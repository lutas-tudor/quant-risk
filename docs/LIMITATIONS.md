# Limitations

What quant_risk does not do, or does only approximately. Read this before you rely on any figure. The same limits
appear in the app (the "About and limits" page) and in the methodology section of every report; this page collects
them in one place, with the reasons ([METHODOLOGY.md](METHODOLOGY.md) describes the models). Nothing in the program or
here is financial advice or a trading signal.

## Scope

- **Not advice, not a signal, not a forecast.** The program describes statistical scenarios computed from past prices.
  It does not pick stocks and does not tell you to buy or sell. A ranking in `scan.py` or on the Compare page is a sort
  by a column, not a recommendation.
- **Long positions only** (buying). No short selling and no options: an instrument is modelled as a CFD, real shares
  or an ETF. In the app, indices, currency pairs and crypto-assets can be added only as CFDs.
- **One instrument and one position per analysis.** No portfolio, no correlations between positions, no combined risk.
  The scan and the Compare page put several symbols side by side, each analysed on its own.
- **Fixed exit rules.** A position ends at the target, at the stop, by a CFD forced close-out or at the end of the
  horizon. Trailing stops, partial exits, adding to a position or moving the levels are not modelled.
- **A limit entry is assumed to fill.** With `--entry-mode limit` the results are conditional on the order filling at
  your price; the probability and the timing of the fill are not modelled.
- **No trading and no broker connection.** The program never places an order and never logs in to a broker. It does
  not know your balance, your open positions or your other trades.
- **No news, earnings, fundamentals or regime changes.** The models repeat the statistical features of the symbol's own
  past. They know nothing about the company or about anything that happens after the last price.
- **No personal taxes.** Your own tax on gains and on dividends is not computed, neither for CFDs nor for real shares.
  Transaction taxes, stamp duties and the broker's dividend withholding (see "Costs and broker") are included only when
  your broker profile lists them.
- **No AI inside.** The prompt is built from the computed figures and goes to your clipboard. Whatever an AI assistant
  answers with it is outside the program and is not checked by it.

## Data

- **Yahoo Finance through `yfinance`** (an unofficial open-source library, not affiliated with Yahoo) is the only
  online price source; a folder of CSV files can replace it. Yahoo data can be missing, late or wrongly adjusted, and
  Yahoo allows personal and research use only. Every report shows the date of the last close used.
- **Daily bars.** The analysis and the historical tests use daily bars; weekly or monthly bars (`--interval`) were
  never validated. There are no intraday prices: the "intraday" check of the target and the stop uses, in the
  simulation, a Brownian-bridge correction between closes (GBM, GJR-GARCH; also the bootstrap when the data have no
  High and Low) or the real daily High and Low sampled together with each return (bootstrap), and in the history replay
  the day's High and Low. When the stop and the target are both reached in the same bar (and it does not open beyond one
  of them), the order is unknown and the stop is counted.
- **Adjusted prices.** The analysis uses the adjusted close (splits and gross dividends). Yahoo rescales it backwards
  after every dividend, so the past prices in a report can differ slightly from an older report of the same symbol. An
  adjustment found during an update triggers a full download again.
- **London prices are in pence.** Levels typed in pounds need `--price-scale 0.01` (or the price scale in Settings);
  the program warns for `.L` symbols. Yahoo sometimes gives London dividends in pounds while the prices are in pence:
  the program corrects a series about 100 times too small, and it does not estimate a dividend yield from adjusted
  prices in pence.
- **Data checks only warn.** In the calibration window the program flags one-day moves beyond ×3 or ÷3 (often an
  unadjusted split or a wrong price), gaps longer than 10 business days and weekend rows for an instrument that does
  not trade at weekends; it removes rows with a zero or negative price. Flagged data still enter the calculation: the
  figures are the same with or without the warnings.
- **Old prices.** When the last bar is more than 5 business days old, the report says the figures may mislead; more
  than 30 days old blocks the decision. Without internet the program uses the cached prices and says so.
- **Short histories.** With fewer than 60 daily returns no simulation runs. GJR-GARCH needs at least 250 observations;
  a model that cannot be calibrated is skipped with a warning. A delisted symbol gets no new prices.
- **Bars per year.** 252 for exchange-traded instruments; 365 for crypto (`-USD`, `-EUR`, `-USDT`) and for series with
  at least 15% weekend bars over the last two years. Future dividends are projected from last year's payments.

## Models and figures

- **The past is the only input.** The three models (GBM, block bootstrap, GJR-GARCH with Student-t shocks) are
  calibrated on the symbol's own history, by default the last 5 years. They reproduce its volatility, and the bootstrap
  and GJR-GARCH also its fat tails and volatility clusters, but no model anticipates a change of regime.
- **Zero drift by default** (the expected price does not move). With zero drift, P(target before stop) is a geometric
  reference: it depends almost only on where you put the target and the stop, close to `(S0 − stop) / (target − stop)`.
  It is not an estimate of your setup's chance. In a rising market zero drift is pessimistic on direction (see
  "Historical tests"). The "historical" drift extrapolates the symbol's past growth; the risk-free (2% a year when not
  set) and moderate (5% a year by default) scenarios are sensitivities, not forecasts.
- **Each model has its own bias.** GBM has normal returns without jumps, so its short-horizon tails are the thinnest.
  The bootstrap can show a negative gross result at zero drift when exits depend on the path: rebounds after falls,
  kept inside its blocks, are missed by an exit at the stop; the report flags it when the difference from GBM exceeds
  3 standard errors; when the GBM control itself fails (more than 3 standard errors from 0), the difference is not put
  down to the bootstrap alone. GJR-GARCH starts from the current volatility and reverts to the long-run level.
- **Volatility changes.** When the volatility of the recent risk window differs by more than 25% from the one used for
  calibration, a warning shows both, with a GBM-only sensitivity; the main figures stay as they are.
- **Monte Carlo error.** "Fast" uses 5,000 paths per model ("rough estimate"), "precise" 20,000. Probabilities and the
  expected value carry a "±" error; when the expected value is within two standard errors of zero, "In plain words"
  says only that the trade roughly breaks even (within the simulation's noise). In the grid of levels, the best cell is
  optimistic through selection.
- **GJR-GARCH figures can differ slightly between computers.** The model's estimate stops at the optimiser's
  tolerance, and the last digits of exp / log depend on the processor and the C library, so another computer can end
  at slightly different parameters and, through them, at partly different random shocks. In a test that imitates this
  by nudging the optimiser's starting point (by 1e-12, relative; 20 variations, SAP.DE and BTC-USD, 5,000 paths), the
  measured GARCH figures (the probability of a loss, the median, P5 and P95, from 1 month to 2 years) moved by at most
  about 1.2 times their Monte Carlo standard error, the size of the "±" the report shows next to a probability. That
  test simulates the effect; it is not a measurement on other computers. GBM and the bootstrap do not depend on the
  estimate: their golden-value tests pass to 1e-12 on both Windows and Linux in the continuous integration.
- **Execution is idealised.** With intraday checks, simulated exits are at the level; opening gaps (exit at the Open)
  exist only in the bootstrap with sampled excursions and in the history replay, not in GBM and GJR-GARCH. Slippage is
  not modelled, so a real loss at the stop can be larger. When levels are checked on closes
  only, a gap through a level is paid in full. A gap through a CFD's margin level can push the loss beyond the margin.
- **Horizons** from 5 bars to 5 years are accepted; the default ones go from 1 month to 2 years. Horizons shorter than
  60 trading days are marked "†" (outside the historical tests). The longest horizon ever tested was 250 trading days,
  so the 2-year figures are untested. When more than half of the scenarios end at the horizon, or when a CFD's forced
  close-out comes before the stop or the target in at least 2 in 100 scenarios, the
  break-even threshold is not compared with P(target before stop).
- **"In plain words" rounds:** frequencies "in 100" and whole EUR amounts. The exact figures are in the tables. Small
  probabilities of the stop, the margin warning and the forced close-out were too low in the historical test (below).

## Costs and broker

- **Costs are only what you configure.** This repository ships no real broker costs (the example profile in
  `brokers/example` is invented), and the ready-made XTB preset of the private pilot is not included
  ([PRESET_SCHEMA.md](PRESET_SCHEMA.md) describes its format). Without a broker profile or costs you enter, the net
  figures carry no costs (so they are optimistic), and the report says so. Fees change; the program does not check
  them online and warns when a profile's documents are more than 90 days old.
- **XTB documents.** The importer reads the XTB PDFs (commissions and fees, specifications, swap tables) in their
  Romanian-language version only: it recognises them by Romanian words in their content and was tested only on those
  documents. A missing document leaves the costs it covers at 0 (a missing swap table gives a CFD financing cost of 0,
  for example), and the wizard says which ones.
- **Leverage and margin thresholds.** The importer does not read XTB's margin table, and the documents it reads do not
  state the margin-warning and forced close-out levels: confirm them from your account in the wizard. Otherwise a
  default applies (leverage 5, forced close-out when the equity falls to 50% of the margin), labelled "generic default".
  Per-instrument margins are used only when your instrument table contains them.
- **Spreads are estimates.** Without a bid / ask or a spread you enter, a CFD uses the broker's published minimum (the
  markup included in the spread; the real spread is wider, especially at the open and in volatile markets) and real
  shares use 0. Both are flagged as optimistic.
- **CFD financing** is a daily rate on a fixed number of charged days a year (365 by default), on the current position
  value, without triple-swap days or holidays: an approximation. A share or ETF CFD without a swap row in the broker's
  table gets a financing cost of 0, flagged as optimistic.
- **Transaction taxes** (for example the French, Spanish and Italian FTT) are applied by default when the profile lists
  them: the program cannot check whether an issuer is on the broker's list, nor conditions such as the market value of
  the company. A commission-free monthly turnover allowance depends on your other trades that month; the program only
  knows your answer (no / yes / an amount).
- **Dividend withholding** comes from the broker's documents or from your confirmation. An unknown rate is not
  deducted, and the net figures are then higher than what you would receive. A stop that is closer to the starting
  price than the next estimated dividend within the horizon is flagged: the market price drops by the dividend on the
  ex-date, while the adjusted price in the simulation does not.
- **Not modelled:** account-level fees such as custody or inactivity fees. An ETF's TER is not deducted separately: it
  is already in the ETF's price, and therefore in the history.
- **Symbols are not linked** between Yahoo and the broker for indices, currencies, commodities and crypto-assets (for
  example XTB's `DE40` and Yahoo's `^GDAXI`): such an analysis treats the instrument as missing from the broker's table
  and says so.

## Currencies

- **The account must be in EUR.** All amounts (capital, risk, position, costs, margin, expected value) are in EUR.
  With another account currency, real analyses are switched off and only the demo works. What an account in USD would
  need is described, in Romanian and not implemented, in [cont_usd.md](cont_usd.md).
- **The quote currency** is taken, in this order, from the value you set (the "Price currency" column, `symbols.toml`,
  `--quote-currency`), the broker's row, the data source (Yahoo reports it), the links to a broker's instrument and
  the symbol's suffix: `.DE .PA .AS .MI .MC .BR .LS .HE .VI` are EUR, `.L` is GBP in pence, `.SW` CHF, `.ST` SEK,
  `.CO` DKK, `.OL` NOK, `.WA` PLN, `.US`, no suffix or a US share class such as `BRK-B` USD, crypto `-USD` / `-EUR`.
  With none of them (old cached data or a CSV for another exchange such as `.TO`), the currency is unknown and the
  EUR amounts are computed as if 1 unit = 1 EUR, with a warning. A value you set that the data source or the broker's
  row contradicts gives the warning “the price currency is uncertain”; the figures still use your value. EUR, USD, GBP, CHF, SEK, DKK, NOK, PLN, CAD, JPY,
  HKD, AUD, NZD and SGD are converted; any other code, and subunits such as ZAc or ILA, are not: when such a code is
  the currency used, a warning blocks the decision, because the number of units and the EUR amounts are wrong. A value
  you set that is converted comes first in the order above: a source reporting such a code then only gives the warning
  “the price currency is uncertain”. Next to a broker's row that is converted, another code (such as CZK) gives the
  same warning, while a subunit (ZAc, USd) still blocks, because the prices may be in hundredths.
- **One fixed exchange rate.** An instrument in a known foreign currency is converted at one spot rate for the whole
  horizon: the last Yahoo close of the pair (for example `USDEUR=X`) or a rate you enter. Prices, levels and the
  simulation stay in the instrument's currency. A rate more than 3 business days old (configurable), or more than
  5 days older than the prices, is marked "STALE"; a rate you enter that differs by more than 10% from the cached one
  is flagged. Without internet and without a cached rate the analysis stops and asks for a rate.
- **Currency risk is not simulated.** The report shows only a ±10% sensitivity of the EUR result (real shares: on the
  position value at exit; CFDs: on the outcomes at the target and at the stop).
- The individual reports of `scan.py --report-top` do not get the exchange rate: their EUR amounts for a foreign
  instrument are computed as if 1 unit = 1 EUR, with the warning. The scan table itself is converted.

## Platform and installation

- **Windows first.** `START_AICI.bat` ("start here"), `run_app.bat`, `install.bat`, the optional shortcut and the
  app window (Edge / Chrome with `--app`) are for Windows. The author tested the program on Windows 10 and 11 (64-bit) with Python 3.12, the version that
  `START_AICI.bat` prepares.
- **Not verified yet:** a company antivirus or proxy, SmartScreen on a zip downloaded from the internet, and an active
  Smart App Control (Windows 11), which blocks unsigned code (the compiled modules of Python packages are not signed).
  `START_AICI.bat --doctor` reports its state.
- **The first start needs internet** (the Python packages, Python itself if missing, then prices from Yahoo): about
  155 MB of packages plus about 21 MB for Python, usually 2–10 minutes. The installer warns below 1.5 GB of free disk
  space, and it stops when the folder path is longer than 98 characters while Windows long paths are switched off.
- **Time and memory.** "Fast" takes about 40 seconds, "precise" 2–3 minutes; the first analysis of a symbol takes
  longer, because its price history is downloaded first. The memory needed grows with the number of paths and the
  longest horizon; an analysis estimated above 6,000 MB, or above the free memory, is refused with a message that says
  what to change.
- **Local use only.** The interface listens only on your computer (localhost). It has no login and is not meant to be
  reachable from a network.
- **Linux:** install manually with uv. The web app, the command-line tools and the tests need no extra system packages;
  the repository's workflow runs the fast test suite on Linux as an experimental job, and nothing else was verified on
  Linux before publication. The chart window of `main.py` uses pywebview, which on Linux needs a GTK or Qt backend that
  is not in the lock file. Copying the prompt needs `xclip` or `xsel` (X11) or `wl-clipboard` (Wayland); without them
  the copy fails with a message, and the prompt is still saved as a text file next to the report. macOS: not tested.

## Historical tests

Two tests were pre-registered (the rules were fixed before the data for the first and before any prediction for the
second). In both, the models saw only the prices before each entry. The first was evaluated once, on a test period
kept aside; the second has no separate test period, and a timing run on 400 entries went through its evaluation before
the full run (a reported deviation; nothing was changed after it). The full reports, in Romanian, are
[VALIDARE.md](../validation/out/VALIDARE.md) and [BARIERE.md](../validation/out/BARIERE.md);
[validation/README.md](../validation/README.md) (also in Romanian) points to the commands that reproduce them (their
price data are not in the repository and are downloaded again from Yahoo).

**Target before stop (M9).** 7,635 mechanical long setups at 60 days, 7,156 at 120 days, on 103 large US and
European stocks and ETFs (71 stocks, 32 ETFs), entries from 2022-11-01. At 120 trading days the target was hit
first in 40.7% of the cases against 33.2% predicted (at 60 days: 40.0% against 32.9%). The AUC was 0.487 (0.483 at
60 days; 0.5 = no separation), and the five pre-registered criteria (C1–C5) all failed. The probabilities were
almost the same for every setup: they did not tell the setups that reached the target from those that reached the
stop.

**Barriers below the price (M10).** 7,952 entries on the same 103 instruments, 2016–2026: the probability of touching
a level 3–25% below the price within 60, 120 or 250 trading days, which is the logic of the stop, the margin warning
and the forced close-out. With zero drift, touches were overestimated on average (realised / predicted ×0.70–0.90,
with one exception, ×1.07 at −25% within 60 days); at −10% within 120 days, 48.8% predicted against 38.0% realised.
Small probabilities were too small: where the app predicted under 5% (barriers 10–25% below the price), 1.7% on
average against 4.6% realised (95% CI 4.0–5.1%). The error depends on the period: in 2020 deep touches were up to
4.7 times more frequent than predicted, in 2023–2026 down to about a third as frequent (×0.31). The Brownian bridge
between closes was accurate from −10% downward and about 1 percentage point too low at −5%.

**Where the small-probability note applies.** The app does not correct its figures. Next to a stop, margin-warning or
forced close-out probability below 5% it adds a note, with the figures above only inside the tested domain: a fixed
barrier 10–25% below the starting price, 60–252 trading days, the median of the three models, a 5-year window, zero
drift, intraday checks, 252 bars a year. A CFD margin threshold that moves with the swap is outside it. Elsewhere the
note only says that small probabilities may be underestimated, without figures.

What the tests do not cover:

- **Selection and survivorship:** the universe is made of today's large instruments; delisted or collapsed ones are
  missing, so large falls are probably under-represented. A symbol you analyse today has, by definition, survived.
- **A single market regime:** 2016–2026, mostly rising, with 2020 and 2022 as the main falls. Other periods can give
  other results.
- **A single geometry:** every M9 setup had the target twice as far from the entry as the stop (1.5 / 3 ATR, and a
  1 / 2 ATR variant), so the test says nothing about other reward / risk ratios. The setups were mechanical (daily
  bars, long only, horizons of 60 and 120 trading days); discretionary setups may behave differently.
- **Not tested:** costs, spreads, CFD financing and forced close-out with real leverage, position sizing, cash
  dividends, short positions, crypto-assets, currencies, small companies. The barrier test's secondary set (entries
  after a breakout or a fall below the 20-day low) was not run, and neither test has been repeated on other instruments.
- **Dependence:** entries overlap in time across instruments. The confidence intervals use clusters of instrument ×
  month, but the market-wide correlation within a month is not fully removed.
- **The first simulated step** after an entry at the open counts as a full day of volatility (an approximation).
- Recalibration maps were evaluated once on the test period but are not applied in the app. The results say how the
  probabilities behaved on these events in this period; they are not a definitive validation.

## Language

- The program has two languages, Romanian and English. The English text was written by the author with automated help
  and has not yet been checked by a native speaker; [de_verificat_en.md](de_verificat_en.md) (in Romanian) lists where
  to look first.
- Some parts stay in Romanian: the code comments and docstrings, the technical reference [TEHNIC.md](TEHNIC.md),
  [importator.md](importator.md), [cont_usd.md](cont_usd.md), the validation reports and pre-registrations, and some
  file names (`START_AICI.bat` "start here", `CITESTE_ma.txt` "read me", `SABLON_FEEDBACK.md` "feedback template").
- Text imported from the Romanian XTB documents (tax names, conditions, notes) stays in Romanian in English reports.
- The program uses generic terms ("margin call warning", "forced close-out"). XTB's own platform labels are not filled
  in, so the words can differ from the ones your platform shows.
- Numeric input fields are text fields read in the number format of the app language (“20.000,5” in Romanian,
  “20,000.5” in English), whatever the browser language; an ambiguous value (“1.500” in Romanian) is refused with a
  message, not guessed. The +/− step buttons are gone.

To report a problem you found, see [CONTRIBUTING.md](../CONTRIBUTING.md), or [SECURITY.md](../SECURITY.md) for a
security or privacy problem; never include personal data.
