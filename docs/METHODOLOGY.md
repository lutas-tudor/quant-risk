# Methodology: how the numbers are computed and how well they held up

This document describes what the program computes for one trade setup (symbol, entry, target, stop, capital) and what
two pre-registered historical tests found about those numbers. It is a risk-assessment tool: it describes scenarios
computed from past prices. It is **not a trading signal and not financial advice**, and it can be wrong.

Every figure below comes from the code (module names are given so you can check) or from the validation reports in
[validation/](../validation/README.md). The validation reports themselves are in Romanian; the main figures are repeated
here in English.

## 1. Inputs and the starting price S0

**Prices.** Daily bars (Open, High, Low, Close, Adj Close) from Yahoo Finance through `yfinance`, or from a CSV file.
All returns use the adjusted close, so splits and gross dividends are included: the simulated price is a total-return
price. The chart, the simulation and the historical replay use the same adjusted series.

**Your setup.** Symbol, target, stop, an optional entry price, the capital, the risk per trade, the instrument type
(CFD, real shares or ETF) and its costs (from a broker profile, `instrument.toml` or the command line).

**One starting price for everything** (`basis.py`). The simulation, the position sizing, R, the break-even threshold,
the expected value and the margin levels all start from the same price S0:

- **market** entry: S0 = the mid of the bid / ask quote if you give one, otherwise the last close. The purchase pays
  half the spread at entry, so a market buy effectively happens at the ask.
- **limit** entry: S0 = your entry price. It must be at or below the market price (a buy limit above the market would
  fill at once). The results are conditional on the order being filled; the probability and the timing of the fill are
  not modelled, and the report says so at the top.
- Without an explicit mode, an entry within 1% of the market price is treated as a market entry
  (`basis.ENTRY_TOLERANCE`); an entry further away is refused with a message asking you to choose the mode.

**Calibration window.** The models are calibrated on the last 5 years of bars by default (`--calibration-years`): that
is 5 × bars per year returns. At least 61 closes are needed (`simulation.MIN_OBS` + 1), and GJR-GARCH needs at least
250 returns (`simulation.MIN_GARCH_OBS`); with a shorter history the window is shorter and the report warns. The models
work on log returns, so the whole window is used for calibration while S0 only sets the starting level.

**Bars per year** (`pipeline.periods_per_year_for`). 252 for daily stocks and ETFs; 365 for crypto (Yahoo suffixes
`-USD`, `-EUR`, `-USDT`) and for any daily series with at least 15% weekend bars over its last two years
(`data_quality.WEEKEND_SHARE`). A horizon in years becomes `round(years × bars per year)` bars, so "1y" is 252 bars for
a stock and 365 for bitcoin. A horizon written in trading days, such as `120d`, is exactly that number of bars.

**Historical risk figures.** VaR, CVaR, skewness, kurtosis, maximum drawdown and Sharpe ratio are computed on the last
year of bars (the "risk window"), at 95% confidence by default, also in the chart (`main.py --confidence 0.99` for
99%). The VaR is the empirical
quantile of the window's returns and the CVaR is the mean of the returns at or below it, on the same sample; below
10 tail observations the report says that the estimate is unreliable. The normal-distribution pair (through
`quantstats`) appears only as a labelled comparison. VaR, CVaR and drawdowns are negative numbers.

**Data checks** (`data_quality.py`) only add warnings, never change the figures: a threefold move in one bar, gaps of
more than 10 business days, weekend rows for a non-crypto instrument, zero or negative prices (dropped), prices older
than 5 business days, and, as a warning that blocks the decision, prices older than 30 days.

## 2. The three models and the drift

All three models start from the same S0 and use the same calibration window. Their shocks have zero mean and the drift
is added separately, so the differences between models come from the shape of the distribution and the dynamics of
volatility, not from estimating an average return (`simulation.py`).

- **Geometric Brownian motion (GBM).** Normal shocks with the standard deviation of the window's daily log returns.
  **Antithetic variates**: every random draw `z` is used together with `-z`, which reduces the simulation noise.
- **Stationary block bootstrap.** Resamples the window's own (demeaned) daily log returns in blocks of random length:
  at each step, with probability 1/10 the path jumps to a new random day, otherwise it takes the next day (wrapping
  around), so the mean block length is 10 bars. It keeps fat tails, volatility clustering and short-term
  autocorrelation without assuming a distribution.
- **GJR-GARCH(1,1) with Student-t shocks.** Fitted by maximum likelihood with the `arch` package (zero mean). The
  long-run variance is fixed to the sample variance of the window (**variance targeting**):
  `omega = sample variance × (1 - persistence)`, with `persistence = alpha + beta + gamma / 2`; alpha, beta, gamma and
  the degrees of freedom come from the fit, and the conditional variance is re-filtered with the targeted omega. This
  stops a heavy-tailed fit from putting the long-run volatility far above any year observed. A persistence of 0.9999 or
  more is rejected. The recursion runs on the program's own random generator, because the simulation forecast of
  `arch` ignores the random seed in some versions.

The generator is seeded (42 by default, one stream per model), so the same inputs give the same numbers. A model that
cannot be calibrated (for example GJR-GARCH on a short history) is skipped with a warning; the others continue.

### Drift options

- **zero** (the default): the *mean* price stays equal to S0 at every horizon. This is an assumption, not a forecast.
- **historical**: the mean daily log return of the calibration window. It extrapolates the past.
- **risk_free**: the mean price grows at the risk-free rate you set.

**How zero drift is enforced on each model.** A log-return drift of zero would make the mean price rise (Jensen's
inequality), so each model subtracts its own compensator:

- GBM: `-sigma^2 / 2` per step.
- Bootstrap: `-sigma_eff^2 / 2`, where `sigma_eff^2 = gamma_0 + 2 × sum over k of (1 - p)^k × gamma_k` is the effective
  per-step variance of the block process (`gamma_k` = circular autocovariances of the window, `p` = 1 / mean block
  length; `simulation.bootstrap_effective_var`). With the plain one-step variance, a series with negative short-term
  autocorrelation lost about 0.6% a year of mean price in an example on SAP.DE.
- GJR-GARCH: `-sigma_t^2 / 2` with the conditional variance of *each* step, so the mean price stays constant even when
  today's volatility differs from the long-run level.

A test checks, for every model at 1, 3, 6 and 12 months with 20,000 paths, that the simulated mean of `S_T / S0` is
within 3 standard errors of 1 (`tests/test_zero_drift.py`). Zero drift fixes the mean price at fixed horizons; exits
at a target or a stop depend on the path. For the bootstrap, whose blocks keep the tendency of falls to be followed by
rebounds, the gross result of exits at the stop can be negative even at zero drift; the report flags it when the
bootstrap's mean gross result differs from GBM's by more than 3 standard errors (`pipeline.BOOTSTRAP_BIAS_SE`).
The GBM control itself is stated as ≈ 0 only when its own z is at most 3 (`bootstrap_checks.CONTROL_SE`); beyond that the
report says the control fails (the gross result then comes from how the exits are executed or, rarely, from chance), and
at a drift other than zero (a risk-free drift at a rate of 0 counts as zero) it says the control does not apply.

### Drift scenarios on the same shocks

The drift is additive in log returns, so a scenario path is the main path multiplied by `exp(delta × t)`, with
`delta = log1p(rate) / bars_per_year - variance / 2 - drift_used`. No new random numbers are drawn and the main results
do not change. Three scenarios are evaluated (`simulation.scenario_rates`): zero; risk-free (the rate from your
settings, or 2% a year if it is 0); and moderate (+5% a year by default, explicitly an assumption). The historical
drift is not one of the scenarios.

## 3. Horizons, number of paths and the Monte Carlo error

**Horizons.** By default 1m, 3m, 6m, 1y and 2y, that is 21, 63, 126, 252 and 504 bars for a stock. The reference
("focus") horizon used in the text is 1y.

**Number of paths per model.** "Precise": 20,000 (`simulation.DECISION_PATHS`, the command-line default). "Fast":
5,000 (`simulation.ROUGH_PATHS`, `--fast`); below 20,000 the report labels the result "rough estimate". The app starts
on fast.

**The "±" next to a figure** is the Monte Carlo error, one standard deviation:

- for a probability, `sqrt(p × (1 - p) / n)` per model; at its largest (p = 50%) that is about 0.4 percentage points
  with 20,000 paths and about 0.7 points with 5,000;
- for the expected value in EUR, the standard deviation of the simulated P&L divided by `sqrt(n)`, the largest of the
  three models; when it is 1 EUR or more, the EV is shown without cents. When the EV is within 2 standard errors of
  zero, "In plain words" says the trade roughly breaks even within the simulation's noise, without an amount.

The "±" only measures the noise of a finite number of scenarios, not whether the models are right (sections 8, 9).

## 4. Detecting the target and the stop

Two methods are available (`--levels-mode`, `level_modes.py`). The analysis tools and the app use **intraday** by
default; the library default (`SimulationConfig`) stays **close**.

- **close**: a level counts as hit only when a daily close is beyond it. The exit is at that close, so a gap through
  the stop is paid in full.
- **intraday**: the level can also be hit between two closes.
  - GBM and GJR-GARCH use the **Brownian-bridge correction**. If both ends of a step are on the same side of the level
    `B`, the probability that the price touched `B` in between is `P = exp(-2 × a × c / var_step)`, where
    `a = ln(S_start / B)` and `c = ln(S_end / B)` are the log distances of the two ends from the level and `var_step` is
    the model's variance for that step (GBM: the calibrated variance; GJR-GARCH: the conditional variance of that step).
    A uniform random number `u` decides: touched if `u < P`. The exit is exactly at the level; every step starts on the
    right side of it, so there are no gaps between closes in these two models.
  - The bootstrap, when the data have real High and Low prices (at least half of the days with High or Low different
    from Close), uses the **sampled excursion**: each resampled day brings its own Open, High and Low relative to its
    close. The stop is hit if that Low reaches it, the target if that High reaches it; an Open already beyond the level
    is a gap, with the exit at the Open. Without real High / Low prices the bootstrap uses the Brownian bridge too.
  - Otherwise, if the stop and the target are both hit in the same step, the **stop counts first**: the order inside a day
    is unknown, so the program takes the conservative side.
  - The uniforms come from a **separate random stream** derived from the same seed, so the simulated prices and the
    close-based results are identical in both modes (tested against saved values); the report shows both side by side.

Real-world execution slippage is not modelled in either method; a real stop can fill worse than the simulated one.

## 5. What P(target before stop) means at zero drift

P(target before stop) is the share of simulated paths, starting at S0, that reach the target before the stop within
the horizon, before costs (the median of the three models).

For a price with no trend whose exits happen exactly at the levels, if one of the two levels is eventually reached, the
probability that it is the target is `P(target first) = (S0 - stop) / (target - stop)`, regardless of the instrument
or its volatility. With a finite horizon some paths end without reaching either level, so the figure is roughly this
ratio minus a share that grows with the fraction of paths that expire: close to the ratio when most paths reach a level
within the horizon, well below it when many expire (short horizons, distant levels). Example: stop 1.5 ATR below S0 and
target 3 ATR above gives `1.5 / 4.5 = 33.3%`. In the historical test (section 8), 80% of the engine's predictions for
that geometry lay between 32.0% and 33.9% at 60 days.

This is why the app labels the figure a **geometric reference (zero drift)**: it reflects where you put the target and
the stop relative to each other, **not the chance of your setup**. Moving the target closer or the stop further away
raises it without making the trade any better; the expected value and the break-even threshold below are what account
for that trade-off. With a non-zero drift the figure moves, but the historical test did not find that it separated good
setups from bad ones at any drift tested either.

## 6. Costs, execution and the net figures

Every simulated path is executed as one long position by a single function, `instrument.execute_paths`, for CFDs, real
shares and ETFs alike. The historical replay (section 7) uses the same function.

- **Spread.** The full bid-ask spread as a fraction of the price: half is paid at entry, half at exit. A profile can set
  different spreads at entry, at a normal exit and at a stressed exit (stop, forced close-out).
- **Commission.** A percentage with a minimum per trade, a fixed amount, or the larger of the two when both are set.
  With a monthly turnover threshold, the part of a trade below the threshold pays the base commission and the part
  above it pays a separate rate with its own minimum; entry and exit are assumed to fall in the same month.
- **CFD financing (swap).** Charged at every bar on the *current* position value: either an annual rate / 365 for every
  calendar day, or the broker's daily rate × the charged days per year (365 calendar, 364 with a triple swap, 260
  business days) / bars per year. Triple swaps and holidays are not simulated day by day, so this is an approximation.
- **Currency conversion.** The account is in EUR. For an instrument quoted in another currency, amounts are converted
  at a fixed rate (the last Yahoo close of the currency pair, or a rate you enter); prices, levels and the simulation
  stay in the instrument's currency. **Currency risk is not modelled**; a separate ±10% exchange-rate sensitivity is
  shown as a sensitivity, not a simulation. A conversion fee can apply to the trade result (CFD: the absolute difference
  between exit and entry value plus commissions) or to the value of each trade (real shares, at purchase and at sale).
- **Transaction taxes** (for example financial transaction taxes or stamp duty): a percentage, a fixed amount or tiers,
  on the purchase, the sale or both, optionally only above a trade value. Conditions the program cannot check (such as
  an issuer's market capitalisation) are applied anyway, conservatively, and named in the report.
- **Dividends.** The adjusted price credits gross dividends. The part the broker withholds is subtracted on the
  projected ex-dividend dates (or spread evenly over the year when the dates are unknown), from the P&L and, for a CFD,
  from the account equity. When the dividend source does not answer, the saved series is kept (or, if it no longer explains the adjusted prices,
  the estimate is used) and a note says which; a series saved from another source than the prices is not used, unless your
  own `<SYMBOL>_dividends.csv` is still there. When the
  source's last answer has no dividend in the last 12 months but the adjusted prices show one (an upward step of the Adj
  Close / Close ratio of at least 0.00001 and five times its largest downward step), the estimate from the price is used,
  with a note.
  Personal income taxes on gains and dividends are not modelled.
- **CFD forced close-out and margin warning.** Equity = capital − entry costs − financing paid so far − dividend
  withholding + position value × (price ratio − 1); margin = current position value / leverage. The position is closed
  when equity ≤ close-out level × margin. In intraday mode this condition is a price barrier,
  `x* = (value - fixed part of equity) / (value × (1 - level / leverage))` relative to S0, checked between closes with
  the same bridge formula and its own random stream (the bootstrap uses the sampled Low). A level equal to the leverage
  (100% at leverage 1) does not depend on the price — the required margin falls together with the equity — so it is
  reached on entry or by the costs (the close-out is then at the start of the step, or at the Open when the bar has one,
  before any target or stop touched in the same step);
  a warning level above the leverage is reached by a rise, or already on entry. A close-out level that the equity after
  the entry costs does not exceed (by more than 0.01% of the position value) is reached on entry at any leverage: the
  position closes at the start of the first step (on closes, at the first close), a warning reached on entry counts from
  the start, and the report puts a
  warning that blocks the decision at the top. The margin warning is the
  same check at the warning level and is informational only: it never changes an exit. On closes, a close-out takes
  priority over a target or stop at the same close; intraday, a level touched during the step comes first (except at a level
  equal to the leverage or one already reached on entry, above). If no
  leverage or close-out level is configured, the code falls back to leverage 5 and close-out at 50% of margin
  (`instrument.DEFAULT_LEVERAGE`, `DEFAULT_CLOSEOUT`); the report shows the values used, and you should confirm your
  own from your account.
- **Real shares and ETFs** have no leverage, no financing and no forced close-out; the largest loss is the amount
  invested.

**Position sizing** (`sizing.py`, `instrument.build_plan`). With a stop, the quantity is
`capital × risk fraction / (S0 - stop)` in EUR, rounded down to the lot step (default risk 1% of capital). The position
value is capped at capital × maximum position fraction × leverage, and the cash paid at entry (value with half the
spread, commission, taxes and conversion fee; for a CFD, the margin plus the entry costs) must fit in the capital;
otherwise the quantity is reduced and the report says "Capped by capital", with the effective risk taken. Without a
capital, an example account of 10,000 EUR is used and flagged (`instrument.NOMINAL_CAPITAL`). Without a stop, a CFD
gets an exposure of 1× the capital without leverage, with a warning; real shares and ETFs need an explicit allocation,
otherwise there are no net figures. The lot step is whole units for real shares and 0.0001 for CFDs unless the broker
profile says otherwise (an assumed step is marked as such). If the position value is below the broker's minimum trade
value, a warning at the top says the decision is blocked; the figures themselves are not changed.

**Net expected value (EV) per trade.** The mean net P&L over all simulated paths, with the exits that actually happen
on each path: target, stop, expiry at the horizon and, for CFDs, forced close-out. It is not the formula
`p × W - (1 - p) × L`. It is shown in EUR, as a percentage of capital and in R, where 1R is the planned loss when
exiting exactly at the stop after costs. The "Basis of the calculation" table shows the identity
`EV = sum over outcomes of P(outcome) × mean P&L(outcome) = mean gross result - mean costs`. At zero drift the mean
gross result is close to zero by construction, so the EV mostly shows what the costs take.

**Break-even threshold.** The P(target before stop) at which wins and losses balance:

`threshold = L / (W + L)`

where `W` and `L` are the mean net P&L of the simulated exits at the target and at the stop, with the same costs as the
EV (including the financing accrued until the exit), so it depends on the horizon. Without costs, and with exits
exactly at the levels, it reduces to `1 / (1 + R)`, with `R = (target - S0) / (S0 - stop)`. When more than 50% of
the trades expire without reaching either level, P(target before stop) is not compared with the threshold
(`expectancy.EXPIRY_NO_COMPARE`); nor is it for a CFD whose forced close-out comes before the stop or the target in at
least 2% of the scenarios (`instrument.closeout_first`; “the stop cannot be reached” only when the stop is beyond the
close-out price on entry and the simulation has no exits at the stop),
because P(target before stop) is the price's and the position exits differently; and horizons under 60 bars are
marked as outside the historical test
(`expectancy.TESTED_MIN_BARS`). The report also gives the price move that covers the entry and exit costs and, for
CFDs, the move that covers all mean costs up to each horizon.

**One figure from three models.** Every aggregated figure in the report, the prompt, the app and the scanner is the
**median of the three models** (`expectancy.model_median`, `ExecutionReport.median_over_models`). Per-model values
appear in the detailed tables, so you can see how much the models disagree.

## 7. Historical replay, drift sensitivity and break-even drift

### Historical replay (`history_replay.py`)

The same setup, expressed relative to the entry (target +X%, stop −Y%, horizon H bars: the focus horizon, otherwise the
longest), is replayed on the symbol's real history. One entry is taken at the close every 5 bars (`--replay-step`)
and executed by the same `execute_paths`, with the same costs, financing and forced close-out. In intraday mode the
real Open, High and Low (adjusted like the closes) are used: a bar that opens beyond a level exits at the Open; otherwise
a stop and a target in the same bar count as the stop and are reported as ambiguous. Without real High / Low data the replay
falls back to closes and says so.

Entries in the last H bars are excluded from the statistics (otherwise only the quick exits would count) and shown
separately as "recent entries". Results are given for the last 3 years, the last 5 years and the whole history.
Neighbouring entries overlap in time, so they are not independent and no confidence intervals are computed; the count
of non-overlapping entries (at least H bars apart) is reported as a check, flagged below 30. The replay is compared
with the simulated P(target before stop) (median of the models); under 2 percentage points apart counts as close. When
history beat the simulation, a note warns of selection bias: the history contains the symbol's past rise, so if you
picked the symbol because it rose, the difference favours the setup.

### Drift sensitivity (`sensitivity.py`)

The three scenarios of section 2 on the same shocks: per scenario and horizon, the median of the three models for the
median return, P5, P95, P(loss), P(target before stop) and the net EV. The text compares P(loss) with P(gain) and
P(target before stop) with the actual break-even threshold (never a fixed threshold); it chooses no drift.

### Break-even drift (`breakeven_drift.py`)

For each model and horizon: the annual growth rate `g` of the mean price at which the net EV per trade is zero, found
on the same paths shifted as in section 2 (`rate = g`). The EV is evaluated on a 10-point grid from −30% to +60% a
year (which also checks whether it rises with the drift), then the root is refined with the Illinois variant of regula
falsi; without a sign change the result is "outside the range" (below −30% or above +60% a year), without a point
figure. The median of the models is shown with the typical (median) growth it implies,
`exp(ln(1 + g) - sigma^2 / 2) - 1`, next to the 5- and 10-year compound annual growth of the adjusted price, which is
the comparable quantity.

## 8. Validation test 1 (M9): target before stop

**Question.** Do the engine's raw probabilities (before costs) for "target before stop" match the frequencies actually
observed, on mechanical setups taken from data the engine had not seen?

**Design**, fixed in [validation/PREREGISTRATION.md](../validation/PREREGISTRATION.md) before any data was downloaded:

- **Universe:** 104 large US and European stocks and ETFs chosen in advance; 103 after one returned no data (71 stocks,
  32 ETFs; 72 US, 31 Europe), daily Yahoo bars up to 28 October 2026. The list reflects today's well-known
  instruments, so it contains only survivors.
- **Events** (long only): a signal at the close of day t, entry at the adjusted Open of day t+1 (that Open is S0).
  Family A: pseudo-random dates; family B: a close above the 20-day high; family C: a close below the 20-day low.
- **Levels** from ATR(14): V1 (primary) stop 1.5 ATR below S0 and target 3 ATR above; V2 stop 1 ATR, target 2 ATR.
  Both have a reward / risk ratio of 2 and the same geometric ratio of 1/3.
- **Horizons:** 60 and 120 trading days. The real outcome uses the replay conventions (a gap at the Open exits at the
  Open; stop and target in the same bar count as the stop).
- **Walk-forward predictions:** for each event the engine, unchanged, saw only the bars up to the signal day; 3,000
  paths per model (a deviation from the 5,000 first estimated, decided from timing before any prediction was used; the
  Monte Carlo error is about 0.9 points per model at p ≈ 1/3).
- **Split:** development entries from 1 November 2016 to 31 October 2022 (11,639 evaluable events); test entries from
  1 November 2022 (7,635 events). The test was evaluated **once**; the lock file `validation/out/final_test.lock`
  records the single evaluation.
- **Primary predictor:** median of the three models, zero drift, 5-year window, V1, all families. Criteria fixed in
  advance: C1 mean calibration within ±3 points for target first and stop first; C2 calibration slope in 0.8–1.25; C3
  ECE at most 0.03; C4 Brier skill score above 0 against the development base rate; C5 P5–P95 coverage in 85–95% and
  mean PIT in 0.45–0.55.

**Results on the test period** ([validation/out/VALIDARE.md](../validation/out/VALIDARE.md),
[validation/out/test/metrics.json](../validation/out/test/metrics.json)):

| Primary predictor, test period | 60 days | 120 days |
|---|---|---|
| Setups evaluated (effective n, instrument × month clusters) | 7,635 (6,104) | 7,156 (6,157) |
| Target first: realised | 40.0% | 40.7% |
| Target first: predicted (mean) | 32.9% | 33.2% |
| Realised − predicted (95% CI) | +7.1 pts (+5.9 to +8.3) | +7.5 pts (+6.2 to +8.7) |
| Stop first: realised / predicted | 59.2% / 66.3% | 59.2% / 66.7% |
| AUC (0.5 = no separation) | 0.483 | 0.487 |
| ECE | 0.071 | 0.075 |
| Calibration slope (95% CI) | -0.72 (-1.52 to 0.09) | -1.14 (-2.83 to 0.54) |
| BSS vs the development base rate (95% CI) | -0.023 (-0.030 to -0.017) | -0.024 (-0.030 to -0.017) |
| BSS vs the geometric ratio 1/3 | -0.005 | -0.001 |
| Brier resolution / uncertainty | 0.0005 / 0.240 | 0.0001 / 0.241 |

- **No criterion was met**, at either horizon (C1 to C5 all "no").
- **No discrimination.** 80% of the predictions lay between 32.0% and 33.9% at 60 days. AUC stayed between 0.48 and
  0.52 for all 80 combinations of model, drift, window, variant and horizon. The probabilities did not separate the
  setups that reached the target from those that reached the stop.
- **No skill over a constant.** The constant frequency observed in 2016–2022 (37–41% depending on family and variant)
  predicted better than the engine (negative BSS); against the constant 1/3 the engine was practically equal.
- **The mean gap comes from the market's direction.** With the historical drift the mean gap shrank to +1.9 / +2.3
  points, but AUC was still 0.504 / 0.513 and BSS -0.006 / -0.005. The realised frequency changed with the period: on
  the test, 38.7% (2023) to 41.4% (2025) at 60 days, and 47.4% for the 308 entries of November–December 2022.
- **Return percentiles** (mixture of the three models, zero drift): P5–P95 coverage 92.5% / 91.5%, so the width was
  about right, but the distribution was shifted down: 6.4% / 7.7% of outcomes above P95 against 1.1% / 0.9% below P5;
  mean PIT 0.608 / 0.658 (0.5 = centred).
- Recalibration maps fitted on the development period (isotonic, Platt) moved the mean but added no discrimination.
  They are **not applied** in the app.

**What this test does not cover.** A single geometry: every setup had a reward / risk ratio of 2 and a geometric ratio
of 1/3 (stop 1.5 ATR and target 3 ATR in the primary variant), so the test says nothing about setups placed
differently. Only 60 and 120 trading days (the app marks horizons under 60 bars with "†"). No costs, spread,
financing, forced close-out, sizing, cash dividends or short positions. Only large US and European stocks and ETFs that
still exist today; no small caps, crypto, currencies or indices; daily bars only; mechanical rules, not discretionary
setups; a period that was mostly rising. Events overlap across instruments in the same month, and the cluster
bootstrap does not fully remove that market-wide correlation.

## 9. Validation test 2 (M10): reaching a level below the price

**Why it matters.** The stop, the CFD margin warning and the forced close-out are all a price barrier below S0, checked
by the same touch logic (Brownian bridge for GBM and GJR-GARCH, the sampled Low for the bootstrap). The question is how
well the engine predicts P(the price touches `S0 × (1 - d)` within H trading days).

**Design**, fixed in [validation/BARRIER_PREREGISTRATION.md](../validation/BARRIER_PREREGISTRATION.md) before any
prediction:

- **Entries:** the pseudo-random family A of test 1: 7,952 entries on the same 103 instruments, 2016–2026, with the
  same S0 and the same rule that the engine sees only past bars. The secondary set (families B and C) was not run.
- **Barriers and horizons:** d = 3, 5, 7.5, 10, 12.5, 15, 20 and 25%; H = 60, 120 and 250 bars, entry bar included.
- **Real outcome:** intraday, touched if the lowest adjusted Low reaches the barrier (a gap below it counts); on closes,
  if the lowest adjusted close does. Windows running past the last bar are excluded (censoring).
- **Predictions:** the app's engine unchanged, through the same touch function as the stop and the close-out; 3,000
  paths per model; calibration windows of 1, 3 and 5 years at zero drift, plus 5 years with the historical drift as a
  diagnostic.
- **Metrics and verdicts** fixed in advance: the difference realised − predicted and the ratio realised / predicted,
  with 95% intervals from a bootstrap over instrument × month clusters (1,000 resamples). "Underestimates" = interval
  of the difference above 0 and ratio ≥ 1.25; "overestimates" = interval below 0 and ratio ≤ 0.8.
- Unlike test 1 there is no separate test period: all entries are evaluated, with walk-forward predictions (a timing
  run on 400 events went through the evaluation before the full run; this deviation is reported).

**Results, primary predictor** (median of the models, 5-year window, zero drift, intraday; realised / predicted, ratio;
[validation/out/BARIERE.md](../validation/out/BARIERE.md)):

| Barrier below S0 | 60 days | 120 days | 250 days |
|---|---|---|---|
| 5% | 51.6% / 61.0% (×0.85) | 61.3% / 71.9% (×0.85) | 69.4% / 80.6% (×0.86) |
| 10% | 26.4% / 33.5% (×0.79) | 38.0% / 48.8% (×0.78) | 50.0% / 63.2% (×0.79) |
| 15% | 13.4% / 16.9% (×0.79) | 23.0% / 31.0% (×0.74) | 35.9% / 47.6% (×0.75) |
| 20% | 6.9% / 8.1% (×0.85) | 13.9% / 18.7% (×0.74) | 24.4% / 34.5% (×0.71) |
| 25% | 4.0% / 3.7% (×1.07) | 8.4% / 10.7% (×0.78) | 16.8% / 24.1% (×0.70) |

- **At zero drift, touching was overestimated on average** (ratios ×0.70–0.90), except 25% at 60 days (×1.07, interval
  containing 1). In a mostly rising decade, a model without trend expects too many falls.
- **Most of the gap is the drift.** With the historical drift, 10% within 120 days was predicted at 37.4% against 38.0%
  realised (×1.02). Once the direction is removed, the real tails are thicker than the simulated ones and the gap grows
  with depth: at 60 days ×1.05 / ×1.16 / ×1.46 at 15% / 20% / 25%; GBM alone ×1.77 at 25% in 60 days.
- **By model** (zero drift): GJR-GARCH was closest (×0.82–0.93 for barriers under 15%, ×0.73–0.85 for 15–25%), GBM
  furthest (×0.73–0.90 and ×0.66–1.18), the bootstrap in between. The calibration window (1, 3 or 5 years) mattered
  much less than the drift.
- **Ordering was informative:** AUC 0.57–0.65 for every model and horizon, unlike test 1.
- **Probabilities too spread out.** At 20% within 120 days, the decile with the lowest predictions had 1.2% predicted
  and 5.7% realised (95% CI 4.0–7.5%); the highest decile 41.7% predicted and 27.1% realised.

**Small probabilities** (barriers of 10–25%, primary predictor;
[small_probabilities.csv](../validation/out/barrier/principal/small_probabilities.csv)):

| Predicted | Horizon | Effective n | Predicted (mean) | Realised (95% CI) | Ratio |
|---|---|---|---|---|---|
| under 5% | 60–250 days pooled | 4,448 | 1.7% | 4.6% (4.0–5.1%) | ×2.67 |
| under 5% | 60 days | 4,481 | 1.8% | 3.8% (3.2–4.3%) | ×2.12 |
| under 5% | 120 days | 2,474 | 1.7% | 5.7% (4.9–6.6%) | ×3.31 |
| under 5% | 250 days | 718 | 1.2% | 7.1% (5.3–8.9%) | ×5.73 |
| 5–10% | 60–250 days pooled | 5,163 | 7.4% | 7.9% (7.2–8.7%) | ×1.08 |
| 10–20% | 60–250 days pooled | 7,289 | 14.9% | 12.8% (12.0–13.6%) | ×0.86 |

**The 2020 effect.** The sign of the error changes with the period. In 2020, a 25% fall within 60 days happened in
19.6% of entries against 4.2% predicted (×4.70); in 2023–2026, a 25% fall within 250 days happened in 9.3% against
29.9% predicted (×0.31). Without 2020
([small_probabilities_no2020.csv](../validation/out/barrier/principal/small_probabilities_no2020.csv)), probabilities
under 5% were **not** underestimated at 60 days (1.7% predicted, 1.3% realised, 95% CI 1.0–1.6%), but they still were
at 120 days (1.7% against 3.5%, CI 2.8–4.2%) and at 250 days (1.2% against 6.4%, CI 4.5–8.4%); pooled, 1.7% against
2.3% (CI 2.0–2.7%).

**Brownian-bridge accuracy** ([bridge.csv](../validation/out/barrier/principal/bridge.csv)). How much intraday checking
adds over closes, median of the models at 120 days: at a 10% barrier, +4.0 points predicted against +3.7 realised
(difference -0.3, CI -0.7 to +0.2), and also correct at 15% and 25%; at 5%, +4.5 against +5.6 points, too small by
1.1 points (GBM alone by 2.0 points). The bootstrap's sampled Low added 0.8 points too much at 10% and 15%.

### Where the app quotes these figures (`tail_note.py`)

Because the sign of the error depends on the market regime, the app **does not correct** any probability. Instead,
next to every stop, margin-warning or forced close-out probability **displayed** below 5% (with one decimal: 4.9% is
below, 5.0% is not), it adds a note. The note carries figures only inside the domain the test measured:

- the analysis settings are the tested ones: zero drift, 5-year window, intraday checking, 252 bars per year, all three
  models, and the bootstrap with sampled excursions (real High / Low data);
- the value is the median of the three models (never a single model's table) and is checked intraday;
- the barrier is fixed and lies 10–25% below S0; a CFD's margin warning or close-out qualifies only without financing
  and without dividend withholding, because otherwise the barrier moves over time;
- the horizon is 60–252 bars (252 = one year; the test measured 60, 120 and 250). Values at 1 month, within the first
  5, 10 or 21 bars, or at 2 years are outside.

Inside the domain the note says, in natural frequencies: out of 100 cases where the model gave under 5% (about 2 on
average), about 4 to 7 happened, 2020 included, depending on the horizon; treat the figure as a minimum, not as a
guarantee that the risk is small. Outside the domain the app shows a note **without figures**: the historical
calibration does not cover the case, and small probabilities may be underestimated.

**What this test does not cover.** The same survivors and mostly rising period as test 1, overlapping entries, 2020 as
the dominant stress event, a first simulated step of a full day although the entry is at the Open; no costs, and not
the financing that moves a CFD's close-out barrier over time, crypto, currencies or short positions.

## 10. What this means for you

Read the simulated distribution as a description of the range of outcomes under stated assumptions and of what the
costs take, not as a forecast. At the default zero drift, the centre of that range is set by assumption; over the
tested decade, which mostly rose, it was pessimistic on direction, and the historical drift, while closer on average,
did not rank setups any better. P(target before stop) at zero drift mostly reflects where you placed the target and
the stop: a high value is not evidence that the setup is good, and the net EV at zero drift mainly shows the cost of
the trade if the price has no trend. Small probabilities of hitting the stop or of a forced close-out (under 5%) came
out too low in the test: treat them as a minimum. Larger ones (10–20%) were too high on average. The tests covered
large US and European stocks and ETFs in 2016–2026; elsewhere, how well the figures hold up is unknown (see
[LIMITATIONS.md](LIMITATIONS.md)). You alone decide and carry the risk of any trade.

## Reproducing the validation

The scripts and pre-registrations are in [validation/](../validation/README.md); the commands are at the end of each
report. Prices are downloaded from Yahoo into a local cache that is not in the repository, and a full run takes hours;
the validation's own tests run with `python -m pytest validation/tests -q`. Full technical reference (Romanian):
[docs/TEHNIC.md](TEHNIC.md).

**About the pre-registration in this repository.** The pre-registration documents were fixed before the data were
evaluated by tags in the private development history (`val-prereg`, 2026-10-29, for test 1; `m10-prereg`, 2026-10-30,
for test 2; the hold-out list by `m12-1-holdout` and `m12-2-holdout`, 2026-10-31). This public repository starts from a
single commit without that history, so the tags and the commit identifiers quoted in the reports cannot be checked
here; the documents themselves are unchanged, except that the author's name and the references to private notes were
replaced ("autor", "notele de dezvoltare").
