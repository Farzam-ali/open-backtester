# Open Backtester

![Open Backtester](docs/screenshot.png)

Test trading strategies on 1-minute data, on your own laptop, with realistic fills. Write a strategy as a small Python
file, save it, and run it from a web page in your browser. Works on **Windows, macOS and Linux**, needs **only Python** —
no packages to install, no account, nothing sent anywhere.

- **Realistic fills**: signals on closed candles, orders filled at the next minute's real price — the ask for buys and
  the bid for sells (or fee + slippage for exchange data). Stops and targets are checked on every 1-minute bar.
- **Add your own strategies**: one file each in `strategies/`. They show up in the app as soon as you save, with a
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

## Write your own strategy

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
│   └── web/index.html     the local web server (server.py) and the page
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
