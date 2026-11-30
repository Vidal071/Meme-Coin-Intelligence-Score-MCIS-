"""Run frozen MCIS research candidates on exported point-in-time observations."""

import argparse
import csv
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from meme_coin_intelligence.analytics.backtest import BacktestConfig
from meme_coin_intelligence.research.strategy_search import ResearchRow, walk_forward


def _optional_decimal(value: str) -> Decimal | None:
    return Decimal(value) if value.strip() else None


def _optional_int(value: str) -> int | None:
    return int(value) if value.strip() else None


def _optional_bool(value: str) -> bool | None:
    normalized = value.strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    if not normalized:
        return None
    raise ValueError(f"invalid evidence value {value!r}; use true, false, or blank")


def load_rows(path: Path) -> list[ResearchRow]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = set(ResearchRow.__dataclass_fields__)
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError(
                f"CSV missing columns: {sorted(required - set(reader.fieldnames or []))}"
            )
        rows = []
        for item in reader:
            rows.append(
                ResearchRow(
                    token_address=item["token_address"],
                    pair_address=item["pair_address"],
                    observed_at=datetime.fromisoformat(item["observed_at"].replace("Z", "+00:00")),
                    price_usd=_optional_decimal(item["price_usd"]),
                    liquidity_usd=_optional_decimal(item["liquidity_usd"]),
                    volume_5m_usd=_optional_decimal(item["volume_5m_usd"]),
                    buys_5m=_optional_int(item["buys_5m"]),
                    sells_5m=_optional_int(item["sells_5m"]),
                    security_pass=_optional_bool(item["security_pass"]),
                    execution_cost_pass=_optional_bool(item["execution_cost_pass"]),
                    decision_ready_at=(
                        datetime.fromisoformat(item["decision_ready_at"].replace("Z", "+00:00"))
                        if item["decision_ready_at"].strip()
                        else None
                    ),
                )
            )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--sol-usd-price", type=Decimal, required=True)
    parser.add_argument("--fee-bps", type=Decimal, required=True)
    parser.add_argument("--slippage-bps", type=Decimal, required=True)
    args = parser.parse_args()
    config = BacktestConfig(
        sol_usd_price=args.sol_usd_price,
        fee_bps_per_side=args.fee_bps,
        slippage_bps_per_side=args.slippage_bps,
    )
    result = walk_forward(load_rows(args.csv_path), config)
    result["assumptions"] = {
        "sol_usd_price": str(args.sol_usd_price),
        "fee_bps_per_side": str(args.fee_bps),
        "slippage_bps_per_side": str(args.slippage_bps),
        "horizon_minutes": 15,
        "maximum_exit_delay_minutes": 5,
        "maximum_position_sol": "0.05",
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
