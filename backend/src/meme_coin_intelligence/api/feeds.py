"""Feed label shown to callers of the research API."""

from fastapi import APIRouter

from meme_coin_intelligence.collectors.labels import (
    DEXSCREENER_OBSERVATION_LABEL,
    DEXSCREENER_SOURCE,
)

router = APIRouter()


@router.get("/feeds/dex-screener")
def dex_screener_feed() -> dict[str, str]:
    return {"source": DEXSCREENER_SOURCE, "label": DEXSCREENER_OBSERVATION_LABEL}
