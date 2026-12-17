# Preînregistrare — validarea predictivă a motorului quant_risk (misiunea 9)

Scris pe 29.10.2026, ÎNAINTE de descărcarea datelor și de orice rezultat; fixat prin commit + tag `val-prereg`.
Orice abatere de la acest document se raportează în `validation/out/VALIDARE.md` („Abateri de la preînregistrare”).
Orice schimbare de model făcută după ce testul final a fost văzut invalidează acel test final și se raportează ca atare.

## 1. Întrebarea

Probabilitățile pe care motorul aplicației le dă pentru „ținta înainte de stop” (și „stopul întâi”, „niciunul până
la orizont”), precum și percentilele randamentului la orizont, se potrivesc cu frecvențele realizate pe evenimente
mecanice, ieșite din date pe care motorul nu le-a văzut? Se testează probabilitățile BRUTE (fără costuri). Costurile,
dimensionarea, CFD-ul, finanțarea și închiderea forțată NU se testează aici.

## 2. Motorul testat (neschimbat)

- `simulation.Simulator(SimulationConfig).run(frame, TradeLevels, start_price=S0, path_analyzer=…)`, configurat ca în
  aplicație prin `pipeline.build_configs` (modelele GBM, bootstrap pe blocuri, GJR-GARCH(1,1)-t; `levels_mode
  ="intraday"`; `bootstrap_excursion="sampled"`; `MODEL_VERSION` 3), cu orizonturile 60 și 120 de bare.
- A doua variantă de niveluri pe ACELEAȘI traiectorii și uniforme: `levels_grid.make_grid_analyzer`.
- ATR(14) = `level_context.typical_daily_move` (media True Range pe 14 bare, ca în aplicație).
- Rezultatul real: aceleași convenții ca rejucarea istorică (`history_replay._adjusted_ohlc`,
  `history_replay._touch_from_ratios`, `instrument.execute_paths`): gap la deschidere → ieșire la deschidere, țintă și
  stop în aceeași bară → stop.
- Nicio funcție a motorului nu e reimplementată sau modificată pentru validare.

## 3. Universul

- Candidați: `validation/universe.csv` (104: 42 de acțiuni americane mari, 30 de acțiuni europene mari, 32 de ETF-uri
  mari, listă fixată aici). Date zilnice OHLC + Adj Close + volum + dividende din sursa existentă (`DataManager`,
  Yahoo), într-un cache separat (`validation/data/`, ignorat de git).
- Filtre (aplicate o dată, înainte de evenimente, raportate în `validation/out/data_quality.md`):
  1. istoric: prima bară cel târziu la 01.10.2011 (5 ani de calibrare + ATR înainte de 01.11.2016);
  2. lichiditate: mediana (volum × închidere) pe ultimul an ≥ 5 milioane (moneda instrumentului);
  3. fără goluri mari: nicio pauză > 10 zile calendaristice între două bare consecutive după 01.10.2011;
  4. date valide: `backtest_universe.validate_close` (niciun |log r| > ln 20 în perioada folosită); zilele cu
     |randament ajustat| > 40% sunt doar raportate.
- Survivorship bias: universul e ales după componența și notorietatea de AZI (supraviețuitori). Rezultatele nu spun
  nimic despre instrumente delistate sau prăbușite; se spune explicit în raport.

## 4. Evenimentele (reguli mecanice, long)

- Perioada intrărilor: 01.11.2016 – ultima bară disponibilă. Semnal la închiderea zilei t, intrare la DESCHIDEREA zilei
  t+1: S0 = Open ajustat (Open × Adj Close / Close) al zilei t+1.
- Familii: **A** — date pseudoaleatoare (după ce instrumentul e liber, așteptare geometrică cu media 20 de bare,
  sămânță CRC32(simbol, familie)); **B** — spargere: Close ajustat(t) > max(High ajustat) din barele t−20…t−1;
  **C** — revenire: Close ajustat(t) < min(Low ajustat) din barele t−20…t−1.
- Niveluri, ca multipli ai ATR(14) din ziua t (ATR absolut = fracția × Close ajustat(t)): **V1** stop = S0 − 1,5·ATR,
  țintă = S0 + 3·ATR; **V2** stop = S0 − 1·ATR, țintă = S0 + 2·ATR (ambele R = 2).
- Orizonturi: **H60** și **H120** bare de tranzacționare, numărate de la ziua intrării inclusiv.
- Un singur eveniment activ pe (instrument, familie): evenimentul e activ de la intrare până la ieșirea lui reală în
  setarea de referință (V1, H120: țintă, stop sau sfârșitul orizontului); următorul semnal al aceleiași familii poate
  fi cel mai devreme în ziua de după ieșire și la ≥ 10 bare după intrarea precedentă. (Interpretare: „pe instrument”
  = pe instrument și familie; familiile se pot suprapune în timp.)
- Fiecare eveniment are 4 vederi (V1/V2 × H60/H120), evaluate pe aceeași intrare.
- Se salvează: instrument, familie, data semnalului, data intrării, S0, ATR, volatilitatea anuală (fereastra de 5 ani),
  cluster = instrument × luna intrării, tipul (acțiune / ETF), regiunea (SUA / Europa).
- Rezultat real pe vedere: ținta întâi / stopul întâi / niciunul în orizont, plus randamentul la orizont
  (Close ajustat(intrare + H − 1) / S0 − 1, fără ieșiri).
- Cenzurare: o vedere al cărei orizont depășește ultima bară e CENZURATĂ: exclusă din toate metricile, numărată și
  raportată (inclusiv câte erau deja rezolvate). Excluderea tuturor cenzuratelor evită favorizarea ieșirilor rapide.
- Dacă numărul de evenimente depășește bugetul de calcul (secțiunea 6), se păstrează un subeșantion aleator
  determinist (sămânță fixă), stratificat pe familie, cu cel puțin 5 000 de evenimente; regula se aplică ÎNAINTE de
  orice predicție.

## 5. Predicțiile (walk-forward)

- Pentru fiecare eveniment, motorul primește DOAR barele până la ziua semnalului t inclusiv (nicio bară din ziua
  intrării sau de după); S0 = Open-ul zilei t+1 (prețul de execuție, ca `start_price` în aplicație).
- Fereastra de calibrare implicită 5 ani; sensibilitate 1 și 3 ani (doar cu deriva zero).
- Moduri de derivă (fereastra de 5 ani): **zero** (implicitul aplicației), **moderat** (prețul mediu crește cu 5%/an:
  `drift_mode="risk_free"`, rată 5%), **istoric** (media log-randamentelor din fereastră, doar din trecut).
- Pentru fiecare model și pentru mediana celor trei modele (ca în aplicație): P(țintă întâi), P(stop întâi),
  P(niciunul) = 1 − celelalte două; percentilele 5…95 ale randamentului la orizont, PIT-ul randamentului realizat (din
  eșantionul simulat al fiecărui model; „combinat” = amestec egal al celor trei eșantioane), randamentul mediu prezis.
- Semințe deterministe: CRC32(simbol, familie, data intrării, fereastră, derivă).
- Numărul de traiectorii per model: ales din cronometrarea a 50 de evenimente (NU din rezultate), cel mai mare din
  {2 000, 3 000, 5 000} cu care rularea completă încape în ~10 ore pe această mașină; minimum 2 000 (eroarea Monte
  Carlo a unei probabilități de ~1/3 ≤ 1,1 pp per model). Documentat înainte de rularea completă.

## 6. Împărțirea datelor

- **Dezvoltare:** intrări 01.11.2016 – 31.10.2022 (6 ani). **Test final:** intrări 01.11.2022 – ultima bară (4 ani).
- Purjare: o vedere de dezvoltare al cărei orizont se termină după 31.10.2022 e exclusă din metricile de dezvoltare
  (nu vede prețuri din perioada de test).
- Dezvoltarea servește la verificarea instrumentelor de măsură, la alegerea numărului de traiectorii și la potrivirea
  hărților de recalibrare opționale (secțiunea 9). Testul final se evaluează O SINGURĂ DATĂ, cu un fișier-lacăt
  (`validation/out/final_test.lock`); o a doua evaluare e refuzată de program și, dacă e forțată, raportată.

## 7. Metricile

- Diagrama de fiabilitate pentru P(țintă întâi): decile ale predicției și 10 intervale egale, cu benzi de încredere 95%
  prin bootstrap pe CLUSTERE (instrument × lună; 1 000 de reeșantionări), nu pe evenimente.
- Mărimea efectivă a eșantionului: n_eff = n × Var_iid / Var_cluster (varianța mediei frecvenței realizate).
- Scorul Brier și descompunerea Murphy (fiabilitate, rezoluție, incertitudine; 10 intervale egale); Brier skill score
  față de (i) rata de bază din DEZVOLTARE pe (familie, variantă, orizont) — referința onestă — și, informativ, rata de
  bază a eșantionului evaluat, și (ii) predicția geometrică (S0 − stop) / (țintă − stop) = 1/3 la ambele variante;
  log-loss; ECE (10 intervale egale); histograma de claritate; panta și interceptul de calibrare (regresie logistică
  a rezultatului pe logit(p); interceptul cu panta fixată la 1). Brier multiclasă pentru cele trei rezultate.
- Percentilele: acoperirea P5–P95 a randamentului realizat la orizont, PIT mediu și histograma PIT.
- Randamentul mediu prezis față de cel realizat, pe decile ale predicției și pe familii (cu IC prin bootstrap pe clustere).
- Stratificare: model, mod de derivă, fereastră, familie, variantă, orizont, regim de volatilitate (terțilele
  volatilității anuale a instrumentului, calculate pe dezvoltare), an, tip (acțiune / ETF), regiune (SUA / Europa).
- Extra (nu metrică principală): tabel de clasificare la pragul P(țintă întâi) ≥ 1/3 (echilibrul brut la R = 2).

## 8. Criterii de reușită (fixate acum)

Predictorul principal: **mediana celor trei modele, deriva zero, fereastra de 5 ani, varianta V1**, toate familiile
împreună; criteriile se verifică SEPARAT la H60 și la H120, pe testul final.

- **C1 — calibrarea medie:** |frecvența realizată − media predicțiilor| ≤ 3 pp pentru ținta întâi ȘI pentru stopul întâi.
- **C2 — panta de calibrare** a țintei întâi în [0,8; 1,25].
- **C3 — ECE** (10 intervale egale) al țintei întâi ≤ 0,03.
- **C4 — utilitate:** Brier skill score față de rata de bază din dezvoltare > 0 (estimarea punctuală; se raportează și
  intervalul de încredere prin bootstrap pe clustere).
- **C5 — percentilele** (amestecul celor trei modele, deriva zero): acoperirea P5–P95 în [85%; 95%] și PIT mediu în
  [0,45; 0,55].

„**Bine calibrat**” = C1, C2 și C3 îndeplinite la ambele orizonturi. „**Util peste rata de bază**” = C4 la ambele
orizonturi. C5 se raportează separat (percentilele). Rezultatul fiecărui criteriu se raportează ca atare (DA / NU),
inclusiv cele nefavorabile; nicio formulare „validat definitiv”.

## 9. Diagnostic și recalibrare opțională

Dacă un criteriu nu e îndeplinit: diagnosticul pe model, regim, familie și direcție (supra-/subestimare). Hărți de
recalibrare opționale pentru predictorul principal — izotonică (PAV) și Platt (logistică pe logit(p)) — potrivite DOAR
pe dezvoltare și evaluate o dată pe testul final, odată cu el. Nu se aplică în aplicație fără decizia autorului.

## 10. Ce NU se testează

Costuri, spread, comisioane, finanțare, închidere forțată, dimensionare, dividende în numerar, intrări short,
orizonturi peste 120 de bare, alte bare decât cele zilnice, instrumente în afara universului, regimuri absente din
2011–2026, setup-uri discreționare ale utilizatorului (regulile de aici sunt mecanice).
