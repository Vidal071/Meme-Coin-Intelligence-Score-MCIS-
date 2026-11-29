"""Holder concentration aggregation is wallet-based and fails closed."""

from decimal import Decimal

from meme_coin_intelligence.analytics.holders import (
    aggregate_token_account_pages,
    holder_balance_coverage,
)
from meme_coin_intelligence.collectors.source import FetchResult


def _page(number: int, total: int, accounts: list[dict], limit: int = 2) -> FetchResult:
    parsed = {"result": {"total": total, "limit": limit, "page": number,
                         "token_accounts": accounts}}
    return FetchResult("/", {"page": number}, 200, b"{}", parsed, None, None)


def test_aggregates_multiple_token_accounts_per_wallet() -> None:
    result = aggregate_token_account_pages([
        _page(1, 3, [
            {"address": "a1", "owner": "wallet-a", "amount": 40},
            {"address": "a2", "owner": "wallet-a", "amount": 30},
        ]),
        _page(2, 3, [{"address": "b1", "owner": "wallet-b", "amount": 30}]),
    ], max_pages=2)
    assert result.complete
    assert result.account_count == 3
    assert result.unique_owner_count == 2
    assert result.top10_holder_pct == Decimal(100)
    assert result.reason is None


def test_incomplete_capped_scan_does_not_emit_top10_percentage() -> None:
    result = aggregate_token_account_pages([
        _page(1, 5, [
            {"address": "a", "owner": "wallet-a", "amount": 10},
            {"address": "b", "owner": "wallet-b", "amount": 10},
        ])
    ], max_pages=1)
    assert not result.complete
    assert result.top10_holder_pct is None
    assert result.reason == "scan_incomplete"


def test_duplicate_accounts_or_negative_balances_fail_closed() -> None:
    repeated = {"address": "same", "owner": "wallet", "amount": 10}
    duplicate = aggregate_token_account_pages(
        [_page(1, 1, [repeated, repeated], limit=2)], max_pages=1
    )
    negative = aggregate_token_account_pages(
        [_page(1, 1, [{"address": "x", "owner": "wallet", "amount": -1}])], max_pages=1
    )
    assert duplicate.top10_holder_pct is None and duplicate.reason == "duplicate_account"
    assert negative.top10_holder_pct is None and negative.reason == "balance_invalid"


def test_page_metadata_must_be_complete_and_stable() -> None:
    first = _page(1, 2, [{"address": "a", "owner": "w1", "amount": 1}])
    changed = _page(2, 3, [{"address": "b", "owner": "w2", "amount": 1}])
    result = aggregate_token_account_pages([first, changed], max_pages=2)
    assert not result.complete
    assert result.reason == "total_changed_during_scan"



def test_vault_adjustment_excludes_account_without_excluding_its_owner() -> None:
    accounts = [
        {"address": f"account-{i}", "owner": f"owner-{i}", "amount": 10}
        for i in range(11)
    ]
    accounts.append({"address": "vault", "owner": "owner-0", "amount": 890})
    pages = [_page(1, len(accounts), accounts, limit=len(accounts))]
    raw = aggregate_token_account_pages(pages, max_pages=1)
    adjusted = aggregate_token_account_pages(
        pages, max_pages=1, excluded_accounts=frozenset({"vault"})
    )
    assert raw.top10_holder_pct == Decimal(99)
    assert adjusted.complete
    assert adjusted.unique_owner_count == 11
    assert adjusted.top10_holder_pct == Decimal(100) / 110 * 100
    assert holder_balance_coverage(raw, adjusted) == {
        "observed_balance_base_units": "1000",
        "verified_vault_balance_base_units": "890",
        "unclassified_balance_base_units": "110",
        "verified_vault_pct": "89.00",
        "unclassified_pct": "11.00",
    }
    assert holder_balance_coverage(raw, raw)["unclassified_pct"] == "100"
    incomplete = aggregate_token_account_pages([], max_pages=1)
    assert holder_balance_coverage(incomplete, incomplete) is None
