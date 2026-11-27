# meme-coin-intelligence

Permanent project rules. Apply to every change.

## Scope

Allowed: analytics, alerts, research, paper trading.

Forbidden: wallet signing, private keys, on-chain transactions, auto-buy, auto-sell.
Do not add code, endpoints, dependencies, config, or docs that sign, store keys, or send live orders.

## Data

- NULL is not 0. A missing field stays NULL. Never substitute 0.
- A negative value on a non-negative field is kept as the raw value and marked with a quality flag. Do not clamp, abs, or drop it silently.
- Snapshots are append-only. Never UPDATE or DELETE snapshot history.
- Token identity is `(chain, address)`. Pair identity is `(chain, pair_address)`.

```text
price missing  -> price_usd NULL, flag price_missing
price 0        -> price_usd 0,    flag price_zero
price -1       -> price_usd -1,   flag price_negative
```

## Secrets

Secrets come only from the environment. Never log, print, or commit them.

## External APIs

When writing provider code, verify the endpoint, rate limit, and response fields against the official documentation in that session. Do not trust memory. Store limits in config.

## Done means tested

Every change includes a test. Do not claim a feature is finished until its tests have been run and the output is shown.
