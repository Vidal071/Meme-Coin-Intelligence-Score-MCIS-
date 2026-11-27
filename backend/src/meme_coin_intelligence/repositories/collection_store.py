"""Persist one DEX Screener collection without duplicating a re-run."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import cast, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from meme_coin_intelligence.analytics.candles import MinuteCandle
from meme_coin_intelligence.collectors.labels import DEXSCREENER_SOURCE, GECKOTERMINAL_SOURCE
from meme_coin_intelligence.collectors.normalize import NORMALIZATION_VERSION, PairObservation
from meme_coin_intelligence.collectors.source import FetchResult
from meme_coin_intelligence.db.models import (
    CollectionRun,
    DataQualityFlag,
    MarketCandle,
    Pair,
    RawPayload,
    SnapshotMetric,
    Token,
    TokenRole,
    TokenSecuritySnapshot,
    TokenSnapshot,
)
from meme_coin_intelligence.quality.market_context import (
    COMMON_QUOTE_ADDRESSES,
    DOCUMENTED_PAIR_TYPES,
    pair_type_for,
    uncommon_quote_flag,
    window_age_flags,
)
from meme_coin_intelligence.quality.primary import PrimaryDecision, decision_flag
from meme_coin_intelligence.repositories.primary_history import remember_primary_pair


@dataclass(frozen=True)
class StoredResponse:
    raw_payload_id: uuid.UUID
    inserted: bool


class CollectionStore(Protocol):
    def begin_run(self, collection_id: uuid.UUID, started_at: datetime) -> None:
        """Create the run when this id is new."""

    def save_response(
        self, collection_id: uuid.UUID, fetched: FetchResult, fetched_at: datetime, *,
        source: str = DEXSCREENER_SOURCE,
    ) -> StoredResponse:
        """Store the raw response once per collection, endpoint, and params."""

    def save_security_evidence(
        self, collection_id: uuid.UUID, token_address: str, raw_payload_id: uuid.UUID,
        captured_at: datetime, *, provider: str,
        normalized_evidence: dict[str, Any] | None = None,
        normalization_version: int = 1,
    ) -> bool:
        """Insert an immutable provider evidence link for a Solana token."""

    def save_pair(
        self,
        collection_id: uuid.UUID,
        raw_payload_id: uuid.UUID,
        observation: PairObservation,
        captured_at: datetime,
    ) -> bool:
        """Insert the snapshot when this pair is new for the run."""

    def save_candles(
        self,
        collection_id: uuid.UUID,
        token_address: str,
        pair_address: str,
        raw_payload_id: uuid.UUID,
        observed_at: datetime,
        candles: list[MinuteCandle],
    ) -> int:
        """Insert append-only normalized candles linked to their raw response."""

    def record_primary_decision(
        self,
        collection_id: uuid.UUID,
        observations: list[PairObservation],
        decision: PrimaryDecision,
        field: str = "primary_pair",
    ) -> None:
        """Store the primary-pair reason on snapshots from this collection."""

    def finish_run(
        self,
        collection_id: uuid.UUID,
        *,
        finished_at: datetime,
        status: str,
        candidates: int,
        succeeded: int,
        skipped: int,
        failed: int,
        error_summary: str | None,
    ) -> None:
        """Write the closing counters."""


class SqlCollectionStore:
    def __init__(
        self,
        session: Session,
        *,
        pair_types: dict[str, str] | None = None,
        common_quotes: list[str] | tuple[str, ...] | None = None,
        collector_interval_seconds: float | None = None,
        config_version: str | None = None,
    ) -> None:
        self._session = session
        self._pair_types = dict(DOCUMENTED_PAIR_TYPES if pair_types is None else pair_types)
        self._common_quotes = tuple(
            COMMON_QUOTE_ADDRESSES if common_quotes is None else common_quotes
        )
        self._collector_interval_seconds = collector_interval_seconds
        self._config_version = config_version

    def begin_run(self, collection_id: uuid.UUID, started_at: datetime) -> None:
        exists = self._session.get(CollectionRun, collection_id)
        if exists is not None:
            return
        self._session.add(
            CollectionRun(
                collection_id=collection_id,
                source=DEXSCREENER_SOURCE,
                started_at=started_at,
                finished_at=None,
                status="started",
                candidates=0,
                succeeded=0,
                skipped=0,
                failed=0,
                error_summary=None,
                collector_interval_seconds=_interval_value(self._collector_interval_seconds),
                config_version=self._config_version,
            )
        )
        self._session.flush()

    def save_response(
        self, collection_id: uuid.UUID, fetched: FetchResult, fetched_at: datetime, *,
        source: str = DEXSCREENER_SOURCE,
    ) -> StoredResponse:
        payload = _stored_payload(fetched)
        raw_id = uuid.uuid4()
        statement = (
            pg_insert(RawPayload)
            .values(
                id=raw_id,
                collection_id=collection_id,
                source=source,
                endpoint=fetched.endpoint,
                request_params=fetched.request_params,
                fetched_at=fetched_at,
                http_status=fetched.http_status,
                payload=payload,
                payload_hash=_hash(fetched),
            )
            .on_conflict_do_nothing(constraint="uq_raw_payloads_collection_endpoint_params")
            .returning(RawPayload.id)
        )
        inserted_id = self._session.execute(statement).scalar_one_or_none()
        if inserted_id is not None:
            return StoredResponse(inserted_id, True)
        existing = self._session.execute(
            select(RawPayload.id).where(
                RawPayload.collection_id == collection_id,
                RawPayload.endpoint == fetched.endpoint,
                RawPayload.request_params == fetched.request_params,
            )
        ).scalar_one()
        return StoredResponse(existing, False)

    def save_security_evidence(
        self,
        collection_id: uuid.UUID,
        token_address: str,
        raw_payload_id: uuid.UUID,
        captured_at: datetime,
        *,
        provider: str,
        normalized_evidence: dict[str, Any] | None = None,
        normalization_version: int = 1,
    ) -> bool:
        """Insert an immutable evidence link; unknown normalized values remain NULL."""
        token_id = self._session.execute(
            select(Token.id).where(Token.chain == "solana", Token.address == token_address)
        ).scalar_one_or_none()
        if token_id is None:
            raise LookupError("security evidence token does not exist")
        inserted = self._session.execute(
            pg_insert(TokenSecuritySnapshot)
            .values(
                id=uuid.uuid4(),
                token_id=token_id,
                collection_id=collection_id,
                raw_payload_id=raw_payload_id,
                provider=provider,
                captured_at=captured_at,
                normalization_version=normalization_version,
                normalized_evidence=normalized_evidence,
            )
            .on_conflict_do_nothing(constraint="uq_token_security_token_provider_collection")
            .returning(TokenSecuritySnapshot.id)
        ).scalar_one_or_none()
        self._session.flush()
        return inserted is not None

    def save_pair(
        self,
        collection_id: uuid.UUID,
        raw_payload_id: uuid.UUID,
        observation: PairObservation,
        captured_at: datetime,
    ) -> bool:
        base_id = self._token(observation.chain, observation.base_address)
        quote_id = self._token(observation.chain, observation.quote_address)
        self._assign_role(base_id, "base")
        self._assign_role(quote_id, "quote")
        pair_id = self._pair(observation, base_id, quote_id)
        researched_is_base = observation.researched_address == observation.base_address
        token_id = base_id if researched_is_base else quote_id
        snapshot_id = uuid.uuid4()
        inserted = self._session.execute(
            pg_insert(TokenSnapshot)
            .values(
                id=snapshot_id,
                token_id=token_id,
                pair_id=pair_id,
                collection_id=collection_id,
                captured_at=captured_at,
                source_timestamp=None,
                raw_payload_id=raw_payload_id,
                normalization_version=NORMALIZATION_VERSION,
                price=observation.price,
                liquidity=observation.liquidity,
                pair_created_at=observation.pair_created_at,
            )
            .on_conflict_do_nothing(constraint="uq_token_snapshots_pair_collection")
            .returning(TokenSnapshot.id)
        ).scalar_one_or_none()
        if inserted is None:
            return False
        for metric in observation.metrics:
            self._session.add(
                SnapshotMetric(
                    snapshot_id=inserted,
                    window=metric.window,
                    price_change=metric.price_change,
                    volume=metric.volume,
                    buys=metric.buys,
                    sells=metric.sells,
                )
            )
        for flag in observation.flags:
            self._add_flag(inserted, flag.field, flag.flag_code, flag.severity, flag.details)
        for flag in window_age_flags(observation.pair_created_at, captured_at):
            self._add_flag(inserted, flag.field, flag.flag_code, flag.severity, flag.details)
        quote_flag = uncommon_quote_flag(observation.quote_address, self._common_quotes)
        if quote_flag is not None:
            self._add_flag(
                inserted,
                quote_flag.field,
                quote_flag.flag_code,
                quote_flag.severity,
                quote_flag.details,
            )
        self._session.flush()
        return True

    def save_candles(
        self,
        collection_id: uuid.UUID,
        token_address: str,
        pair_address: str,
        raw_payload_id: uuid.UUID,
        observed_at: datetime,
        candles: list[MinuteCandle],
    ) -> int:
        identity = self._session.execute(
            select(Token.id, Pair.id)
            .join(Pair, Pair.base_token_id == Token.id)
            .where(
                Token.chain == "solana",
                Token.address == token_address,
                Pair.chain == "solana",
                Pair.pair_address == pair_address,
            )
        ).one_or_none()
        if identity is None:
            raise LookupError("selected Solana token/pair does not exist")
        token_id, pair_id = identity
        inserted = 0
        for candle in candles:
            statement = (
                pg_insert(MarketCandle)
                .values(
                    id=uuid.uuid4(),
                    token_id=token_id,
                    pair_id=pair_id,
                    collection_id=collection_id,
                    raw_payload_id=raw_payload_id,
                    provider=GECKOTERMINAL_SOURCE,
                    interval="1m",
                    opened_at=candle.opened_at,
                    observed_at=observed_at,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=candle.volume,
                    quality_flags=list(candle.quality_flags) or None,
                    normalization_version=1,
                )
                .on_conflict_do_nothing(constraint="uq_market_candles_collection_pair_open")
                .returning(MarketCandle.id)
            )
            inserted += self._session.execute(statement).scalar_one_or_none() is not None
        self._session.flush()
        return inserted

    def _add_flag(
        self,
        snapshot_id: uuid.UUID,
        field_name: str,
        flag_code: str,
        severity: str,
        details: dict[str, Any] | None,
    ) -> None:
        self._session.add(
            DataQualityFlag(
                id=uuid.uuid4(),
                snapshot_id=snapshot_id,
                field=field_name,
                flag_code=flag_code,
                severity=severity,
                details=details,
            )
        )

    def record_primary_decision(
        self,
        collection_id: uuid.UUID,
        observations: list[PairObservation],
        decision: PrimaryDecision,
        field: str = "primary_pair",
    ) -> None:
        selected_snapshot_id: uuid.UUID | None = None
        selected_pair_id: uuid.UUID | None = None
        liquidity_known = False
        token_id: uuid.UUID | None = None
        for observation in observations:
            located = self._session.execute(
                select(TokenSnapshot.id, Pair.id)
                .join(Pair, Pair.id == TokenSnapshot.pair_id)
                .where(
                    TokenSnapshot.collection_id == collection_id,
                    Pair.chain == observation.chain,
                    Pair.pair_address == observation.pair_address,
                )
            ).one_or_none()
            if located is None:
                continue
            snapshot_id, pair_id = located
            if token_id is None:
                token_id = self._session.execute(
                    select(Token.id).where(
                        Token.chain == observation.chain,
                        Token.address == observation.researched_address,
                    )
                ).scalar_one()
            if observation.pair_address == decision.pair_address:
                selected_snapshot_id = snapshot_id
                selected_pair_id = pair_id
                liquidity_known = observation.liquidity is not None
            flag = decision_flag(observation.pair_address, decision, field=field)
            existing = self._session.execute(
                select(DataQualityFlag.id).where(
                    DataQualityFlag.snapshot_id == snapshot_id,
                    DataQualityFlag.field == flag.field,
                )
            ).scalar_one_or_none()
            if existing is not None:
                continue
            self._session.add(
                DataQualityFlag(
                    id=uuid.uuid4(),
                    snapshot_id=snapshot_id,
                    field=flag.field,
                    flag_code=flag.flag_code,
                    severity=flag.severity,
                    details=flag.details,
                )
            )
        if field == "primary_pair" and token_id is not None:
            targets = [selected_snapshot_id] if selected_snapshot_id is not None else []
            remember_primary_pair(
                self._session,
                token_id=token_id,
                collection_id=collection_id,
                pair_id=selected_pair_id,
                pair_address=decision.pair_address,
                decision=decision,
                liquidity_known=liquidity_known,
                snapshot_ids=targets,
            )
        self._session.flush()

    def finish_run(
        self,
        collection_id: uuid.UUID,
        *,
        finished_at: datetime,
        status: str,
        candidates: int,
        succeeded: int,
        skipped: int,
        failed: int,
        error_summary: str | None,
    ) -> None:
        run = self._session.get(CollectionRun, collection_id)
        if run is None:
            raise LookupError("collection run does not exist")
        run.finished_at = finished_at
        run.status = status
        run.candidates = candidates
        run.succeeded = succeeded
        run.skipped = skipped
        run.failed = failed
        run.error_summary = error_summary
        self._session.flush()

    def _token(self, chain: str, address: str) -> uuid.UUID:
        token_id = uuid.uuid4()
        inserted = self._session.execute(
            pg_insert(Token)
            .values(id=token_id, chain=chain, address=address)
            .on_conflict_do_nothing(constraint="uq_tokens_chain_address")
            .returning(Token.id)
        ).scalar_one_or_none()
        if inserted is not None:
            return inserted
        return self._session.execute(
            select(Token.id).where(Token.chain == chain, Token.address == address)
        ).scalar_one()

    def _pair(
        self, observation: PairObservation, base_id: uuid.UUID, quote_id: uuid.UUID
    ) -> uuid.UUID:
        pair_id = uuid.uuid4()
        inserted = self._session.execute(
            pg_insert(Pair)
            .values(
                id=pair_id,
                chain=observation.chain,
                pair_address=observation.pair_address,
                base_token_id=base_id,
                quote_token_id=quote_id,
                dex_id=observation.dex_id,
                pair_type=pair_type_for(observation.dex_id, self._pair_types),
            )
            .on_conflict_do_nothing(constraint="uq_pairs_chain_pair_address")
            .returning(Pair.id)
        ).scalar_one_or_none()
        if inserted is not None:
            return inserted
        return self._session.execute(
            select(Pair.id).where(
                Pair.chain == observation.chain,
                Pair.pair_address == observation.pair_address,
            )
        ).scalar_one()

    def _assign_role(self, token_id: uuid.UUID, side: str) -> None:
        inserted = self._session.execute(
            pg_insert(TokenRole)
            .values(token_id=token_id, role=side)
            .on_conflict_do_nothing(index_elements=["token_id"])
            .returning(TokenRole.token_id)
        ).scalar_one_or_none()
        if inserted is not None:
            return
        current = self._session.execute(
            select(TokenRole.role).where(TokenRole.token_id == token_id)
        ).scalar_one()
        if current == side or current == "both":
            return
        self._session.execute(
            update(TokenRole).where(TokenRole.token_id == token_id).values(role="both")
        )


def _stored_payload(fetched: FetchResult) -> Any:
    if (
        fetched.transport_error is None
        and fetched.parse_error is None
        and fetched.parsed is not None
    ):
        return cast(literal(fetched.raw_body.decode("utf-8")), JSONB)
    return _payload_document(fetched)


def _payload_document(fetched: FetchResult) -> Any:
    if fetched.transport_error is not None:
        return {"transport_error": fetched.transport_error}
    if fetched.parse_error is not None:
        return {"raw_text": fetched.raw_body.decode("utf-8", errors="replace")}
    if fetched.parsed is None:
        return {"raw_text": ""}
    return fetched.parsed


def _hash(fetched: FetchResult) -> str:
    body = fetched.raw_body or json.dumps(
        {"transport_error": fetched.transport_error}, separators=(",", ":")
    ).encode()
    return hashlib.sha256(body).hexdigest()


def _interval_value(seconds: float | None) -> Decimal | None:
    if seconds is None:
        return None
    return Decimal(str(seconds))
