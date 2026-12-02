# Writing strategies

Every `.py` file in this folder is one strategy (files starting with `_` are skipped: templates and helpers). The file
name is the strategy's id, so use letters, digits and `_` only. The app re-reads a file when you save it — press
**Run backtest** again, or **↻ Reload** — no restart needed. If a file has an error, the page shows it with the file
name and line number, and the other strategies keep working.

The easiest way needs no code: the **Strategy builder** tab writes the file for you (files it makes start with
*"Made with the Strategy builder"*; once you edit one by hand, the builder leaves it alone). To write one yourself,
there are two ways:

| | Simple mode | Full mode |
|---|---|---|
| You write | `signal(P, c, i)` → Buy / Sell / Close / nothing | `run(P, data)` → list of trades |
| Fills, stops, targets, sizing | done for you | you do them (with helpers) |
| One position at a time | yes | anything you like |
| Start from | `_template_simple.py`, `ema_crossover.py`, `first_candle_breakout.py` | `_template_full.py`, every other built-in |

## The `STRATEGY` dictionary

```python
from backtester import api as bt

STRATEGY = {
    "name": "Shown in the strategy list",
    "about": "One or two sentences shown under it: the rules, in plain words.",
    "params": [ ...settings, see below... ],
    # optional:
    "markets": ["GOLD", "DK_*"],   # only offer these markets (names or patterns). Default: every data file
    "data": "1m",                  # which data file to use (1m = 1-minute; also 1h / 1d if you have such files)
    "warmup": 50,                  # simple mode: candles skipped at the start, so indicators have history
    "timeframe": 15,               # simple mode: candle minutes, if you don't have a "tf" setting
}
```

### Settings: `bt.p(key, label, default, ...)`

Each one becomes a field on the page; the chosen value arrives as `P["key"]`.

```python
bt.p("ema", "EMA length", 20, min=2, max=500)                      # number (step=0.1 for decimals)
bt.p("tf", "Candle minutes", 15, options=[5, 15, 60])              # drop-down
bt.p("session", "Session", "London", options=["London", "New York"])
bt.p("filter", "Use the trend filter", True)                       # checkbox
bt.p("start", "Start time (HH:MM)", "09:30")                       # text
bt.p("x", "...", 1.0, group="Exits")                               # put it in a collapsible group
```

Simple mode adds **Risk per trade %** and **Take longs / Take shorts** automatically (unless you define `risk`,
`longs` or `shorts` yourself). If a setting is called `tf`, simple mode uses it as the candle size in minutes.

## Simple mode: `signal(P, c, i)`

Called at the **close** of every candle. `i` is the candle that just closed. Only use values up to index `i`: the
lists hold the whole history, so `c.close[i + 1]` would be peeking into the future (and the results would be fake).

```python
def signal(P, c, i):
    if c.position is not None:                       # already in a trade
        return None
    if c.close[i] > c.highest(20)[i - 1]:            # close above the previous 20-candle high
        return bt.Buy(stop=c.low[i], target_r=2, breakeven_r=1)
```

Return one of:

| Return | Effect |
|---|---|
| `bt.Buy(...)` / `bt.Sell(...)` | open a long / short at the next minute (ask / bid). An opposite signal while in a trade closes it and reverses. The same direction while in a trade is ignored. |
| `bt.Close()` | close the open trade at the next minute (`bt.Close(why="time")` labels it) |
| `None` | nothing |

Options of `Buy` / `Sell` (all optional):

| Option | Meaning |
|---|---|
| `stop=price` or `stop_pct=1.5` | stop loss (price, or % from the entry). Checked on every 1-minute bar. With a stop, the trade is sized so the stop loses *Risk per trade %* of the account. |
| `target=price` or `target_r=2` | take profit at a price, or at 2× the stop distance |
| `breakeven_r=1` | move the stop to the entry price once the trade is 1R in profit |
| `max_bars=12` | close after 12 candles |
| `size=2` | without a stop: position = 2× the account (default 1×) |
| `why="breakout"` | label in the trade list |

If the price is already past the stop or target when the order fills, the trade is skipped. Stop and target in the
same minute: the stop counts (the cautious assumption).

### What `c` gives you

| | |
|---|---|
| `c.open`, `c.high`, `c.low`, `c.close`, `c.volume`, `c.time` | lists, one value per candle (mid prices; `time` = candle start, UTC ms) |
| `c.ema(n)`, `c.sma(n)`, `c.rsi(n)`, `c.atr(n)` | indicator lists (`src="high"` etc. for ema/sma) — `None` until enough history |
| `c.highest(n)`, `c.lowest(n)` | highest high / lowest low of the last n candles, including candle i |
| `c.vwap(tz="New York", start_hour=0)` | VWAP restarting every day |
| `c.heikin_ashi()` | `(ha_open, ha_close)` lists — for signals only: Heikin Ashi prices can't be traded |
| `c.clock(i, "London")` | `(hour, minute, weekday)` at the candle's **close** on that clock (weekday 0 = Monday) |
| `c.minute_of_day(i, tz)` | minutes after midnight at the close (09:35 → 575) |
| `c.day(i, tz)` | day number — changes when a new day starts on that clock |
| `c.date(i)` | `"YYYY-MM-DD"` (UTC) |
| `c.position` | the open trade or `None`: `.side` ("long"/"short"), `.dir` (1/-1), `.entry`, `.entry_time`, `.bars`, `.stop`, `.target` |
| `c.state` | a dict that keeps its contents between calls, e.g. `c.state["trades_today"]` |
| `c.market`, `c.tf` | market name, candle minutes |

Clocks: `"New York"`, `"London"`, `"Frankfurt"`, `"Tokyo"`, `"Hong Kong"`, `"Sydney"`, `"UTC"` — daylight saving
included. Helpers: `bt.crossed_above(a, b, i)`, `bt.crossed_below(a, b, i)` (b can be a list or a number).

## Full mode: `run(P, data)`

You get the raw 1-minute data and return the finished trades. Use it for limit orders, several positions, partial
exits — anything. Read `_template_full.py` first; it lists the data fields and helpers. In short:

```python
def run(P, b):
    trades = []
    for k, c in enumerate(bt.candles(b, 15)):        # 15-minute candles: t, o, h, l, c, v, i0, i1
        ...
        i = c["i1"] + 1                              # the next minute
        if bt.blocked(P, b["t"][i]):                 # outside the chosen dates / news filter: no new trade
            continue
        entry = bt.entry_price(b, i, 1)              # buy at the ask (+ fee) of minute i
        hit = bt.scan_exit(b, i, 1, stop, target, last_i)   # -> (minute, price, "stop"/"target") or None
        ...
        trades.append(bt.trade(t_in, t_out, 1, entry, exit_price, "target", R=r, frac=P["risk"] / 100 * r))
    return {"trades": trades}
```

`frac` is what the trade does to the account (0.01 = +1%). Leave it out and it is the price move (1× the account).
Always call `bt.blocked(P, t)` before opening a trade, so the date range and the news filter work.

## Good habits

- **Decide on closed candles, fill at the next minute.** Never use a candle's close to fill a trade decided on that
  same candle, and never look at index `i + 1`.
- **Test on DEMO first.** It's random data: a big, consistent profit on it usually means the code peeks at the future.
- **Check the luck test and both halves** (the *Try several values of one setting* box). A result that needs one exact
  setting, or only works in one half of the data, is usually luck.
- Keep the costs real: data with one price (exchanges, futures) uses the fee + slippage in `data/markets.json`.

## Sharing a strategy

Send the `.py` file, or open a pull request that adds it to this folder (see `CONTRIBUTING.md`). Strategy files are
Python code that runs on the computer that loads them: **read a strategy from someone else before you run it.**
