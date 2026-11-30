"""solana-sprint-bot-01: deterministic momentum-scalp bot for the 6-hour
Solana memecoin paper-trading sprint (agent-fun/replay/v2).

How it talks to the harness: the hello message opens the session (capital,
caps, fees, latency), then the harness sends one batch per slot and this bot
answers each batch with at most one reply listing its orders for that slot.
stdout carries replies only; diagnostics go to stderr.

Strategy (own design, tuned on the dev window — see STRATEGY.md):
  * Watch every new mint's tape from its CreateEvent. A coin becomes a
    candidate only once it is proven: at least 200 slots old, price up
    >= 45% from creation, net buy flow >= 0.30 SOL, >= 5 distinct buyers,
    no single buyer dominating, real reserve 1-60 SOL, creator has not
    sold, curve not complete. Older, stronger coins lose less: the dev
    window punishes fresh launches, tight stops churn fees, and 27 of its
    35 completers finish in the same slot they are created, so no bot can
    buy them — the edge left is patient, selective scalping.
  * Buy once per mint, 0.05 SOL (small and equal-ish, so the 10 SOL
    bankroll can reach 20+ distinct mints with only 5 open positions).
  * Exit fast, sell the whole position on the first of: take-profit +25%,
    hard stop-loss -6%, trailing stop 20% off the peak once armed at +30%,
    fade (net sell flow of 0.02 SOL since entry while flat or down),
    creator sells, or 1500 slots max hold.
  * Pace-based loose mode: if the distinct-mint count lags the dev pace
    badly after 30000 slots, relax the entry filters so the 20-mint
    guardrail stays in reach on a quieter final window.
  * Fully deterministic: no clock, no randomness, no network, no dict-order
    dependence (iteration follows insertion order fed by the batch stream,
    and every threshold is a constant). Two runs give byte-identical logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL

# --- entry filters -------------------------------------------------------
# Final: strict, patient momentum. Each tightening step improved the dev
# grade (v1 -0.94 -> v2 -0.80 -> strict combo -0.44 -> this -0.11): older
# coins, stronger run-ups, one entry per mint, small stake, quick fade
# exits. 93 coins on the 24h dev window (~23 per 6h) keeps the 20-mint
# guardrail in reach on a similar final window.
MIN_AGE_SLOTS = 200
MAX_AGE_SLOTS = 3000
MIN_TRADES = 8
MIN_PRICE_UP = 0.45        # price vs creation price
MIN_NET_BUY_SOL = 0.30     # buys minus sells, SOL, since creation
MIN_BUYERS = 5
MAX_BUYER_SHARE = 0.70     # largest single buyer / total buy SOL
MIN_REAL_SOL = 1.0
MAX_REAL_SOL = 60.0
STAKE_LAMPORTS = 50_000_000         # 0.05 SOL per entry
BUY_SLIPPAGE_BPS = 1500
SELL_SLIPPAGE_BPS = 10_000
MAX_ENTRIES_PER_MINT = 1
COOLDOWN_SLOTS = 120

# --- loose mode (guardrail pacing) ---------------------------------------
# Pace-based: the strict filter trades ~93 coins per 400k-slot dev window.
# Only relax if the count lags that pace badly (under 60% of expected
# after 30000 slots) — a quieter final window. The relaxed filters are the
# earlier "combo" set, which still graded -0.44 on dev.
LOOSE_AFTER_SLOTS = 30_000
LOOSE_MIN_COINS = 4
LOOSE_MIN_PRICE_UP = 0.25
LOOSE_MIN_NET_BUY_SOL = 0.10
LOOSE_MIN_BUYERS = 3
LOOSE_MIN_AGE_SLOTS = 100
LOOSE_MIN_REAL_SOL = 0.5
LOOSE_MIN_TRADES = 5

# --- exits ---------------------------------------------------------------
TAKE_PROFIT = 1.25
STOP_LOSS = 0.94
TRAIL_ARM = 1.30
TRAIL_DROP = 0.80
MAX_HOLD_SLOTS = 1500
FADE_NET_SELL_SOL = 0.02
CREATOR_EXIT = True  # exit at once when the creator sells (may be disabled)


class Tape:
    """Per-mint early tape, built only from the batch events the harness sends."""

    __slots__ = (
        "mint", "creator", "created_slot", "first_price", "trades",
        "buy_sol", "sell_sol", "buyers", "buyer_sol", "creator_sold",
        "entries", "last_exit_slot", "high_price",
    )

    def __init__(self, mint, creator, created_slot, first_price):
        self.mint = mint
        self.creator = creator
        self.created_slot = created_slot
        self.first_price = first_price
        self.trades = 0
        self.buy_sol = 0.0
        self.sell_sol = 0.0
        self.buyers = set()
        self.buyer_sol = {}
        self.creator_sold = False
        self.entries = 0
        self.last_exit_slot = -10 ** 9
        self.high_price = first_price


class Position:
    """A held position plus the exit state tracked for it."""

    __slots__ = ("mint", "entry_slot", "peak_ratio", "buy_sol_at_entry",
                 "sell_sol_at_entry")

    def __init__(self, mint, entry_slot, buy_sol, sell_sol):
        self.mint = mint
        self.entry_slot = entry_slot
        self.peak_ratio = 1.0
        self.buy_sol_at_entry = buy_sol
        self.sell_sol_at_entry = sell_sol


tapes = {}          # mint -> Tape, insertion order = first-seen order
positions = {}      # mint -> Position (mirrors state.positions, kept for exits)
traded_mints = set()
buy_order_mint = {}  # client_id -> mint, for counting fills per mint
sell_order_mint = {}  # client_id -> mint, for tracking pending sells
pending_sells = set()  # mints with a sell order in flight (do not re-sell)
start_slot = None
loose = False
EXIT_LOG = []       # (mint, decision slot, reason, value/cost ratio) per sell


def price_of(curve):
    """Lamports of quote per token unit, from virtual reserves."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def value_lamports(state, mint, tokens):
    curve = state.curves.get(mint)
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0
    return int(tokens * curve.virtual_quote_reserves / curve.virtual_token_reserves)


def note_fill(batch):
    """Fold this batch's fills into the traded-mint count and clear sells."""
    for f in batch.get("fills", []):
        mint = buy_order_mint.pop(f["client_id"], None)
        if mint is not None and f.get("status") == "filled":
            traded_mints.add(mint)
        mint = sell_order_mint.pop(f["client_id"], None)
        if mint is not None:
            pending_sells.discard(mint)


def update_tapes(batch):
    """Update every touched tape from this batch's events, in event order."""
    touched = []
    seen = set()
    for e in batch.get("events", []):
        mint = e.get("mint")
        if not mint:
            continue
        kind = e.get("event")
        if kind == "CreateEvent":
            vq = int(e.get("virtual_sol_reserves") or e.get("virtual_quote_reserves") or 0)
            vt = int(e.get("virtual_token_reserves") or 0)
            first = (vq / vt) if vt > 0 else 0.0
            tape = Tape(mint, e.get("creator") or e.get("user") or "",
                        e.get("slot") if isinstance(e.get("slot"), int) else batch["slot"],
                        first)
            tapes[mint] = tape
        tape = tapes.get(mint)
        if tape is None:
            tape = Tape(mint, e.get("creator") or "", batch["slot"], 0.0)
            tapes[mint] = tape
        if kind == "TradeEvent":
            sol = int(e.get("sol_amount") or 0) / LAMPORTS
            tape.trades += 1
            if e.get("is_buy"):
                tape.buy_sol += sol
                user = e.get("user") or ""
                tape.buyers.add(user)
                tape.buyer_sol[user] = tape.buyer_sol.get(user, 0.0) + sol
            else:
                tape.sell_sol += sol
                if tape.creator and e.get("user") == tape.creator:
                    tape.creator_sold = True
        elif kind == "CompleteEvent":
            pass
        if mint not in seen:
            seen.add(mint)
            touched.append(mint)
    return touched


def entry_ok(state, tape, slot):
    """True when a touched mint passes the (possibly loosened) entry filters."""
    curve = state.curves.get(tape.mint)
    if curve is None or curve.complete:
        return False
    age = slot - tape.created_slot
    min_age = LOOSE_MIN_AGE_SLOTS if loose else MIN_AGE_SLOTS
    if age < min_age or age > MAX_AGE_SLOTS:
        return False
    min_trades = LOOSE_MIN_TRADES if loose else MIN_TRADES
    if tape.trades < min_trades:
        return False
    if tape.creator_sold or tape.entries >= MAX_ENTRIES_PER_MINT:
        return False
    if slot - tape.last_exit_slot < COOLDOWN_SLOTS:
        return False
    if tape.first_price <= 0.0:
        return False
    now = price_of(curve)
    if now <= 0.0:
        return False
    if now > tape.high_price:
        tape.high_price = now
    min_up = LOOSE_MIN_PRICE_UP if loose else MIN_PRICE_UP
    if now < tape.first_price * (1.0 + min_up):
        return False
    if now < tape.high_price * 0.95:
        return False
    net_buy = tape.buy_sol - tape.sell_sol
    min_net = LOOSE_MIN_NET_BUY_SOL if loose else MIN_NET_BUY_SOL
    if net_buy < min_net:
        return False
    min_buyers = LOOSE_MIN_BUYERS if loose else MIN_BUYERS
    if len(tape.buyers) < min_buyers:
        return False
    if tape.buy_sol > 0.0:
        biggest = max(tape.buyer_sol.values()) if tape.buyer_sol else 0.0
        if biggest / tape.buy_sol > MAX_BUYER_SHARE:
            return False
    real_sol = curve.real_quote_reserves / LAMPORTS
    min_real = LOOSE_MIN_REAL_SOL if loose else MIN_REAL_SOL
    if real_sol < min_real or real_sol > MAX_REAL_SOL:
        return False
    return True


def on_batch(state, batch):
    global start_slot, loose
    slot = batch["slot"]
    if start_slot is None:
        start_slot = slot
    note_fill(batch)
    touched = update_tapes(batch)

    # Loose mode: relax entry filters only if the mint count lags the
    # dev-calibrated strict pace badly (under 60% of the expected count
    # after LOOSE_AFTER_SLOTS) — insurance for a quieter final window.
    if (not loose and start_slot is not None
            and slot - start_slot >= LOOSE_AFTER_SLOTS
            and len(traded_mints) < LOOSE_MIN_COINS):
        loose = True
        print("loose mode on: coins=%d slot=%d" % (len(traded_mints), slot),
              file=sys.stderr)

    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []

    # --- exits first: free position slots before any new buy -------------
    for mint in list(state.positions):
        if mint in pending_sells:
            continue  # a sell for this mint is already in flight; wait
        holding = state.positions[mint]
        pos = positions.get(mint)
        if pos is None:
            tape = tapes.get(mint)
            pos = Position(mint, slot,
                           tape.buy_sol if tape else 0.0,
                           tape.sell_sol if tape else 0.0)
            positions[mint] = pos
        if holding.cost_lamports <= 0:
            continue
        value = value_lamports(state, mint, holding.token_amount)
        ratio = value / holding.cost_lamports
        if ratio > pos.peak_ratio:
            pos.peak_ratio = ratio
        curve = state.curves.get(mint)
        tape = tapes.get(mint)
        creator_dumped = bool(CREATOR_EXIT and tape and tape.creator_sold)
        fade = False
        if tape is not None:
            net_since = ((tape.buy_sol - pos.buy_sol_at_entry)
                         - (tape.sell_sol - pos.sell_sol_at_entry))
            fade = net_since < -FADE_NET_SELL_SOL and ratio < 1.05
        done = (curve is not None and curve.complete)
        if done:
            reason = "complete"
        elif creator_dumped:
            reason = "creator"
        elif ratio >= TAKE_PROFIT:
            reason = "tp"
        elif ratio <= STOP_LOSS:
            reason = "sl"
        elif pos.peak_ratio >= TRAIL_ARM and ratio <= pos.peak_ratio * TRAIL_DROP:
            reason = "trail"
        elif fade:
            reason = "fade"
        elif slot - pos.entry_slot >= MAX_HOLD_SLOTS:
            reason = "hold"
        else:
            reason = None
        if reason is not None:
            if len(orders) >= caps["max_orders_per_batch"]:
                continue
            EXIT_LOG.append((mint, slot, reason, ratio))
            cid = state.client_id()
            sell_order_mint[cid] = mint
            pending_sells.add(mint)
            orders.append({"side": "sell", "mint": mint,
                           "client_id": cid,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            if tape is not None:
                tape.last_exit_slot = slot
            del positions[mint]
            free += value  # rough credit so later buys in this batch stay sized

    # --- entries: one small buy per touched mint that proves momentum ----
    open_slots = caps["max_open_positions"] - state.committed_position_count()
    # Sells just queued free slots too (they leave committed count unchanged
    # until filled, so count them by hand).
    open_slots += sum(1 for o in orders if o["side"] == "sell")
    for mint in touched:
        if open_slots <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        # state.positions holds filled buys; committed_position_count (used
        # for open_slots) already counts buys still in flight, so a second
        # buy for the same mint cannot slip through while one is pending.
        if mint in state.positions:
            continue
        tape = tapes.get(mint)
        if tape is None or not entry_ok(state, tape, slot):
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(STAKE_LAMPORTS, cap)
        if amount < 10_000_000:  # round-trip minimum is 0.01 SOL
            continue
        if free < amount + tx:
            continue
        cid = state.client_id()
        buy_order_mint[cid] = mint
        orders.append({"side": "buy", "mint": mint,
                       "client_id": cid,
                       "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        tape.entries += 1
        # Do NOT pre-create the Position here: the buy may be rejected, and
        # a phantom position would block re-entry. The exits loop creates
        # the Position lazily the first batch the holding actually appears.
        free -= amount + tx
        open_slots -= 1
    return orders


def on_done(state, done):
    print("done: cash=%.6f SOL coins=%d batches=%d loose=%s"
          % (state.cash / LAMPORTS, len(traded_mints), state.seq, loose),
          file=sys.stderr)


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)
