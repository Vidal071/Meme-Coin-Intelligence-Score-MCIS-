"""Read-only collector operations report.

Rates are NULL when the selected runs contain no sample for that rate.
A measured zero stays zero.
"""

import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from meme_coin_intelligence.db.models import (
    CollectionRun,
    DataQualityFlag,
    RawPayload,
    TokenSnapshot,
)

_PRIMARY_CODES = ("primary_selected", "primary_not_selected", "primary_unresolved")


def build_collector_report(session: Session, *, now: datetime, limit: int) -> dict[str, Any]:
    runs = list(
        session.scalars(
            select(CollectionRun).order_by(CollectionRun.started_at.desc()).limit(limit)
        )
    )
    run_ids = [run.collection_id for run in runs]
    last_snapshot = session.scalar(select(func.max(TokenSnapshot.captured_at)))
    if last_snapshot is None:
        freshness: dict[str, Any] = {"last_snapshot_at": None, "age_seconds": None}
    else:
        freshness = {
            "last_snapshot_at": last_snapshot,
            "age_seconds": (now - last_snapshot).total_seconds(),
        }
    return {
        "runs": [_run_row(run) for run in runs],
        "freshness": freshness,
        "null_rate": _null_rate(session, run_ids),
        "duplicate_rate": _duplicate_rate(session, run_ids),
        "unresolved_pair_rate": _unresolved_rate(session, run_ids),
    }


def _run_row(run: CollectionRun) -> dict[str, Any]:
    if run.finished_at is None:
        duration = None
    else:
        duration = (run.finished_at - run.started_at).total_seconds()
    return {
        "collection_id": str(run.collection_id),
        "source": run.source,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "duration_seconds": duration,
        "candidates": run.candidates,
        "succeeded": run.succeeded,
        "skipped": run.skipped,
        "failed": run.failed,
        "reason": _reason(run.error_summary),
    }


def _null_rate(session: Session, run_ids: list[uuid.UUID]) -> float | None:
    if not run_ids:
        return None
    snapshots, null_price, null_liquidity = session.execute(
        select(
            func.count(TokenSnapshot.id),
            func.count(TokenSnapshot.id).filter(TokenSnapshot.price.is_(None)),
            func.count(TokenSnapshot.id).filter(TokenSnapshot.liquidity.is_(None)),
        ).where(TokenSnapshot.collection_id.in_(run_ids))
    ).one()
    return _ratio(int(null_price) + int(null_liquidity), int(snapshots) * 2)


def _duplicate_rate(session: Session, run_ids: list[uuid.UUID]) -> float | None:
    if not run_ids:
        return None
    total = session.scalar(
        select(func.count()).select_from(RawPayload).where(RawPayload.collection_id.in_(run_ids))
    )
    if not total:
        return None
    older = aliased(RawPayload)
    duplicates = session.scalar(
        select(func.count())
        .select_from(RawPayload)
        .where(
            RawPayload.collection_id.in_(run_ids),
            exists(
                select(older.id).where(
                    older.payload_hash == RawPayload.payload_hash,
                    or_(
                        older.fetched_at < RawPayload.fetched_at,
                        and_(
                            older.fetched_at == RawPayload.fetched_at,
                            older.id < RawPayload.id,
                        ),
                    ),
                )
            ),
        )
    )
    return _ratio(int(duplicates or 0), int(total))


def _unresolved_rate(session: Session, run_ids: list[uuid.UUID]) -> float | None:
    if not run_ids:
        return None
    joined = (
        select(DataQualityFlag.flag_code)
        .join(TokenSnapshot, TokenSnapshot.id == DataQualityFlag.snapshot_id)
        .where(
            TokenSnapshot.collection_id.in_(run_ids),
            DataQualityFlag.field == "primary_pair",
            DataQualityFlag.flag_code.in_(_PRIMARY_CODES),
        )
    )
    total = session.scalar(select(func.count()).select_from(joined.subquery()))
    if not total:
        return None
    unresolved = session.scalar(
        select(func.count()).select_from(
            joined.where(DataQualityFlag.flag_code == "primary_unresolved").subquery()
        )
    )
    return _ratio(int(unresolved or 0), int(total))


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    quantized = (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.000001"))
    return float(quantized)


def _reason(summary: str | None) -> str | None:
    if not summary:
        return None
    try:
        document = json.loads(summary)
    except json.JSONDecodeError:
        return None
    if not isinstance(document, dict):
        return None
    notes = document.get("notes")
    if isinstance(notes, list):
        for note in notes:
            if isinstance(note, dict) and note.get("reason") == "shutdown":
                return "shutdown"
    reason = document.get("reason")
    if isinstance(reason, str) and reason:
        return reason
    if isinstance(notes, list):
        for note in notes:
            if isinstance(note, dict) and isinstance(note.get("reason"), str):
                return note["reason"]
    return None
