# Architecture

This page is for someone who wants to read or change the code: how the modules fit together, where the program
writes, how a broker is added and how the tests are organised. The models are described in
[METHODOLOGY.md](METHODOLOGY.md), the limits of the figures in [LIMITATIONS.md](LIMITATIONS.md); the complete
technical reference, with every command-line option, is [TEHNIC.md](TEHNIC.md) (Romanian). Comments and docstrings in
the code are in Romanian; every module starts with a docstring that says what it does and why.

## Conventions you will meet everywhere

- Returns and probabilities are fractions (`-0.05` = −5%); VaR, CVaR and drawdowns are negative; a "bar" is one
  observation (a trading day for daily data). Percentages in broker files are fractions too (`0.003` = 0.3%).
- One starting price S0 for everything: simulation, position sizing, R, break-even threshold and expected value
  (`basis.resolve_start`).
- A figure aggregated over the three models is the **median** of the models (`expectancy.model_median`,
  `ExecutionReport.median_over_models`), in the report, the prompt, the console, the app and the scan alike.
- Results are deterministic for a given seed (`SimulationConfig.seed`, 42 by default). A change that alters a simulated
  distribution increments `simulation.MODEL_VERSION`, which is stored with every prediction in the journal.
- The text must agree with the numbers: a sentence, a key figure and a table cell that show the same quantity come
  from the same function, and several tests compare them.

## 1. Data flow

```text
 Yahoo Finance (yfinance)          CSV files (CsvProvider)
              \                    /
        data_manager.DataManager          clean_ohlcv, Parquet cache, incremental update,
              |                           full re-download after a dividend / split adjustment
              |   OHLCV + Adj Close
              v
 pipeline.compute_core
   risk_engine.RiskEngine.analyze_at      historical window: VaR, CVaR, drawdown, Sharpe
   simulation.Simulator.run               gbm / bootstrap / garch, statistics per horizon
     path_hook      -> instrument.execute_paths      costs, exits, CFD financing and margin
     path_analyzer  -> breakeven_drift, levels_grid, shares_compare (spread grid)
     scenarios      -> sensitivity (same shocks, other drifts)
              |
              v
 pipeline.run_full_analysis
   basis (S0), broker (costs and provenance), fx, dividends, expectancy, history_replay,
   level_context, level_modes, vol_check, cost_checks, shares_compare, bootstrap_checks
              |
              v
 alerts.build_alerts, plain_summary.build_summary, key_figures, run_header, tail_note
              |
              +--> report_builder.build_report_html     one self-contained HTML file
              +--> prompt_generator.PromptGenerator     the prompt: clipboard, or a fallback file
              +--> report_markdown                      Markdown download (the prompt without its task)
              +--> journal.try_record, run_archive.archive_run
```

**Prices (`data_manager.py`).** Sources implement the `DataProvider` protocol (`fetch(symbol, start, end, interval)`):
`YFinanceProvider` (free, no key) and `CsvProvider` (`<directory>/<SYMBOL>.csv`, used by the demo and the tests).
Cached prices that came from a CSV are not replaced by another source when the file cannot be used (locked, unreachable,
broken or empty): the saved prices are used, with a warning that names the file (a deleted file does fall through to the
next source). When the source that answers is not the one in the metadata (a deleted CSV, a run without the CSV folder, a
new CSV over network prices), the two series are never merged: the whole series is rebuilt from the new source, with a
warning. On a regular update, a source that does not reach the last saved bar does not take over the other one's prices,
and the prices of your CSV are not replaced either by a source with fewer than 61 bars (too few for an analysis) and
fewer than the saved ones; currency pairs excepted. A requested refresh takes the first source of the list, like the first load. Dividends saved from another source than
the prices are not used, unless your own `<SYMBOL>_dividends.csv` is still there.
`to_yahoo_symbol` maps broker-style symbols (`AAPL.US` → `AAPL`, `VOD.UK` → `VOD.L`). `clean_ohlcv` returns Open,
High, Low, Close, Adj Close and Volume on a sorted, time-zone-naive index. The cache follows "download once, slice
forever": the first request saves the whole history in `<cache_dir>/<symbol>__<interval>.parquet` (plus `.meta.json`);
after `max_age_hours` (12 by default) only the last bars are fetched again, with an overlap of 5 bars; if `Close` or
`Adj Close` in the overlap moved by more than the relative tolerance (1e-4), a dividend or a split has rescaled the
past and the whole history is downloaded again. When an update fails and a cache exists, the cache is served with
`stale=True` and a warning. `DataManager.load` holds a lock for the whole load, so `scan.py --workers` is safe.
`data_quality.py` only adds warnings (jumps, gaps, weekend rows, stale prices). Returns are computed on `Adj Close`;
where Open, High and Low are needed (the intraday checks, the replay) they are taken relative to the same day's close
or scaled by `Adj Close / Close`.

**Historical risk (`risk_engine.py`).** `RiskEngine.analyze_at(df, at, lookback_bars)` computes the empirical VaR and
CVaR (the mean of the tail) on the recent window (one year of bars by default), and skewness, kurtosis, maximum
drawdown and Sharpe through quantstats, imported lazily. It also keeps the single-model GBM used by the chart window of `main.py`.

**Simulation (`simulation.py`).** `Simulator(SimulationConfig).run(prices, levels, ...)` calibrates each model on the
last `calibration_years` (5 by default), simulates `n_paths` paths per model in blocks and reports, per horizon (1m,
3m, 6m, 1y, 2y by default): percentiles, P(loss), VaR / CVaR, drawdown, P(target), P(stop), P(target before stop). The
models are `gbm`, `bootstrap` and `garch`; one that cannot be calibrated is skipped with a warning. Shocks have zero
mean and the drift is added separately (`drift_mode`: `zero` by default, `risk_free`, `historical`). `levels_mode` is
`close` (the library default) or `intraday` (the default of `pipeline.build_configs`, used by the command line and the
app); the intraday touches draw their uniforms from a separate random stream, so prices and close-only results are
identical in both modes. The app's "precise" speed uses `DECISION_PATHS` (20,000 paths per model), "fast" uses
`ROUGH_PATHS` (5,000) and the report calls it a rough estimate. `check_memory` refuses an analysis that would not fit
in memory before it starts.

Three arguments of `run` compute more from **the same paths**, without a second simulation:

- `path_hook` receives each block of paths (price / S0 ratios) and the horizon steps, without access to the random
  generator, so the raw results cannot change → `ModelResult.path_outputs`. Used by `pipeline.InstrumentRun`, whose
  `alternatives` (the spread at the broker's minimum, real shares instead of a CFD) run in the same hook with the same
  quantity; their outputs carry the prefix `name:` and the main outputs stay identical.
- `path_analyzer` receives all paths of one model, the drift and variance per step and, in intraday mode, `touch_fn`
  (touches with the same uniforms; with exactly one level in the analysis, the other one, asked for explicitly, draws
  from a separate stream; with no level, only the levels grid gets a `touch_fn`, for the forced close-out — its cells'
  levels are checked on closes) →
  `ModelResult.analysis`. Used by `breakeven_drift`, `levels_grid` and the spread
  grid of `shares_compare`; `pipeline.combine_analyzers` runs several. (`analysis_only=True` is for the validation.)
- `scenarios` (annual drift rates) re-uses the same shocks with other drifts → `ModelResult.scenarios` (`sensitivity`).

**Execution and costs (`instrument.py`).** `InstrumentConfig` (frozen, validated) describes a `cfd`, `shares` or
`etf` position; all cost fields unset means gross results. `build_plan` turns it into an `ExecutionPlan`: the quantity
(from the risk budget with `sizing.size_position`, limited by the capital), the FX rate and the dividend withholding.
`execute_paths` is the single execution function for every kind, for the simulation and for the history replay: half
the spread at entry and at exit, commissions and taxes, exit at the target or the stop (on closes: the first close
beyond the level, gap paid; intraday: at the level, or at the Open when the bar opens beyond it (bootstrap with sampled
excursions, history replay); the stop wins when both are touched in the same step in an unknown order), the CFD
financing (swap) for the days held, a margin-warning flag and the forced close-out when equity falls to the close-out
level times the margin.
`summarize_execution` aggregates the outputs into an `ExecutionReport`.

**Analyses on top of the simulation.** `expectancy` (net expected value per trade = mean P&L of the simulated exits,
and the break-even threshold for P(target before stop)), `sensitivity` (zero / risk-free / moderate drift),
`breakeven_drift` (the annual drift at which the net EV is zero), `levels_grid` (an optional stop × target grid),
`history_replay` (the same setup replayed on the real history through `execute_paths`), `level_modes` (intraday
against close-only), `level_context` (levels against volatility, ATR 14), `vol_check` (recent against calibration
volatility), `cost_checks` (the same position with the spread raised to the broker's minimum), `shares_compare` (a CFD
setup executed as real shares), `bootstrap_checks` (GBM control, block widths). `fx`, `currency`, `dividends`, `quotes`
and `sizing` supply inputs. `levels_text` is the only place for sentences about how the target and the stop are
checked.

**Orchestration (`pipeline.py`).** `build_configs` and `build_data_manager` give the command line, the scan and the app
the same configuration. `compute_core` loads the data, computes the historical window and runs the simulation, without
writing files (used by `run_full_analysis` and `scan.py`). `run_full_analysis` adds everything else and returns an
`AnalysisResult`: start price, broker costs, sizing, the analyzers, the replay, the alerts, "In plain words", the HTML
report, the prompt, the run archive and the journal. A failure to write the run archive or the journal becomes a
warning, not a crash. The `progress` callback feeds the app and never changes a figure.

**Output.** `alerts.build_alerts` collects every warning once, classifies it with `alerts.RULES` (`blocks` the
decision / `misleads` / `info`; an unknown text counts as `misleads`) and numbers it A1, A2, …; only a rule can give a
new warning the severity `blocks` or `info`. `run_header` writes the header, each line labelled as data, calculated or
assumed. `key_figures` gives the five figures at the top, from the same functions as the tables.
`plain_summary.build_summary` writes "In plain words" (at most 8 sentences, plus a note when the horizon is shorter
than the historical test's; deterministic); every figure in it is a `Fact` that a test looks up in the report.
`tail_note` and `target_first_note` hold the notes based on the validation; their constants are copied from
`validation/out/` and tested against those files. `report_builder.build_report_html` makes one HTML file with
matplotlib charts embedded as images (no network). `prompt_generator.PromptGenerator` builds the prompt from the local
figures and copies it with `pyperclip`, or writes a fallback file. `report_markdown` is the prompt without its task
section. `disclaimer` holds the one "not financial advice" text shown in every report, prompt and page.

## 2. Entry points

- `app.py`: the Streamlit interface. The language screen and the broker wizard come first, then the tabs List,
  Analysis, Compare, History, Calibration, Settings, Feedback, About and limits. Display and session state only.
- `services.py`: everything the app computes or saves, without Streamlit, tested with a fake data provider. Paths come
  from `AppPaths` (the `QUANT_RISK_*` variables or the arguments after `--`).
- `jobs.py`: an analysis in a background thread (`Job`) with the caller's context copied (language, broker labels).
  Cancelling is cooperative: `Cancelled`, a `BaseException`, is raised at the next progress point.
- `wizard.py`: the logic of the broker wizard (flows `xtb`, `other`, `demo`), without Streamlit.
- `analyze.py`: one setup → HTML report and prompt; saves to the journal unless `--no-journal`.
- `scan.py`: a list of symbols (a TradingView CSV or `--symbols`) through `compute_core`, ranked in a CSV and an HTML
  table, without recommendations.
- `backtest.py`: walk-forward; at each scheduled month end the simulation sees only the prices up to that date.
  Predictions go to the journal with `source=backtest`; `--compare-drifts` uses `drift_compare.py`.
- `journal.py`: `list` and `evaluate` (coverage, PIT, calibration of P(loss)) over the saved predictions.
- `main.py` with `controller.py`: the chart window (lightweight-charts); a click on a candle puts a prompt in the
  clipboard; `--headless` runs without a window. `--no-clipboard` (or the variable `QUANT_RISK_CLIPBOARD=off`, which
  also covers `analyze.py` and the app button) leaves the clipboard alone: the prompt is saved instead.
- `profile_wizard.py`: a broker profile from `brokers/_template/`.
- `demo.py`: a complete report on the synthetic prices of `samples/DEMO.DE.csv`, without network.

Under `tools/`:

- `installer.py` (standard library only), called by `START_AICI.bat`: installs `requirements-lock.txt` with uv, runs
  `health_check.py` (a full analysis on the synthetic data in a temporary folder) and starts the app; `--doctor`
  writes `doctor.txt` without names or paths.
- `launcher.py` (standard library only): the target of the optional "quant_risk" shortcut, run by `pythonw.exe`
  (no console). It finds Edge or Chrome in the registry ("App Paths") or their standard folders and opens the app with
  `--app` and a separate profile (`<data>/browser`); otherwise the usual browser plus a small "running" window whose
  OK stops the program. It stops only the processes it started, recorded in `<data>/run/server_pids.json` with their
  executable path and start time and checked again through the handle before stopping, never an ancestor of
  itself (tested on fake process trees). The shortcuts themselves are written by `shortcuts.py` through the Unicode
  shell-link interface (`IShellLinkW`), so paths with any letters work. `make_icon.py`: draws the logo in `assets/`
  (SVG source, `.ico` with 16–256 px, PNG) with Pillow; `--check` compares.
- `make_dist.py`: the release zip from `git archive HEAD`, with `uv.exe` pinned in `tools/uv_pin.toml` and checked by
  SHA-256; it refuses personal data, PDFs and broker folders other than the template, the example, the importers and
  the adapters.
- `review_pack.py`: a feedback file without amounts, prices, paths, e-mail addresses or symbols (`sanitize.mask_values`
  turns every other number of the header, warnings and errors into `<value>`), shown before it is saved.
  `prune_runs.py`: the archived runs over the limit (`--apply` deletes the oldest).
- `snapshot_run.py`, `diff_runs.py`, `compare_numbers.py`: reference runs offline on a copy of a price cache, then
  every difference, or only the numbers whatever the language format. `bench.py`: timing and output hashes (needs
  `psutil` and copies of data that are not in the repository). `smoke_streamlit.py`: a real Streamlit server, started
  on a free port, checked and stopped.
- `leak_scan.py`: scans a tree, or the git history, for personal data, secrets and files that do not belong in a
  public repository. `app_port.py`: the port check of `run_app.bat`. `cleanup_xtb_sources.py`: moves duplicated
  broker documents to an archive folder, never deletes.

## 3. Internationalisation

- No displayed text is a literal in the code. `i18n.t("key", name=value)` returns the template of `locales/ro.json`
  or `locales/en.json` with its parameters filled in. The catalogs are flat, sorted, indented with one space, and have
  the same keys and the same parameters (a test checks). Terms follow [locales/glosar.md](../locales/glosar.md).
- Templates use the `str.format` syntax. Numbers and dates are formatted per language (Romanian `1.234,56` and
  `15.10.2026`, English `1,234.56` and `2026-10-15`); outside templates use `i18n.num`, `i18n.pct`, `i18n.date`.
  Only the display changes: a test compares every figure of an analysis in both languages. The format suffix `|de`
  adds the Romanian "de" after a number when the grammar needs it (`i18n.needs_de`).
- `t` returns a `Text`: a string that remembers its key and parameters, so `i18n.relang` rebuilds it in the other
  language (the prompt can be in another language than the report, without a second simulation). `+` keeps that
  recipe; `"".join`, f-strings and `%` lose it, so use `i18n.join`, `i18n.concat` or a template with parameters.
- The language: `i18n.set_language` for the program, `i18n.using(lang)` temporarily (a context variable, copied into
  background jobs). A command line takes `--lang`, otherwise `QUANT_RISK_LANG`, otherwise the language saved in
  `language.txt` in the data folder, otherwise Romanian; `--prompt-lang` changes only the prompt. `i18n.hint(name)`
  names the command-line option or the app field, depending on where the text is shown.
- Text constants are lazy: a module declares them with `__getattr__ = lazy_texts(__name__, {...})` and the code writes
  `module.CONSTANT`. `from module import CONSTANT` at module level would freeze the language of the import, and a test
  forbids it. Default argument values and dataclass fields must not call `t` at import time.
- `test_no_romanian_text_in_python_sources_outside_the_catalogs` refuses Romanian diacritics in string literals outside
  docstrings and comments. Data that must stay Romanian (expressions that read Romanian broker PDFs, category names in
  `instruments.csv`) carries the marker `# i18n: date` on the statement or on the comment above it. The test does not
  catch an English literal; reviewers do.
- Broker wording: `broker.terms_context` replaces the generic terms (margin call warning, forced close-out, margin
  level, real shares) in the templates of each language with the broker's own labels, when they are known.

## 4. Where user data lives

`datahome.py` decides. Without `QUANT_RISK_HOME` (a clone started with `streamlit run app.py`, or a command line run
from the repository folder) the paths are relative to the current folder, and git ignores all of them:

- `data/`: `cache/` (Parquet prices), `watchlist.sqlite` (`store.py`), `journal.sqlite` (`journal.py`), `language.txt`;
- `brokers/<name>/`: your broker profiles, with `source/` for the broker's documents;
- `reports/`: the latest HTML report and prompt per symbol and date of the last close;
- `out/runs/`: the run archive (`run_archive.py`), one folder per analysis plus `index.csv`; 200 runs are kept by
  default (`QUANT_RISK_RUNS_KEEP`) and older ones are deleted only on request;
- `logs/quant_risk.log`: warnings and errors, cleaned of amounts, paths and symbols by `sanitize.py`;
- `feedback/` (feedback packs) and `instrument.toml` (manual cost overrides, format in `instrument.example.toml`).

With `QUANT_RISK_HOME` set, `datahome.apply_env` puts every location inside that one folder (`brokers/`, `cache/`,
`logs/`, `reports/`, `runs/`, `feedback/`, `instrument.toml`, the SQLite files), unless a more specific variable
(`QUANT_RISK_DATA_DIR`, `QUANT_RISK_BROKERS_DIR`, `QUANT_RISK_RUNS_DIR`, …) is already set. `START_AICI.bat` sets it
to the `data` folder next to itself: in a clone that is `data/` inside the repository; in the release package the code
sits in `program/` and the data in `data/` beside it, so a new version unpacked next to the old one never touches the
data (`datahome.find_previous` / `copy_previous` copy them over, with confirmation). Command lines run from `program/`
find that folder by themselves (`datahome.init_cli`). The folder and both SQLite files carry a schema version
(`quant_risk_data.json`, `PRAGMA user_version`); SQLite failures become `StoreError` / `JournalError`, and a journal
that cannot be written only adds a warning to the analysis (`journal.try_record`).

## 5. Broker profiles

A broker is data, never code: no broker value is written in Python. A profile folder `brokers/<name>/` holds:

- `profile.toml`: account currency, commissions per kind (with a monthly turnover allowance), the currency
  conversion fee, leverage, the close-out level, the swap convention, local taxes by country or symbol suffix, default
  values per kind and the source documents (`[[documents]]` with `valid_from`, `valid_until`, `retrieved_at`);
- `instruments.csv`: one row per instrument (`broker.INSTRUMENT_COLUMNS`; `symbol`, `kind`, `currency` required): the
  minimum spread, daily long / short swaps, minimum trade value, quantity step, "close only", price scale, margin;
- `platform.toml` (optional): what the user saw in the platform and no document states (CFD leverage, margin warning
  and close-out levels, the withholding rate on real-share dividends per country, the broker's labels), kept apart so
  that a new import of the documents never overwrites it.

**Layers.** A cost comes from up to four layers. `broker.load_broker` reads three of them: at the bottom a **preset**
shipped with the program (`brokers/adapters/<name>/preset_ro/`; none ships in this repository), above it the user's
**import** (`brokers/<name>/profile.toml`, `instruments.csv`) and the **account confirmation** (`platform.toml`).
`broker.resolve_instrument_config` puts the **manual** values on top (command-line options, `instrument.toml`, the
fields of the Settings and Analysis pages); below every layer are the program's generic defaults. The import and the
account confirmation hold different fields: `load_broker` refuses the same CFD leverage rule, close-out level or
withholding rate written in both. They meet only on the CFD leverage, where an instrument's margin in your own table
ranks above `platform.toml` ([PRESET_SCHEMA.md](PRESET_SCHEMA.md) gives the full order). The import overrides the
preset key by key (a rule per instrument kind as a whole) and cell by cell (`merge_profile_data`,
`merge_instrument_rows`). Below the manual values, an instrument row beats a rule for the whole kind (for the CFD
leverage only inside each layer). A manual value replaces the profile's value, never adds to it.

**Provenance.** `broker.resolve_instrument_config(symbol, broker, user_overrides, kind=...)` returns a
`ResolvedInstrument`: the `InstrumentConfig` used by the execution and a `FieldSource` per cost (value, origin,
detail, note). The origins are `manual`, `csv` (instrument table), `minim` (the broker's minimum: an optimistic
estimate), `derivat` / `derivat_cfd` (derived from the other spread), `platforma` (confirmed in the platform),
`profil` and `implicit` (generic default); with a preset, "preset" plus the document date, or "imported". The report,
the prompt and the app show this table, and a banner lists the active manual overrides. A missing spread is never
invented: the broker's minimum from the instrument row is used and labelled as such, or the report says that the net
figures are optimistic.

**Validation and age.** `load_broker` is strict: unknown keys, values that look like percentages instead of
fractions, malformed dates, rows that cite an undeclared document and duplicate symbols are refused, each problem with
its file and, in a table, its row and column (`BrokerError`). Cost data older than `broker.DEFAULT_MAX_AGE_DAYS` (90
days, counted from `retrieved_at`, otherwise `valid_from`), an expired `valid_until`, an old account confirmation and
an instrument missing from the table produce warnings. "Today" is `clock.today()`, which `QUANT_RISK_TODAY` can fix.
Check a profile with `python -m brokers.check <name>` (it also writes `CHECK.md`).

### Adding a broker

Whatever you add: values come only from the broker's published documents or from what the user sees in the platform;
an unknown value stays empty and the report says "not confirmed". Never commit a broker's PDFs or account values.

**(a) A profile for your own use** (no code change; it stays in your data folder, ignored by git).

- In the app: the wizard (first start, or Settings → Broker) → "Another broker": account currency, a costs form,
  "Check" (an optional `instruments.csv` in the program's format), then the values from your account.
- From the command line: `python profile_wizard.py` starts from `brokers/_template/`, asks what is missing, never
  overwrites and validates the result with `load_broker` (also in Settings → "New broker profile (wizard)").
- The broker's instrument table in CSV or Excel: `python -m brokers.importers.generic_csv table.csv --mapping
  mapping.toml --out brokers/<name>/instruments.csv`. The mapping names the source columns and their units
  (`fraction`, `percent`, `bp`; `scale = -1` for a swap given as a positive cost); see
  [brokers/example/mapping.toml](../brokers/example/mapping.toml) and
  [samples/other_broker/mapping.toml](../samples/other_broker/mapping.toml) with its invented
  [specs.csv](../samples/other_broker/specs.csv). Taxes, dividend withholding and commission allowances are written by
  hand in `profile.toml` ([brokers/example/profile.toml](../brokers/example/profile.toml) shows these sections, with
  invented values). Step by step: [importator.md](importator.md) (Romanian).
- Tests: none for a private profile. If you contribute a mapping for a common export format, add an invented sample
  next to `samples/other_broker/` and a test like
  `tests/test_profile_wizard.py::test_import_other_broker_csv_into_a_wizard_profile_and_check_it`.

**(b) Broker wording: `brokers/adapters/<name>/labels.toml`**, where `<name>` is the profile name. The file has
`[labels.ro]` and `[labels.en]`, each with `source` (where and when the labels were seen) and up to four labels:
`margin_call`, `margin_level`, `stop_out`, `real_shares` (one line, at most 40 characters). An empty field means
unknown, and the generic term stays. It has the lowest priority: `[labels.<lang>]` in `profile.toml` or
`platform.toml` wins. Copy [brokers/adapters/xtb/labels.toml](../brokers/adapters/xtb/labels.toml), whose fields are
still empty. Tests: follow `tests/test_broker_labels.py` and the adapter tests in `tests/test_m17_language.py` (an
adapter in `tmp_path`, `broker.ADAPTERS_DIR` patched), and check that an alert keeps its severity with your labels
active (`alerts.classify` inside `broker.labels_context`).

**(c) A preset (optional)** lets the program work for that broker without any import:
`brokers/adapters/<name>/preset_ro/` with `profile.toml` (its presence enables the preset), `instruments.csv` and
`preset.toml` (entity, client category, document dates, age thresholds, margin coverage). Every rule and row should
cite its document (`document = ...` in `profile.toml`, the `source` column in `instruments.csv`). The format and an
invented example are in [PRESET_SCHEMA.md](PRESET_SCHEMA.md). The private pilot's XTB preset is not part of this
repository; a preset republishes values transcribed from a broker's documents, so check that you may do that.
`QUANT_RISK_PRESETS=off` disables presets. Tests: build the preset in `tmp_path` and pass `adapters_dir` to
`load_broker`; tests that need a shipped preset skip without it (`tests/repo_layout.needs_preset`).

**(d) A PDF importer**, if the broker publishes its tables as PDFs. Model it on
[brokers/importers/xtb_pdf.py](../brokers/importers/xtb_pdf.py): recognise each document by the text of its first
page (`classify`), not by its file name; one parser per document type, on the text extracted with pdfplumber; write
`instruments.csv`, `profile.toml` and an `import_report.txt` that lists what was read, what was not and what the
documents do not contain; never overwrite a hand-written `profile.toml`; keep the previous table with
`brokers/importers/history.py` (a dated copy in `history/` and a `CHANGELOG.md` entry); validate the output with the
same parsers as `load_broker`. Tests: synthetic mini-documents generated by the test (the document structure, with
invented values and dates), as `tests/test_broker_importers.py` does; tests on real broker documents stay out of
this repository. The document step of the in-app wizard is specific to XTB (`wizard.XTB_DOCS`,
`wizard.recognize_pdf`); offering a new importer there needs a flow in `wizard.FLOWS` and its pages in `app.py`.

## 6. Tests

```bash
python -m pytest -m "not slow" --skip-medium -q     # the fast suite (run_fast_tests.bat / .ps1)
python -m pytest -q                                 # everything, the slow and medium tests too
python -m pytest -m medium -q                       # only the "medium" tests
python -m pytest tests/test_profile_wizard.py -k other_broker -q    # one file, filtered by test name
python -m pytest validation/tests -q                # the validation's own tests
```

- `pytest.ini` sets `testpaths = tests` and `pythonpath = .` and declares the markers `slow` (long tests: large
  simulations, complete analyses) and `medium` (the test IDs listed in `tests/medium_tests.txt`; `tests/conftest.py`
  adds the marker at collection, and `--skip-medium` deselects them).
- `tests/conftest.py` applies to every test: the network is blocked (only loopback connections; `yfinance` is
  replaced by a module that refuses every request); the day is fixed (`QUANT_RISK_TODAY`) and the price-age check is
  off; the language is Romanian unless the test changes it; the run archive, the log, the data folder and the default
  `instrument.toml` point to temporary folders; the broker profiles are a copy of `brokers/example` and
  `brokers/_template`. The data guard (`tests/data_guard.py`) fails any test that creates, changes or deletes a file
  in the project's `data/` folder. The clipboard guard (`tests/clipboard_guard.py`, also in `validation/tests`) fails
  any test that reaches the real clipboard.
- Market data come from a fake provider defined in the test file,
  `DataManager(DataManagerConfig(cache_dir=...), [FakeProvider()])`, or from synthetic CSV files; never from the
  network.
- The interface is tested with Streamlit's `AppTest` (`tests/test_streamlit_app.py` and the other files that import
  it), skipped when streamlit is missing. Analyses run in a background thread: `settle(at)` waits for them. `AppTest`
  re-reads `app.py` for every test, so do not edit it while the suite runs.
- `tests/repo_layout.py` lets the same tests run in the private development repository and in this one. Here the XTB
  preset is absent, so the tests that read it skip with a stated reason (`needs_preset`), and the README checks use
  `README.md` (the English project page) and `README.ro.md` instead of the pilot's guides (`PUBLIC_LAYOUT`).
- Snapshots of "In plain words" live in `tests/data/plain/` (`QUANT_RISK_UPDATE_SNAPSHOTS=1` rewrites them). To show
  that a change moved no figure, run `tools/snapshot_run.py` on a copy of a price cache before and after the change,
  then `tools/diff_runs.py`. Files named `test_mNN_*.py` group the tests of one development stage.

## 7. The `validation/` folder

The predictive tests of the engine live apart from the app: they are not in `testpaths`, not in the release package,
and they use the engine (`simulation`, `pipeline.build_configs`, `instrument.execute_paths`, `history_replay`,
`levels_grid`, `data_manager`) without changing it. Their documents are in Romanian; [METHODOLOGY.md](METHODOLOGY.md)
summarises the results in English, and [validation/README.md](../validation/README.md) lists the files.

- Two studies, each with its rules fixed in advance:
  [PREREGISTRATION.md](../validation/PREREGISTRATION.md) (target before stop) and
  [BARRIER_PREREGISTRATION.md](../validation/BARRIER_PREREGISTRATION.md) (touching a level below the price).
- The chain: `data.py` → `events.py` → `predict.py` → `evaluate.py` → `report.py` for the first study,
  `barrier_events.py` → `barrier_predict.py` → `barrier_evaluate.py` → `barrier_report.py` for the second. Downloads
  go to `validation/data/` and intermediate files to `validation/work/`, neither of them in git; the results are in
  `validation/out/` ([VALIDARE.md](../validation/out/VALIDARE.md), [BARIERE.md](../validation/out/BARIERE.md), their
  HTML versions and the CSV / JSON tables). The commands are in the "Reproducere" section of `VALIDARE.md`.
- The final test was evaluated once: `evaluate.py --split test --final` writes `validation/out/final_test.lock` and
  refuses a second evaluation unless it is forced with `--force-second-evaluation`, which the lock file records.
- After a model change, `run_smoke.py` re-runs the engine on 300 development events (2,000 paths per model) and fails
  if the mean prediction at 60 or 120 bars moves by more than 3 percentage points from
  `validation/out/smoke_reference.json`.
