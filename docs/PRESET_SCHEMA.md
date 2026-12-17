# Broker presets: the format, and how to work without one

A **preset** is a ready-made broker profile that sits next to the code, so that a user can get net figures (minimum
spread, commission, swap, conversion fee, local taxes, margin) without importing any document first. The private pilot
of this program shipped a preset for XTB (retail clients in Romania), transcribed from XTB's public PDF documents.

**That preset is not part of this repository.** Its values are transcribed from the broker's documents, and
redistributing such a transcription may not be allowed by the broker's terms. What is here instead:

- this description of the format;
- an invented example, [examples/preset_example](examples/preset_example/README.md), loaded by the test
  `tests/test_preset_example.py`;
- the tools to build the same data from your own copy of the documents (sections at the end).

If you build a preset from a broker's documents, check the broker's terms before you share it with anyone. Costs
change: a preset is a dated snapshot, and none of it is advice.

## Layers: where each value comes from

For each cost the program takes the value from the highest layer that has it (one exception, "rows come before
rules", is below):

1. **entered manually**: the fields in "Analysis → Advanced", `instrument.toml`, command-line options;
2. **your import**: `brokers/<name>/profile.toml` and `instruments.csv` in your data folder (from the wizard or the
   importers);
3. **confirmed in the platform**: `brokers/<name>/platform.toml`, section `[confirmed]` (CFD leverage, margin warning
   level, forced close-out level, as you read them in your own account);
4. **the preset**: `brokers/adapters/<name>/preset_ro/` next to the code;
5. **the program's generic values** (for example a CFD leverage of 5, and a forced close-out when the equity falls to
   0.5 of the margin).

An upper layer replaces only what it contains:

- `profile.toml`: tables merge key by key; a rule per instrument kind (`[commission.shares]`, `[fx_fee.cfd]`) comes
  whole from the layer that has it; `[[documents]]` merge by `key`, `[[taxes]]` and `[[dividend_tax]]` by `name`.
- `instruments.csv`: rows merge by symbol and kind, cell by cell. A filled cell of your import wins, an empty one
  keeps the preset's value, and rows that exist only in the preset stay.
- The same value may not be in two files: a CFD leverage in `profile.toml [leverage]` (any layer) and in
  `platform.toml`, or a close-out level in both, stops the loading with an error. A preset therefore leaves the
  leverage rule and `closeout_level` out, since users confirm them from their own account.
- Rows come before rules: a filled cell of the instrument's row, whichever layer it comes from, is used before a rule
  for the whole kind (`[defaults.<kind>]`, `[fx_fee.<kind>]`). So a preset row's `fx_fee_pct` or swap still applies
  when your import only has an `[fx_fee]` or `[defaults]` rule; only the CFD leverage interleaves rows and rules by
  layer.
- The CFD leverage follows the same order, with the instrument's own margin before a rule for the whole kind inside
  each layer: manual, the margin in your import's table, `[leverage]` of your import, `platform.toml`, the margin in
  the preset's table, `[leverage]` of the preset, the generic value.

`QUANT_RISK_PRESETS=off` turns every preset off (the program then behaves as if none existed).

## Folder layout

```text
brokers/adapters/<name>/
    labels.toml          optional: the broker's own words for "margin call", "stop out" ...
    preset_ro/           fixed folder name (broker.PRESET_DIRNAME), whatever the country
        profile.toml     required: the rules and the source documents
        instruments.csv  optional: one row per instrument
        preset.toml      optional: the manifest (dates, age thresholds, margin coverage)
        margins.csv      informative: not read by the program
        cfd_specs.csv    informative: not read by the program
```

`<name>` is the profile name: the same folder name as your own `brokers/<name>/`. A folder without
`profile.toml` is not a preset. Every preset appears in the broker list of Settings → Broker; the wizard's step "XTB
data" (bundled data or your PDFs) exists only for `xtb`.

## Units and conventions

- **Percentages are fractions**: `0.0025` = 0.25%. A value written as a percentage (`0.25` for 0.25%) is out of the
  plausible range of most fields and is refused, with the place named (the row and the column in a CSV).
- **Swaps keep the broker's sign**: a negative daily swap is a cost. The financing used for a long CFD is minus the
  long swap; the report also shows the yearly equivalent (daily × 365).
- **Amounts** of commissions are in the account currency; `min_trade_value` is in the instrument's currency.
- **Dates**: TOML dates (`2026-05-02`); in CSV `YYYY-MM-DD` or `DD.MM.YYYY`.
- **CSV**: UTF-8 (with or without BOM), comma separator, decimal point, header on the first line, no comment lines.
  Booleans: `true` / `false`, `1` / `0`, `yes` / `no`, `da` / `nu`, `y` / `n`, `t` / `f`, and `x` for true. An empty
  cell means unknown, never zero.

## `profile.toml`

The same format as any broker profile (see also [the profile template](../brokers/_template/profile.toml) and
[the invented example broker](../brokers/example/profile.toml)). Unknown sections or keys are an error. Top-level
sections: `profile`, `leverage`, `commission`, `fx_fee`, `swap`, `defaults`, `documents`, `taxes`, `dividend_tax`,
`dividends`, `labels`.

- `[profile]`: `name`, `display_name` (shown in reports), `account_currency` (three letters, required; real analyses
  need EUR), `valid_from`, `valid_until`, `retrieved_at` (at least one of `valid_from` and `retrieved_at`), `source`,
  `notes`, `closeout_level` (equity / margin at which positions are closed, 0.0001–1).
- `[leverage]`: per kind; `cfd` between 1 and 100, `shares` and `etf` only 1.
- `[commission.<kind>]` (kinds `cfd`, `shares`, `etf`): `pct` (0–0.1), `min` and `fixed` (0–10,000), `document`.
  A monthly allowance: `monthly_free_turnover`, and above it `pct_above` (0–0.1) and `min_above` (0–10,000), charged
  only on the part above the allowance; `pct_above` / `min_above` need `monthly_free_turnover`.
- `[fx_fee.<kind>]`: `pct` (0–0.05), `on` = `pnl` (on the trade's result; default for CFDs) or `value` (on the value
  of each buy and sell; default otherwise), `document`. It applies only when the instrument's currency differs from
  the account's.
- `[swap]`: `convention` = `calendar` (365 charged days a year) or `business` (260, or 364 with a `triple_day`
  `mon`…`sun`); `short_never_positive` = `true`, `false` or a list of categories whose short swap may not be positive.
- `[defaults.<kind>]`: `lot_size`, `min_trade_value`, `spread_floor_pct`, `swap_long_daily_pct`,
  `swap_short_daily_pct`, `fx_fee_pct`, `price_scale`, and `quantity_step` (only here). They fill what an
  instrument's row lacks; `spread_floor_pct` applies only to instruments missing from the table, and
  `swap_short_daily_pct` and `price_scale` are checked but not used.
- `[[documents]]`: `key` (required, unique), `title`, `valid_from`, `valid_until`, `retrieved_at`, `source` (the file
  name), `source_url` (empty if unknown), `entity`, `client_category`, `extracted_on` (when the values were
  transcribed). Every `document = "..."` of a rule and every key in the `source` column must be listed here.
- `[[taxes]]`: `name` (required), `side` = `buy` / `sell` / `both`, `kinds` (default shares and ETFs), `countries`
  (from the symbol's exchange suffix) or `suffixes` (at least one of the two), `pct` (0–0.05), `fixed` (0–10,000),
  `above` (only above this trade value), `tiers` (a list of `[upper limit, fixed fee]`, increasing; the last limit
  may be `inf`), `condition` (what the program cannot check: the tax is applied anyway and the report says so),
  `list_based` (`true` for taxes on a published list of issuers), `currency` (the currency `fixed` and `above` are
  written in; not converted), `document`, `valid_from`, `retrieved_at`, `source`.
- `[[dividend_tax]]` (the part of the dividend equivalent kept on long CFDs): `name`, `rate` (0–0.99), `kinds`
  (default CFD), `categories`, `currencies`, `countries`, `region` (`europe` = any known exchange outside the US),
  `document`. The most specific matching rule wins.
- `[dividends]`: `shares_note`, `shares_examples` (country → withholding rate on real shares, as stated in the
  document), `document`.
- `[labels.ro]`, `[labels.en]`: `source` plus `margin_call`, `stop_out`, `margin_level`, `real_shares` (at most 40
  characters each), the broker's own words used in reports. In a preset, put them in `labels.toml` next to
  `preset_ro/`: the reports take labels only from that file, your own `profile.toml` and `platform.toml`, so labels in
  a preset's `profile.toml` are checked but not used.

## `instruments.csv`

Required columns: `symbol`, `kind`, `currency`. An unknown column is an error; a missing optional column is unknown
for every row. Error messages count rows from 2, as a spreadsheet does.

- `symbol`: the broker's symbol. It is also found by its Yahoo form (`ABC.US` = `ABC`, `.UK` = `.L`).
- `kind`: `cfd`, `shares` or `etf`. Symbol and kind are unique (also through the Yahoo form).
- `currency`: the quote currency, three letters.
- `description`: free text.
- `category`: free text. The values `acțiuni` (shares) and `etf` have a meaning of their own: share and ETF checks,
  the comparison with real shares. Any value, such as `indici`, can also be named by `[swap] short_never_positive`
  and `[[dividend_tax]] categories`; otherwise it is a label only.
- `lot_size`: the quantity step (1 = whole units, `0.01`, …).
- `min_trade_value`: the broker's minimum value per trade, in the instrument's currency.
- `spread_floor_pct`: the broker's minimum spread (for example the markup included in the spread), 0–0.2. With no
  spread from the user it is used and labelled "estimated: broker minimum (optimistic)".
- `spread_entry_pct`, `spread_exit_pct`, `spread_stress_pct`: spreads given by the user (full bid–ask, 0–0.2); a
  preset normally leaves them empty.
- `swap_long_daily_pct`, `swap_short_daily_pct`: the daily swap, broker's sign, between −0.01 and 0.01.
- `fx_fee_pct`: a conversion fee for this instrument only (0–0.05), before `[defaults.<kind>]` and `[fx_fee]`.
- `hours`: trading hours, free text (informative).
- `shortable`, `close_only`: booleans. `close_only = true` puts a "close only" warning first in every analysis of the
  instrument.
- `price_scale`: for example `0.01` when the prices are quoted in pence.
- `margin_pct` (fraction, up to 1) and `leverage` (the printed ratio 1:r, 1–100): CFDs only. With both,
  `1 / margin_pct` and `leverage` may differ by at most 0.5 (rounding); without `leverage` the program uses
  `1 / margin_pct`; a margin of 1 means "no leverage (100% margin)".
- `source`: the keys of the row's documents, separated by `;` (for example `stock_specs;stock_swaps;margins`).
- `valid_from`, `retrieved_at`: dates of this row, when they differ from its documents.
- `notes`: free text, shown as a warning whenever the instrument is analysed.

### Document keys with a meaning

The provenance date of a value is the newest `valid_from` among its documents. These keys mean something to the code
(the XTB importer names its documents `fees`, `stock_specs`, `stock_swaps`, `cfd_specs` and `other_swaps`):

- `margins`: the margin table; `margin_pct` and `leverage` take its date;
- a key ending in `swaps` (`stock_swaps`, `other_swaps`): the swap columns take the date of these documents, the
  other columns the date of the remaining keys of the row;
- `stock_swaps`: also the date of the `[swap]` section;
- `fees`: also the date of `[defaults.<kind>]`.

## `preset.toml` (the manifest)

Read by the program (`broker.load_preset_info`):

- `[preset]`: `entity` (shown in the "Source" column, "the ... preset", and in the wizard), `client_category`,
  `effective_from` (the newest `valid_from` among the documents; the age is counted from it),
  `oldest_effective_from`, `extracted_on` (the date of the transcription, shown in the wizard);
- `[age]`: `note_after_days`, `warn_after_days`;
- `[margins]`: `covered` (the number of CFD rows with `margin_pct`; above 0 the wizard no longer asks for the CFD
  leverage, 0 = no margin table), `effective_from` (of the margin table, shown in the report header and the wizard),
  and the descriptive texts `status` (the state of the margin data) and `missing_status` (the state of the CFDs
  without a margin, which then use the generic leverage); these two texts are read but not shown.

Everything else is for the people who check or rebuild the preset: `[preset] broker`, `country`, `generator`,
`note`; one `[[documents]]` per source with `key`, `file`, `title`, `effective_from`, `retrieved_at`, `extracted_on`,
`pages`, `sha256` (of the PDF that was transcribed), `source_url`, `entity`, `client_category`; in `[margins]` the
column used, the lists of uncovered symbols and the table's own comments. The pilot's manifest also kept, as text,
the wording of rules the program does not model, and the counts of the extraction.

## `margins.csv` and `cfd_specs.csv` (informative)

The program does not read them; they keep the source tables whole, for checking.

- `margins.csv`: `symbol`, `part` (`cfd` = a row of the CFD table, `acțiuni_etf` = a share or ETF CFD listed under a
  margin group), `section`, `group` (for example `70%`), `margin_pct`, `leverage`, `close_only_star`, the
  professional-client columns `pro_0_5m_margin_pct`, `pro_0_5m_leverage`, `pro_0_20m_margin_pct`,
  `pro_0_20m_leverage`, `page`, `visible` (whether the symbol shows on the rendered page), `occurrences`, `in_preset`
  (`da` / `nu`: has a row in `instruments.csv`), `source`.
- `cfd_specs.csv`: `symbol`, `category`, `underlying`, `nominal`, `pip_size`, `min_price_step`, `min_order_lots`,
  `lot_step`, `hours`, `spread`, `max_open_nominal`, `page`, `normalized` (the columns whose numeric cells had their
  inner spaces removed during extraction), `source`.

## Age and provenance in the app

- **Preset age** (only while there is no import of yours): more than `note_after_days` after `effective_from` a
  discreet note, more than `warn_after_days` a warning to check the platform or import the new tables. The example
  uses 45 and 120 days.
- **Your import's age**: more than 30 days after its `[profile] retrieved_at` (or `valid_from`) a warning, more than
  90 days a stronger one.
- **Each document used for an analysis**: older than 90 days (from `retrieved_at`, else `valid_from`) or past its
  `valid_until`, a warning in the report.
- **Provenance**: in a profile with a preset, the "Origin" column of the cost table says, for each value,
  `preset 2026-05-02` (the date of its document; `02.05.2026` in Romanian), `imported`, `entered manually`,
  `confirmed in the platform`, `estimated: broker minimum (optimistic)` (with a note that the minimum comes from the
  bundled preset) or `generic default`. The report header line about the broker profile gives the span of the
  document dates and, with margins, the date of the margin table.

## Using your own XTB documents (no preset needed)

The program works without any preset: it reads the XTB PDFs that you download yourself. The Romanian-language XTB
documents are recognised; the file names do not matter, the content does.

**In the app** (at the first start, or Settings → Broker): Broker = XTB → Account currency → **Documents**: drop the
PDFs on the page and press "Recognise the documents". The app reads the first pages of each file, says what it found
and what is missing, and keeps the recognised files in `brokers/xtb/source/` of your data folder (an identical copy
is not stored twice; an older version goes to `source/arhiva/`, nothing is deleted). Then **Check** (the import and a
summary: dates, number of instruments, markup, swap basis, what is missing) and **Confirm from your account**: the
CFD leverage and the margin warning and forced close-out levels you see in your platform (written to `platform.toml`,
which a later import never touches), and this month's turnover for real shares. You can continue with documents
missing; the figures are then optimistic where data are missing.

| Document (`key`) | What it gives |
|---|---|
| fees and charges (`fees`) | commissions on real shares and ETFs, conversion fee, local taxes, dividend tax on CFDs |
| share and ETF CFD specifications (`stock_specs`) | currency, markup in the spread, minimum trade value, "close only" |
| share and ETF CFD swaps (`stock_swaps`) | the daily swap on share and ETF CFDs |
| CFD specifications (`cfd_specs`) | the list of CFDs on indices, currencies, commodities and crypto-assets |
| other CFD swaps (`other_swaps`) | the daily swap on CFDs on indices, currencies, commodities and crypto-assets |

A missing document leaves its costs out (a swap of 0, no commission rule, unknown "close only" instruments), so the
net figures come out optimistic; the Documents step says what each missing document means, and gives each title as
XTB prints it, to search for on the XTB website. The margin table is not read by the importer: without a preset the
CFD leverage is the one you confirm (or the generic 5). No document gives the real spread (only its minimum), the
margin warning level or the forced close-out level.

**From the command line**, in the repository folder, with the program's Python (`.venv\Scripts\python` on Windows,
`.venv/bin/python` elsewhere):

```bash
python -m brokers.importers.xtb_pdf --specs s1.pdf s2.pdf --swaps w1.pdf w2.pdf --fees f.pdf --out data/brokers/xtb
python -m brokers.check xtb --brokers-dir data/brokers
```

- `--specs`, `--swaps`, `--fees`: one or more PDFs each (at least one in total). The type of each file is recognised
  from its text, so the option a file is listed under does not decide anything.
- `--out`: the profile folder, default `brokers/xtb`. Use the folder the app reads: `data/brokers/xtb` when you start
  with `START_AICI.bat`, `brokers/xtb` inside `QUANT_RISK_HOME` if you set it, and the default `brokers/xtb` for a
  manual start without `QUANT_RISK_HOME`.
- `--account-currency`: your account's currency, default EUR.

It writes `instruments.csv` (the previous version is kept in `history/` and the changes are listed in
`CHANGELOG.md`), `profile.toml` (a hand-written `profile.toml` is not overwritten: the new one is
`profile.imported.toml`) and `import_report.txt` (every row it could not read). `brokers.check` writes `CHECK.md`:
counts, missing fields, document ages, unusual swaps. For another broker, see [importator.md](importator.md)
(Romanian): a CSV or Excel table with a mapping file.

## Building your own preset

The pilot's preset was produced by a private builder (with a second PDF engine and visual checks); it is not
published. By hand, from a validated import:

1. Import your documents (the wizard or the command line above) and read `import_report.txt` and `CHECK.md`.
2. Create `brokers/adapters/<name>/preset_ro/` next to the code and copy `profile.toml` and `instruments.csv` from
   your import. Do not copy `platform.toml` (your account), `source/` (the PDFs) or `history/`.
3. In `profile.toml`, check that every `[[documents]]` entry has its dates and add, if known, `source_url`, `entity`,
   `client_category`, `extracted_on`; keep `document` on every rule and `source` on every row, and keep the document
   keys described above so that the dates show correctly. Leave `[leverage] cfd` and `closeout_level` out: users
   confirm them in `platform.toml`, and the same value in both files stops the loading.
4. Optionally add `margin_pct` (and the printed `leverage`) to CFD rows, a `margins` document and `margins` in their
   `source`.
5. Write `preset.toml`: `[preset]` with `effective_from` = the newest `valid_from`, `[age]`, and `[margins]` with the
   real `covered` count.
6. To see the preset alone, move the `profile.toml` and `instruments.csv` of your import aside and restart the app:
   the "Origin" column then shows `preset` with the document dates. `QUANT_RISK_PRESETS=off` shows the program
   without it.
7. Keep it local. `brokers/adapters/` is tracked by git in this repository, so list your preset folder in
   `.git/info/exclude`, and check the broker's terms before you publish or send it.

Each new version of the broker's documents means a new import and a new copy: the preset never updates itself.
