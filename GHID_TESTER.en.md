# Tester guide — quant_risk Beta 0.9.5

> **Not financial advice.** The program shows statistical scenarios from past prices. It makes no recommendations.
> Română: [GHID_TESTER.md](GHID_TESTER.md). This guide describes the Windows release package; from a git clone see [README.md](README.md).

## 1. Start: a single double-click

1. **Unzip** `quant_risk_beta_0.9.5_pilot.zip`: right-click the file → **“Extract All...”**. Do not start anything
   straight from the archive. A good place: Downloads or `C:\quant_risk`. Avoid “Program Files” and OneDrive folders.
   Optionally, check the checksum: `certutil -hashfile quant_risk_beta_0.9.5_pilot.zip SHA256` (it must match the
   `.sha256` file you received with the archive).
2. Open the extracted folder and **double-click `START_AICI.bat`** (“start here”; next to it there is only
   `CITESTE_ma.txt`, “read me”, in Romanian and English).
3. If “Windows protected your PC” appears (SmartScreen), press **“More info” → “Run anyway”**. The program is not
   digitally signed, which is why the message appears.
4. **The first time, wait 2–10 minutes** (about 2 minutes on a fast connection). The program downloads Python 3.12 (if
   missing, about 21 MB) and the packages (about 155 MB), in `%LOCALAPPDATA%\qr` (a short path; your data stays in `data`), without admin rights. The black window shows
   the progress, in Romanian and English until you choose the language. Later starts take a few seconds.
5. A page opens in the browser (`localhost`, on your computer; **the first opening can take about a minute**). **Keep
   the black window open** while you work. Tested by the author on Windows 10 and 11; not verified yet: a company
   antivirus or proxy, SmartScreen on a zip from the internet and an active Smart App Control.

## 2. The language, then the wizard (5 minutes)

- **Language**, then **Quick start** (no broker data included): the account currency (**for now, real calculations
  work only with an EUR account; in other currencies you can run the demo**), the capital (optional) and “Quick start
  → first analysis”. The currency of your trading account, not of the shares you analyze. Shares in USD, GBP, CHF
  are converted automatically. You enter the costs (spread, swap, commission) in Settings → Costs per instrument
  type or on “Analysis”; the margin levels (CFDs only) have default values, marked “generic default — check with
  your broker”. **First analysis:** the price now is next to the entry; “At market” (the default) or “Limit order”;
  long positions only. **Full setup** (XTB with your PDFs, another broker, demo only): the button under “Quick
  start” or Settings → Broker; a received profile (.zip) too.
  The shortcut: Settings → Shortcuts. Under each account value: **“Where do I find this?”**.

## 3. How long an analysis takes and how to stop it

- **“fast”:** about 40 seconds, a rough estimate (the first option). The first analysis of a symbol takes 1–2 minutes
  (the price history is downloaded first). **“precise”:** 2–3 minutes, for decisions. **The demo:** about 10 seconds.
- **“In plain words”** (with a chart), **“Simple / Detailed”**; in the header, **“Amounts shown in”**: EUR or the share's.
- **P(target before stop)** is a geometric reference: at zero drift it depends almost only on where you put the
  target and the stop; the historical test (M9) did not find that it separates good setups from bad ones; in the test
  every setup had the same geometry (stop 1.5 ATR, target 3 ATR), so the figure varied little, and the test says
  nothing about setups with different geometries (details in “About and limits”). The “±” is only the Monte Carlo error.
- The analysis runs in the background (other tabs and buttons stay usable); **“Cancel”** (at the top) stops it. After
  a reload (F5) during an analysis it continues and the report is saved to disk, but the page no longer follows it.

Started from `START_AICI.bat`, the program stops when you **close the black command window** (or Ctrl+C); from the
“quant_risk” shortcut, it runs in its own window and stops when you **close that window**. Your data stays in `data`.

## 4. Three tests with your own stocks

1. **A real setup.** In List, add a symbol you follow (e.g. `SAP.DE`, `AAPL.US`): the price now appears next to the
   entry; choose “At market” or “Limit order”, then the target and the stop. An entry more than 1% away from the price
   now is not refused: the app asks how to analyse it. Then, in Analysis, press “Analyse the chosen item”. Does “In
   plain words” match the figures? What is unclear?
2. **The comparison with your broker's platform.** For the same instrument, compare the spread, the swap (for CFDs)
   and the commission with the platform (you can enter its Bid / Ask on the “Analysis” page). Note any difference.
3. **A wrong input, on purpose.** For example: a stop above the entry, a target below the entry, capital 0 or a symbol
   that does not exist. Did you get a clear message that says what to do? Did you see any technical error text?

## 5. When something does not work

- **Read the message in the black window.** Usually: check the internet, run `START_AICI.bat` again; downloads are kept.
- **Checking the computer:** in the folder with `START_AICI.bat`, click the address bar, type `cmd`, press Enter, then
  run `START_AICI.bat --doctor`; in an issue you can copy lines from `doctor.txt` (no name, no paths).
- **Smart App Control (Windows 11)** may block the unsigned Python packages: `doctor.txt` says if it is on and what to do.
- **The installation log:** `data\logs\install.log`.
- **A new version:** unzip it next to the old one. The wizard offers “Use the data from the previous version” and copies
  it only with your confirmation.

## 6. What to report

- For each problem, fill in the A–H template (in the “Feedback” tab, or **`SABLON_FEEDBACK.md`** in the `program`
  folder, which has an English part). No amounts, no account data.
- In the public repository, for a problem **open an issue** (**GitHub → quant-risk → Issues**) and describe what you did, without
  the feedback pack (the “Feedback” tab does not generate it): an issue is a public place, so no amounts or
  account data.
- Any “traceback” or blank page is a serious problem: say exactly what you clicked before.
- Wording in English that sounds unnatural is welcome feedback too (see `docs/de_verificat_en.md`).
