# Third-party software

quant-risk itself is MIT-licensed (see [LICENSE](../LICENSE)). It depends on the packages below, each under its
own licence; none of them is included in this repository: they are installed from PyPI with the pinned
versions of `requirements-lock.txt` (the program) and `requirements-dev.txt` (the tests). The licence and the
project address are read from the installed package metadata by `tools/third_party_licenses.py` (regenerate
this file after changing the requirements; `--check` compares).

## Direct dependencies (used by the program)

| Package | Version | Licence (from the package metadata) | Project |
|---|---|---|---|
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | https://github.com/numpy/numpy |
| pandas | 3.0.6 | BSD License | https://github.com/pandas-dev/pandas |
| quantstats | 0.0.86 | Apache-2.0 | https://github.com/ranaroussi/quantstats |
| pyperclip | 1.11.0 | BSD License | https://github.com/asweigart/pyperclip |
| pyarrow | 26.0.0 | Apache-2.0 | https://github.com/apache/arrow |
| yfinance | 1.7.0 | Apache Software License | https://github.com/ranaroussi/yfinance |
| lightweight-charts | 2.1 | MIT | https://github.com/louisnw01/lightweight-charts-python |
| arch | 8.0.0 | NCSA | https://github.com/bashtage/arch |
| matplotlib | 3.11.2 | Python Software Foundation License | https://github.com/matplotlib/matplotlib |
| pdfplumber | 0.11.10 | MIT License | https://github.com/jsvine/pdfplumber |
| openpyxl | 3.1.5 | MIT License | https://foss.heptapod.net/openpyxl/openpyxl |
| streamlit | 1.66.0 | Apache-2.0 | https://github.com/streamlit/streamlit |
| certifi | 2026.7.22 | Mozilla Public License 2.0 (MPL 2.0) | https://github.com/certifi/python-certifi |

## Development tools (tests and static checks)

| Package | Version | Licence (from the package metadata) | Project |
|---|---|---|---|
| psutil | 7.1.3 | BSD-3-Clause | https://github.com/giampaolo/psutil |
| pyflakes | 4.0.3 | MIT License | https://github.com/PyCQA/pyflakes |
| pytest | 9.1.1 | MIT | https://github.com/pytest-dev/pytest |
| ruff | 0.17.4 | MIT | https://github.com/astral-sh/ruff |

## Copyleft

No package is under a GPL, LGPL or AGPL licence.

Weak (file-level) copyleft: certifi 2026.7.22 (Mozilla Public License 2.0 (MPL 2.0)). The obligations of such a licence concern the files of that package (for example, a modified copy of them must stay under the same licence); quant-risk installs it from PyPI and uses it as a library, and this repository neither includes nor modifies its files (at run time `certs.py` may copy certifi's certificate bundle, unchanged, to a folder with an ASCII-only path).

## Every pinned package

The direct dependencies, the development tools and everything they bring with them (the exact list of
`requirements-lock.txt` and `requirements-dev.txt`).

| Package | Version | Licence | Used as | Note |
|---|---|---|---|---|
| altair | 6.3.0 | BSD License | dependency of a package above |  |
| anyio | 4.15.1 | MIT | dependency of a package above |  |
| arch | 8.0.0 | NCSA | direct |  |
| attrs | 26.1.0 | MIT | dependency of a package above |  |
| beautifulsoup4 | 4.15.0 | MIT License | dependency of a package above |  |
| bottle | 0.13.4 | MIT License | dependency of a package above |  |
| certifi | 2026.7.22 | Mozilla Public License 2.0 (MPL 2.0) | direct | weak copyleft (file-level) |
| cffi | 2.1.1 | MIT-0 | dependency of a package above |  |
| charset-normalizer | 3.5.2 | MIT | dependency of a package above |  |
| click | 8.5.0 | BSD-3-Clause | dependency of a package above |  |
| clr_loader | 0.3.1 | MIT (from the licence file) | dependency of a package above |  |
| colorama | 0.4.6 | BSD License | development |  |
| contourpy | 1.4.0 | BSD-3-Clause | dependency of a package above |  |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | dependency of a package above |  |
| curl_cffi | 0.16.3 | MIT | dependency of a package above |  |
| cycler | 0.12.1 | BSD License | dependency of a package above |  |
| et_xmlfile | 2.0.0 | MIT License | dependency of a package above |  |
| fonttools | 4.67.0 | MIT | dependency of a package above |  |
| formulaic | 1.2.2 | MIT | dependency of a package above |  |
| h11 | 0.16.0 | MIT License | dependency of a package above |  |
| idna | 3.20 | BSD-3-Clause | dependency of a package above |  |
| iniconfig | 2.3.1 | MIT | development |  |
| interface_meta | 2.0.1 | MIT | dependency of a package above |  |
| itsdangerous | 2.2.0 | BSD License | dependency of a package above |  |
| Jinja2 | 3.1.6 | BSD License | dependency of a package above |  |
| jsonschema | 4.26.0 | MIT | dependency of a package above |  |
| jsonschema-specifications | 2025.9.1 | MIT | dependency of a package above |  |
| kiwisolver | 1.5.1 | BSD License | dependency of a package above |  |
| lightweight-charts | 2.1 | MIT | direct |  |
| lxml | 6.1.3 | BSD-3-Clause | dependency of a package above |  |
| MarkupSafe | 3.0.4 | BSD-3-Clause | dependency of a package above |  |
| matplotlib | 3.11.2 | Python Software Foundation License | direct |  |
| multitasking | 0.0.13 | Apache Software License | dependency of a package above |  |
| narwhals | 2.27.1 | MIT | dependency of a package above |  |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | direct |  |
| openpyxl | 3.1.5 | MIT License | direct |  |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | dependency of a package above |  |
| pandas | 3.0.6 | BSD License | direct |  |
| patsy | 1.0.3 | BSD License | dependency of a package above |  |
| pdfminer.six | 20260107 | MIT | dependency of a package above |  |
| pdfplumber | 0.11.10 | MIT License | direct |  |
| peewee | 4.5.3 | MIT (from the licence file) | dependency of a package above |  |
| pillow | 12.3.0 | MIT-CMU | dependency of a package above |  |
| platformdirs | 4.13.0 | MIT | dependency of a package above |  |
| pluggy | 1.7.0 | MIT License | development |  |
| protobuf | 7.36.2 | 3-Clause BSD License | dependency of a package above |  |
| proxy_tools | 0.1.0 | MIT License | dependency of a package above |  |
| psutil | 7.1.3 | BSD-3-Clause | development |  |
| pyarrow | 26.0.0 | Apache-2.0 | direct |  |
| pycparser | 3.11 | BSD-3-Clause | dependency of a package above |  |
| pydeck | 0.9.3 | Apache License 2.0 | dependency of a package above |  |
| pyflakes | 4.0.3 | MIT License | development |  |
| Pygments | 2.21.0 | BSD-2-Clause | development |  |
| pyparsing | 3.3.3 | MIT | dependency of a package above |  |
| pypdfium2 | 5.14.0 | BSD-3-Clause, Apache-2.0, dependency licenses | dependency of a package above |  |
| pyperclip | 1.11.0 | BSD License | direct |  |
| pytest | 9.1.1 | MIT | development |  |
| python-dateutil | 2.9.0.post0 | BSD License; Apache Software License | dependency of a package above |  |
| python-multipart | 0.0.32 | Apache-2.0 | dependency of a package above |  |
| pythonnet | 3.2.1 | MIT | dependency of a package above |  |
| pytz | 2026.5 | MIT License | dependency of a package above |  |
| pywebview | 6.2.1 | BSD License | dependency of a package above |  |
| quantstats | 0.0.86 | Apache-2.0 | direct |  |
| referencing | 0.37.0 | MIT | dependency of a package above |  |
| requests | 2.34.2 | Apache Software License | dependency of a package above |  |
| rpds-py | 2026.9.1 | MIT | dependency of a package above |  |
| ruff | 0.17.4 | MIT | development |  |
| scipy | 1.18.1 | BSD License | dependency of a package above |  |
| seaborn | 0.13.2 | BSD License | dependency of a package above |  |
| six | 1.17.0 | MIT License | dependency of a package above |  |
| soupsieve | 3.0.3 | MIT | dependency of a package above |  |
| starlette | 1.8.0 | BSD-3-Clause | dependency of a package above |  |
| statsmodels | 0.15.0 | BSD-3-Clause | dependency of a package above |  |
| streamlit | 1.66.0 | Apache-2.0 | direct |  |
| tabulate | 0.10.0 | MIT | dependency of a package above |  |
| typing_extensions | 4.16.0 | PSF-2.0 | dependency of a package above |  |
| tzdata | 2026.5 | Apache-2.0 | dependency of a package above |  |
| urllib3 | 2.8.0 | MIT | dependency of a package above |  |
| uvicorn | 0.54.0 | BSD-3-Clause | dependency of a package above |  |
| watchdog | 6.0.0 | Apache Software License | dependency of a package above |  |
| websockets | 17.2 | BSD-3-Clause | dependency of a package above |  |
| wrapt | 2.5.1 | BSD-2-Clause | dependency of a package above |  |
| yfinance | 1.7.0 | Apache Software License | direct |  |

## Bundled in the Windows release package only

The Windows release package built by `tools/make_dist.py` contains `uv.exe` (Astral), at the version pinned in
`tools/uv_pin.toml`, together with its licence files (Apache-2.0 and MIT), downloaded and verified by SHA-256.
The repository itself does not contain it.

## Data

- **Market data:** none in the repository. Prices, dividends and exchange rates are downloaded at run time from
  Yahoo Finance through `yfinance`, kept in your local cache (`data/cache`, ignored by git) and never
  redistributed. They are for your personal use and subject to the terms of the source; check them for your use.
- **Demo data:** `samples/DEMO.DE.csv` is a synthetic series (generated prices, a constant volume, rows on every
  weekday including the days when exchanges are closed); it is not taken from any market data source.
- **Validation results** (`validation/out/`): aggregated statistics (probabilities, coverage rates, counts)
  computed by the author from downloaded prices; no prices are included.
