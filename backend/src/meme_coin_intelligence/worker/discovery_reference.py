"""Sample an independent new-pool feed; failures remain in the audit trail."""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import cast, literal
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from meme_coin_intelligence.analytics.discovery_reference import parse_reference_page
from meme_coin_intelligence.collectors.geckoterminal import GeckoTerminalClient, GeckoTerminalConfig
from meme_coin_intelligence.core.config import Settings
from meme_coin_intelligence.core.logging import get_logger
from meme_coin_intelligence.db.models import DiscoveryReferencePoll, DiscoveryReferencePool

logger = get_logger("worker.discovery_reference")


async def sample_reference(engine: Engine, settings: Settings) -> None:
    client = GeckoTerminalClient(GeckoTerminalConfig.from_settings(settings))
    try:
        for page in range(1, settings.discovery_reference_pages + 1):
            result = await client.fetch_new_pools(page)
            observed_at = datetime.now(UTC)
            error = result.transport_error or result.parse_error
            pools = []
            if result.http_status != 200:
                error = error or f"http_{result.http_status}"
            elif error is None:
                try:
                    pools = parse_reference_page(result.parsed)
                except ValueError as exc:
                    error = str(exc)
            poll = DiscoveryReferencePoll(
                observed_at=observed_at, page=page,
                status="failed" if error else "success",
                http_status=result.http_status, error=error,
                # Preserve provider JSON numbers exactly; parsed floats are Decimal
                # and Python's default JSONB serializer cannot encode Decimal.
                payload=(cast(literal(result.raw_body.decode("utf-8")), JSONB)
                         if result.parsed is not None else
                         {"raw_text": result.raw_body.decode("utf-8", errors="replace")}
                         if result.raw_body else None),
            )
            with Session(engine) as session:
                session.add(poll)
                session.flush()
                session.add_all(
                    DiscoveryReferencePool(
                        poll_id=poll.id, pair_address=item.address,
                        pool_created_at=item.created_at,
                    ) for item in pools
                )
                session.commit()
            if error:
                logger.warning("reference page failed: page %d, %s", page, error)
                break  # Later pages depend on a successful earlier page.
    finally:
        await client.aclose()


def collect_reference(engine: Engine, settings: Settings) -> None:
    asyncio.run(sample_reference(engine, settings))
