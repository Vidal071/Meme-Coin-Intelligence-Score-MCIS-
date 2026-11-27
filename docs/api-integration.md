# DEX Screener integration design

Source checked 2026-11-01 against the public reference at `https://docs.dexscreener.com/api/reference`.

Base URL default: `https://api.dexscreener.com`. Override with `DEXSCREENER_BASE_URL`. The public reference does not require an API key. No key is read, logged, or sent. If a future deployment adds a header, the header name and value come from the environment and are excluded from logs.

TLS verification is enabled (`verify=True`). Redirects are disabled. Timeout is 5 seconds to connect and 20 seconds to read, both configurable. The client sends `Accept: application/json` and a fixed User-Agent `meme-coin-intelligence/0.1`.

JSON decoding uses `parse_float=Decimal` and `parse_int=int`. A market number must not pass through binary float before validation.

## Endpoints used in Phase 1

### 1. Latest profiles

`GET /token-profiles/latest/v1`

Documented limit: **60 requests per minute**.

Documented profile fields, all optional in the published schema:

| Field | Use |
| --- | --- |
| chainId | Filter |
| tokenAddress | Identity |
| url | `tokens.profile_url` |
| icon, header, description, links | Ignored by Phase 1 storage. Left out of the relational tables. A profile is not a market snapshot, so these strings are not invented into the snapshot. |

The published 200 schema shows one object. The WebSocket form of the same resource wraps an array in `data`. The parser therefore accepts, in order:

1. A JSON array of objects.
2. An object with a `data` array.
3. A single object that itself contains `chainId` or `tokenAddress`.

Any other JSON type fails the request. Elements that are not objects are counted invalid and skipped.

### 2. Markets for many tokens

`GET /tokens/v1/{chainId}/{tokenAddresses}`

`tokenAddresses` is a comma-separated list of at most **30** addresses. Phase 1 calls it as `/tokens/v1/solana/...`.

The reference groups this endpoint with the pair endpoints at **300 requests per minute**. The machine-readable dump retrieved on 2026-11-01 inlined the 60/minute profile routes and left the pair-route bodies as external OpenAPI includes, so the 300 figure is taken from those reference headings. Both budgets are configurable and default **below** the published ceiling: 50 profile requests per minute and 240 pair requests per minute.

The parser accepts:

1. A JSON array of pair objects.
2. An object with a `pairs` array.
3. An object with a `data` array.

### Endpoint deliberately unused in the steady path

`GET /token-pairs/v1/{chainId}/{tokenAddress}` returns pools for one token. It spends the same rate budget one token at a time. It is reserved for a single-address investigation, not for the scheduled pass.

Search, boosts, ads, orders, and WebSockets are outside Phase 1. WebSockets on this API stream profile and promotion events. They do not replace the pair snapshot.

## Collection sequence

```text
start collection_logs row
fetch latest profiles
keep chain solana and a valid token address
drop duplicate addresses in this run
split into chunks of 30
for each chunk:
    take a pair-budget token
    GET /tokens/v1/solana/{chunk}
    parse pairs
    validate
    insert identities and snapshots
finish collection_logs row
```

The profile fetch uses the profile budget. Pair fetches use the pair budget. A local token bucket is process-wide and in-memory. Phase 1 runs one collector process. A second process on the same IP would share DEX Screener's limit without sharing this bucket, so the job must be single-instance until a shared limiter exists.

The client does not add a cache-busting query parameter. Pair responses are cached upstream for about 30 seconds and profile responses for about 60 seconds. The proposed schedule is one profile pull per minute, then as many 30-address batches as that pull produced. Polling faster than the cache repeats the same body and spends the budget.

## Field mapping

The pair schema published inside the reference lists these properties and does not mark them required. Absent, null, and wrong types are normal.

| Research field | API location | Storage |
| --- | --- | --- |
| Token address | `baseToken.address` or `quoteToken.address`, whichever equals the discovered address | `tokens.address` and the snapshot's token |
| Token name | Matching side's `name` | Snapshot `token_name`; token row if non-null |
| Token symbol | Matching side's `symbol` | Snapshot `token_symbol`; token row if non-null |
| Pair address | `pairAddress` | `trading_pairs.pair_address` |
| DEX name | `dexId` | `trading_pairs.dex_id` |
| Price USD | `priceUsd` | `price_usd` |
| Market capitalization | `marketCap` | `market_cap_usd` |
| Fully diluted valuation | `fdv` | `fdv_usd` |
| Liquidity USD | `liquidity.usd` | `liquidity_usd` |
| Volume 5m, 1h, 6h, 24h | `volume.m5`, `volume.h1`, `volume.h6`, `volume.h24` | matching `volume_*_usd` columns |
| Price change 5m, 1h, 6h, 24h | `priceChange.m5`, `h1`, `h6`, `h24` | matching `price_change_*_pct` columns |
| Buy and sell transactions | `txns.m5`, `txns.h1`, `txns.h6`, `txns.h24` each with `buys` and `sells` | eight integer columns |
| Pair creation timestamp | `pairCreatedAt` | `pair_created_at` when the integer rule accepts it |
| Data collection timestamp | local clock at response receipt | `collected_at` |

`priceNative`, `url`, `labels`, `info`, and `boosts` stay inside `raw_payload` only.

If the discovered address equals neither side, the pair is skipped and counted invalid. It is not assigned by guessing.

Unknown `txns` or `volume` keys are ignored for columns and kept in `raw_payload`. A flag `unknown_window` is added when a key other than `m5`, `h1`, `h6`, or `h24` is present.

## Pair selection

Every valid pair is stored. `is_primary` marks one current pair per token.

Eligible primary candidates are pairs where `token_side = base`. Ranking:

1. Higher `liquidity_usd` when the value is non-null.
2. A non-null liquidity outranks a null liquidity. Null is unknown. It is not zero.
3. Higher `volume_h24_usd` when liquidity ties or both are null.
4. Earlier valid `pair_created_at`.
5. Lexicographic `pair_address`, so the choice is stable.

If the token has pairs and none are on the base side, candidates are the quote-side pairs and `primary_reason` is `highest_quote_liquidity`. If every liquidity and every 24h volume is null, no pair is marked primary and the log records `primary_unresolved`.

The previous primary is cleared inside the same transaction that sets the new one, so the partial unique index holds.

## Validation rule version 1

| Input | Stored value | Valid flag | Flag |
| --- | --- | --- | --- |
| Price missing, null, or blank | NULL | false | `price_missing` |
| Price not a number | NULL | false | `price_unparseable` |
| Price `< 0` | the number | false | `price_negative` |
| Price `= 0` | 0 | false | `price_zero` |
| Price `> 0` | the number | true | |
| Liquidity object or `usd` missing | NULL | false | `liquidity_missing` |
| Liquidity `< 0` | the number | false | `liquidity_negative` |
| Liquidity `= 0` | 0 | false | `liquidity_zero` |
| Liquidity `> 0` | the number | true | |
| Market cap or FDV missing | NULL | | |
| Market cap or FDV `< 0` | the number | | `market_cap_negative` or `fdv_negative` |
| Market cap or FDV `= 0` | 0 | | `market_cap_zero` or `fdv_zero` |
| Volume missing | NULL | | |
| Volume `< 0` | the number | | `volume_negative` |
| Transaction count missing | NULL | | |
| Transaction count `< 0` or not an integer | NULL | | `txn_invalid` |
| Price change missing | NULL | | |
| Price change numeric, including negative | the number | | |

A negative price change is a real decline. A negative price is not a real print under rule version 1.

Strings are stripped. A numeric JSON value that arrived as `Decimal` is accepted. `NaN` and `Infinity` are unparseable.

A pair still needs `pairAddress`, `dexId`, and `chainId` equal to `solana` before a snapshot exists. Without those, there is no identity to attach history to.

## Errors, retries, and rate limits

Retryable:

- connect timeout, read timeout, connection reset
- HTTP 429, 500, 502, 503, 504

Not retryable:

- HTTP 400, 401, 403, 404, 422, and any other 4xx except 429
- a response whose body is not JSON after a 200
- a 200 whose shape matches none of the accepted envelopes

Attempt budget: 4 attempts total (1 plus 3 retries), configurable.

Backoff for timeouts and 5xx: 1s, 2s, 4s, with full jitter, capped at 30s.

Backoff for 429: wait `Retry-After` when that header is a delay in seconds. When the header is absent, wait 20 seconds. The wait grows with the attempt number and is capped at 60 seconds. The profile or pair bucket is paused for the same wait. Immediate retries against 429 are how a temporary block gets longer.

Each attempt is logged with method, path template, status, and latency. The path log uses the route template plus a count of addresses, not a dump of every address at INFO.

After the attempt budget, that batch is failed. Earlier batches in the same run remain committed only if the service has already finished their transaction. Proposed transaction boundary: one transaction per batch, and the collection log update commits with that batch. A later batch failure yields status `partial` when any snapshot exists, otherwise `failed`.

## Clock and cache headers

If the response includes an HTTP `Age` header, the integer is copied into `collection_logs.details` for that batch. It is not subtracted from prices or written over `collected_at`. It exists so a later analyst can see that the origin served a cached body.

## Failure examples the tests will lock

| Response | Expected outcome |
| --- | --- |
| Profile array with Ethereum and Solana items | Only Solana addresses continue |
| Profile missing `tokenAddress` | Skipped, `profiles_invalid` |
| Pair object without `priceUsd` and without `liquidity` | Snapshot inserted, both columns NULL, both valid flags false |
| Pair with `priceUsd` of `"-1"` | Stored `-1`, `price_valid` false |
| HTTP 429 then HTTP 200 | One warning, one success, snapshot from the 200 body |
| HTTP 429 four times | No snapshot for that batch, `http_429_count` incremented, run `partial` or `failed` |
| HTTP 500 then a valid body | Retried, then parsed |
| HTTP 400 | No retry |
| Two identical pair addresses in one batch | One snapshot, one skipped |
| Same run id inserted twice | Second insert hits the unique key and skips |
