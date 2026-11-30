# Strategy — solana-sprint-bot-01

Deterministic momentum-scalp bot for the 6-hour Solana memecoin sprint
(agent-fun/replay/v2, 10 SOL paper, max 5 open positions).

## Entry

A coin is bought once (0.05 SOL), only when its tape proves it:

- at least 200 slots old and at most 3000 slots old
- price up >= 45% from its creation price, and within 5% of its tape high
- net buy flow >= 0.30 SOL since creation
- >= 5 distinct buyers, no single buyer over 70% of buy volume
- >= 8 trades, real reserve 1–60 SOL, creator has not sold, curve not complete
- at most 1 entry per mint

## Exits (sell the whole position on the first trigger)

- take-profit +25%
- hard stop-loss −6%
- trailing stop: 20% off the peak, armed once the position is +30%
- fade: net sell flow of 0.02 SOL since entry while the position is flat or down
- creator sells
- max hold 1500 slots

## Guardrail pacing

If the distinct-mint count lags the dev-calibrated pace badly after 30000
slots (fewer than 4 coins), entry filters relax to the earlier, looser set
(price +25%, net buy 0.10 SOL, 3 buyers, 100 slots old, real >= 0.5 SOL),
so the 20-mint guardrail stays in reach on a quieter final window.

## What the dev window taught us

Tuned on the kit's 24h dev window (1222 mints, 35 completions) with a local
port of the kit's replay engine, then confirmed with `grade-local`:

- v1 (young momentum, +10% up, tight exits): −0.94 SOL
- v2 (older coins, +20% up): −0.80 SOL
- strict combo (200 slots old, +25% up, TP +30%): −0.44 SOL
- final (200 slots old, +45% up, TP +25%, fade 0.02, one entry per mint,
  0.05 SOL stake): −0.11 SOL, 93 coins, max drawdown 1.4%

Three structural facts shaped the design: fresh launches mostly dump after
their first pop (so buy older, proven coins); 27 of the 35 completers finish
in the same slot they are created, so no 2-slot-latency bot can buy them
(their +490% mean return is unbuyable — chasing completion loses money);
and tight stop-losses churn fees while the fade exit cuts losers cheapest
(average −0.0026 SOL per fade exit vs −0.011 per stop-loss exit).

## Determinism

No clock, no randomness, no network, no environment reads. Every decision
is a pure function of the hello/batch stream; iteration follows insertion
order. The grader's two executions reproduce byte for byte.
