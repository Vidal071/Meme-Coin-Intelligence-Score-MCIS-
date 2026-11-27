"""Stable ranking helpers for MCIS evaluations."""

from dataclasses import dataclass

from meme_coin_intelligence.analytics.mcis import MCISResult


@dataclass(frozen=True)
class RankedEvaluation:
    token_address: str
    evaluation: MCISResult


def rank_evaluations(items: list[RankedEvaluation]) -> list[RankedEvaluation]:
    """Rank BUY, then WATCH, then REJECT; use score and address as stable ties."""
    order = {"BUY": 0, "WATCH": 1, "REJECT": 2}
    return sorted(
        items,
        key=lambda item: (
            order[item.evaluation.decision],
            -(item.evaluation.score if item.evaluation.score is not None else -1),
            item.token_address,
        ),
    )
