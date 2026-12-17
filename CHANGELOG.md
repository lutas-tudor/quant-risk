# Changelog

The version is defined once in `version.py` and appears in the app (header, "About and limits"), in every report, in
the prompt and in the feedback pack. Dates are those of the private beta releases; this repository starts at 0.9.5.

## 0.9.5 — Beta 0.9.5 (first public release)

- **First public release** of the source code, as a clean tree without the private development history.
- **Figures changed (before this release):**
  - the main CVaR (report card, prompt, chart) is the empirical mean of the tail, on the same sample as the VaR; the
    normal-distribution pair is only a labelled comparison, and fewer than 10 tail observations are marked unreliable;
  - the GARCH "current" volatility includes the last day (the simulation is unchanged);
  - the levels grid of a stop-only or target-only analysis checks the missing level for GBM and GARCH;
  - the scan and "Compare" deduct the profile's dividend withholding; "Compare" uses the values typed in "Analysis" and
    the levels method from Settings;
  - CAD, JPY, HKD, AUD, NZD and SGD are converted automatically;
  - the chart (`main.py`) shows VaR and CVaR at 95%, like the report (they were at 99%, with a handful of tail losses);
    `--confidence 0.99` brings the old level back;
  - the scan and "Compare" read absolute targets and stops with the price scale of the broker's row (pounds for a share
    quoted in pence), like "Analysis"; the list, the level form and the Compare table show the price in the same unit;
  - the levels grid of a CFD without a target and a stop checks the forced close-out between closes, so its "hold to the
    horizon" row equals the EV of the analysis;
  - a CFD whose margin threshold equals the leverage (100% at leverage 1) no longer stops the analysis or gives infinite
    figures in the scan: the costs reach the threshold, or it is reached on entry; a margin warning above the leverage (120%
    at leverage 1) is reached by a rise, or on entry; with a large balance its probability is no longer a false 100% for the
    bootstrap and in the history;
  - when the price source changes (a deleted CSV, a new CSV over network prices), the series is rebuilt from a single
    source, with a warning, instead of being mixed — a CSV deleted from a CSV folder of the run from the next run, a new CSV at the next update;
  - "no dividends" from the source, contradicted by the adjusted prices, uses the estimate from the price, with a note;
  - a CFD whose margin level on entry is already at the forced close-out level (at any leverage) is closed in the first
    bar, as at leverage 1 (P(forced close-out) 100%), with a warning that blocks the decision; a margin warning already
    reached on entry is 100%;
  - your CSV file that exists but cannot be used is never replaced by the network (a first load stops with a message that
    names the file; prices saved from another source stay, not updated, with a warning); a CSV deleted from a CSV folder of
    the run is seen at the next read; a cut-off last row is ignored and reported; the currency reported by the network no
    longer stays with prices taken over by your CSV.
  - numeric fields are text fields read in the number format of the app language, whatever the browser language
    ("20.000,5" in Romanian, "20,000.5" in English); what was read is shown under the field; an ambiguous, unreadable or
    out-of-range value stays in the field with a message and is not saved (no success message, no silent correction);
  - after a language switch, a result kept in the app is replaced by "The result is in Romanian. Run it again to see it in
    English." with a button that reruns it (same figures); the broker wizard writes stable values instead of translated
    sentences (old sentences are recognised, files are not rewritten);
  - the level form drops the old "market / limit order" proposal when the symbol changes (it used to add the old symbol)
    and notes that the levels were written for another symbol; "Instrument not found" is shown once; "Compare" has a
    "Currency" column and a short label for P(target first);
  - a capital above 10,000,000 EUR gets a warning; a CSV given over prices recently saved from another source gets a note
    saying it was not read and how to use it; the "source changed" note stays with the run that rebuilt the series;
  - in the EV table of a CFD force-closed before the stop, P(expiry) is "—"; the bootstrap warning for shares no longer
    mentions the forced close-out.
- **Other changes (before this release):** a currency that is not converted blocks the decision with a warning; a
  "Download the data again" button; a CSV file exported again is read at the next run; a failed download is asked once
  per run; the forced close-out is described as a simulated broker rule, not a cost; `--doctor` reports a yfinance version without the price currency;
  the text about the forced close-out says how it is checked; a prompt in another language than the report has no program text left in the
  report's language; a failed or unconfirmed empty dividend answer no longer replaces the saved series (used, or the estimate from the
  price if it misses a dividend that the prices show); a CSV file that cannot be used keeps the saved prices, with
  a warning, instead of switching to Yahoo (and stops the analysis on a first load); the texts about gaps say that the bootstrap exits at the Open too; "Price now" in
  the levels form shows the resolved currency; `main.py --no-clipboard` (or `QUANT_RISK_CLIPBOARD=off`) leaves the clipboard
  alone.
- **More fixes (before this release):**
  - a CFD without overnight financing carries a warning and a reservation wherever "after costs" is said;
  - "What has to be true" and the sensitivity skip the threshold comparison when most trades expire;
  - CSV prices with a time-zone offset keep their local date;
  - an import row in Yahoo form merges with the preset row;
  - ambiguous decimal commas are refused in the generic CSV import;
  - a split left unadjusted in the saved data is flagged;
  - `--allocation-pct` next to a stop is refused;
  - the price currency per symbol (the source's GBp / GBP, a "Price currency" column, `--quote-currency`) fixes London
    ETFs quoted in pounds;
  - to report a problem, open an issue and describe what you did, without the feedback pack (the “Feedback” tab does not generate it);
  - "In plain words" for a CFD that is often force-closed (from 2 in 100 scenarios) says so right after the price's target frequency
    (right after the levels when there is no stop); the break-even threshold is no longer compared with it;
  - the GBM control is "≈ 0" only within 3 standard errors, at zero drift;
  - a "Price source" row in the header and the console ("unadjusted prices" for a CSV without Adj Close values); a history
    under 61 bars says how many bars it has and which file;
  - a currency you set that the data source contradicts gives the warning "the price currency is uncertain";
  - `run_python.bat` runs a script with the environment chosen like `START_AICI.bat` (in a clone, the repository's
    `.venv`); the export refuses any to-do marker;
  - a threshold price "after a year of financing" above the start price is no longer called a fall; the reason of an
    unknown CFD withholding states the real cause;
  - a number that cannot have a thousands separator ("0,825", "1234,567" in English) is read as a decimal instead of being
    refused as ambiguous; the question left ("1,500") gives both meanings; "Read: …" appears after an edit (in a form,
    after its button); a saved value outside the limits says "the saved value … is not accepted", not "you wrote"; a
    refused field in a collapsed section opens it and the button's message names the section; the costs wizard writes a
    stable source value.
- **Known limitation:** after a language switch, the value shown in some dropdown lists is updated only after the page is
  reloaded (F5); the choice itself is correct.
- **Fixes from an independent code audit (before this release):** the currency of a London symbol quoted in USD or
  EUR comes from the broker's row (it was treated as GBP in pence, so a risk-sized position came out about 75 times
  too large), with a warning when the row and the suffix disagree; "Compare" and the scan size positions and resolve
  costs like "Analysis" (risk at the stop, the profile's commission allowance, the generic margin levels, the item's
  entry and limit order); `--notional` / `--margin` next to `--stop` take priority and the report shows the effective
  risk; the feedback pack also hides prices and is not meant for public issues; the demo with `--csv-dir samples` runs
  without any network request; "Save costs" keeps the keys the page does not show and backs up the old file; an
  analysis is hidden behind "The parameters changed after this analysis. Run it again." after its levels, type,
  capital or broker change.
- **The public repository:** the MIT licence with its holder; no e-mail address anywhere: questions and feedback go
  to GitHub Issues, vulnerabilities to GitHub's private vulnerability reporting ([SECURITY.md](SECURITY.md));
  [docs/BROKERS.md](docs/BROKERS.md) (what the XTB import adapter does, and that the repository contains no XTB
  documents or values); [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md) (every pinned package with its licence, the
  copyleft check, the data sources); one CI workflow (Windows first: the pinned packages, ruff, pyflakes, the leak
  scan and the fast suite; Linux as an experimental job); issue templates that ask you to remove personal data from
  logs; new screenshots on the synthetic demo data.
- **"Where do I find this?"** under every field that asks for a value from your broker account or platform: where the
  value is shown at any broker and what the report does if you leave it empty (the same text in `--help`).
  **"Quick start"** is the first screen here too: it creates a neutral profile with only the account currency; the
  costs are entered in Settings or on the "Analysis" page, and the margin levels have default values marked
  "generic default — check with your broker". The tests and documents of this repository use invented example
  values only (a check of the export refuses any value transcribed from a broker's documents).
- **Long Windows paths:** the Python environment and the uv caches live in a short place outside the program
  folder (`%LOCALAPPDATA%\qr`, the old place in the program folder as a fallback); the "path too long" limit is
  computed from a measurement of a real installation (`path_budget.json`, `tools/measure_paths.py`). Futures
  contracts (`=F`) are CFD-only; "Analyse" from "List" opens "Analysis"; one precision choice on both pages;
  every warning has an explicit severity (a test); "0.00" instead of "-0.00" for a zero cost. A broker name and a
  Yahoo symbol are kept apart when rows are de-duplicated (a commodity CFD named like a share's Yahoo form is no
  longer dropped); the unknown swap and an expired broker document are "may mislead" warnings; the quantity of an
  index, currency, commodity or crypto is written in units, never "shares".
- **First contact:** the price now next to the entry and an "Entry mode" (at market / limit order) in the level form;
  an entry more than 1% away from the price asks "at market or limit order?" instead of being refused with a
  command-line message; the mode is kept on the item. The account currency step says that real calculations work only
  with an EUR account before "Continue". Refused attempts no longer stay in the list; the capital lives only in
  Settings; warnings without an explicit rule are "informational" and name no internal files in the app; "In plain
  words" says why there are no costs and, for CFDs, the position, margin and leverage; shortcuts belong to their
  installation (another installation's "quant_risk" is never redirected or removed). `analyze.py --target-pct /
  --stop-pct`.
- **Program look:** a logo (a distribution curve with its left tail highlighted, no letters) as the page and window
  icon; an optional "quant_risk" shortcut on the Desktop and in the Start menu, created or removed only on a click in
  Settings → Shortcuts; the shortcut opens the app in its own Edge / Chrome window with a separate profile, and closing
  the window stops only the processes the program started (checked by path and start time).
- **"Simple / Detailed" switches linked:** the full report embedded in the Analysis page opens in the app's mode (it
  used to open in its generation-time mode, "Simple" for the first analyses, which hid every chart under "Detailed");
  one switch on the page, kept for the rest of the session; Settings → Analysis view stays the permanent choice.
- **A chart in "Simple":** the distribution of the final return at the main horizon, with the entry, stop and target
  lines and the label "A no-edge baseline, not a forecast."; "Detailed" keeps the same charts as before.
- **"Amounts shown in: account currency / instrument currency"** in the header: display only (the calculations, the
  prompt and the Markdown export stay in the account currency), at the same exchange rate as the analysis; disabled,
  with the reason, for an instrument in the account currency, an unknown currency, a missing or a stale rate.
- **Report "Header" table readable:** left-aligned values that wrap (a long broker profile or dividend list used to push
  every value out of view), the dividend list condensed to the first dates with the count and total (full list on
  demand); wide numeric tables keep their first column fixed when scrolled.
- **Not included:** the ready-made XTB Romania preset of the private pilot (values transcribed from XTB documents).
  The program works without it: the XTB wizard imports your own XTB PDFs. The preset format is described, with an
  invented example, in [docs/PRESET_SCHEMA.md](docs/PRESET_SCHEMA.md).
- **Currencies:** the account currency question says it is the currency of your account, not of the shares; a
  conversion at a fresh exchange rate (at most 3 business days old, configurable) is informational, an older one is
  marked "STALE"; an optional "Exchange rate" field in Analysis → Advanced; the minimum trade value of London shares
  compared in GBP also when prices are in pence.
- **Margins and leverage** read per instrument from a margin table when a broker profile has one: a margin in your
  own instrument table comes first, then the leverage confirmed from your account, then a preset's margin table;
  differences between them are flagged.
- **Monthly turnover** question for the commission allowance on real shares (No / Yes / amount).
- **Fixes before the pilot:** the certificate path for downloads when the folder or the Windows user name contains
  non-ASCII letters; command lines in the documents run literally; reports and prompts never contain absolute paths;
  "In plain words" in every analysis, including setups without target or stop; memory guard with a plain message.
- **Audit fixes:** data-quality checks (jumps, gaps, weekend rows, non-positive prices, stale prices), 365 bars per
  year for crypto, analyses in the background with "Cancel", horizon limits, "†" for horizons shorter than the tested
  ones, a short note about small probabilities based on the historical test of barriers.

## 0.9.4 — Beta 0.9.4

- Tests isolated from the user's data folder; numbers in tables formatted per language with numeric sorting kept.
- Broker-specific labels (margin call, stop out) in the reports, in both languages.

## 0.9.3 — Beta 0.9.3

- Romanian and English everywhere (interface, reports, prompt, messages, installer); the prompt can use another
  language than the report.
- "In plain words": at most 8 plain sentences built from the same figures, with a "Simple / Detailed" switch.

## 0.9.2 — Beta 0.9.2

- One double-click installer (`START_AICI.bat`): a pinned `uv` prepares Python 3.12 and the pinned packages inside the
  application folder, without admin rights; `--doctor` for a diagnostic file without names or paths.
- The broker wizard (XTB documents, another broker, demo), the data folder separate from the code, profile export and
  import, the option to reuse the data of a previous version.

## 0.9.1 — Beta 0.9.1

- MIT licence; "fast" precision by default for the first analysis, with honest waiting times.

## 0.9.0 — Beta 0.9

- The first beta: the Streamlit app (List, Analysis, Compare, History, Calibration, Settings, Feedback, About), the
  HTML report with key figures, "What must be true", numbered warnings and collapsible sections, the demo on
  synthetic data, the feedback pack.
