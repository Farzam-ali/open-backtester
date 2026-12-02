# Open Backtester

![Open Backtester](docs/screenshot.png)

Test trading strategies on 1-minute data, on your own laptop, with realistic fills. Build a strategy by picking rules
(no coding), describe it in plain words to an AI of your choice, or write it as a small Python file — then run it from a
web page in your browser. Works on **Windows, macOS and Linux**, needs **only Python** —
no packages to install, no account, nothing sent anywhere.

- **Realistic fills**: signals on closed candles, orders filled at the next minute's real price — the ask for buys and
  the bid for sells (or fee + slippage for exchange data). Stops and targets are checked on every 1-minute bar.
- **No-code strategy builder**: pick rules from drop-downs ("buy when the close crosses above the 20 EMA, only between
  09:30 and 16:00, stop 1.5 ATR, target 2R"), read them back in plain English, save. Optional AI helper with your own
  key (Claude, OpenAI, or any OpenAI-compatible service, including free local models).
- **Add your own strategies in Python**: one file each in `strategies/`. They show up in the app as soon as you save, with a
  settings form built from the file. Errors point at the file and line.
- **Honest statistics**: returns, drawdown, monthly table, longs vs shorts, a luck test (would random directions do
  as well?), a t-stat, results by setting with first-half / second-half splits, a news-day filter and a prop-firm
  challenge simulator.
- **Bring any data**: free downloaders for Dukascopy (forex, gold, indices) and Binance/Bybit (crypto), Databento for
  futures and US stocks, or any CSV of 1-minute candles.

> For research and education only — **not financial advice**. Past results don't predict future results, and a
> backtest is only as good as its data and its assumptions.

## Start it

1. Install **Python 3.9 or newer** from [python.org](https://www.python.org/downloads/) (on Windows, tick
   *"Add python.exe to PATH"* during the install). macOS and Linux usually have it already.
2. Download this repository (green **Code** button → *Download ZIP*, or `git clone`).
3. Start it:
   - **Windows**: double-click `start.bat`
   - **macOS**: double-click `start.command` (the first time: right-click → *Open*, because it's a downloaded file)
   - **Any system**: `python start.py` in a terminal in this folder (`py start.py` on Windows)

Your browser opens <http://localhost:8777>. Leave the terminal window open while you use it; close it (or press
Ctrl+C) to stop. Options: `python start.py --port 8778`, `--no-browser`.

It comes with **DEMO**, three months of *synthetic* random data, so you can try everything right away. Random data has
no edge to find, so results there are luck plus the spread; a strategy that makes a lot of money on it, consistently,
probably has a bug (often: it peeks at the future).

## Get real data

Price files go in the `data/` folder. See [data/README.md](data/README.md) for the format and more sources.

| Market | Command (run in this folder; on Windows use `py` instead of `python3`) | Cost |
|---|---|---|
| Forex, gold, silver, indices (bid/ask, years of history) | `python3 tools/fetch_dukascopy.py --symbols GOLD,EURUSD,US100 --years 5` | free |
| Crypto (Binance or Bybit futures/spot, with funding) | `python3 tools/fetch_crypto.py --symbols BTCUSDT,ETHUSDT --months 24` | free |
| CME futures (NQ, ES, GC …) and US stocks/ETFs | `python3 tools/fetch_databento.py --symbols NQ --years 3` | paid per download, needs your own key |
| Anything else | put a CSV in `data/` named `MARKET_1m.csv` | — |

Check each provider's terms: most don't allow sharing their data, which is why no real data is included here.

## Make a strategy without code

Open the **Strategy builder** tab:

![Strategy builder](docs/builder.png)

1. Pick an example or start new. Set the candle size, time zone and direction.
2. **Buy when** — add conditions: *[the close] [crosses above] [the 20 EMA]*, *[the RSI 14] [is below] [30]*, *[the
   candle] closes [green]*, *[the close] [crosses above] [the high of today's 00:00–07:00 range]* … combined with
   *all of these* or *any of these*. Sell rules are the buy rules turned around, or your own.
3. **When to open trades** (time window, days, max trades a day) and **exits** (stop: ATR / % / signal candle / swing;
   target: R / % / ATR; breakeven, close at a time, close after N candles, opposite signal).
4. Check the plain-English summary on the right, then **Save and backtest it**.

Saving writes a normal strategy file to `strategies/` (you never have to look at it — *Show the Python code* if you're
curious). Every number becomes a setting you can change or sweep on the Backtest page, and **✎ Edit in builder** opens
it again. If someone edits the file by hand, the builder stops overwriting it and offers to open a copy instead.

Blocks: price (open/high/low/close), EMA, SMA, RSI, VWAP, highest high / lowest low of N candles, previous day's high /
low, a time range's high / low, numbers, candle colour (normal or Heikin Ashi). For things the blocks can't express
(several positions, limit orders, partial exits), write the strategy in Python.

### Let an AI fill in the builder

Describe the idea in plain words in the purple box ("buy gold when it closes above the Asian range high, only until noon
London, one trade a day, stop 1.5 ATR, target 2R") and press **Fill in the builder**. The AI only fills in the builder's
blocks — it never writes code — and tells you what it assumed. You check the rules and save.

Click **⚙ AI settings** once and pick a provider, with **your own API key**:

| Provider | Model | Key |
|---|---|---|
| Anthropic (Claude) | `claude-sonnet-5-5` (default) or another Claude model | [Claude Console](https://platform.claude.com) |
| OpenAI | the model name you want | [OpenAI API keys](https://platform.openai.com/api-keys) |
| Other, OpenAI-compatible | e.g. OpenRouter, Groq, Google Gemini's OpenAI endpoint | that service |
| Local and free | Ollama (`http://localhost:11434/v1`) or LM Studio, no key needed | — |

The key is saved on your computer in `ai_settings.json` (in `.gitignore` — never commit it), or set the
`ANTHROPIC_API_KEY` / `OPENAI_API_KEY` environment variable. Requests go straight from your computer to that provider and
are billed to your account there; one request is usually a fraction of a cent.

## Write your own strategy in Python

Copy `strategies/_template_simple.py` to a new name (no leading `_`), e.g. `strategies/my_breakout.py`, and edit it.
Save, go back to the browser, and it's in the Strategy list.

```python
from backtester import api as bt

STRATEGY = {
    "name": "My RSI dip buy",
    "about": "Buy when the 15-minute RSI drops below a level. Stop 1.5 ATR, target in R.",
    "params": [
        bt.p("tf", "Candle minutes", 15, options=[5, 15, 60]),
        bt.p("rsi_len", "RSI length", 14, min=2, max=50),
        bt.p("buy_below", "Buy when RSI below", 30, min=1, max=50),
        bt.p("target_r", "Target (x the stop)", 2.0, min=0.5, max=10, step=0.5),
    ],
}

def signal(P, c, i):                        # called at the close of every candle
    if c.position is None and c.rsi(P["rsi_len"])[i] < P["buy_below"]:
        return bt.Buy(stop=c.close[i] - 1.5 * c.atr(14)[i], target_r=P["target_r"])
```

That's a complete strategy: the backtester handles fills, stops, targets, position sizing ("risk per trade %"),
long/short switches and all the statistics. **Simple mode** (`signal`) covers most ideas; **full mode** (`run`) gives
you the raw 1-minute data for anything else. The full guide, with every option and helper, is in
[strategies/README.md](strategies/README.md). The built-in strategies in `strategies/` are full-mode examples.

## How it works

```
open-backtester/
├── start.py / start.bat / start.command   start the app
├── backtester/            the engine (engine.py), simple mode (simple.py), what strategies import (api.py),
│   │                      the strategy builder (builder.py), the AI helper (ai.py), the local web server (server.py)
│   └── web/index.html     the page
├── strategies/            one file per strategy - add yours here
├── data/                  price files (DEMO included; download the rest)
├── tools/                 data downloaders + demo data maker
├── tests/                 python -m unittest discover -s tests
└── saved_runs/            runs you save from the page (created when you save one)
```

- The server only listens on `127.0.0.1`, so only your own computer can open it.
- Strategy files are Python code that runs on your computer. **Read a strategy from someone else before you run it**,
  like any other program.
- Times are UTC in the data; strategies can use New York, London, Frankfurt, Tokyo, Hong Kong, Sydney or UTC clocks
  (daylight saving included, no extra packages needed).

## Contributing

New strategies, data sources and fixes are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). Provided as is, without warranty. Not financial advice.
