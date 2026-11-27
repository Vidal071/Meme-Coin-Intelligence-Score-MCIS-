from decimal import Decimal

import pytest

from meme_coin_intelligence.paper_trading.ledger import (
    close_paper_position,
    open_paper_position,
)


def test_paper_position_applies_two_sided_fee_without_live_execution() -> None:
    position = open_paper_position(
        token_address="mint",
        signal_id="signal-1",
        decision="BUY",
        score=90,
        entry_price_usd=Decimal("1"),
        sol_usd_price=Decimal("200"),
    )
    trade = close_paper_position(position, exit_price_usd=Decimal("1.1"))
    assert position.size_sol == Decimal("0.05")
    assert trade.fees_usd == Decimal("0.21")
    assert trade.net_pnl_usd == Decimal("0.79")


def test_paper_entry_refuses_non_buy_or_low_score() -> None:
    with pytest.raises(ValueError):
        open_paper_position(
            token_address="mint",
            signal_id="signal-2",
            decision="WATCH",
            score=90,
            entry_price_usd=Decimal("1"),
            sol_usd_price=Decimal("200"),
        )
