# Contributing

Thank you for taking the time. quant-risk is a **personal project maintained in spare time**: issues and pull requests
are welcome, but a review or an answer can take a while, and some proposals will be declined to keep the project
small. For anything larger than a small fix, open an issue first and describe the problem and the change you have in
mind.

**Never attach personal data** to an issue, a pull request, a log or a test: no account values, balances, positions,
amounts, broker statements or PDFs, paths from your computer, user names or screenshots of your platform. Use
invented values (the tests use names such as "Ion Popescu" and amounts such as 10,000).

To report a problem, open an issue and describe what you did, without the feedback pack: this repository has no
channel for it.

## Running the tests

```bash
uv venv .venv --python 3.12
uv pip install -r requirements-dev.txt                                        # pinned versions
.venv/bin/python -m pytest -m "not slow" --skip-medium -q                     # the fast suite
.venv/bin/python -m ruff check .                                              # the linter (pyproject.toml)
.venv/bin/python -m pyflakes *.py tests brokers tools validation              # as in CI
.venv/bin/python tools/leak_scan.py . --quiet --no-history-terms --public-strings   # no personal data
```

On Windows replace `.venv/bin/python` with `.venv\Scripts\python`. On a recent laptop the fast suite takes about 30
minutes and the full suite (`pytest -q`) about 75 minutes; the CI runs the fast suite.
The tests never use the network and never write to your `data/` folder; a test that needs a file which is not in the
repository must skip with a clear reason.

Four golden-value test cases of the GJR-GARCH model are exact only on the computer where their values were produced
(the model's estimate depends on the processor's last digits). On Windows outside a CI they run with a tolerance of
1e-12; on other systems and in a CI they are skipped (`pytest -rs` shows the reason). If they fail on your machine
without any change of yours, run the suite with `QUANT_RISK_EXACT_GARCH=0` (they are skipped);
`QUANT_RISK_EXACT_GARCH=1` runs them anywhere.

## Style

- **Every change comes with tests.** Modular, type-hinted, documented code; no placeholders.
- **No paid API and no call to an AI model** from the code; the computation stays local.
- **Displayed text lives in `locales/ro.json` and `locales/en.json`** (`i18n.t("key", ...)`), never as a literal in
  the code; both catalogs have the same keys and parameters (a test checks).
- **Numbers do not change silently:** a change to a simulated distribution increments `simulation.MODEL_VERSION`.
- The existing comments and docstrings are in Romanian; new code may use English, one language per module.

## Pull requests

- One topic per pull request, with what changes for the user and how you tested it.
- The fast suite, ruff and pyflakes pass (the CI runs them on Windows; Linux is an experimental job).
- New user-facing text in both languages; if you are not a native speaker of one of them, say so.
- By contributing you agree that your contribution is licensed under the MIT licence of the project.

See also [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) and [SECURITY.md](SECURITY.md).
