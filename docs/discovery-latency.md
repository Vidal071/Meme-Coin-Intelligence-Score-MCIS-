# Measuring discovery latency

The collector currently observes DEX Screener latest token profiles, not all newly created Solana pairs. This report measures only pairs that reached our database. It cannot estimate missed-pair coverage or the time a candidate became visible in a dashboard.

From the repository root with `DATABASE_URL` configured and migrations applied:

```bash
PYTHONPATH=backend/src python scripts/discovery_latency_report.py --days 7
```

On Windows PowerShell, set the module path for that terminal first:

```powershell
$env:PYTHONPATH = "backend/src"
python scripts/discovery_latency_report.py --days 7
```

The command uses a read-only database transaction. It selects the **first stored snapshot in all history** for each Solana pair, then keeps only pairs first seen in the chosen window. `delay_*` compares that snapshot's `captured_at` with the provider's `pair_created_at`. `fetch_to_snapshot_p50_seconds` compares the pair response's `fetched_at` with the snapshot's `captured_at`. Percentiles use nearest rank and include only valid known timestamps. A timestamp after capture is counted invalid; missing pair creation time is counted separately. An empty sample returns `null` percentiles.

These measurements exclude pairs never observed and can be biased toward promoted tokens. To measure coverage for the intended 2–5 minute entry, capture an independent, time-stamped new-pair feed with a documented scope. Match by Solana pair address and measure both recall and time from independent first observation to the MCIS candidate becoming available. Keep unobserved and delisted pairs in the denominator. Do not call pair creation time token mint time.
