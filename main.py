"""BTC scalp race bot for make.fun btc-race-4h-20261201-1000.

Strategy (built from the kit's frozen 24h dev window, 1,440 one-minute cbBTC bars):
  * The dev window shows 1-minute momentum signals have no predictive edge beyond
    the background drift, and every full-size round trip costs ~37 bps in fees,
    slippage and pool impact. Active trend trading loses money there.
  * So the bot does the cheapest thing that still captures the drift and meets
    the 20-trade guardrail:
      1. CHUNKED ENTRY: buy the whole $1,000 in 8 chunks of $125 on the first
         8 tradable bars. Splitting the entry across bars cuts the pool-impact
         cost roughly 8x versus one $1,000 buy (impact is quadratic in size,
         and every bar's pool starts again from its own open depth).
      2. HOLD: no exits. The dev window punishes every exit (its dip recovers
         and the exit locks the loss in); the bot simply rides the window.
      3. TIMER FILLER: every 25 bars, one $105 round trip (sell $105, rebuy
         the next bar while long; buy/sell while flat). At $105 a leg costs
         ~7 bps, so a cycle costs ~$0.15, and it keeps the trade count above
         the 20-trade bar with a wide margin.
  * Dust-safe: a position worth under $100 counts as flat, and a partial sell
    that would leave dust sells everything instead.
  * Deterministic: no clock, no randomness, no environment, no network. The
    same bars always produce the same orders.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
MIN_NOTIONAL = 100_000_000      # $100, the harness minimum per order
FILLER_SIZE = 105_000_000       # $105: proceeds stay above the $100 minimum
FILLER_EVERY = 25               # bars between filler cycles
N_CHUNKS = 8                    # entry chunks
CHUNK = 125_000_000             # $125 per entry chunk
DUST = 150_000_000              # $150: remainder below this is sold whole
MAX_SLIPPAGE_BPS = 200          # 2%: covers 1-minute gaps, caps a bad fill

# Strategy state (module level: run() is called once).
_entered = 0                    # entry chunks sent so far
_pend = None                    # pending filler leg: "rebuy" | "resell" | None
_last_fill = -10 ** 9           # bar index of the last order sent


def _is_flat(state):
    held = state.positions.get(SYMBOL)
    if held is None:
        return True
    price = state.close(SYMBOL)
    if price is None:
        return True
    return state.value(SYMBOL, held.qty, price) < MIN_NOTIONAL


def _sell_qty(state, want_value):
    """Qty worth about want_value at the latest close, selling everything rather
    than leaving dust behind."""
    held = state.positions.get(SYMBOL)
    if held is None:
        return 0
    price = state.close(SYMBOL)
    if price is None:
        return 0
    qty = want_value * 10 ** 7 // price
    qty = min(qty, held.qty)
    if qty <= 0:
        return 0
    rest = held.qty - qty
    if rest > 0 and state.value(SYMBOL, rest, price) < DUST:
        qty = held.qty
    return qty


def on_batch(state, batch):
    global _entered, _pend, _last_fill
    if state.warming_up:
        return []
    price = state.close(SYMBOL)
    if price is None:
        return []

    # 1. Chunked entry on the first tradable bars.
    if _entered < N_CHUNKS and state.seq < 40:
        amount = min(CHUNK, state.cash)
        if amount >= MIN_NOTIONAL:
            _entered += 1
            _last_fill = state.seq
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": amount,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    # 2. Complete a pending filler leg.
    if _pend is not None:
        leg = _pend
        _pend = None
        _last_fill = state.seq
        if leg == "rebuy":
            amount = min(FILLER_SIZE, state.cash)
            if amount >= MIN_NOTIONAL:
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": amount,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            return []
        # resell
        if not _is_flat(state):
            qty = _sell_qty(state, FILLER_SIZE)
            if qty > 0:
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []

    # 3. Start a filler cycle every FILLER_EVERY bars.
    if _entered >= N_CHUNKS and state.seq - _last_fill >= FILLER_EVERY:
        if not _is_flat(state):
            qty = _sell_qty(state, FILLER_SIZE)
            if qty > 0 and qty < state.positions[SYMBOL].qty:
                _pend = "rebuy"
                _last_fill = state.seq
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        else:
            amount = min(FILLER_SIZE, state.cash)
            if amount >= MIN_NOTIONAL:
                _pend = "resell"
                _last_fill = state.seq
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": amount,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
    return []


makefun_bars.run(on_batch)
