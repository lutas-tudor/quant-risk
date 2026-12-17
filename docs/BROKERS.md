# Brokers

quant-risk computes the net result of a setup from a **broker profile**: the spread, the commission, the CFD financing
(swap), the currency conversion, taxes and duties, the leverage and the margin levels. The profile is a set of files
on your computer (`data/brokers/<name>/` when the app is started with `START_AICI.bat`, `brokers/<name>/` next to the
code otherwise; both ignored by git); nothing is sent anywhere.

> **No affiliation.** This project is not affiliated with, endorsed by or sponsored by XTB or any other broker. "XTB",
> "xStation" and the names of other brokers and platforms are trademarks of their owners; they are used here only to
> say which document formats the program can read.

## Ways to set up a profile

| Way | What you do | What the repository contains |
|---|---|---|
| **Quick start** (the first screen) | choose your account currency; enter the costs in Settings → Costs per instrument type or on the "Analysis" page | the code; the neutral profile is created on your computer with only your account currency |
| **XTB documents** (compatibility) | download the XTB PDFs from your own account (fees and commissions, instrument specifications, swap tables) and drop them into the wizard, or run `python -m brokers.importers.xtb_pdf` | only the import adapter (`brokers/importers/xtb_pdf.py`) and empty label files (`brokers/adapters/xtb/labels.toml`) |
| **Another broker** | answer the wizard's questions, or convert the broker's own CSV / Excel table with `python -m brokers.importers.generic_csv` ([importator.md](importator.md), Romanian) | the template (`brokers/_template/`), an invented example (`brokers/example/`, `samples/other_broker/`) |
| **Demo only** | nothing | the synthetic demo data (`samples/DEMO.DE.csv`) |

Each field that needs a value from your account or platform has a **"Where do I find this?"** note in the app, with
what the report does when you leave it empty: a value the program does not know is marked in the report (for
example "generic default — check with your broker" for the margin levels), never invented.

## XTB: what the import adapter does

- It reads the PDF documents that **you** have on your computer; it recognises them by their content, not by their
  file name, and says which figures become optimistic when a document is missing.
- It writes the profile (`profile.toml`, `instruments.csv`) into your data folder. The documents stay where you keep
  them; the program never downloads them and never uploads them.
- The repository contains **no XTB documents, no tables and no values** taken from them (commissions, margins,
  swaps, withholding taxes, thresholds). A check in the maintainer's export tool compares the public version with
  those documents (the values of each row, the fee rules, the document dates) and refuses it when it finds one;
  values written out in words or shown in images are checked by reading.
- The statutory taxes that appear in the examples and tests (the French and Italian financial transaction taxes,
  the UK stamp duty and PTM levy, the US and Swiss withholding rates) and the regulatory limits (the leverage caps
  and the 50% margin close-out level) are public law, not values of a broker.
- Values that no document states (for example the leverage of your account and the margin levels of your platform)
  are confirmed by you, from your own account, in the wizard; until then the report uses a generic default and says
  so.
- The tests of the adapter use invented mini-documents with the same structure (the sentences the parser looks for),
  not real documents.

Documents and their formats change. If an import fails or a figure looks wrong, open an issue with the import report
(`import_report.txt`) **after removing any personal data**, never with the PDF itself.

## Adding a broker

The profile format (the files, the fields, the layers manual > platform > import > preset) is described in
[PRESET_SCHEMA.md](PRESET_SCHEMA.md), with an invented example in [examples/preset_example/](examples/preset_example/).
The code that reads it is `broker.py`; how a new broker fits in: [ARCHITECTURE.md](ARCHITECTURE.md).
