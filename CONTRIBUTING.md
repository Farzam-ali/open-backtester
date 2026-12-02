# Contributing

Thanks for helping! Strategies, data downloaders, fixes and better explanations are all welcome.

## Ground rules

- **Standard library only.** The app must start with nothing but Python 3.9+ on Windows, macOS and Linux. No pip
  packages in `backtester/`, `strategies/` or `tools/`.
- **No look-ahead.** Decide on closed candles, fill at the next minute's real price (use `entry_price`, `exit_open`,
  `scan_exit`, or simple mode). Pull requests that fill at a candle's own close or at Heikin Ashi prices won't be merged.
- **No price data, no keys.** Don't commit data files (most providers forbid sharing) or API keys.
- Use `open(..., encoding="utf-8")` for text files and `os.path.join` for paths, so Windows works.

## Adding a strategy

1. Copy `strategies/_template_simple.py` (or `_template_full.py`) to `strategies/<short_name>.py`.
2. Fill in `name` and an `about` that states the rules plainly, so a reader can check the code against them.
3. Run it on DEMO: random data has no edge, so expect luck-sized results. A big, steady profit there usually means a bug.
4. Run the tests: `python -m unittest discover -s tests -v` — they load and run every strategy on DEMO.
5. Open a pull request. Say where the idea comes from and what you saw on real data (market, period, costs).

## Adding a builder block

Blocks live in `backtester/builder.py` (the lists at the top, `validate`, `english` and the code generator) and the
matching helper in `backtester/simple.py` or `api.py`. Every block must be checked in `validate`, described in
`english` and `SPEC_DOC` (the AI reads that), and covered by `tests/test_builder.py`, which saves and runs a strategy for
every combination. User text must never end up in the generated code except as a Python string literal.

## Changing the engine

`backtester/engine.py` decides every fill, so changes there change every result. Explain why in the pull request and
add a test in `tests/`. The GitHub workflow runs the tests on Windows, macOS and Linux with Python 3.9 and the newest
Python.

## Reporting a problem

Open an issue with: your system (Windows / macOS / Linux), `python --version`, what you did, and the error from the
page or the terminal window. Don't paste API keys.
