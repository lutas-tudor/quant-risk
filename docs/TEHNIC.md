# quant_risk — documentația tehnică (toate modulele și opțiunile)

Sistem local de analiză cantitativă și management al riscului (swing / 1–3 ani).
Python rulează matematica local; promptul rezultat ajunge în clipboard, iar interpretarea o faci în Claude/Gemini.

## Structură
- `data_manager.py` — date OHLCV (yfinance / CSV), curățare, cache Parquet „Download Once, Slice Forever"
- `risk_engine.py` — metrici de risc (VaR / CVaR empirice, pe aceeași probă; restul prin quantstats) + Monte Carlo GBM
- `prompt_generator.py` — formatează cifrele într-un prompt și îl copiază cu `pyperclip`
- `controller.py` — logica aplicației (click → analiză → prompt), fără GUI
- `main.py` — grafic lightweight-charts + linie de comandă
- `simulation.py`, `sizing.py`, `report_builder.py`, `pipeline.py` — simulări multi-model, dimensionare, raport HTML
- `analyze.py` — raport HTML complet pentru un simbol
- `scan.py` — clasare pe o listă de simboluri (CSV exportat din TradingView sau `--symbols`)
- `journal.py` — jurnalul analizelor și verificarea calibrării probabilităților față de realitate
- `instrument.py` — costuri și mecanica poziției pentru CFD, acțiuni reale și ETF-uri
- `history_replay.py` — același setup (țintă/stop/orizont) rejucat pe istoricul real, comparat cu simularea
- `backtest.py` — walk-forward pe istoric: cât de calibrate sunt probabilitățile simulate
- `backtest_universe.py` — universuri predefinite de simboluri europene pe categorii, pentru backtest
- `drift_compare.py` — compararea derivelor (zero / rata fără risc / istorică) pe backtest
- `sensitivity.py` — cât depind cifrele unei analize de ipoteza de derivă (zero / rata fără risc / moderat)
- `expectancy.py` — valoarea așteptată netă per tranzacție și pragul de echilibru al țintei/stopului
- `breakeven_drift.py` — ce creștere anuală medie a prețului face valoarea așteptată netă zero
- `level_context.py` — țintă/stop față de volatilitate (σ pe orizont, mișcarea zilnică tipică)
- `level_modes.py` — ținta/stopul verificate intraday vs doar pe închideri, una lângă alta (simulare și istoric)
- `broker.py` + `brokers/` — profile de broker în fișiere (costuri, swap-uri, taxe) și importatorii lor
- `levels_text.py` — textul unic despre metoda de verificare a țintei/stopului (pe închideri / intraday)
- `cost_checks.py` — spread-ul față de minimul brokerului, cu sensibilitatea „la minim” pe aceleași traiectorii
- `vol_check.py` — volatilitatea recentă față de cea din calibrare (avertisment + sensibilitate doar-GBM)
- `shares_compare.py` — același setup ca CFD, executat ca acțiuni reale (comparația costurilor)
- `currency.py` — moneda de cotare din sufixul simbolului (fără curs valutar)
- `fx.py` — cursul pentru sumele în EUR la instrumentele cotate în altă monedă (curs spot fix, fără riscul valutar)
- `app.py` (interfața locală Streamlit), `services.py` (logica ei), `store.py` (lista de urmărire în SQLite)
- `tests/` — teste fără rețea și fără GUI

## Rulare
Comenzile `python …` din acest document sunt scrise pentru clona git, cu mediul activat (vezi „Pornire în VS Code”). În
pachetul instalat cu `START_AICI.bat`, din folderul `program`, scrie `.\run_python.bat` în loc de `python` (de exemplu
`.\run_python.bat analyze.py SAP.DE …`, `.\run_python.bat -m brokers.check xtb`), iar profilele de broker sunt în
`..\data\brokers\…`. Secțiunile „Teste”, „Pornire în VS Code” și uneltele din `tools/` folosite doar la dezvoltare sunt
pentru clonă: fișierele lor nu sunt în pachet.

```powershell
python main.py AAPL.US                    # grafic: click pe lumânare → prompt în clipboard
python main.py SAP.DE --lookback 126      # fereastră de 126 bare la click
python main.py AAPL.US --headless --no-clipboard   # fără grafic: afișează promptul și îl salvează (last_prompt.txt)
python main.py AAPL.US --confidence 0.99  # VaR / CVaR la 99% (implicit 95%, ca restul programului)
python analyze.py AAPL.US --entry 230 --target 280 --stop 205 --capital 10000 --open   # raport HTML cu simulări pe orizonturi
python main.py AAPL.US --notes "intrare 210, teză: rezultate Q4"   # context adăugat în prompt
python main.py --help
```
În grafic:
- mod **Candle**: click pe o lumânare → analizează ultimele N bare (meniul *Lookback*) până la ea;
- mod **Interval**: click pe început, apoi pe sfârșit;
- **Reset** anulează selecția; caseta de căutare (simbol + Enter) schimbă instrumentul.

VaR / CVaR din grafic și din promptul lui sunt la 95% (misiunea 38). La 99% (`--confidence 0.99`) coada are 1–8
observații la ferestrele oferite, deci CVaR-ul e marcat „nesigur”.

Graficul afișează prețuri **ajustate** (dividende/splituri), ca să coincidă cu cifrele din prompt;
pot diferi de cotațiile brute din broker.

## Interfața locală (`app.py`)
O singură dată, în mediul virtual: `.venv\Scripts\python -m pip install -r requirements.txt` (adaugă streamlit).
Apoi dublu-click pe `run_app.bat` (sau `.venv\Scripts\python -m streamlit run app.py`); se deschide în browser,
pe `localhost`. Nimic nu pleacă din calculator (statisticile Streamlit sunt dezactivate în `.streamlit/config.toml`).

- **Listă** — adaugi simboluri (`SAP.DE`, `ASML.AS`, `EUNL.DE` sau stil TradingView `XETR:SAP`), tipul instrumentului
  (CFD / acțiuni / ETF), intrare / țintă / stop opționale, teza și starea (`acum` = de analizat acum, `urmărire`,
  `arhivat`). Tabelul se editează direct („Salvează modificările din tabel”); arată ultimul preț din cache, vârsta
  datelor și distanța până la intrare / țintă / stop. Ștergerea cere confirmare. Un simbol intră în listă doar dacă
  are date (cache sau o descărcare de test); altfel „instrument negăsit: X” cu formatele acceptate (SAP.DE, MC.PA,
  VOD.L, AAPL; stil XTB MC.FR, VOD.UK; TradingView XETR:SAP). „Curăță lista: elemente fără date” găsește elementele
  vechi fără date și le șterge doar după confirmare.
- **Analiză** — rulează analiza completă (simulări, costuri, rejucare istorică, jurnal) pe elementul ales sau pe toate
  cele „acum”: P(pierdere), P(țintă înainte de stop), MDD P5, volatilitate, break-even după costuri, apoi raportul HTML
  în pagină; „Copiază promptul” (clipboard, cu text de rezervă), „Deschide în browser”, descărcare.
- **Comparare** — aceeași logică ca `scan.py` pe elementele alese, cu sortare; reținerea pe dividend din profil, valorile
  scrise în „Analiză” pentru element și metoda nivelurilor din Setări se aplică și aici (misiunea 37).
- **Istoric** — rulările anterioare ale elementelor analizate cu succes, evoluția cifrelor cheie și rapoartele lor.
- **Calibrare** — evaluarea jurnalului (analize reale) și a backtestului, cu explicații dacă nu există încă date;
  compararea derivelor, cu selectoare pentru derivă, categorie și orizont.
- **Setări** — costurile per tip de instrument (scrise în `instrument.toml`, cu confirmare înainte de suprascriere),
  parametrii simulării, capitalul, riscul la stop, directorul rapoartelor.

Lista și istoricul stau în `data/watchlist.sqlite`. Alte directoare (ex. pentru încercări):
`run_app.bat --server.port 8502 -- --data-dir D:\test\data --reports-dir D:\test\rapoarte --instrument-config D:\test\instrument.toml`.

`run_app.bat` verifică întâi dacă portul (8501, `[server] port` din `.streamlit/config.toml` sau `--server.port N`)
e deja ocupat (`tools/app_port.py`): dacă da, aplicația rulează deja — scrie adresa de deschis în browser și NU
pornește al doilea server.

**Fereastra de aplicație și scurtăturile (misiunea 25).** Setări → Scurtături (doar pe Windows, doar pornit din
pachet) scrie `quant_risk.lnk` pe Desktop și în meniul Start (`shortcuts.py`, interfața Unicode `IShellLinkW` prin
ctypes; WScript.Shell refuză „ș / ț / ă”). Ținta: `pythonw.exe` din mediul ales de `envplace` (`%LOCALAPPDATA%\qr\<id>\venv`, rezerva `program\.venv`) cu
`"program\tools\launcher.py"`. Liniile de comandă din documente folosesc `program\run_python.bat` (misiunea 40, E6): aceeași
alegere a mediului ca `START_AICI.bat`, fără instalare. Limită a fișierelor `.bat`: din PowerShell, un argument fără spații
care conține „&” sau „^” ajunge la cmd fără ghilimele: „&” taie argumentul, iar „^” dispare din el, de aceea pagina „Calibrare” (comanda cu căile datelor)
spune Command Prompt (cmd). Iconița `assets\quant_risk.ico` (desenată de `tools/make_icon.py`; `--check` compară). Lansatorul: un mutex per
instalare (a doua pornire doar deschide o fereastră); Edge / Chrome găsite în „App Paths” și în folderele standard,
`--app` + profilul `data\browser`; serverul cu `CREATE_NO_WINDOW` (`data\logs\app_server.log`); închiderea ferestrei =
dispare `lockfile` din profil; oprirea = DOAR PID-urile din `data\run\server_pids.json`, reverificate prin handle
(calea, ora de start), niciodată un strămoș (`launcher.stop_plan`, testat pe arbori falși), niciodată după nume,
port, titlul ferestrei sau grupul de consolă. Testele nu pornesc browsere și nu deschid ferestre (sistem fals +
stub-uri).

## Istoricul rulărilor (`out/runs/`)
Raportul din `reports/` rămâne „ultima rulare” pentru simbol și dată, dar fiecare analiză (`analyze.py`, aplicația)
își păstrează și o copie în `out/runs/<AAAALLZZ_HHMMSS>_<simbol>_<hash>/` (`report.html`, `prompt.txt`, `args.json`),
iar `out/runs/index.csv` primește un rând: data, simbolul, hash-ul argumentelor (aceeași configurație → același
hash), prețul de start, modul de intrare, instrumentul, traiectoriile, seed-ul, deriva, orizontul, EV ± eroarea Monte
Carlo, P(țintă înainte de stop) și pragul. Alt director: variabila de mediu `QUANT_RISK_RUNS_DIR`. Un eșec la arhivare
nu oprește analiza.

## Teste
Testele sunt doar în clona git (pachetul pentru testeri nu le conține, misiunea 17). Mediul de dezvoltare: vezi
„Pornire în VS Code” mai jos.
```powershell
.venv\Scripts\python -m pytest                         # suita completă (~75 de minute)
run_fast_tests.bat                                     # -m "not slow" --skip-medium: fără slow și medium (~30 de minute)
.venv\Scripts\python -m pytest -m medium -q             # doar testele „medium” (tests/medium_tests.txt)
```
Markerul `slow` (înregistrat în `pytest.ini`) e pus pe testele care au durat cel puțin 4 s (analize complete, CLI,
aplicația), `medium` pe cele din `tests/medium_tests.txt`; rulează suita completă înainte de un commit. Testele nu
folosesc rețeaua (blocată în `tests/conftest.py`, doar loopback), au ziua fixată (`QUANT_RISK_TODAY`) și o copie a
profilului exemplu ca folder implicit al profilelor de broker.

## Scanare pe listă (`scan.py`)
Scannerul de oportunități rămâne în TradingView: exportă lista (CSV cu coloana „Symbol”) și dă-o lui `scan.py`.
```powershell
python scan.py lista.csv                                         # implicit: 6m,1y, focus 1y, 2000 traiectorii/model
python scan.py --symbols AAPL.US,SAP.DE,KO.US,SPY.US,BTC-USD     # listă directă
python scan.py lista.csv --report-top 3 --open                   # + raport HTML complet pentru primele 3
python scan.py lista.csv --focus 6m --sort cvar --desc            # altă clasare (vezi --help pentru coloane)
python scan.py lista.csv --target-pct 0.25 --stop-pct 0.10 --sort target_first   # cu țintă/stop
```
- `NASDAQ:AAPL` → `AAPL`, `XETR:SAP` → `SAP.DE`, `LSE:VOD` → `VOD.L`, `BINANCE:BTCUSDT` → `BTC-USD`.
  Simbolurile care nu se pot mapa sigur (ex. `TSX:RY`, `BINANCE:BTCEUR`) apar la „Sărite” cu motivul.
- `EURONEXT:` (fără piață) se încearcă pe rând ca `.PA`, `.AS`, `.BR`; se alege prima piață cu istoric suficient
  (`--min-obs`, implicit 60 de randamente), iar alegerea apare în coloana „Note” și în CSV. Dacă niciuna nu merge → „Sărite”.
- Țintă/stop: `--target-pct 0.25 --stop-pct 0.10` = +25% / −10% față de ultimul preț. Coloanele opționale `Target`/`Stop`
  din CSV (prețuri) au prioritate pe rândul lor și se citesc cu scara de preț a instrumentului, ca în analiză: manuală
  (`--price-scale`), altfel din rândul brokerului (0.01 la o acțiune cotată în pence = niveluri în lire; misiunea 38).
  Cu niveluri apar P(țintă), P(stop) și P(țintă înainte de stop) la
  orizontul focus, cu metoda `--levels-mode` (implicit intraday; `close` = doar pe închideri); `--sort target_first`
  sortează descrescător. Fără niveluri, ieșirea e ca înainte.
- Ieșire: `reports/scan_<data_ora>.csv` (fracții: 0.25 = 25%) și `.html` (tabel sortabil la click pe antet).
- Crypto zilnic (`-USD`) folosește automat 365 bare/an; `--periods` suprascrie pentru toate simbolurile.
- Clasarea compară riscul istoric condiționat (volatilitate, cozi), nu e o recomandare de investiții.

## Instrument și costuri (`instrument.py`)
Rezultatele „nete” țin cont de tipul instrumentului și de costurile tale (toate valorile vin de la tine; nimic nu e
presupus despre un broker anume). Procentele sunt fracții: `0.001` = 0,1%.
```powershell
python analyze.py SAP.DE  --entry 201 --target 241 --stop 181 --capital 10000 --instrument shares --spread-pct 0.0005 --commission-pct 0.001 --commission-min 5
python analyze.py EUNL.DE --entry 131 --target 157 --stop 118 --capital 10000 --instrument etf --commission-fixed 2 --ter 0.002
python analyze.py ASML.AS --entry 1464 --target 1757 --stop 1318 --capital 10000 --instrument cfd --leverage 5 --spread-pct 0.001 --financing-rate 0.07
python scan.py lista.csv --instrument cfd --leverage 5 --spread-pct 0.001   # + P(închidere forțată) și finanțare
```
- Tipuri: `shares` (implicit), `etf`, `cfd`. Opțiuni: `--spread-pct` (spread bid–ask complet), `--commission-pct`,
  `--commission-min`, `--commission-fixed` (dacă dai și procent și fix, se aplică maximul), `--fractional`,
  `--price-scale 0.01` (Londra cotează în pence), doar CFD: `--leverage` (implicit 5), `--financing-rate`,
  `--closeout` (implicit 0.5), doar ETF: `--ter` (informativ, TER-ul e deja în preț).
- Sau în `instrument.toml` cu secțiunile `[cfd]`, `[shares]`, `[etf]` (pornește de la `instrument.example.toml`,
  ale cărui valori sunt doar EXEMPLE); linia de comandă are prioritate.
- Raportul și promptul arată break-even-ul după costuri, randamentul net pe capital, ieșirile la țintă/stop (cu metoda
  aleasă: intraday la nivel sau, la un gap, la Open, unde simularea are Open; ori pe închideri cu gap-ul plătit — vezi
  „Ținta și stopul” mai jos), iar la CFD finanțarea
  și P(închidere forțată). Acțiunile și ETF-urile
  nu au levier, finanțare sau închidere forțată. Dividendele sunt incluse prin prețul ajustat; impozitul nu e modelat.
- **Dimensionare executabilă (misiunea 5):** ce plătește contul la intrare nu depășește niciodată capitalul (× plafonul
  `--max-position`). Acțiuni / ETF: valoarea × (1 + jumătatea de spread) + comision + taxe locale (FTT, timbru) +
  conversia pe valoare; CFD: marja + costurile de intrare. Cantitatea se rotunjește în jos la pasul permis (fracțiuni
  doar dacă profilul / `--fractional` le permite). Dacă dimensionarea după risc cere mai mult, cantitatea e limitată și
  avertismentul „Limitat de capital” spune cât cerea, cât încape și riscul efectiv asumat la stop (EUR și % din cont).
  Raportul nu arată cifre pentru o cantitate neexecutabilă: comparația CFD vs acțiuni reale e omisă (cu motivul) când
  aceeași cantitate ca acțiuni n-ar putea fi cumpărată din cont.
- **Acțiuni / ETF fără stop (misiunea 5):** nu mai primesc implicit tot contul. Dă un stop, alocarea ca procent din
  cont (`--allocation-pct 0.25`) sau suma (`--notional 2500`); în aplicație: „Alocare fără stop” (EUR sau %). Fără ele,
  primul avertisment („blochează decizia”) o cere, iar cifrele nete nu se calculează (distribuțiile brute rămân).
  Scanarea fără niveluri folosește tot contul EXEMPLU, plafonat la costuri, doar pentru clasare.
- **CFD fără stop (misiunea 4):** poziția nu se mai dimensionează implicit la expunerea maximă permisă de levier
  (marja = tot capitalul). Fără `--stop`, dă expunerea cu `--notional EUR` sau marja cu `--margin EUR` (expunerea =
  marja × levier; în aplicație: „Expunere fără stop” în pagina „Analiză”). Dacă lipsesc, analiza folosește o expunere
  CONSERVATOARE de 1× capitalul (fără levier) și scrie primul avertisment „Fără stop: …” cu valoarea folosită și
  expunerea maximă la care NU s-a mers — o propunere de calcul, nu o recomandare.
- **Prețurile de marjă:** raportul și promptul dau marja folosită (EUR și % din capital) și prețurile la care equity-ul
  atinge avertizarea de marjă și închiderea forțată (formula exactă cu marja la prețul curent:
  p* = (valoare − (capital − costuri de intrare − swap)) / (cantitate × (1 − nivel / levier))), cu scăderea în % față
  de S0 care le declanșează, fără swap și după un an de swap la preț constant. Un nivel egal cu levierul (100% la levier 1)
  nu depinde de preț: marja cerută scade odată cu equity-ul, deci îl ating costurile (swap, reținere) sau e atins deja la
  intrare; unul peste levier (avertizare 120% la levier 1) e atins la o CREȘTERE sau deja la intrare. Misiunea 40 (E2): un
  prag pe care equity-ul după costurile de intrare nu îl depășește (cu mai mult de `MARGIN_REST` = 0,01% din valoarea poziției) e atins la
  intrare la ORICE levier (`instrument._reached_at_entry`, `closeout_kind` „entry”): fără preț de prag, închiderea în prima
  bară (la începutul ei; cu `--levels-mode close`, la prima închidere), avertizarea numărată de la început și avertismentul `closeout_at_entry` („blochează”,
  `instrument.closeout_at_entry_text`, și în scanare). Închiderea forțată la
  nivel = levier iese
  la începutul pasului (închiderea anterioară, sau Open-ul, unde bara are unul), înaintea unui nivel din aceeași bară, ori,
  cu `--levels-mode close`, la închidere.
- **Închiderea forțată intraday:** cu `--levels-mode intraday` (implicit), pragul de marjă e verificat și între două
  închideri — în simulare prin corecția podului brownian pe prețul p* (uniforme dintr-un flux separat, deci prețurile
  și rezultatele pe închideri nu se schimbă; la bootstrap-ul cu excursii eșantionate, implicit când datele au High/Low,
  pe Low-ul zilei eșantionate), în
  rejucarea istorică prin Low-ul barei (ieșire la p*, sau la Open dacă bara deschide sub el). Stopul sau ținta atinse în
  aceeași bară se numără înaintea ei (în afara nivelului egal cu levierul, mai sus). Cu `--levels-mode close`: numai la închideri, la prețul acelei închideri. Secțiunea „intraday vs pe închideri” arată P(închidere forțată) cu ambele metode. Avertizarea
  de marjă folosește aceeași verificare, deci orice închidere forțată a fost întâi avertizată. Reținerea pe dividend
  scade și ea equity-ul folosit pentru închiderea forțată.

## Conversia valutară (`fx.py`)
Contul e în EUR. La un instrument cotat în altă monedă (`.L` = GBP, `.US` = USD, `.SW` = CHF …), `analyze.py` și
aplicația convertesc SUMELE (capitalul, bugetul de risc, poziția, costurile, marja, valoarea așteptată) în EUR cu un
curs spot FIX; prețurile, nivelurile și simularea rămân în moneda instrumentului.
```powershell
python analyze.py VOD.L --entry 1.22 --target 1.40 --stop 1.13 --price-scale 0.01 --capital 10000 --instrument cfd --broker xtb  # curs din Yahoo
python analyze.py VOD.L --entry 1.22 --target 1.40 --stop 1.13 --price-scale 0.01 --capital 10000 --instrument cfd --broker xtb --fx-rate 1.15  # cursul tău
```
- Cursul: `--fx-rate` (câți EUR valorează 1 unitate din moneda instrumentului; are prioritate) sau ultima închidere
  Yahoo a perechii (`GBPEUR=X`, `USDEUR=X` …), din cache-ul de date ca orice simbol (descărcată la prima folosire,
  apoi actualizată; dacă actualizarea eșuează, sursa spune că e ultima valoare din cache). Fără curs (fără rețea și
  fără cache) analiza se oprește cu un mesaj clar — nu se presupune un curs. `--fx-rate 1` = calculul vechi
  „1 unitate = 1 EUR”.
- Dimensionarea după risc e în EUR: riscul la stop rămâne `--risk` × capitalul în EUR, deci se schimbă cantitatea
  (ex. VOD.L la 1 GBP = 1,19 EUR: ~932 de unități în loc de ~1 111), nu sumele în EUR.
- Prețurile în pence (`.L`) fără `--price-scale 0.01`: cursul lirei se aplică pe penny (÷ 100).
- Avertismentul de la început și metodologia spun cursul, sursa lui și că **riscul valutar nu e modelat** (cifrele
  în EUR ignoră variația cursului pe orizont). Instrumentele în EUR nu se schimbă deloc (bit cu bit).
- **Misiunea 5:** antetul are rândul „Monedă” (moneda instrumentului, a contului, cursul și data lui) și prețul de
  start și în EUR („230.00 USD (= 211.60 EUR)”). Un curs mai vechi decât prețurile cu peste 5 zile (sau a cărui
  actualizare a eșuat) e marcat „VECHI”, cu un avertisment o singură dată.
- **Acțiuni americane, cont în EUR:** conversia valutară pe valoare la cumpărare și la vânzare (acțiuni / ETF) sau
  pe rezultat (CFD) și taxele locale la vânzare (ex. taxa SEC în SUA) vin din profilul brokerului (documentul lui
  de comisioane).
- **Risc valutar (sensibilitate, nu simulare):** secțiunea dă efectul în EUR al unei mișcări EURUSD (sau EURGBP …) de
  ±10% la orizontul principal — la acțiuni pe toată valoarea poziției la ieșire, la CFD doar pe rezultat; cursul NU e
  simulat, cifrele nete rămân la cursul fix.
- `scan.py` convertește în EUR cu același curs automat (nota rândului spune cursul și data); fără curs, rândul rămâne
  cu avertismentul de monedă. Cont doar în EUR; un cont în USD e doar proiectat (`docs/cont_usd.md`).
- **Misiunea 22 — moneda contului, cursul proaspăt / vechi, cursul introdus în aplicație:**
  - pasul 2 al asistentului, Setări → Broker și ghidul spun același lucru: moneda aleasă e a **contului**, nu a
    acțiunilor; acțiunile în USD, GBP, CHF sunt convertite automat (un cont în altă monedă decât EUR rămâne oprit);
  - **curs proaspăt** = ultima închidere a perechii de cel mult `--fx-fresh-days` zile lucrătoare până azi (implicit 3;
    în aplicație Setări → Avansat): avertismentul de conversie începe cu „Conversie automată:” și e **informativ**;
    altfel cursul e „VECHI (<data>; motivul)” și avertismentul rămâne „înșală”, lângă „Curs valutar vechi”. Fără rețea,
    cu perechea în cache, se folosește ultima valoare din cache (marcată „VECHI”); fără niciun curs, mesajul din
    aplicație nu trimite la linia de comandă;
  - **„Curs valutar (1 USD = ? EUR)”** în „Analiză → Avansat: date live din xStation” (ca `--fx-rate`): prioritar,
    „introdus manual” în raport; ≤ 0 e refuzat, iar o abatere de peste 10% față de ultimul curs din cache dă un
    avertisment (curs inversat? altă unitate?), fără refuz;
  - valoarea minimă per tranzacție a brokerului (în GBP la `.L`) se compară acum în GBP și la prețurile în pence (fără
    `--price-scale 0.01`); înainte comparația era în pence, de 100 de ori prea permisivă.

## Profile de broker (`broker.py`, `brokers/`)
Costurile pot veni din fișierele unui broker, nu din linia de comandă: `--broker NUME` citește
`brokers/NUME/profile.toml` (reguli generale) și `brokers/NUME/instruments.csv` (un rând per instrument).
```powershell
python analyze.py SAP.DE --entry 202 --target 240 --stop 188 --capital 10000 --instrument cfd --broker xtb
python analyze.py SAP.DE ... --instrument cfd --broker xtb --spread-pct 0.004     # spread-ul tău are prioritate
python analyze.py SAP.DE --target 240 --stop 188 --capital 10000 --instrument cfd --broker xtb --bid 206.12 --ask 206.71
python analyze.py AIR.PA ... --instrument shares --broker xtb --monthly-turnover 45000   # plafonul lunar de comision
python scan.py lista.csv --target-pct 0.2 --stop-pct 0.1 --instrument cfd --broker xtb   # rezolvat pe fiecare simbol
```
- **Cotația din platformă în loc de procente:** `--bid 206.12 --ask 206.71` (Sell / Buy din platformă; cotație
  inventată) → spread-ul complet = (ask − bid) / prețul mediu = 0,59 / 206,415 = 0,286%, cu proveniența „manual” și sursa „calculat din
  bid/ask …”. Fără `--entry`, intrarea = prețul mediu. Valid doar cu ask > bid > 0. Dacă dai și `--spread-pct`, câștigă
  cotația; când cele două diferă cu peste 10% (relativ) apare un avertisment. La fel `--shares-bid/--shares-ask` pentru
  spread-ul acțiunii reale din comparație (în locul lui `--shares-spread-pct`). În aplicație, pagina „Analiză” are
  câmpurile opționale Bid / Ask (și Bid / Ask acțiune reală la CFD), cu aceeași logică.
- Precedența: valoarea ta (linia de comandă, `instrument.toml`, pagina Setări) > rândul din `instruments.csv` >
  valorile implicite ale profilului > valorile generice ale programului. Raportul, promptul și aplicația listează
  brokerul, data datelor de cost și **proveniența fiecărui cost** (manual / tabelul instrumentelor / profilul
  brokerului / implicit generic).
- Avertismente: date de cost mai vechi de 90 de zile (`--broker-max-age-days`), documente expirate, instrument lipsă
  din tabel, swap necunoscut. **Spread-ul nu e inventat**: dacă nu îl dai tu, se folosește minimul cunoscut
  (`spread_floor_pct`, de ex. markup-ul inclus în spread) și se spune explicit că e un minim, nu o estimare.
- Costuri modelate: spread (și separat la intrare / ieșire / ieșire în stres), comision cu plafon lunar de rulaj
  (doar partea de peste plafon plătește tariful mare), swap ZILNIC long pe zilele taxate ale convenției (calendar sau
  zile lucrătoare cu swap triplu; o rată anuală r pe calendar e echivalentă cu r/365 pe zi), taxa de conversie
  valutară (la CFD pe rezultatul tranzacției — |valoarea la ieșire − valoarea la intrare| la prețurile de execuție,
  plus comisioanele; swap-ul și taxele locale se convertesc fără markup, deci nu intră în bază —, la acțiuni reale pe
  valoarea fiecărei tranzacții, la cumpărare și la vânzare; doar când moneda instrumentului diferă de a contului),
  taxe locale pe țară sau pe simbol (procent, fix, prag, trepte; la cumpărare și/sau vânzare), valoarea minimă a
  tranzacției și pasul de cantitate. Variația cursului valutar pe orizont nu e modelată (vezi „Conversia valutară”).
- Instrumentele „close only” (la XTB: simbolul cu asterisc în tabelul de specificații) au coloana `close_only = true`
  și un avertisment roșu, primul, în raport, prompt, consolă și aplicație: „DOAR ÎNCHIDERE: nu se pot deschide poziții
  noi la <broker>”.
- Bannerul de la începutul raportului, al promptului, al consolei și al aplicației spune de unde vin costurile:
  „Costuri: profil Brokerul meu (documente din 01.03.2026), fără override-uri manuale.” sau lista override-urilor active cu
  sursa lor (linia de comandă, `instrument.toml` — cheile necomentate —, pagina „Analiză”), marcate „(= valoarea
  implicită; nu schimbă cifrele)” când au același efect ca valoarea din profil. Un override ÎNLOCUIEȘTE valoarea din
  profil, nu se adună cu ea (un `--spread-pct` egal cu minimul brokerului → aceleași costuri, același break-even).
- În aplicație: Setări → „Profil de broker” (alegere, rulaj lunar, prag de actualitate, costurile rezolvate pentru un
  simbol cu proveniența lor); analiza și compararea folosesc profilul ales. Dacă nu ai ales niciunul și în `brokers/`
  există un singur profil real (`example` are date fictive și nu contează), aplicația îl folosește implicit, pentru
  CFD, acțiuni și ETF, și spune asta sus; „fără profil” ales în Setări e respectat.
- **Valori confirmate în platformă** (`brokers/<broker>/platform.toml`, opțional): ce nu apare în documentele
  brokerului, dar ai văzut în platformă — levierul CFD, nivelul de închidere forțată (stop out) și cel de avertizare de
  marjă. Apar în tabelul de proveniență ca „confirmat în platformă” (nu „neconfirmat în documente”); după 90 de zile
  programul cere reverificarea. Fișierul e separat de `profile.toml`, deci rămâne la reimportul documentelor; asistentul
  îl scrie prin îmbinare (secțiunile tale rămân, o valoare confirmată se schimbă doar cu bifa ei) și face întâi o copie
  `platform.toml.bak-AAAAMMZZ`. Documentele sursă stau în `source/` (câte unul pe tip, fără dubluri după conținut);
  versiunile vechi și copiile în `source/arhiva/` (`python tools/cleanup_xtb_sources.py --apply` le mută pe cele
  existente). Cu
  nivelul de avertizare, tabelul net al unui CFD are și „P(avertizare de marjă)” (equity ≤ nivel × marjă pe parcurs,
  lângă P(închidere forțată)), calculat pe capitalul analizei: dă `--capital` = soldul real din contul brokerului;
  o marjă inițială peste 30% din capital produce un avertisment.
  ```toml
  # EXEMPLU: valorile tale, văzute în platforma brokerului
  [confirmed]
  source = "confirmat de utilizator în platforma brokerului"
  date = 2026-01-15
  leverage_cfd = 1.4              # marja ≈ 71,4% din valoarea contractului
  margin_closeout_level = 0.7     # închiderea forțată la 70%
  margin_warning_level = 1.3      # avertizarea de marjă (informativ)
  ```

### Adaugă alt broker
1. Creează `brokers/<nume>/` (copiază `brokers/example/`, care are date **fictive**). Documentele brokerului (PDF-uri)
   pune-le în `brokers/<nume>/source/` — directorul nu intră în repository.
2. `profile.toml` — toate procentele sunt **fracții** (`0.001` = 0,1%; swap `-0.0004` = −0,04% pe zi, negativ = cost),
   valori EXEMPLU (inventate, ca în `brokers/example/`):
   ```toml
   [profile]
   name = "brokerul_meu"
   display_name = "Brokerul meu"
   account_currency = "EUR"
   valid_from = 2026-03-02        # de când sunt în vigoare datele
   retrieved_at = 2026-03-20      # când le-ai copiat (contează pentru avertismentul de 90 de zile)
   source = "Tabelul de comisioane, versiunea X"
   closeout_level = 0.7           # opțional, doar CFD

   [leverage]
   cfd = 1.4

   [commission.shares]            # la fel pentru [commission.etf], [commission.cfd]
   pct = 0.0
   min = 0.0
   monthly_free_turnover = 30000.0   # opțional: plafonul lunar
   pct_above = 0.0012
   min_above = 3.0

   [fx_fee]                       # taxa de conversie valutară; on = "pnl" sau "value"
   cfd = { pct = 0.0035, on = "pnl" }
   shares = { pct = 0.0035, on = "value" }

   [swap]
   convention = "calendar"        # sau "business" (+ triple_day = "fri")
   short_never_positive = true    # sau o listă de categorii: ["acțiuni", "etf"]

   [defaults.cfd]                 # pentru instrumentele care lipsesc din instruments.csv
   spread_floor_pct = 0.0015

   [[documents]]                  # documentele-sursă, cu datele lor (rândurile și regulile le pot referi)
   key = "swap"
   title = "Tabelul de swap-uri"
   valid_from = 2026-03-16
   retrieved_at = 2026-03-18

   [[taxes]]                      # taxe locale: countries (FR, ES, IT, UK, US, DE…) sau suffixes (".PA")
   name = "FTT Franța"
   countries = ["FR"]
   kinds = ["shares", "etf"]
   side = "buy"                   # buy / sell / both
   pct = 0.004
   condition = "doar companii cu capitalizare > 1 mld EUR"   # neverificabilă → aplicată conservator, afișată
   # fixed = 1.5, above = 10000.0 (doar peste prag), tiers = [[2500.0, 0.25], [inf, 1.0]] (taxă fixă pe trepte)
   ```
3. `instruments.csv` — coloane obligatorii `symbol,kind,currency`; opționale: `description, category, lot_size,
   min_trade_value, spread_floor_pct, spread_entry_pct, spread_exit_pct, spread_stress_pct, swap_long_daily_pct,
   swap_short_daily_pct, fx_fee_pct, hours, shortable, close_only, price_scale, source, valid_from, retrieved_at,
   notes` (un tabel mai vechi fără `close_only` se încarcă în continuare).
   Simbolul poate fi în forma brokerului (`AAPL.US`, `VOD.UK`) sau Yahoo (`AAPL`, `VOD.L`); `source` = cheia unui
   document din `[[documents]]` (mai multe cu `;`). Valorile absurde (ex. `0.10` în loc de `0.001`) sunt respinse cu
   rândul și coloana.
4. Dintr-un tabel al brokerului (CSV sau Excel) fără să scrii manual: un `mapping.toml` spune ce coloană devine ce
   câmp și în ce unitate (`fraction`, `percent` = ÷100, `bp` = ÷10 000; `scale = -1` dacă brokerul dă costul pozitiv):
   ```powershell
   python -m brokers.importers.generic_csv tabel.csv --mapping brokers/example/mapping.toml --out brokers/brokerul_meu/instruments.csv
   ```
   ```toml
   [source]
   delimiter = ";"
   decimal = ","
   [constants]
   kind = "cfd"
   [columns]
   symbol = "Instrument"
   currency = "Monedă"
   spread_floor_pct = { column = "Markup", unit = "percent" }
   swap_long_daily_pct = { column = "Swap long", unit = "percent" }
   shortable = { column = "Short", true = ["Da"], false = ["Nu"] }
   ```
5. Verifică: `python analyze.py SIMBOL ... --broker brokerul_meu` (secțiunea „Costuri: broker și proveniență”) sau
   pagina Setări din aplicație.

**XTB** are un importator dedicat pentru PDF-urile oficiale (specificații acțiuni/ETF CFD, specificații CFD, swap-uri,
tabelul de comisioane) — profilul XTB nu e livrat în repository, îl generezi local din documentele tale:
```powershell
python -m brokers.importers.xtb_pdf --specs tabel-specificatii-actiuni-cfd-etf-cfd.pdf tabel-specificatii-cfd.pdf `
    --swaps ro-rm.pdf swaps-ro.pdf --fees tabelul-de-comisioane-si-taxe.pdf --out brokers/xtb
```
Raportul `brokers/xtb/import_report.txt` arată ce s-a citit, ce nu și ce lipsește din documente (spread-ul real,
levierul și nivelul de închidere forțată nu sunt publicate acolo).

### Actualizarea datelor (sau un broker nou), pas cu pas
1. **Documentele** (PDF-uri, tabele) în `brokers/<broker>/source/` — directorul e în `.gitignore`, ca și profilul XTB
   generat (`brokers/xtb/`): documentele și datele derivate din ele rămân locale.
2. **Importul**: `python -m brokers.importers.xtb_pdf … --out brokers/xtb` sau
   `python -m brokers.importers.generic_csv tabel.csv --mapping … --out brokers/<broker>/instruments.csv`. Înainte de a
   suprascrie tabelul, importatorul copiază versiunea veche în `brokers/<broker>/history/instruments_AAAALLZZ_HHMM.csv`
   (istoricul nu se șterge și nu se suprascrie).
3. **Verificarea**: `python -m brokers.check <broker>` → consolă și `brokers/<broker>/CHECK.md`: câte instrumente,
   câmpuri lipsă, vechimea fiecărui document față de prag (`--max-age-days`), swap-urile pe grupe (categorie / monedă /
   bursă) cu valorile ieșite din comun, instrumentele cu swap 0 (probabil neoferite), cele „close only” și
   acțiunile/ETF-urile CFD fără minimul de spread. Codul de ieșire e diferit de 0 doar la erori de structură (profilul
   sau tabelul nu se pot încărca), nu la date vechi.
4. **Ce s-a schimbat**: `brokers/<broker>/CHANGELOG.md` (cel mai nou primul) — instrumente adăugate și șterse, swap
   sau markup schimbat cu peste 5% relativ, instrumente devenite „close only”.
5. **Analiza**: `python analyze.py SIMBOL … --broker <broker>`; bannerul de la început arată data documentelor.

> **Atenție:** datele de cost se schimbă. Reîmprospătează-le (reimportă sau editează fișierele) din documentele
> brokerului TĂU când apar versiuni noi; aplicația te avertizează după 90 de zile. Profilele și cifrele rezultate sunt
> informații de calcul, nu constituie recomandare de investiții.

## Avertismente de cost (cu un profil de broker)
Valorile tale nu sunt schimbate niciodată în tăcere; când nu se potrivesc cu tabelul brokerului, apare un avertisment
la începutul raportului, în prompt („AVERTISMENTE”), în consolă și în aplicație, iar tabelul de proveniență are
coloana „Observații”:
- **Spread sub minimul brokerului** (ex. 0,1% manual, față de un markup de 0,20% inclus în spread la CFD-urile pe
  acțiuni ale brokerului): avertisment + o linie „Cu spread-ul la minimul brokerului (0.2%)” cu break-even-ul, costul la intrare și
  valoarea așteptată netă (EUR și R) recalculate pe ACELEAȘI traiectorii, plus diferența față de valoarea curentă.
- **Spread nedat**: se folosește minimul brokerului, cu proveniența „minim broker (estimare optimistă)” — spread-ul real
  e mai mare. Pentru CFD-urile pe valute, indici, mărfuri și cripto (spread „Variabil”) nu există minim.
- **Finanțare manuală diferită de tabel**: dacă finanțarea long dată de tine (anual, sau zilnic × 365) diferă cu peste
  10% (relativ) de swap-ul long din tabel (zilnic × 365), avertisment cu ambele valori. Tabelul de proveniență arată
  mereu swap-ul long și short din tabel, zilnic și anual (exemplu: −0,01500%/zi ≈ −5,48%/an long).
- **Taxe „posibil aplicabile”** (FTT Franța/Spania/Italia depind de o listă de emitenți): aplicate implicit, cu
  „verifică dacă emitentul e pe lista brokerului”.
- **Volatilitate**: dacă volatilitatea ultimei ferestre de risc diferă cu peste 25% (relativ) de cea din calibrare
  (ex. SAP.DE: 41% față de 29%), avertisment cu ambele valori și volatilitatea curentă GJR-GARCH, plus o linie de
  sensibilitate doar-GBM cu volatilitatea recentă (aceeași sămânță; setările simulării nu se schimbă).

### Convenții de swap
Tabelul brokerului dă o rată ZILNICĂ (semnul brokerului: negativ = cost). Programul o aplică pe zile calendaristice,
inclusiv weekendul (365 de zile taxate pe an; pe o bară zilnică: rata × 365/252), pe valoarea curentă a poziției, cum
descriu documentele brokerului (swap-ul se debitează o dată pe zi). Echivalentul anual
afișat e rata × 365. Brokerul își poate aplica regulile lui (zile cu swap triplu, sărbători), deci costul simulat e o
aproximare. O rată anuală veche (`--financing-rate 0.07`) e echivalentă cu 0,07/365 pe zi.

## Comparația CFD vs acțiuni reale
La CFD, finanțarea overnight (rata de referință plus marja brokerului, câteva procente pe an) domină costul pe
orizonturi lungi; acțiunile reale
nu au finanțare, dar cer capitalul întreg. Pentru același setup (aceleași niveluri, aceleași traiectorii simulate, aceeași
sămânță, ACEEAȘI cantitate deci același risc la stop), raportul și promptul arată pe orizonturi EV net (EUR și R-ul
analizei), P5/mediană/P95 net, P(pierdere netă), capitalul angajat (marja la CFD; la acțiuni valoarea poziției cu
costurile de intrare) și randamentul pe el, pierderea la stop, break-even-ul și o concluzie calculată: varianta mai
ieftină pe fiecare orizont și după câte zile de deținere (la preț constant) acțiunile devin mai ieftine. Dacă poziția
de acțiuni depășește capitalul permis: „NEEXECUTABIL la acest capital” (cifrele sunt arătate totuși). Costul de
oportunitate al capitalului blocat e o linie opțională, NEINCLUSĂ în EV.
```powershell
python analyze.py SAP.DE --entry 202 --target 240 --stop 188 --capital 10000 --instrument cfd --broker xtb    # automat
python analyze.py SAP.DE ... --instrument cfd --broker xtb --monthly-turnover 45000    # plafonul de comision al acțiunilor
python analyze.py SAP.DE ... --instrument cfd --broker xtb --no-compare-shares        # fără comparație
python analyze.py SAP.DE ... --instrument cfd --spread-pct 0.002 --compare-shares     # fără broker: [shares] din instrument.toml
python analyze.py SAP.DE ... --instrument cfd --broker xtb --shares-spread-pct 0.0005 # spread-ul acțiunii din xStation
python analyze.py SAP.DE ... --instrument cfd --broker xtb --dividend-yield-pct 0.012  # randamentul din dividende (informativ)
```
- Costurile acțiunilor reale vin din profilul brokerului (`[commission.shares]` cu plafonul lunar, `[fx_fee] shares`,
  `[[taxes]]`) sau din `instrument.toml` `[shares]`; de exemplu: 0% comision până la un plafon de rulaj lunar, peste
  el un procent cu un minim (doar pe partea de peste plafon), conversie pe valoare dacă moneda diferă de a contului,
  taxe locale.
- Două spread-uri, cum le vezi în platformă: `--spread-pct` = spread-ul CFD (cu markup-ul inclus) și
  `--shares-spread-pct` = spread-ul acțiunii reale (fără markup); în aplicație, câmpurile din pagina „Analiză”.
  Doar CFD dat → acțiunile = max(CFD − markup, 0); doar acțiunea dată → CFD = acțiunea + markup („derivat”); amândouă
  → folosite ca atare, cu avertisment dacă diferența lor se abate cu peste 30% de la markup (posibilă eroare de
  citire); niciunul → CFD = minimul brokerului, acțiunile 0, ambele marcate „estimare optimistă (spread de piață
  necunoscut)”.
- **Sensibilitatea la spreadul de piață**: tabelul refă comparația pe ACELEAȘI traiectorii pentru un spread de piață de
  0 / 0,05 / 0,10 / 0,20 / 0,40% (dus-întors; CFD-ul plătește în plus markup-ul): break-even-ul de preț și EV-ul net la
  orizontul principal, în EUR și R. Fraza de sub tabel dă variația REALĂ a diferenței acțiuni − CFD în EUR: fără
  costuri proporționale cu valoarea (ex. o acțiune în EUR, cont în EUR, fără comision) e 0, pentru că spread-ul de
  piață îl plătesc ambele variante;
  cu conversie valutară sau taxe pe valoare variază puțin, iar textul spune cât și de ce.
- **Rata de echilibru a capitalului liber (r\*)**, pe fiecare orizont: r\* = (EV acțiuni − EV CFD) / (capitalul
  acțiunilor − marja CFD) / durata medie în poziție (ani, din simulare). Dacă banii eliberați de CFD ți-ar aduce mai
  mult de r\* pe an, CFD-ul ar costa mai puțin decât acțiunile pe acel orizont; e descriptivă, lângă rata fără risc din
  configurare, și nu presupune dobânda brokerului pe fondurile libere. Cu CFD-ul deja mai ieftin, nu există un prag.
- **Dividende (misiunea 5)**: randamentul dat cu `--dividend-yield-pct`; altfel seria de dividende ÎN NUMERAR a sursei
  (Yahoo `Ticker.dividends`, cu datele ex-dividend; în cache `data/cache/<simbol>__dividends.parquet`, sau
  `<simbol>_dividends.csv` cu coloanele Date și Dividends lângă CSV-urile de prețuri): suma brută pe ultimele 12 luni /
  ultimul preț, cu unitatea scrisă (la Londra: pence; o serie în lire e convertită × 100, spus în text); altfel
  estimarea veche, marcată „estimat din preț ajustat”. Datele ex-dividend de anul trecut sunt proiectate în orizont
  (aceeași lună și zi, aceeași sumă) și apar în antet („Dividende în orizont”); reținerea se scade la acele date, doar
  pentru pozițiile încă deschise atunci (fără date ex-dividend: uniform pe an). Creditul brut e în prețul ajustat.
  Un eșec al sursei (sau un răspuns gol neconfirmat) nu înlocuiește seria salvată: se folosește ea, iar dacă nu mai explică
  prețurile ajustate (îi lipsește un dividend), estimarea; nota din raport, prompt și scanare spune care. Doar un „fără
  dividende” explicit o înlocuiește (misiunea 38). Un răspuns (și cel din cache) fără niciun dividend în ultimele 12 luni, contrazis de
  prețurile ajustate (un salt în sus al raportului Adj Close / Close de cel puțin 0,00001 și de 5 ori saltul lui cel mai
  mare în jos), se tratează ca „fără serie”: estimarea din preț, cu o notă (misiunea 39).
- **Reținerea pe fiecare parte, cu starea ei:** CFD long — `[[dividend_tax]]` din documentele brokerului
  („documentat”); acțiuni reale — documentele (`[dividends] shares_examples`, „documentat”) sau
  `brokers/<nume>/platform.toml` `[dividend_withholding_shares]` (exemplu: `XX = { rate = 0.15, status = "presupus",
  source = "…" }`, XX = codul țării): „presupus” = rata statutară dintr-o sursă oficială, neconfirmată la broker; o piață lipsă = 0 „neconfirmat”
  (raportul spune atunci că ACȚIUNILE REALE NU AU REȚINERE INCLUSĂ și că asta le avantajează). Comparația CFD vs acțiuni
  arată reținerea pe rânduri separate, cu starea și sursa; dacă ratele diferă, un singur avertisment spune în ce
  direcție înclină comparația și cât.
- Nu sunt modelate: impozitul pe câștig și pe dividende, lista emitenților pentru FTT, variația cursului valutar
  (sumele se convertesc cu un curs fix, vezi „Conversia valutară”); rulajul lunar e
  presupus 0 (sub plafon) dacă nu îl dai.
- În aplicație: Setări → „Compară cu acțiuni reale (la CFD)”; rezultatul apare în pagina „Analiză”. Pentru CFD-uri pe
  indici/valute/mărfuri/cripto comparația nu apare (fără eroare).

## Ce arată raportul unei analize cu țintă și stop
- **Avertismentele (misiunea 5):** o singură listă, sus, fiecare avertisment o singură dată, numerotat (A1, A2, …) și
  ordonat după gravitate: „blochează decizia” (ex. instrument doar pe închidere, fără stop, poziție neexecutabilă),
  „înșală” (ex. cont exemplu, spread minim în loc de cel real, curs valutar vechi sau lipsă, volatilitate recentă
  diferită) și „informativ” (ex. estimarea grosieră „rapid”, conversia cu un curs proaspăt). Secțiunile nu le repetă,
  ci trimit la ele („vezi avertismentul A3”). La fel în prompt,
  în consolă și în aplicație.
- **Antetul (misiunea 4), în raport și în prompt:** tipul instrumentului, prețul de start S0 și intrarea ta, Bid/Ask,
  deriva, σ pe fiecare model (GBM; bootstrap cu autocorelația blocurilor; GJR-GARCH acum → pe termen lung), fereastra
  de calibrare, spread-ul și sursa lui, swap-ul efectiv pe an, traiectoriile și seed-ul. Fiecare rând e etichetat
  `date` (piață sau intrări), `calculat` (local) sau `presupus` (ipoteză).
- **„Ce trebuie să fie adevărat”**, imediat după antet: deriva de echilibru (creșterea medie anuală la care EV net = 0)
  lângă CAGR-ul istoric și pragul pentru P(țintă înainte de stop). Rezultatele cu derivă zero sunt etichetate
  „reper fără avantaj”.
- **Promptul** are în plus blocul fix „Fapte pe care nu ai voie să le ghicești”: tipul instrumentului, sursa
  costurilor, „nu inventa un TER” sau alte costuri, legenda etichetelor `[date]` / `[calculat]` / `[presupus]`.
- **Avertismentele de sus:** fără `--capital`, cifrele nete sunt pentru un cont EXEMPLU de 10 000 EUR, cu poziția
  dimensionată pentru riscul `--risk` (implicit 1%) la stop — nu tot capitalul. Pentru simboluri care nu sunt cotate în
  EUR (ex. `.L` = GBP în pence, `.SW` = CHF, `.US` = USD) apare cursul folosit pentru sumele în EUR și sursa lui, cu
  „riscul valutar nu e modelat” (în scanare și la o monedă necunoscută rămâne avertismentul că conversia în EUR nu e
  modelată, iar sumele sunt aproximative). Moneda vine din valoarea manuală, rândul brokerului, sursa datelor, legături,
  apoi sufix; fără nimic scrie „monedă necunoscută”. O monedă cunoscută care nu se convertește (ZAc, ILA …) dă un
  avertisment care blochează decizia (misiunea 37).
- **Prețul de start (misiunea 4):** simularea, dimensionarea, R, pragul, EV-ul și marja pornesc TOATE de la același
  preț S0. `--entry-mode market` = intrare acum: S0 = mijlocul cotației `--bid/--ask` (altfel ultima închidere), iar
  cumpărarea la ask intră prin jumătatea de spread; `--entry-mode limit` = ordin limită: S0 = `--entry`, iar raportul
  spune sus că rezultatele sunt condiționate de umplerea ordinului la acel preț. Fără mod, o intrare la cel mult 1% de
  piață e tratată ca intrare la piață; peste 1% analiza se oprește și cere modul (în aplicație: „Mod de intrare”).
  Secțiunea „Baza calculului” spune ce preț a fost folosit și ce înseamnă fiecare mărime.
- **Valoarea așteptată și pragul de echilibru:** P(țintă înainte de stop) simulată față de pragul de echilibru
  L̄/(W̄+L̄) pe fiecare orizont, cu W̄ / L̄ = P&L-ul net mediu al ieșirilor simulate la țintă / stop — aceleași costuri ca
  EV (spread, swap acumulat, comisioane, taxe, conversie, reținerea pe dividend); fără costuri și cu ieșiri exact la niveluri pragul e 1/(1+R).
  EV = Σ P(rezultat) × P&L mediu al rezultatului (țintă / stop / orizont / închidere forțată), tabelul din „Baza
  calculului” le arată pe toate, cu liniile de cost. Cu derivă zero prețul mediu la orice orizont fix rămâne S0
  (verificat pe fiecare model, ±3 erori standard), deci cifra arată în principal costurile; un avantaj trebuie să vină
  din teza ta.
- **Eroarea Monte Carlo:** lângă fiecare probabilitate „± x pp” (√(p(1−p)/n)) și lângă EV „± y EUR”. Implicit 20 000 de
  traiectorii pe model (pentru decizie); `--fast` = 5 000, marcat sus „Estimare grosieră” (eroarea ~2× mai mare).
- **Prețul de ieșire la stop:** în simulare, cu nivelurile intraday (implicit), la GBM și GARCH ieșirea e exact la stop (un
  pas pornește de partea bună a nivelului, deci nu există gap între închideri), iar la bootstrap-ul cu excursii eșantionate
  (implicit când datele au High/Low) la stop sau la Open-ul zilei eșantionate, dacă ea deschide sub stop (gap); cu
  `--levels-mode close`, la prima închidere sub stop (gap-ul plătit). În rejucarea istorică intraday: la stop, sau la Open-ul
  barei dacă deschide sub stop (gap); fără High/Low reale, la prima închidere sub stop.
- **Dividendele în EV:** prețul ajustat creditează dividendul BRUT (la data ex-dividend nu scade); reținerea
  fiecărei părți se scade la datele ex-dividend proiectate (vezi „Comparația CFD vs acțiuni reale” mai sus), deci intră
  în EV și în prag. O rată necunoscută nu se scade, iar textul o spune.
- **Ce creștere ai nevoie ca să ieși pe zero:** creșterea anuală medie a prețului la care valoarea așteptată netă
  devine zero (pe fiecare model și mediana lor, pe aceleași traiectorii; „în afara intervalului” dacă nu e între −30% și
  +60% pe an), comparată cu CAGR-ul simbolului pe 5 și 10 ani. Trecutul nu garantează viitorul.
- **Convenții:** toate cifrele agregate pe modele sunt mediana celor trei modele; R (recompensă/risc) e față de prețul
  de start S0 (de acolo pornește simularea).
- **Nivelurile tale față de volatilitate:** distanța la stop/țintă în %, în σ pe fiecare orizont și în multipli ai
  mișcării zilnice tipice (ATR 14), plus probabilitatea ca stopul să fie atins în primele 5 / 10 / 21 de bare.
- **Tabelul net:** EV net, P5/P95 net; mediana apare doar când nu e chiar pierderea la stop („= stop”).
- `scan.py` cu niveluri adaugă coloanele „EV net (R)” și „Deriva de echilibru”; aplicația arată aceleași cifre în
  pagina „Analiză”.

## Grila de niveluri (`--levels-grid`, în aplicație: Setări → „Grilă de niveluri”)
Pe ACELEAȘI traiectorii ale analizei (nicio simulare în plus): stopuri la S0 − k × σ zilnic (k = 2, 3, 4, 6, 8;
`--grid-stops`) și ținte la S0 + m × distanța stopului (m = 1; 1,5; 2; 3; `--grid-r`), cu aceeași cantitate ca analiza.
Pe fiecare celulă: P(țintă întâi), P(stop întâi), P(orizont), durata medie, EV net ± eroarea Monte Carlo și EV în R,
mediana modelelor, în ordinea grilei (nu după EV); ultimul rând = „ține până la orizont” (EV mecanic de expirare), și pe
fiecare model. **Grilă mecanică, nu recomandare:** un singur avertisment spune că celula cu EV maxim e optimistă prin
selecție (câte celule, eroarea Monte Carlo). În modul intraday atingerile folosesc aceleași uniforme ca analiza (un nivel
pe care analiza nu-l are — doar stop / doar țintă — primește la GBM / GARCH uniforme proprii, dintr-un flux separat,
fixate pe sămânță), deci
celula cu nivelurile tale reproduce analiza. La o analiză fără niciun nivel nivelurile celulelor se verifică doar pe
închideri, iar închiderea forțată ca în analiză (și între închideri, înaintea nivelului din aceeași bară): „ține până la
orizont” = EV-ul analizei. Textul grilei o spune.

## Bootstrap: martorul GBM, lățimea blocului, excursia intraday (misiunea 5)
- **Martorul GBM:** în aceeași analiză GBM e un proces martingal; rezultatul lui brut mediu la ieșirile dependente de
  traiectorie (stop, închidere forțată) ar trebui să fie ≈ 0 în eroarea Monte Carlo. Un brut bootstrap departe de 0 vine
  deci din revenirea după scăderi păstrată în blocuri (ratată de un stop), nu dintr-o derivă — scris în raport cu z-urile.
  Misiunea 40 (E3): afirmația „≈ 0” apare doar dacă martorul trece (`bootstrap_checks.gbm_control`: |z| afișat ≤
  `CONTROL_SE` 3, la eroarea 0 brutul zero, `FLAT_GROSS_TOL`); altfel „NU e ≈ 0 … martorul pică” (la eroarea 0 textul
  `_flat`: toate traiectoriile au același brut, deci nu e întâmplarea), iar avertismentul înclinării spune că diferența nu
  ține doar de bootstrap; la altă derivă decât zero „are sens doar la derivă zero”. Deriva se ia efectivă
  (`effective_drift`: „rata fără risc” cu rata 0 = zero), la martor și la avertisment.
- **Lățimea blocului:** P(țintă întâi), P(stop întâi), EV net ± MC și P(închidere forțată) pentru blocuri de 5, 10, 20
  de zile și lățimea automată (Politis–White, `arch`), cu aceeași sămânță; diferențele mari = bootstrap instabil pe acel
  instrument. Simulări separate doar ale bootstrap-ului (analiza nu se schimbă); `--no-bootstrap-check` le oprește.
- **Excursia intraday:** când datele au High/Low reale, bootstrap-ul ia Open/High/Low din ACEEAȘI zi ca randamentul
  eșantionat (gap la Open inclus; stop și țintă în aceeași bară → stop); fără High/Low rămâne podul brownian.
  `--bootstrap-excursion bridge` = varianta veche. Raportul compară P(stop întâi) cu ambele variante și cu rejucarea
  istorică (dacă subestimarea scade).
- **Secvența „V”:** un stop atins într-o capitulare se execută chiar dacă prețul revine în zilele următoare — e
  comportamentul corect al unui stop, nu o eroare (spus în „Baza calculului”).

## Ținta și stopul: intraday (implicit) sau pe închideri
La broker stopul și ținta se declanșează în timpul zilei, nu doar la închidere. De aceea analizele noi verifică nivelurile
**intraday** (`--levels-mode intraday`, implicit în `analyze.py`, `scan.py` și în aplicație — Setări → „Ținta/stopul
verificate”):
- **simularea**: între două închideri simulate se adaugă probabilitatea ca prețul să fi atins nivelul (corecția de
  barieră a podului brownian, cu volatilitatea fiecărui pas al modelului), cu ieșirea exact la nivel; la bootstrap, când
  datele au High/Low, nivelul se verifică pe Open / High / Low ale zilei eșantionate (ieșire la nivel, la Open la un gap);
- **rejucarea istorică**: High/Low/Open reale (ajustate ca închiderile): stop dacă Low ≤ stop, țintă dacă High ≥ țintă;
  dacă bara deschide dincolo de nivel, ieșirea e la Open (gap). Altfel, când ambele sunt atinse în aceeași bară, ordinea nu
  se cunoaște: se consideră stopul (conservator) și cazurile sunt numărate.

Execuția reală (alunecare) poate fi mai rea decât ieșirea la nivel. Toate frazele despre metodă din raport, prompt,
consolă, scanare și aplicație vin dintr-un singur loc (`levels_text.py`) și urmează metoda efectivă (un test verifică
în ambele moduri că niciun text nu o contrazice). Raportul are secțiunea „Ținta și stopul: intraday vs
pe închideri”, cu P(țintă), P(stop), P(țintă înainte de stop) și valoarea așteptată calculate cu ambele metode, plus
aceeași comparație pe istoric. Toate celelalte cifre (prag de echilibru, deriva de echilibru, sensibilitate, scanare,
prompt) folosesc metoda aleasă, scrisă în antet. `--levels-mode close` revine la verificarea doar pe închideri (pentru
comparații). P(țintă) și P(stop) cresc intraday; P(țintă înainte de stop) poate scădea, pentru că stopul, de obicei mai
aproape, e atins mai des și mai devreme.
```powershell
python analyze.py SAP.DE --entry 200 --target 240 --stop 185 --capital 10000                       # intraday
python analyze.py SAP.DE --entry 200 --target 240 --stop 185 --capital 10000 --levels-mode close   # doar închideri
```
În jurnal, metoda e salvată; calibrarea țintei/stopului (`journal.py evaluate`) compară cu lovituri pe închideri, deci
folosește doar analizele `close` (backtestul rulează pe închideri).

## Sensibilitatea la derivă (în `analyze.py`, `scan.py` și în interfață)
Lățimea distribuției simulate s-a dovedit rezonabilă în backtest, dar centrul ei depinde de presupunerea despre
creșterea medie a prețului (deriva), care nu se poate cunoaște. Deriva implicită rămâne **zero** (preț mediu constant);
în plus, fiecare analiză arată aceleași modele, pe ACELEAȘI traiectorii aleatoare, și cu:
- **rata fără risc** (`--rf` din setări; 2%/an dacă e 0);
- **moderat** = +5%/an (`--drift-moderate 0.05`), o ipoteză, nu o predicție.

Raportul are secțiunea „Cât depinde rezultatul de ipoteza de derivă”: tabel pe orizonturi (mediană, P5, P95,
P(pierdere), P(țintă înainte de stop), netul dacă există costuri), grafic și text factual (de ex. „P(țintă înainte de
stop) trece de 40% doar cu deriva moderată — avantajul depinde de presupunerea de creștere”). Aceleași cifre apar în
prompt și în pagina „Analiză”. Rezultatele cu deriva aleasă nu se schimbă; costul în timp e mic (~10%).
```powershell
python analyze.py SAP.DE --entry 202 --target 242 --stop 182 --drift-moderate 0.07
python analyze.py SAP.DE --no-sensitivity
python scan.py lista.csv --target-pct 0.2 --stop-pct 0.1 --sort target_first --sensitivity   # ⚠ când primele 3 se schimbă
```
Deriva istorică nu intră în sensibilitate: extrapolează trecutul și a fost cea mai instabilă în backtest.

## Rejucarea istorică (în `analyze.py` și în interfață)
Când analiza are țintă și stop, același setup (țintă +X%, stop −Y% față de preț, orizontul principal) e rejucat pe tot
istoricul real: o intrare la fiecare 5 bare, ieșire la prima atingere a țintei/stopului (intraday pe High/Low, cu gap
la Open; sau la prima închidere dincolo de nivel cu `--levels-mode close`) ori la expirare, cu aceleași costuri ca
simularea. Raportul arată frecvențele țintă/stop/expirat pe ultimii 3 ani, 5 ani și tot
istoricul, timpul până la rezultat, drawdown-ul pe parcurs și cu cât e simularea mai optimistă/pesimistă decât istoricul.
```powershell
python analyze.py SAP.DE --entry 201 --target 241 --stop 181 --replay-step 10 --replay-horizon 6m
python analyze.py SAP.DE --entry 201 --target 241 --stop 181 --no-replay
```
Intrările vecine se suprapun (nu sunt observații independente); raportul arată și câte intrări non-suprapuse există.
Intrările din ultimul orizont (fără fereastră completă) apar SEPARAT, în blocul „Intrări recente”: câte s-au rezolvat
deja la țintă sau la stop pe datele existente (cu aceeași metodă) și câte sunt încă deschise, cu randamentul lor curent.
Nu sunt comparabile cu tabelul principal (rezolvate sunt doar intrările care au atins repede un nivel, ceea ce
favorizează nivelul mai apropiat de intrare) și nu intră în el. Dacă fereastra de risc a avut un drawdown de peste 30%,
raportul o spune într-o frază.

## Jurnal și calibrare (`journal.py`, `backtest.py`)
Fiecare `analyze.py` (și fiecare analiză din interfață) salvează în `data/journal.sqlite` ce au prezis modelele
(percentile, distribuția randamentului final, P(pierdere), P(țintă), P(stop)) și tipul instrumentului. `scan.py` salvează
doar cu `--journal`; `analyze.py --no-journal` dezactivează. Aceeași analiză (sursă, simbol, dată, derivă, calibrare,
niveluri) rulată din nou o înlocuiește pe cea veche. Un jurnal mai vechi se actualizează automat la prima folosire.
```powershell
python journal.py list                 # ce s-a salvat
python journal.py evaluate --html      # după ce orizonturile trec: cât de bine au prezis modelele
python backtest.py SAP.DE,ASML.AS,EUNL.DE --start 2015-01-01 --step-months 1 --paths 1000 --horizons 3m,6m,1y --open
python journal.py evaluate --source backtest --html   # doar backtestul (implicit se evaluează doar analizele reale)
```
- `backtest.py` simulează la fiecare sfârșit de lună din trecut folosind DOAR prețurile de până atunci și compară cu ce
  s-a întâmplat după; rezultatele merg în același jurnal, marcate `backtest`, separat de analizele tale.
- Un model calibrat: intervalul P5–P95 conține prețul realizat ~90% din timp, P25–P75 ~50%, PIT mediu ~0,50.
- Sub 30 de evaluări pe model/orizont raportul spune „date insuficiente” în loc de procente.
- Analizele făcute la date apropiate se suprapun în timp, deci nu sunt independente: cifrele sunt indicii, nu teste.
- La început nu există nimic de evaluat: primul orizont (1m) se încheie la ~o lună după prima analiză.
- Raportul spune factual unde greșesc modelele (ex. „P5–P95 a conținut realizatul în 79% din cazuri… abaterea vine din
  coada superioară”), fără recomandări de schimbare automată a modelului.

### Univers divers și compararea derivelor
Un backtest doar pe simboluri care au crescut spune puțin despre derivă. `--universe` ia simbolurile dintr-o listă pe
categorii (`castigatori`, `in_urma`, `etf`, `diverse`, sau `mixt` = toate, 23 de simboluri; vezi `backtest_universe.py`),
iar `--compare-drifts` rulează același walk-forward cu fiecare derivă (aceleași date, aceleași semințe):
```powershell
python backtest.py --universe mixt --compare-drifts --rf 0.02 --workers 4 --open     # zeci de minute
python backtest.py SAP.DE,BAYN.DE --drifts zero,historical                         # doar unele derive
python journal.py evaluate --compare-drifts --html                                   # din nou, din jurnalul existent
```
- Derive: `zero` (preț mediu constant, implicitul analizelor), `risk_free` (crește cu `--rf`, implicit 2%/an constant),
  `historical` (media randamentelor din fereastra de calibrare de până la fiecare dată).
- Fiecare simbol e verificat înainte (descărcare, istoric suficient pentru calibrarea completă, niciun salt zilnic de
  peste ×20 în perioada folosită); cele care nu trec apar la „Simboluri sărite”, cu motivul.
- Raportul (`reports/backtest_derive_<data_ora>.html`) arată acoperirea P5–P95 / P25–P75, PIT, P(pierdere) și eroarea
  mediană a medianei prezise pe derivă × categorie × model × orizont și pe simbol, plus acoperirea pe ani. Celulele cu
  prea puține puncte independente apar „insuficient”; **n ef.** = puncte care nu se suprapun în timp.
- Raportul doar descrie: nu alege o derivă și nu schimbă nimic implicit. O derivă care arată bine pe câștigători poate
  fi periculoasă pe simboluri slabe. Universul e ales manual în 2026 (bias de selecție: alegi simbolurile care au crescut deja) și nu conține companii dispărute
  (bias de supraviețuire).

## Sursele de date
XTB a dezactivat xAPI pe 14.03.2025, deci sursa principală este `yfinance` (gratuit, fără cheie);
simbolurile în stil XTB (`AAPL.US`, `SAP.DE`, `VOD.UK`) se mapează automat.
Date proprii: `--csv-dir csv/` cu fișiere `SIMBOL.csv` (Date, Open, High, Low, Close, ...), încercate primele.
Odată ce prețurile salvate vin dintr-un CSV, un fișier care nu se poate folosi acum (deschis în alt program, folder
inaccesibil, conținut stricat sau gol) nu e înlocuit cu Yahoo: se folosesc prețurile salvate, cu un avertisment în raport
și prompt care numește fișierul (misiunea 38); o re-descărcare cerută e atunci o eroare. Când sursa care răspunde nu e cea
din metadate (CSV șters, rulare fără folderul CSV, CSV apărut peste prețuri de la Yahoo), seria NU se îmbină: se reconstruiește
întreagă din sursa nouă, metadatele o spun, iar raportul, promptul și aplicația avertizează; la o actualizare obișnuită, o
sursă care nu ajunge până la ultima bară salvată nu preia prețurile celeilalte, iar prețurile din CSV-ul tău nu sunt
înlocuite nici de una cu prea puține bare pentru o analiză (sub 61 și mai puține decât cele salvate; nu la perechile valutare). O re-descărcare cerută ia prima
sursă din listă, ca prima încărcare. Dividendele salvate de la altă sursă decât a prețurilor nu se mai folosesc, nici când sursa nouă
nu răspunde (atunci: estimarea), în afara fișierului tău `SIMBOL_dividends.csv`, dacă e încă lângă (misiunea 39). Un fișier
șters lasă programul
să caute la Yahoo. Misiunea 40 (E4): regula privește și prima încărcare — un fișier al tău care EXISTĂ în `--csv-dir`
(`DataManager._run_csv`) nu e înlocuit de altă sursă; un folder ilizibil sau lipsă rămâne „nu se știe” (rețeaua). Un CSV
care era sursa prețurilor salvate și lipsește dintr-un folder CSV accesibil al rulării (`_csv_gone`) se actualizează la
citire, nu după `max_age_hours`; fără rețea, avertismentul `data_csv_gone` ajunge în raport. O rulare fără niciun folder CSV
(aplicația, `journal.py evaluate`) păstrează regula misiunii 39 — la expirare —, iar antetul spune că fișierul nu e în rulare
(`_csv_absent`; runda globală: altfel rularea următoare cu fișierul ar fi folosit 12 ore prețurile celeilalte surse).
Rândurile CSV fără dată, fără Close numeric sau tăiate la final (mai puține câmpuri decât antetul, fără sfârșit de rând)
sunt ignorate și spuse („Rânduri eliminate: rânduri incomplete …”, metadatele `incomplete_rows` / `incomplete_last`);
toate stricate = conținut inutilizabil, ca înainte. Antetul are rândul „Sursa prețurilor” (`pipeline.price_source_item`,
`DataManager.saved_source`), cu „prețuri neajustate” la un CSV fără Adj Close (metadata `unadjusted`, și în rejucare:
`ReplayResult.prices`); o serie sub 61 de bare = `pipeline.require_history` (numărul de bare, minimul, fișierul).
Limită: un ultim rând tăiat chiar în ultima coloană (ex. `Date,Close` cu „21.” în loc de „21.925”) are același număr de
câmpuri ca antetul și nu se poate recunoaște. Un CSV fără nicio bară citibilă peste prețuri salvate de la altă sursă e
tratat ca fișierul stricat (prețurile salvate rămân, cu avertismentul care numește sursa lor).
Dividendele unui simbol cu prețurile din CSV vin doar din `SIMBOL_dividends.csv` de lângă ele; fără el, Yahoo nu
e întrebat (misiunea 35: comanda demo rămâne fără rețea), iar raportul spune „Dividende în modul CSV”.

## Pornire în VS Code (terminal PowerShell, în folderul clonei git)
```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-lock.txt -r requirements-dev.txt   # versiunile verificate + pytest, pyflakes, psutil
python -m pytest -m "not slow" --skip-medium -q
python -m streamlit run app.py        # aplicația din clonă (run_app.bat / START_AICI.bat cer uv.exe, adus doar de make_dist)
```
`START_AICI.bat` și `install.bat` sunt pentru pachetul construit cu `python tools/make_dist.py` (care descarcă
`uv.exe` la versiunea din `tools/uv_pin.toml`); într-o clonă fără `program/uv/uv.exe` ele se opresc cu mesajul despre
antivirus. `tools/bench.py` cere `psutil` (în `requirements-dev.txt`), iar baza lui (`out/m11/baseline.json`) se
creează cu `python tools/bench.py measure`.
Dacă PowerShell refuză activarea: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
Apoi: Ctrl+Shift+P → „Python: Select Interpreter" → alege `.venv`.

Dependențele pentru modulele viitoare: `requirements-next.txt`.

## Verificarea unei modificări (`tools/`)
```powershell
python tools/snapshot_run.py --cache-dir COPIE_CACHE --out out/run --standard   # SAP.DE, VOD.L, MC.PA offline, cifrele în JSON
python tools/diff_runs.py out/baseline_m2 out/run --text                       # fiecare diferență de cifră și de text
python tools/smoke_streamlit.py                                                # server Streamlit real: pornit, verificat, oprit
```
- `snapshot_run.py` nu descarcă nimic: citește doar cache-ul dat (folosește o COPIE a `data/cache`; pentru VOD.L
  trebuie să conțină și perechea `GBPEUR=X`). Rulările și baza stau în `out/`, care nu intră în git.
- `smoke_streamlit.py` pornește aplicația pe un port liber, cu directoare temporare (datele tale nu sunt atinse),
  verifică `/_stcore/health` și pagina principală, apoi oprește serverul și verifică eliberarea portului.
