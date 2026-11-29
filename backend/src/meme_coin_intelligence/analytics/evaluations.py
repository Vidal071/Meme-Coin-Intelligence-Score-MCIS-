"""Persist MCIS evaluations from the API or collector worker."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from meme_coin_intelligence.analytics.service import current_rankings
from meme_coin_intelligence.db.models import MCISEvaluation


def persist_evaluations(
    engine: Engine, *, max_age_seconds: int, limit: int, collection_id: UUID | None = None
) -> dict:
    now = datetime.now(UTC)
    with Session(engine) as session:
        items = current_rankings(
            session,
            now=now,
            max_age_seconds=max_age_seconds,
            collection_id=collection_id,
            limit=limit,
        )
        for item in items:
            row = MCISEvaluation(
                token_id=UUID(item["token_id"]),
                snapshot_id=UUID(item["snapshot_id"]),
                evaluated_at=now,
                score=item["score"],
                decision=item["signal"],
                risk_status=item["risk_status"],
                score_version=item["score_version"],
                data_quality=item["data_quality"],
                components=item["components"],
                reasons=item["reasons"],
                warnings=item["warnings"],
            )
            session.add(row)
            session.flush()
            item["evaluation_id"] = str(row.id)
        session.commit()
    return {"evaluated_at": now.isoformat(), "count": len(items), "items": items}
