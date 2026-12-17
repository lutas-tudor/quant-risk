# An invented broker preset (example)

**Every value in this folder is invented.** It describes a fictitious broker called `exemplu`, with six fictitious
instruments whose symbols all start with `EXEMPLU`. It is not a real broker, the instruments are not real listings,
and none of the costs, swaps, margins, dates or document titles come from any broker's documents. Do not use it for
any decision.

The folder shows the file format described in [PRESET_SCHEMA.md](../../PRESET_SCHEMA.md):

- `profile.toml`: the rules. Commissions with a monthly allowance, the conversion fee, the swap convention, the six
  source documents, a local tax matched by symbol suffix and a dividend withholding rule for share CFDs.
- `instruments.csv`: six rows. A share CFD, an ETF CFD without a margin in the table, a close-only share CFD with a
  100% margin, a share CFD quoted in USD, an index CFD with a printed leverage and a real share.
- `preset.toml`: the manifest. Entity, document dates, age thresholds, margin coverage.
- `margins.csv`: the margin table as transcribed (informative; the program does not read it).
- `cfd_specs.csv`: the full specifications of the index CFD (informative; the program does not read it).

CSV files cannot carry a comment line (the loader would read it as the header or as a data row), so in
`instruments.csv` the `description` and `notes` columns say EXAMPLE on every row; `notes` is also shown as a warning
whenever an instrument of the table is analysed.

## How it is used

The test `tests/test_preset_example.py` copies this folder into a temporary adapters folder as
`<adapters>/exemplu/preset_ro/`, loads it the same way the program loads a bundled preset, and checks that the
instruments resolve to the invented values, with the origin "preset" and the date of their document.

Nothing in the app sees this folder where it is. To look at it in the app, copy it to
`brokers/adapters/exemplu/preset_ro/` next to the code and restart the app: the profile `exemplu` then appears in
Settings → Broker. Delete that copy afterwards; the instruments have no price history, so no real analysis can use
them.
