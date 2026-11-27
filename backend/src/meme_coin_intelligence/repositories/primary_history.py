"""Append-only primary pair history for one token and one collection."""

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from meme_coin_intelligence.db.models import (
    CollectionRun,
    DataQualityFlag,
    TokenPrimaryPair,
)
from meme_coin_intelligence.quality.primary import PrimaryDecision


def remember_primary_pair(
    session: Session,
    *,
    token_id: uuid.UUID,
    collection_id: uuid.UUID,
    pair_id: uuid.UUID | None,
    pair_address: str | None,
    decision: PrimaryDecision,
    liquidity_known: bool,
    snapshot_ids: list[uuid.UUID],
) -> None:
    """Insert the decision once. Flag snapshots when it differs from the previous one."""
    started_at = session.execute(
        select(CollectionRun.started_at).where(CollectionRun.collection_id == collection_id)
    ).scalar_one()
    inserted = session.execute(
        pg_insert(TokenPrimaryPair)
        .values(
            id=uuid.uuid4(),
            token_id=token_id,
            collection_id=collection_id,
            pair_id=pair_id,
            pair_address=pair_address,
            status=decision.status,
            rule=decision.rule,
            decision_reason=decision.reason,
            liquidity_known=liquidity_known,
            recorded_at=started_at,
        )
        .on_conflict_do_nothing(constraint="uq_token_primary_pairs_token_collection")
        .returning(TokenPrimaryPair.id)
    ).scalar_one_or_none()
    if inserted is None or not snapshot_ids:
        return
    found, previous = _previous_pair_address(
        session,
        token_id=token_id,
        started_at=started_at,
        collection_id=collection_id,
    )
    if not found or previous == pair_address:
        return
    for snapshot_id in snapshot_ids:
        session.add(
            DataQualityFlag(
                id=uuid.uuid4(),
                snapshot_id=snapshot_id,
                field="primary_pair",
                flag_code="primary_pair_changed",
                severity="info",
                details={
                    "previous_pair_address": previous,
                    "pair_address": pair_address,
                },
            )
        )


def _previous_pair_address(
    session: Session,
    *,
    token_id: uuid.UUID,
    started_at,
    collection_id: uuid.UUID,
) -> tuple[bool, str | None]:
    row = session.execute(
        select(TokenPrimaryPair.pair_address)
        .join(CollectionRun, CollectionRun.collection_id == TokenPrimaryPair.collection_id)
        .where(
            TokenPrimaryPair.token_id == token_id,
            TokenPrimaryPair.collection_id != collection_id,
            CollectionRun.started_at < started_at,
        )
        .order_by(CollectionRun.started_at.desc(), TokenPrimaryPair.collection_id.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        return False, None
    return True, row.pair_address
