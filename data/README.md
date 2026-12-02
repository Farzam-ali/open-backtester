# Price data

Put price files in this folder. The file name says the market and the candle size: `MARKET_1m.csv` or
`MARKET_1m.csv.gz` (gzip-compressed, about 5x smaller). `1m` = 1-minute candles, which every strategy uses for fills.
`MARKET` can be anything with letters, digits and `_`, e.g. `EURUSD_1m.csv`, `DK_GOLD_1m.csv.gz`, `MY_STOCK_1m.csv`.

New files appear in the app's market list the next time it reads the folder (switch back to the tab or press
↻ Reload). `DEMO_1m.csv.gz` is synthetic random data (no real market, no edge to find) for trying the app;
`python3 tools/make_demo_data.py` makes it again.

## File formats

**One price per candle** (most exchange / broker exports):

```
time,open,high,low,close,volume
2024-03-01 14:30,5120.25,5121.00,5119.75,5120.50,1834
2024-03-01 14:31,5120.50,5122.25,5120.25,5121.75,2210
```

**Bid and ask** (forex / CFD data — the backtester then pays the real spread):

```
time_utc_ms,bid_o,bid_h,bid_l,bid_c,ask_o,ask_h,ask_l,ask_c,volume
1709303400000,2043.10,2043.55,2042.90,2043.40,2043.35,2043.80,2043.15,2043.65,152
```

- **Time is UTC** and is the candle's start. Accepted: milliseconds or seconds since 1970, `YYYY-MM-DD HH:MM[:SS]`,
  `YYYY-MM-DDTHH:MM:SSZ`, `YYYY.MM.DD HH:MM`, `DD.MM.YYYY HH:MM:SS`. If your export is in another time zone, convert it
  first — session-based strategies depend on it.
- The header row is optional; volume is optional (use 0).
- Unreadable rows are skipped; rows out of order are sorted and duplicate times keep the last one.

## Costs: `markets.json`

Data with one price has no spread, so each fill pays a fee + slippage instead. Set them per market in
`data/markets.json` (the downloaders fill it in for their markets):

```json
{
  "NQ":        {"description": "Nasdaq-100 futures (CME)", "fee_pct": 0.0003, "slippage_pct": 0.001},
  "MY_STOCK":  {"description": "My broker's export", "fee_pct": 0.0, "slippage_pct": 0.02},
  "BINANCE_BTCUSDT": {"fee_pct": 0.05, "slippage_pct": 0.01, "funding_file": "BINANCE_BTCUSDT_funding.csv", "crypto": true}
}
```

`fee_pct` and `slippage_pct` are **percent per side** (0.05 = 0.05%). `funding_file` (perpetual futures) is a CSV of
`time_utc_ms,rate` that longs pay and shorts receive. `crypto: true` marks a 24/7 market. Bid/ask files can leave
both at 0 — the spread is the cost.

## Where to get data

| Source | What | Tool |
|---|---|---|
| Dukascopy | forex, gold, silver, oil, stock indices — bid/ask, 1-minute, many years, free | `tools/fetch_dukascopy.py` (`--list` shows the markets) |
| Binance / Bybit | crypto futures and spot, 1-minute + funding, free | `tools/fetch_crypto.py` |
| Databento | CME futures (NQ, ES, GC, CL …) and US stocks/ETFs; paid per download, new accounts get credit | `tools/fetch_databento.py` (key in `tools/databento_key.txt`) |
| Your broker / TradingView / other | export 1-minute candles to CSV | save as `data/MARKET_1m.csv` |

Every provider has its own terms of use; most don't allow sharing their data. That's why `data/` is in `.gitignore`
(except this file and the demo) — don't commit price files to a public repository.
