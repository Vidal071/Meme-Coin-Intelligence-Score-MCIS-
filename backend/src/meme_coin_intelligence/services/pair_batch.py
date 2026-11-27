"""Persist one pair batch in a single transaction.

A failure rolls back tokens, pairs, snapshots, metrics, and quality flags
written for that batch. An existing snapshot for the same pair and collection
is left unchanged, including its flags.
"""

import uuid
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from meme_coin_intelligence.db.models import (
    DataQualityFlag,
    Pair,
    SnapshotMetric,
    Token,
    TokenRole,
    TokenSnapshot,
)
from meme_coin_intelligence.quality.checker import (
    DEFAULT_SNAPSHOT_MAX_AGE_SECONDS,
    check_pair,
)
from meme_coin_intelligence.quality.market_context import pair_type_for
from meme_coin_intelligence.quality.normalizer import normalize_pair
from meme_coin_intelligence.quality.observation import (
    NORMALIZATION_VERSION,
    NormalizedPair,
    QualityFlag,
)
from meme_coin_intelligence.quality.primary import (
    PrimaryDecision,
    decision_flag,
    resolve_primary,
    resolve_primary_v2,
)
from meme_coin_intelligence.repositories.primary_history import remember_primary_pair


def record_pair_batch(
    session: Session,
    *,
    collection_id: uuid.UUID,
    raw_payload_id: uuid.UUID,
    researched_address: str,
    captured_at: datetime,
    raw_pairs: Sequence[Mapping[str, Any]],
    evaluated_at: datetime,
    max_age: timedelta | None = None,
) -> PrimaryDecision:
    age = max_age or timedelta(seconds=DEFAULT_SNAPSHOT_MAX_AGE_SECONDS)
    prepared: list[tuple[NormalizedPair, list[QualityFlag]]] = []
    for raw in raw_pairs:
        if not isinstance(raw, dict):
            continue
        normalized = normalize_pair(raw)
        flags = check_pair(
            normalized,
            raw,
            captured_at=captured_at,
            evaluated_at=evaluated_at,
            max_age=age,
        )
        prepared.append((normalized, flags))
    normalized = [item[0] for item in prepared]
    decision = resolve_primary_v2(researched_address, normalized)
    audit = resolve_primary(researched_address, normalized)
    persist_normalized_batch(
        session,
        collection_id=collection_id,
        raw_payload_id=raw_payload_id,
        researched_address=researched_address,
        captured_at=captured_at,
        pairs=prepared,
        decision=decision,
        audit=audit,
    )
    return decision


def persist_normalized_batch(
    session: Session,
    *,
    collection_id: uuid.UUID,
    raw_payload_id: uuid.UUID,
    researched_address: str,
    captured_at: datetime,
    pairs: Sequence[tuple[NormalizedPair, Sequence[QualityFlag]]],
    decision: PrimaryDecision,
    audit: PrimaryDecision | None = None,
) -> None:
    with _batch_transaction(session):
        researched_token_id: uuid.UUID | None = None
        selected_snapshot_id: uuid.UUID | None = None
        selected_pair_id: uuid.UUID | None = None
        liquidity_known = False
        for pair, flags in pairs:
            if not _identity_complete(pair):
                continue
            stored = _insert_snapshot(
                session,
                collection_id=collection_id,
                raw_payload_id=raw_payload_id,
                researched_address=researched_address,
                captured_at=captured_at,
                pair=pair,
            )
            if stored is None:
                continue
            snapshot_id, pair_id, token_id = stored
            researched_token_id = token_id
            if pair.pair_address == decision.pair_address:
                selected_snapshot_id = snapshot_id
                selected_pair_id = pair_id
                liquidity_known = pair.liquidity_usd is not None
            _insert_metrics(session, snapshot_id, pair)
            _insert_flags(session, snapshot_id, flags)
            _insert_flags(session, snapshot_id, [_decision_flag(pair, decision)])
            if audit is not None:
                _insert_flags(
                    session,
                    snapshot_id,
                    [_decision_flag(pair, audit, field="primary_pair_v1")],
                )
        if researched_token_id is not None:
            targets = [selected_snapshot_id] if selected_snapshot_id is not None else []
            remember_primary_pair(
                session,
                token_id=researched_token_id,
                collection_id=collection_id,
                pair_id=selected_pair_id,
                pair_address=decision.pair_address,
                decision=decision,
                liquidity_known=liquidity_known,
                snapshot_ids=targets,
            )
        session.flush()


def _identity_complete(pair: NormalizedPair) -> bool:
    return bool(
        pair.chain
        and pair.pair_address
        and pair.dex_id
        and pair.base_address
        and pair.quote_address
    )


def _insert_snapshot(
    session: Session,
    *,
    collection_id: uuid.UUID,
    raw_payload_id: uuid.UUID,
    researched_address: str,
    captured_at: datetime,
    pair: NormalizedPair,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID] | None:
    base_id = _token(session, pair.chain or "", pair.base_address or "")
    quote_id = _token(session, pair.chain or "", pair.quote_address or "")
    _assign_role(session, base_id, "base")
    _assign_role(session, quote_id, "quote")
    pair_id = _pair(session, pair, base_id, quote_id)
    token_id = quote_id if pair.quote_address == researched_address else base_id
    snapshot_id = uuid.uuid4()
    inserted = session.execute(
        pg_insert(TokenSnapshot)
        .values(
            id=snapshot_id,
            token_id=token_id,
            pair_id=pair_id,
            collection_id=collection_id,
            captured_at=captured_at,
            source_timestamp=pair.source_timestamp,
            raw_payload_id=raw_payload_id,
            normalization_version=pair.normalization_version or NORMALIZATION_VERSION,
            price=pair.price,
            liquidity=pair.liquidity_usd,
            pair_created_at=pair.source_timestamp,
        )
        .on_conflict_do_nothing(constraint="uq_token_snapshots_pair_collection")
        .returning(TokenSnapshot.id)
    ).scalar_one_or_none()
    if inserted is None:
        return None
    return inserted, pair_id, token_id


def _insert_metrics(session: Session, snapshot_id: uuid.UUID, pair: NormalizedPair) -> None:
    for window in pair.windows:
        session.add(
            SnapshotMetric(
                snapshot_id=snapshot_id,
                window=window.window,
                price_change=window.price_change,
                volume=window.volume,
                buys=window.buys,
                sells=window.sells,
            )
        )


def _insert_flags(
    session: Session, snapshot_id: uuid.UUID, flags: Sequence[QualityFlag]
) -> None:
    for flag in flags:
        session.add(
            DataQualityFlag(
                id=uuid.uuid4(),
                snapshot_id=snapshot_id,
                field=flag.field,
                flag_code=flag.flag_code,
                severity=flag.severity,
                details=flag.details,
            )
        )


def _decision_flag(
    pair: NormalizedPair,
    decision: PrimaryDecision,
    *,
    field: str = "primary_pair",
) -> QualityFlag:
    return decision_flag(pair.pair_address, decision, field=field)


def _token(session: Session, chain: str, address: str) -> uuid.UUID:
    token_id = uuid.uuid4()
    inserted = session.execute(
        pg_insert(Token)
        .values(id=token_id, chain=chain, address=address)
        .on_conflict_do_nothing(constraint="uq_tokens_chain_address")
        .returning(Token.id)
    ).scalar_one_or_none()
    if inserted is not None:
        return inserted
    return session.execute(
        select(Token.id).where(Token.chain == chain, Token.address == address)
    ).scalar_one()


def _pair(
    session: Session, pair: NormalizedPair, base_id: uuid.UUID, quote_id: uuid.UUID
) -> uuid.UUID:
    pair_id = uuid.uuid4()
    inserted = session.execute(
        pg_insert(Pair)
        .values(
            id=pair_id,
            chain=pair.chain,
            pair_address=pair.pair_address,
            base_token_id=base_id,
            quote_token_id=quote_id,
            dex_id=pair.dex_id,
            pair_type=pair_type_for(pair.dex_id or ""),
        )
        .on_conflict_do_nothing(constraint="uq_pairs_chain_pair_address")
        .returning(Pair.id)
    ).scalar_one_or_none()
    if inserted is not None:
        return inserted
    return session.execute(
        select(Pair.id).where(Pair.chain == pair.chain, Pair.pair_address == pair.pair_address)
    ).scalar_one()


def _assign_role(session: Session, token_id: uuid.UUID, side: str) -> None:
    inserted = session.execute(
        pg_insert(TokenRole)
        .values(token_id=token_id, role=side)
        .on_conflict_do_nothing(index_elements=["token_id"])
        .returning(TokenRole.token_id)
    ).scalar_one_or_none()
    if inserted is not None:
        return
    current = session.execute(
        select(TokenRole.role).where(TokenRole.token_id == token_id)
    ).scalar_one()
    if current == side or current == "both":
        return
    session.execute(update(TokenRole).where(TokenRole.token_id == token_id).values(role="both"))


@contextmanager
def _batch_transaction(session: Session):
    if session.in_transaction():
        with session.begin_nested():
            yield
        return
    with session.begin():
        yield
