# Manual Axiom handoff

MCIS provides research output only. A person decides whether to inspect a candidate in Axiom and whether to trade. The project has no wallet, signing, auto-buy, auto-sell, or live-order integration.

## Review sequence

1. Open `GET /api/v1/mcis/rankings` and note the token address, score version, snapshot time, signal, component values, data quality, reasons, and warnings.
2. Skip `REJECT`. Treat `WATCH`, a null score, `UNKNOWN` risk, incomplete evidence, or a stale snapshot as not cleared for entry.
3. For a complete `BUY`, independently verify the mint and pool in Axiom and the named security source. Confirm holder concentration, authority status, liquidity, recent price structure, current buy/sell activity, and estimated round-trip cost.
4. Compare token and pair addresses exactly. Confirm the candidate is on Solana and the selected pool is the one under review.
5. Make any trade decision yourself in Axiom. MCIS does not pass data to a transaction composer.
6. Record the human decision and actual venue fee/fill details outside the MCIS signal. Use those observations to calibrate paper assumptions.

This checklist does not make Axiom data equivalent to a verified security scan. If information cannot be confirmed, keep the candidate at `WATCH` and record the uncertainty.
