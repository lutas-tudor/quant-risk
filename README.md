# quant-risk — Beta 0.9.5

A local risk calculator for **one trade setup** (symbol, entry, target, stop, capital): how often the price reached
the target or the stop in thousands of simulated scenarios and in the real history of the same symbol, and what
remains after your broker's costs. The app itself is called `quant_risk`. Interface, reports and prompt in English
and Romanian. Română: [README.ro.md](README.ro.md).

> **Not financial advice. Not a trading signal.** The program describes statistical scenarios computed from past
> prices. It makes no recommendation and no forecast, it comes with no warranty (see [LICENSE](LICENSE)), and it can
> be wrong. You alone decide and you alone carry the risk of any trade. Read [docs/LIMITATIONS.md](docs/LIMITATIONS.md)
> before you rely on any figure.
>
> **Not affiliated** with XTB, Yahoo, TradingView or any other company named here, and not endorsed or sponsored by
> them. Their names are trademarks of their owners and are used only to say which data formats the program reads
> (see [docs/BROKERS.md](docs/BROKERS.md)).

**Project status:** a personal project, developed and maintained in spare time. Issues and pull requests are welcome,
but answers come when there is time. There is no support and no release schedule. To report a problem, open an
issue and describe what you did, without the feedback pack.

## What it is

- **Three simulation models**, calibrated on the symbol's own price history, at several horizons (1 month to 2
  years): geometric Brownian motion with antithetic variates, a stationary block bootstrap, and GJR-GARCH(1,1) with
  Student-t shocks. They give percentiles, the probability of a loss, VaR / CVaR, drawdown, and the probability of
  reaching the target or the stop first (intraday, with a Brownian-bridge correction or, for the bootstrap, the Open /
  High / Low of the sampled day, or on closes only).
- **The same setup replayed on the real history** of the symbol (one entry every few days, the same exit rules), as a
  check on the simulation.
- **Costs and margin:** spread, commission, CFD financing (swap), currency conversion, stamp duties and transaction
  taxes, forced close-out and margin warnings for CFDs, position sizing from a risk budget. The costs come from a
  broker profile that you set up yourself.
- **An HTML report and a prompt** with the same figures. The prompt is copied to your clipboard so that you can paste
  it into an AI assistant of your choice; the program itself never calls an AI model or any paid API.
- **"In plain words":** at most 8 short sentences built from the same figures, without an AI model, and a "Simple /
  Detailed" switch.

## What it is not

- Not a buy / sell signal, not a stock picker, not a forecast. With the default zero drift, **P(target before stop)
  is a geometric reference** that depends almost only on where you put the target and the stop (see
  [docs/METHODOLOGY.md](docs/METHODOLOGY.md)). It is a reference without an edge, not the setup's chance.
- Not a trading platform: it never connects to a broker and never places an order.
- Not a portfolio tool, and not made for every account (see "Limitations" below).
- It does not know your broker's costs until you enter them; without them the net figures are optimistic, and the
  report says so.

## How well it predicts (the historical tests)

Two pre-registered tests on real data, each evaluated once on data the models had not seen (details in
[validation/](validation/README.md) and [docs/METHODOLOGY.md](docs/METHODOLOGY.md)):

- **Target before stop.** The historical test (M9: 7,635 mechanical setups at 60 days, 7,156 at 120 days, on 103
  stocks and ETFs, entries from
  2022-11-01) did not find that it separates good setups from bad ones: AUC 0.49 at 120 days and 0.48 at 60 days,
  where 0.5 = no separation; none of the five pre-registered criteria was met. In that test every setup had the same
  geometry (stop 1.5 ATR, target 3 ATR), so the figure varied little, and the test says nothing about setups with a
  different geometry. At 120 days the target was hit first in 40.7% of the cases, against 33.2% predicted. Treat the
  figure as a geometric reference without an edge, not as a forecast.
- **Reaching a level below the price** (the logic of the stop, the margin warning and the forced close-out; M10): the
  small probabilities were too low. Where the app predicted under 5% (barriers 10–25% below the price, 60–252 trading
  days), the level was reached in 4.6% of the cases, against 1.7% predicted on average. When the app shows such a value
  inside the tested domain, it adds this note; outside it, a note without figures.

## Quick start on Windows: `START_AICI.bat` ("start here")

1. Install [uv](https://docs.astral.sh/uv/) (one command, no admin rights:
   `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`).
   After installing, open a new terminal window so that the new PATH is picked up.
2. Clone or download this repository, then **double-click `START_AICI.bat`**. The first start prepares Python 3.12
   and the pinned packages from `requirements-lock.txt` (about 155 MB, plus about 21 MB for Python if it is missing;
   usually 2–10 minutes), runs a health check on synthetic data and opens the app in your browser (local address
   only). From a clone, everything stays inside the repository folder: the environment in `.venv`, a downloaded Python
   in `.python`, the uv cache in `.uv-cache`, your data in `data/` (all ignored by git). Later starts take a few
   seconds.
3. The first screen is **Quick start**: your account currency (real calculations need an account in EUR for now), the
   capital (optional), then a first analysis. The costs (spread, swap, commission) are entered in Settings or on the
   "Analysis" page; each field has a "Where do I find this?" note.
4. If Windows shows "Windows protected your PC" (SmartScreen): "More info" → "Run anyway". If something fails,
   `START_AICI.bat --doctor` writes `doctor.txt` (no names, no paths).

Tested by the author on Windows 10 and 11 (64-bit) with Python 3.12. Not verified yet: a company antivirus or proxy,
SmartScreen on a zip downloaded from the internet, and an active Smart App Control.

## For developers

```bash
uv venv .venv --python 3.12
uv pip install -r requirements-dev.txt                        # the pinned packages + pytest, ruff, pyflakes
.venv/bin/python -m pytest -m "not slow" --skip-medium -q     # the fast suite (Windows: .venv\Scripts\python)
.venv/bin/python -m ruff check .                              # the linter (configuration in pyproject.toml)
.venv/bin/python -m streamlit run app.py                      # the app
```

Run the app from the repository folder, so that `.streamlit/config.toml` applies (local address only, no usage
statistics). Your data (watch list, journal, broker profiles, reports) go to `data/`, `reports/` and `brokers/` next
to the code, all ignored by git; set `QUANT_RISK_HOME` to keep them elsewhere. The full suite (`pytest -q`) takes
about an hour. The tests never use the network (it is blocked in `tests/conftest.py`) and never touch your `data/`
folder. More in [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/TEHNIC.md](docs/TEHNIC.md) (the full technical reference
and every command-line option, Romanian).

## First analysis

**Offline, on synthetic data** (no download):

`.venv\Scripts\python analyze.py DEMO.DE --csv-dir samples --target 95 --stop 80 --instrument shares --spread-pct 0.001 --fast --lang en --open`

**A real symbol** (downloads its history from Yahoo once, then uses the cache; the target and the stop are fractions
of the starting price, so the example works at any price of the day):

`.venv\Scripts\python analyze.py SAP.DE --target-pct 0.12 --stop-pct 0.06 --capital 10000 --instrument shares --fast --lang en --open`

Without `--entry` the analysis starts from the last close (a market entry); `--target-pct 0.12` = 12% above it,
`--stop-pct 0.06` = 6% below it. With your own entry below the market price add `--entry X --entry-mode limit` (a
limit order at that price). `--fast` = about 40 seconds and 5,000 paths per model ("rough estimate"); without it,
"precise": 20,000 paths, 2–3 minutes. In the app: List → add a symbol with entry, target and stop → Analysis.

## Screenshots

All taken from this repository on the included **synthetic** demo data (the fictitious symbol DEMO.DE, generated
prices, example costs, the neutral broker profile): the figures say nothing about any real share.

![Quick start: the account currency, the capital and "Where do I find this?"](docs/img/wizard.png)

![An analysis in the "Simple" view: in plain words, the warnings and one chart](docs/img/simple.png)

![The same analysis in the "Detailed" view: key figures and the sections of the report](docs/img/detailed.png)

## Limitations

- **One instrument, one position, long only**: no portfolio, no short positions, no correlations between positions.
- **Real (net) calculations only with an account in EUR** for now; with an account in another currency you can run
  the demo. Instruments quoted in USD, GBP, CHF and others are converted to EUR at a fixed rate (the exchange-rate risk
  is not simulated).
- **Windows first.** The installer, the shortcut and the app window are for Windows. Linux runs the web app, the
  command line and the tests in an experimental CI job, not verified by the author; macOS is untested.
- Prices from Yahoo Finance can be late, adjusted or wrong; the program checks for gaps, jumps and old data and says
  so, but it cannot repair them.
- The full list, with what each limit means for the figures: [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## Data and privacy

- **Market data come from Yahoo Finance through the `yfinance` library** (prices, dividends and exchange rates). They
  are downloaded at run time to your local cache (`data/cache`), for your personal use, and they are subject to the
  terms of their source; check them for your use. This repository contains no market data and does not redistribute
  any: the only price series in it, `samples/DEMO.DE.csv`, is synthetic.
- **Everything is computed on your computer.** The program's own network requests are those Yahoo downloads (and a
  connection check to the same host when a download fails), the installation of Python and of the pinned packages,
  and the connection test of `START_AICI.bat --doctor`. Details: [SECURITY.md](SECURITY.md).
- **No telemetry, no account, no API key.** Streamlit's usage statistics are turned off and the app listens on
  `localhost` only.

## Brokers

The costs come from a broker profile that stays on your computer:

- **Quick start**: a neutral profile with only your account currency; you enter the costs yourself. The margin levels
  have default values, marked in the report "generic default — check with your broker".
- **XTB (compatibility):** an import adapter reads the XTB PDF documents (fees, specifications, swap tables) that
  **you** download from your own account and keep locally. This repository contains no XTB documents, tables or
  values, and the project is not affiliated with, endorsed or sponsored by XTB.
- **Another broker:** answer a few questions, or convert the broker's own CSV / Excel table with
  `python -m brokers.importers.generic_csv` ([docs/importator.md](docs/importator.md), Romanian).

Details, and how to add a broker: [docs/BROKERS.md](docs/BROKERS.md), [docs/PRESET_SCHEMA.md](docs/PRESET_SCHEMA.md).

## Repository layout

| Path | What it is |
|---|---|
| `app.py`, `services.py`, `wizard.py` | the Streamlit interface and its logic |
| analyze.py, scan.py, backtest.py, journal.py | command-line tools (one setup, a list, walk-forward backtest, calibration journal) |
| `pipeline.py`, `simulation.py`, `risk_engine.py`, `instrument.py`, `broker.py` | the engine: data → risk → simulation → costs |
| `data_manager.py` | Yahoo / CSV prices, Parquet cache with incremental updates |
| `locales/` | the Romanian and English texts (no displayed text is written in the code) |
| `brokers/` | the broker profile template, an invented example, the importers, the label adapters |
| `validation/` | the pre-registered historical tests and their results |
| `tests/` | the test suite; no network, no GUI |
| `tools/` | installer, package builder, health check, leak scanner, benchmarks |

More: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (modules and data flow), [docs/METHODOLOGY.md](docs/METHODOLOGY.md)
(models and calibration), [locales/glosar.md](locales/glosar.md) (glossary).

## Contributing, security, licence

- [CONTRIBUTING.md](CONTRIBUTING.md): how to run the tests and propose a change; every change comes with tests.
- [SECURITY.md](SECURITY.md): how to report a vulnerability privately, through GitHub, **without** personal data.
- [CHANGELOG.md](CHANGELOG.md): the version history.
- MIT licence: see [LICENSE](LICENSE). Third-party packages, their licences and the data sources:
  [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md).
