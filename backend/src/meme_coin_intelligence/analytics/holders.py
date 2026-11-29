"""Conservative wallet-level holder concentration from paginated token accounts."""

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from math import ceil
from typing import Any

from meme_coin_intelligence.collectors.source import FetchResult


@dataclass(frozen=True)
class HolderDistribution:
    complete: bool
    pages_fetched: int
    account_count: int | None
    unique_owner_count: int | None
    top10_holder_pct: Decimal | None
    reason: str | None
    balance: Decimal | None = None

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        del result["balance"]
        result["top10_holder_pct"] = (
            str(self.top10_holder_pct) if self.top10_holder_pct is not None else None
        )
        result["scope_note"] = (
            "Owner aggregation includes LP, burn, escrow, and program wallets."
        )
        return result


def aggregate_token_account_pages(
    pages: list[FetchResult], *, max_pages: int, excluded_accounts: frozenset[str] = frozenset()
) -> HolderDistribution:
    """Aggregate token accounts by owner; concentration is NULL until scan is complete.

    Helius reports token-account balances, not unique holder wallets. We combine accounts
    owned by the same wallet before ranking, and require every advertised page to be present.
    """
    if max_pages < 1:
        raise ValueError("max_pages must be positive")
    if not pages:
        return _incomplete(0, "no_pages")

    owner_balances: dict[str, Decimal] = {}
    expected_total: int | None = None
    page_size: int | None = None
    seen_pages: set[int] = set()
    seen_accounts: set[str] = set()
    row_count = 0

    for fetched in pages:
        if (
            fetched.http_status is None
            or not 200 <= fetched.http_status < 300
            or fetched.transport_error is not None
            or fetched.parse_error is not None
            or not isinstance(fetched.parsed, dict)
        ):
            return _incomplete(len(pages), "provider_response_invalid")
        result = fetched.parsed.get("result")
        if not isinstance(result, dict):
            return _incomplete(len(pages), "result_missing")
        total = _nonnegative_int(result.get("total"))
        size = _positive_int(result.get("limit"))
        page_no = _positive_int(result.get("page"))
        accounts = result.get("token_accounts")
        if total is None or size is None or page_no is None or not isinstance(accounts, list):
            return _incomplete(len(pages), "pagination_metadata_invalid")
        if expected_total is not None and total != expected_total:
            return _incomplete(len(pages), "total_changed_during_scan")
        if page_size is not None and size != page_size:
            return _incomplete(len(pages), "page_size_changed_during_scan")
        expected_total, page_size = total, size
        if page_no in seen_pages:
            return _incomplete(len(pages), "duplicate_page")
        seen_pages.add(page_no)
        if len(accounts) > size:
            return _incomplete(len(pages), "page_exceeds_limit")
        for account in accounts:
            if not isinstance(account, dict):
                return _incomplete(len(pages), "account_shape_invalid")
            address = account.get("address")
            owner = account.get("owner")
            if (
                not isinstance(address, str)
                or not address
                or not isinstance(owner, str)
                or not owner
            ):
                return _incomplete(len(pages), "owner_or_account_missing")
            amount = _nonnegative_decimal(account.get("amount"))
            if amount is None:
                return _incomplete(len(pages), "balance_invalid")
            if address in seen_accounts:
                return _incomplete(len(pages), "duplicate_account")
            seen_accounts.add(address)
            row_count += 1
            if amount > 0 and address not in excluded_accounts:
                owner_balances[owner] = owner_balances.get(owner, Decimal(0)) + amount

    assert expected_total is not None and page_size is not None
    required_pages = max(1, ceil(expected_total / page_size))
    complete = (
        len(pages) <= max_pages
        and len(pages) == required_pages
        and seen_pages == set(range(1, required_pages + 1))
        and row_count == expected_total
    )
    if not complete:
        return HolderDistribution(False, len(pages), row_count, None, None, "scan_incomplete")
    total_balance = sum(owner_balances.values(), Decimal(0))
    if total_balance <= 0:
        return HolderDistribution(True, len(pages), row_count, len(owner_balances), None,
                                  "no_positive_balances", total_balance)
    top10_balance = sum(sorted(owner_balances.values(), reverse=True)[:10], Decimal(0))
    pct = top10_balance / total_balance * Decimal(100)
    return HolderDistribution(
        True, len(pages), row_count, len(owner_balances), pct, None, total_balance
    )


def _incomplete(pages: int, reason: str) -> HolderDistribution:
    return HolderDistribution(False, pages, None, None, None, reason)


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _nonnegative_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _nonnegative_decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        return None
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def holder_balance_coverage(
    raw: HolderDistribution, remaining: HolderDistribution
) -> dict[str, str] | None:
    """Measure coverage of verified vault exclusions within one complete scan."""
    total, unknown = raw.balance, remaining.balance
    if total is None or unknown is None or total <= 0 or not 0 <= unknown <= total:
        return None
    verified = total - unknown
    verified_pct = verified / total * Decimal(100)
    return {
        "observed_balance_base_units": str(total),
        "verified_vault_balance_base_units": str(verified),
        "unclassified_balance_base_units": str(unknown),
        "verified_vault_pct": str(verified_pct),
        "unclassified_pct": str(Decimal(100) - verified_pct),
    }
