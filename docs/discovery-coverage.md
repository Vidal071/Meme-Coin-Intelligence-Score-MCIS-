# Independent discovery sampling

GeckoTerminal's [public API](https://api.geckoterminal.com/docs/index.html) documents
`GET /networks/{network}/new_pools`, an approximate 10 calls/minute public limit,
versioned Accept header `20230203`, and roughly one-minute caching. Its pages are
bounded; this feed cannot establish the total number of new Solana on-chain pools.

1. Apply migration `0015_discovery_reference` using the **direct** database URL.
2. Set `DISCOVERY_REFERENCE_ENABLED=true` and `DISCOVERY_REFERENCE_PAGES=1` in the
   worker environment. The worker stores an independent sample each collector
   interval (default five minutes), including failed requests and full JSON pages.
   Start only one worker instance to avoid duplicate samples. Keep the existing
   `GECKOTERMINAL_RATE_LIMIT_PER_MINUTE=5` guardrail; candle sampling on the same
   public IP also consumes the public provider quota.
3. Run `python scripts/discovery_coverage_report.py --days 7` from repository root
   after seven full days. Report percentages are defined only for pairs that first
   appeared in the captured GeckoTerminal sample during that window, matched by
   Solana pair address against the first stored MCIS `available_at` timestamp.

The 2m and 5m percentages include unmatched pairs in the denominator. A pair that
MCIS observed earlier than the reference first appearance counts as zero delay;
this reflects feed order, not proof of immediate execution. Check the failed-poll
count and maximum page-one gap before interpreting percentages. Polls that
failed parsing retain their response and contribute no pool addresses; a failed
page also prevents deeper pages from being fetched in that tick. Enable a
larger page count only if request volume, provider limits, and database capacity
permit it. A NULL
`all_solana_onchain_coverage_pct` is intentional. This is discovery feed coverage,
not backtest profit or strategy validation. Do not enable live orders on its basis.
