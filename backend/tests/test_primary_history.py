"""Primary-pair history, change flags, and queryable decision columns."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.solana_keys import address_for
from tests.test_pair_batch import _seed, _session

from meme_coin_intelligence.db.models import DataQualityFlag, TokenPrimaryPair, TokenSnapshot
from meme_coin_intelligence.services.pair_batch import record_pair_batch

_FIRST = datetime(2026, 11, 1, tzinfo=UTC)
_SECOND = datetime(2026, 11, 2, tzinfo=UTC)
_THIRD = datetime(2026, 11, 3, tzinfo=UTC)


def test_same_primary_pair_twice_has_no_change_flag(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    pair = address_for(uuid.uuid4().int)
    raw = [_pair(pair, token, quote, "pumpfun", liquidity=None)]
    first = _record(test_settings, raw, _FIRST, token)
    second = _record(test_settings, raw, _SECOND, token)

    with _session(test_settings) as session:
        assert _changes(session, first) == []
        assert _changes(session, second) == []


def test_primary_pair_change_and_return_are_flagged(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    curve = address_for(uuid.uuid4().int)
    amm = address_for(uuid.uuid4().int)
    first = _record(
        test_settings,
        [_pair(curve, token, quote, "pumpfun", liquidity=4)],
        _FIRST,
        token,
    )
    second = _record(
        test_settings,
        [_pair(amm, token, quote, "pumpswap", liquidity=9)],
        _SECOND,
        token,
    )
    third = _record(
        test_settings,
        [_pair(curve, token, quote, "pumpfun", liquidity=4)],
        _THIRD,
        token,
    )

    with _session(test_settings) as session:
        assert _changes(session, first) == []
        assert _changes(session, second) == [
            {"previous_pair_address": curve, "pair_address": amm}
        ]
        assert _changes(session, third) == [
            {"previous_pair_address": amm, "pair_address": curve}
        ]


def test_decision_reason_and_liquidity_known_are_queryable(test_settings) -> None:
    quote = address_for(uuid.uuid4().int)
    sole_token = address_for(uuid.uuid4().int)
    ranked_token = address_for(uuid.uuid4().int)
    unknown_token = address_for(uuid.uuid4().int)
    sole = _record(
        test_settings,
        [_pair(address_for(uuid.uuid4().int), sole_token, quote, "pumpfun", liquidity=None)],
        _FIRST,
        sole_token,
    )
    ranked = _record(
        test_settings,
        [
            _pair(address_for(uuid.uuid4().int), ranked_token, quote, "pumpswap", liquidity=1),
            _pair(address_for(uuid.uuid4().int), ranked_token, quote, "pumpswap", liquidity=8),
        ],
        _FIRST,
        ranked_token,
    )
    unknown = _record(
        test_settings,
        [
            _pair(
                address_for(uuid.uuid4().int), unknown_token, quote, "meteoradbc", liquidity=None
            ),
            _pair(
                address_for(uuid.uuid4().int), unknown_token, quote, "meteoradbc", liquidity=None
            ),
        ],
        _FIRST,
        unknown_token,
    )

    with _session(test_settings) as session:
        rows = session.execute(
            select(
                TokenPrimaryPair.decision_reason,
                TokenPrimaryPair.liquidity_known,
                func.count(),
            )
            .where(TokenPrimaryPair.collection_id.in_([sole, ranked, unknown]))
            .group_by(TokenPrimaryPair.decision_reason, TokenPrimaryPair.liquidity_known)
        ).all()

    assert set(rows) == {
        ("sole_base_pair", False, 1),
        ("highest_base_liquidity", True, 1),
        ("liquidity_unknown", False, 1),
    }


def _record(settings, raw_pairs: list[dict], captured: datetime, token: str) -> uuid.UUID:
    collection_id, raw_id = _seed(settings, raw_pairs, captured)
    with _session(settings) as session:
        record_pair_batch(
            session,
            collection_id=collection_id,
            raw_payload_id=raw_id,
            researched_address=token,
            captured_at=captured,
            raw_pairs=raw_pairs,
            evaluated_at=captured,
        )
    return collection_id


def _changes(session: Session, collection_id: uuid.UUID) -> list[dict]:
    return [
        row.details
        for row in session.execute(
            select(DataQualityFlag.details)
            .join(TokenSnapshot, TokenSnapshot.id == DataQualityFlag.snapshot_id)
            .where(
                TokenSnapshot.collection_id == collection_id,
                DataQualityFlag.flag_code == "primary_pair_changed",
            )
        )
    ]


def _pair(
    pair: str,
    base: str,
    quote: str,
    dex_id: str,
    *,
    liquidity: int | None,
) -> dict:
    raw = {
        "chainId": "solana",
        "pairAddress": pair,
        "dexId": dex_id,
        "baseToken": {"address": base},
        "quoteToken": {"address": quote},
        "priceUsd": "1",
    }
    if liquidity is not None:
        raw["liquidity"] = {"usd": liquidity}
    return raw
