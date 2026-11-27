# Testing strategy

Unit tests must pass on a machine with no network, no API key, and no database. Integration tests are the only tests that open PostgreSQL, and they open the project database named by `TEST_DATABASE_URL`.

## Layout

```text
tests/
  unit/
    test_profile_parser.py
    test_solana_filter.py
    test_pair_parser.py
    test_pair_selection.py
    test_validation.py
    test_retry.py
    test_rate_limit.py
    test_freshness.py
  integration/
    test_persistence.py
    test_duplicate_prevention.py
  fixtures/
    profiles_mixed_chains.json
    profiles_missing_fields.json
    profiles_single_object.json
    profiles_data_envelope.json
    pairs_complete.json
    pairs_missing_market_fields.json
    pairs_invalid_numbers.json
    pairs_token_on_quote_side.json
    pairs_duplicate_address.json
    pairs_envelope.json
```

Fixtures are hand-written JSON. They are shaped after the published DEX Screener schemas. They are not captured from a live account, and the unit suite does not refresh them from the network.

HTTPX is mocked with `respx`. A test that forgets a mock and attempts a real connection fails, because the client is constructed with a transport the test controls, or `respx` asserts all routes were mocked.

## Unit cases

### API response parsing

- Array of profiles.
- Single profile object.
- `{ "data": [ ... ] }` envelope.
- Pair array and `{ "pairs": [ ... ] }` envelope.
- Extra unknown keys are ignored and do not raise.
- Non-object elements are skipped.
- `priceUsd` as a string and `marketCap` as a JSON number both become `Decimal` with the same digits. The test feeds the number through the project's JSON decoder, not through `float`.

### Token filtering

- `chainId` values `solana`, `Solana`, and ` solana ` are kept.
- `ethereum`, missing chain, missing address, `0x` addresses, and base58-illegal characters are dropped.
- Duplicate Solana addresses in one payload produce one fetch address.

### Pair selection

- Highest base-side liquidity wins.
- Null liquidity loses to a numeric liquidity, including zero.
- Tie on liquidity uses 24h volume, then earlier `pairCreatedAt`, then `pairAddress`.
- Quote-side-only pairs use the quote rule.
- All-null liquidity and volume leaves `primary_unresolved` and marks no primary.
- A pair whose base and quote both differ from the discovered address is rejected.

### Missing fields and invalid values

- Omitted `marketCap`, `fdv`, `priceUsd`, `liquidity`, `volume`, `priceChange`, and `txns` become NULL columns. No key is filled with zero.
- Present zero stays zero and sets the zero flag.
- Negative price and negative liquidity are stored and marked invalid.
- Negative price change is stored and does not set a price-invalid flag.
- `pairCreatedAt` in milliseconds, in seconds, and outside both ranges.

### API failures

- 400 is attempted once.
- 500 then 200 parses the 200 body and records two attempts.
- Timeout then 200 behaves the same.
- Four timeouts raise a transport error and insert nothing for that batch.
- Invalid JSON on 200 is a parse failure and is not retried as if it were a 503.

### Rate limiting

- The profile bucket denies the 51st immediate request inside a one-minute window when the budget is 50.
- The pair bucket is independent of the profile bucket.
- A 429 with `Retry-After: 20` waits at least 20 seconds before the next attempt. The test injects a fake clock. It does not sleep for 20 real seconds.
- A 429 without `Retry-After` uses the 20-second floor.
- Four 429 responses stop the batch and increment the 429 counter.

### Freshness

- A snapshot collected 60 seconds ago is fresh when the window is 900 seconds.
- A snapshot collected 901 seconds ago is stale.
- The function does not alter the row. It only classifies it.

### Logging

- Formatting a settings object that holds a URL with a password yields a line that contains the host and does not contain the password.

## Integration cases

Require `TEST_DATABASE_URL`. If the variable is unset, these tests skip. The default URL in `.env.example` points at `127.0.0.1:5433/meme_intel_test`, which is a second database on the project container. Tests never use port 5432.

The suite creates the schema with Alembic `upgrade head` against that test database and rolls back per test, or truncates the four tables in a fixture. It does not drop unrelated databases.

| Test | Assert |
| --- | --- |
| Persist a parsed batch | Token, pair, snapshot, and log rows match the fixture, including NULL market cap |
| Second collection id | A new snapshot exists. The first snapshot row is unchanged |
| Same collection id twice | One snapshot row. The second call reports a skip |
| Two primaries | The partial unique index rejects a commit that sets two primaries for one token |
| Null name after a real name | `tokens.name` stays the earlier non-null value. The new snapshot stores a null observed name |
| Pair address linked to another token | The write is rejected and the original `token_id` remains |

SQLite is not a stand-in. Partial indexes, `jsonb`, `timestamptz`, and unbounded `numeric` are part of the contract.

## What is not a unit test

- A live call to `api.dexscreener.com`.
- A test that needs the container on port 5432.
- A performance test against the public rate limit.

A scheduled smoke check can be added later as an explicit opt-in command. It will not run under `pytest` by default.

## Command

After implementation:

```text
pytest tests/unit
pytest tests/integration
```

`tests/unit` is the gate for every change to parsing, selection, validation, retry, and rate limiting.
