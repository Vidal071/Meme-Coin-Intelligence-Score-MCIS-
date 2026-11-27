"""One transaction per normalized pair batch."""

import copy
import hashlib
import json
import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from tests.solana_keys import address_for
from tests.test_quality import _market

from meme_coin_intelligence.db.models import (
    CollectionRun,
    DataQualityFlag,
    Pair,
    RawPayload,
    SnapshotMetric,
    Token,
    TokenRole,
    TokenSnapshot,
)
from meme_coin_intelligence.db.session import create_db_engine
from meme_coin_intelligence.quality.normalizer import normalize_pair
from meme_coin_intelligence.quality.observation import WindowObservation
from meme_coin_intelligence.quality.primary import PrimaryDecision
from meme_coin_intelligence.services.pair_batch import persist_normalized_batch, record_pair_batch


def test_null_zero_and_negative_are_stored_unchanged(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    missing = {
        "chainId": "solana",
        "pairAddress": address_for(uuid.uuid4().int),
        "dexId": "raydium",
        "baseToken": {"address": token},
        "quoteToken": {"address": quote},
    }
    zero = _market(address_for(uuid.uuid4().int), token, quote, price="0", liquidity=0, volume=0)
    negative = _market(
        address_for(uuid.uuid4().int),
        token,
        quote,
        price="-1.25",
        liquidity=-4,
        volume=-8,
        buys=-2,
        sells=-1,
    )
    original = copy.deepcopy([missing, zero, negative])
    captured = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    collection_id, raw_id = _seed(test_settings, original, captured)

    with _session(test_settings) as session:
        record_pair_batch(
            session,
            collection_id=collection_id,
            raw_payload_id=raw_id,
            researched_address=token,
            captured_at=captured,
            raw_pairs=original,
            evaluated_at=captured,
            max_age=timedelta(seconds=900),
        )
    assert original[2]["priceUsd"] == "-1.25"
    assert original[2]["liquidity"]["usd"] == -4

    with _session(test_settings) as session:
        stored = _snapshots(session, collection_id)
        by_price = {row.price: row for row in stored}
        assert set(by_price) == {None, Decimal("0"), Decimal("-1.25")}
        assert by_price[None].liquidity is None
        assert by_price[Decimal("0")].liquidity == Decimal("0")
        assert by_price[Decimal("-1.25")].liquidity == Decimal("-4")
        assert by_price[Decimal("-1.25")].normalization_version == 1
        assert by_price[Decimal("-1.25")].source_timestamp is not None
        negative_volume = session.scalar(
            select(SnapshotMetric.volume).where(
                SnapshotMetric.snapshot_id == by_price[Decimal("-1.25")].id,
                SnapshotMetric.window == "24h",
            )
        )
        assert negative_volume == Decimal("-8")
        codes = set(
            session.execute(
                select(DataQualityFlag.field, DataQualityFlag.flag_code)
                .join(TokenSnapshot, TokenSnapshot.id == DataQualityFlag.snapshot_id)
                .where(TokenSnapshot.collection_id == collection_id)
            ).all()
        )
        assert ("price", "missing") in codes
        assert ("price", "zero_value") in codes
        assert ("price", "negative_value") in codes
        assert ("liquidity", "negative_value") in codes
        payload = session.get(RawPayload, raw_id)
        assert payload is not None
        assert payload.payload[2]["priceUsd"] == "-1.25"


def test_reversed_base_and_null_liquidity_reasons_are_stored(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    other = address_for(uuid.uuid4().int)
    captured = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    reversed_pair = _market(address_for(uuid.uuid4().int), other, token, liquidity=500)
    unknown_a = {
        "chainId": "solana",
        "pairAddress": address_for(uuid.uuid4().int),
        "dexId": "raydium",
        "baseToken": {"address": token},
        "quoteToken": {"address": other},
    }
    unknown_b = {
        "chainId": "solana",
        "pairAddress": address_for(uuid.uuid4().int),
        "dexId": "raydium",
        "baseToken": {"address": token},
        "quoteToken": {"address": other},
    }
    quote_collection, quote_raw = _seed(test_settings, [reversed_pair], captured)
    null_collection, null_raw = _seed(test_settings, [unknown_a, unknown_b], captured)

    with _session(test_settings) as session:
        quote_decision = record_pair_batch(
            session,
            collection_id=quote_collection,
            raw_payload_id=quote_raw,
            researched_address=token,
            captured_at=captured,
            raw_pairs=[reversed_pair],
            evaluated_at=captured,
        )
        null_decision = record_pair_batch(
            session,
            collection_id=null_collection,
            raw_payload_id=null_raw,
            researched_address=token,
            captured_at=captured,
            raw_pairs=[unknown_a, unknown_b],
            evaluated_at=captured,
        )

    assert quote_decision.status == "unresolved"
    assert quote_decision.reason == "no_base_pair"
    assert null_decision.status == "unresolved"
    assert null_decision.reason == "liquidity_unknown"
    with _session(test_settings) as session:
        quote_token_id = session.scalar(
            select(TokenSnapshot.token_id)
            .join(Token, Token.id == TokenSnapshot.token_id)
            .where(TokenSnapshot.collection_id == quote_collection)
        )
        researched = session.scalar(select(Token.id).where(Token.address == token))
        assert quote_token_id == researched
        assert _reasons(session, quote_collection) == {("primary_unresolved", "no_base_pair")}
        assert _reasons(session, null_collection) == {("primary_unresolved", "liquidity_unknown")}


def test_liquidity_tie_reason_is_stored(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    left, right = sorted((address_for(uuid.uuid4().int), address_for(uuid.uuid4().int)))
    raw_pairs = [
        _market(right, token, quote, liquidity=10),
        _market(left, token, quote, liquidity=10),
    ]
    captured = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    collection_id, raw_id = _seed(test_settings, raw_pairs, captured)

    with _session(test_settings) as session:
        decision = record_pair_batch(
            session,
            collection_id=collection_id,
            raw_payload_id=raw_id,
            researched_address=token,
            captured_at=captured,
            raw_pairs=raw_pairs,
            evaluated_at=captured,
        )
    assert decision.reason == "tie_pair_address"
    assert decision.pair_address == left
    with _session(test_settings) as session:
        selected = session.execute(
            select(Pair.pair_address, DataQualityFlag.details)
            .join(TokenSnapshot, TokenSnapshot.pair_id == Pair.id)
            .join(DataQualityFlag, DataQualityFlag.snapshot_id == TokenSnapshot.id)
            .where(
                TokenSnapshot.collection_id == collection_id,
                DataQualityFlag.field == "primary_pair",
                DataQualityFlag.flag_code == "primary_selected",
            )
        ).one()
        audit = session.execute(
            select(DataQualityFlag.details)
            .join(TokenSnapshot, TokenSnapshot.id == DataQualityFlag.snapshot_id)
            .where(
                TokenSnapshot.collection_id == collection_id,
                DataQualityFlag.field == "primary_pair_v1",
                DataQualityFlag.flag_code == "primary_selected",
            )
        ).one()
        assert selected.pair_address == left
        assert selected.details["reason"] == "tie_pair_address"
        assert selected.details["rule"] == "base_liquidity_v2"
        assert selected.details["rule_version"] == "v2"
        assert audit.details["rule"] == "base_liquidity_v1"
        assert audit.details["rule_version"] == "v1_audit"


def test_repeating_a_batch_does_not_duplicate_rows(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    raw_pairs = [_market(address_for(uuid.uuid4().int), token, quote, liquidity=12, volume=3)]
    captured = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    collection_id, raw_id = _seed(test_settings, raw_pairs, captured)

    def run() -> None:
        with _session(test_settings) as session:
            record_pair_batch(
                session,
                collection_id=collection_id,
                raw_payload_id=raw_id,
                researched_address=token,
                captured_at=captured,
                raw_pairs=raw_pairs,
                evaluated_at=captured,
            )

    run()
    first = _counts(test_settings, collection_id, [token, quote])
    run()
    second = _counts(test_settings, collection_id, [token, quote])

    assert first == second
    assert first["snapshots"] == 1
    assert first["metrics"] == 4
    assert first["tokens"] == 2
    assert first["flags"] >= 1


def test_failed_batch_rolls_back_earlier_rows(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    first = normalize_pair(_market(address_for(uuid.uuid4().int), token, quote, liquidity=3))
    second = replace(
        normalize_pair(_market(address_for(uuid.uuid4().int), token, quote, liquidity=4)),
        windows=(WindowObservation("bad", None, None, None, None),),
    )
    captured = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    collection_id, raw_id = _seed(test_settings, [], captured)
    decision = PrimaryDecision("selected", "highest_base_liquidity", first.pair_address)

    with _session(test_settings) as session, pytest.raises(IntegrityError):
        persist_normalized_batch(
            session,
            collection_id=collection_id,
            raw_payload_id=raw_id,
            researched_address=token,
            captured_at=captured,
            pairs=[(first, []), (second, [])],
            decision=decision,
        )

    with _session(test_settings) as session:
        assert session.get(CollectionRun, collection_id) is not None
        remaining = session.scalar(
            select(func.count()).select_from(Token).where(Token.address == token)
        )
        assert remaining == 0
        snapshots = session.scalar(
            select(func.count())
            .select_from(TokenSnapshot)
            .where(TokenSnapshot.collection_id == collection_id)
        )
        assert snapshots == 0


def test_token_seen_as_base_and_quote_is_marked_both(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    other = address_for(uuid.uuid4().int)
    raw_pairs = [
        _market(address_for(uuid.uuid4().int), token, other, liquidity=1),
        _market(address_for(uuid.uuid4().int), other, token, liquidity=2),
    ]
    captured = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    collection_id, raw_id = _seed(test_settings, raw_pairs, captured)

    with _session(test_settings) as session:
        record_pair_batch(
            session,
            collection_id=collection_id,
            raw_payload_id=raw_id,
            researched_address=token,
            captured_at=captured,
            raw_pairs=raw_pairs,
            evaluated_at=captured,
        )
        roles = dict(
            session.execute(select(Token.address, TokenRole.role).join(TokenRole)).all()
        )

    assert roles[token] == "both"
    assert roles[other] == "both"


def _snapshots(session: Session, collection_id: uuid.UUID) -> list[TokenSnapshot]:
    return list(
        session.scalars(select(TokenSnapshot).where(TokenSnapshot.collection_id == collection_id))
    )


def _reasons(session: Session, collection_id: uuid.UUID) -> set[tuple[str, str]]:
    rows = session.execute(
        select(DataQualityFlag.flag_code, DataQualityFlag.details)
        .join(TokenSnapshot, TokenSnapshot.id == DataQualityFlag.snapshot_id)
        .where(
            TokenSnapshot.collection_id == collection_id,
            DataQualityFlag.field == "primary_pair",
        )
    ).all()
    return {(row.flag_code, row.details["reason"]) for row in rows}


def _counts(settings, collection_id: uuid.UUID, addresses: list[str]) -> dict[str, int]:
    with _session(settings) as session:
        snapshot_ids = select(TokenSnapshot.id).where(TokenSnapshot.collection_id == collection_id)
        return {
            "snapshots": session.scalar(
                select(func.count()).select_from(TokenSnapshot).where(
                    TokenSnapshot.collection_id == collection_id
                )
            )
            or 0,
            "metrics": session.scalar(
                select(func.count()).select_from(SnapshotMetric).where(
                    SnapshotMetric.snapshot_id.in_(snapshot_ids)
                )
            )
            or 0,
            "flags": session.scalar(
                select(func.count()).select_from(DataQualityFlag).where(
                    DataQualityFlag.snapshot_id.in_(snapshot_ids)
                )
            )
            or 0,
            "tokens": session.scalar(
                select(func.count()).select_from(Token).where(Token.address.in_(addresses))
            )
            or 0,
        }


def _seed(settings, payload: list, captured: datetime) -> tuple[uuid.UUID, uuid.UUID]:
    collection_id = uuid.uuid4()
    raw_id = uuid.uuid4()
    body = json.dumps(payload).encode()
    with _session(settings) as session:
        session.add(
            CollectionRun(
                collection_id=collection_id,
                source="dexscreener",
                started_at=captured,
                status="started",
                candidates=0,
                succeeded=0,
                skipped=0,
                failed=0,
            )
        )
        session.add(
            RawPayload(
                id=raw_id,
                collection_id=collection_id,
                source="dexscreener",
                endpoint="/tokens/v1/solana/batch",
                request_params={"collection": str(collection_id)},
                fetched_at=captured,
                http_status=200,
                payload=payload,
                payload_hash=hashlib.sha256(body).hexdigest(),
            )
        )
        session.commit()
    return collection_id, raw_id


@contextmanager
def _session(settings):
    engine = create_db_engine(settings.database_url)
    session = Session(engine)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
