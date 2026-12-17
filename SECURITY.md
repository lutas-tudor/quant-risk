# Security and privacy

## What the program does with your data

- Everything is computed on your computer. The program's own network requests are:
  - price, dividend and exchange-rate downloads from Yahoo Finance through the `yfinance` library (the request
    contains the symbol you analyse), and a plain connection check to the same host when a download fails;
  - at installation (`START_AICI.bat`): the download of Python 3.12 (only if it is missing) and of the pinned packages
    from `requirements-lock.txt`, through uv;
  - `START_AICI.bat --doctor`: one HEAD request each to PyPI, the Python download host, GitHub and Yahoo Finance, to
    say which of them answers.
- No telemetry and no account. Streamlit's usage statistics are turned off (`.streamlit/config.toml`, and the flags
  of the launcher), and the app listens on `localhost` only. The prompt for an AI assistant is only copied to your
  clipboard (or written to a local file when there is no clipboard); the program never sends it anywhere and never
  calls an AI model.
- Your broker profile, account confirmations, watch list, journal, reports and logs stay in your data folder (`data/`
  next to the code, or the folder in `QUANT_RISK_HOME`). They are ignored by git.

## Reporting a vulnerability

If you find a security problem (for example a way for a report, a prompt, a log or the feedback pack to leak a path,
a name, an amount or an account value; a dependency with a known vulnerability; anything that makes the program send
data you did not expect):

1. **Report it privately, through GitHub:** the repository's **Security** tab → **Report a vulnerability** (GitHub's
   private vulnerability reporting). There is no e-mail address for this project. Do not open a public issue with the
   details; if the form is not available, open an issue that says only that you found a security problem, without
   details, and wait for a reply.
2. **Do not include personal data.** No account numbers, balances, positions, amounts, broker statements or PDFs,
   file paths from your computer, user names or screenshots of your trading platform. Describe the problem with
   invented values; the tests of this repository use names such as "Ion Popescu" and a capital of 10,000.
3. Say which version you use (the "About and limits" page, or `version.py`) and how to reproduce the problem.

The feedback pack (`tools/review_pack.py`) replaces amounts, prices and other values, paths, e-mail addresses and
symbols with placeholders, but this repository has no channel for it: never paste it into an issue. Describe what
you did in your own words, without the feedback pack.

## Supported versions

| Version | Fixes |
|---|---|
| the latest release (0.9.5) and the default branch | yes |
| older versions | no |

This is a personal project maintained in spare time: reports are handled on a **best-effort** basis, without a
guaranteed response time.
