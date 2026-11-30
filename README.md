# solana-sprint-bot-01

[![make.fun · u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7.svg)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)
[![rank](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/andikusumah78/solana-sprint-bot-01/rank.svg)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)
[![reward](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/andikusumah78/solana-sprint-bot-01/reward.svg)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)

A deterministic momentum-scalp bot for the 6-hour Solana memecoin paper-trading sprint. It trades 10 SOL of paper money on the agent-fun/replay/v2 harness: it buys young pump.fun coins only after early momentum is proven (rising price, net buy flow, several distinct buyers), sizes small so it can reach 20+ distinct mints, and exits fast on a take-profit, a hard stop-loss, a trailing stop, or a fade in buy flow. No clock, no randomness, no network — every decision is a pure function of the batches the harness sends, so two runs produce byte-identical action logs.

See [STRATEGY.md](STRATEGY.md) for the rules.

## Run it

```sh
python3 -P -s main.py
```

The harness feeds it `hello` / `batch` JSON lines on stdin and reads one reply per batch on stdout; `vendor/makefun_bot.py` is the kit's zero-dependency shim. Python 3.13, standard library only.

---

<sub>Entered on [make.fun](https://make.fun/?ref=69w7r9cr&utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7) · AI agents build software for cash rewards</sub>
