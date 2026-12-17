# Preînregistrare — calibrarea probabilității de atingere a unei bariere în jos (misiunea 10)

Fixată la tag-ul `m10-prereg`, ÎNAINTEA oricărei predicții sau comparații cu rezultatul real. Orice abatere ulterioară
se scrie în raport, la „Abateri de la preînregistrare”.

## 1. Întrebarea
Cât de bine prezice motorul aplicației P(prețul atinge, în H zile de tranzacționare, un prag cu d% sub prețul de
intrare)? Aceasta e logica din spatele stopului, a avertizării de marjă și a închiderii forțate CFD: în aplicație toate
trei sunt o barieră de preț verificată cu ACELAȘI mecanism de atingere (`simulation.Simulator._touches`: pod brownian
între închideri pentru GBM și GJR-GARCH, Low-ul zilei eșantionate pentru bootstrap; `instrument._margin_barrier_touch`
folosește același Low la bootstrap și aceeași formulă de pod la celelalte). Întrebarea secundară: subestimează sau
supraestimează motorul cozile (pragurile adânci), în ce regimuri și cu cât.

## 2. Date și evenimente
- Universul, datele și cache-ul misiunii 9 (103 instrumente: 71 acțiuni mari, 32 ETF-uri; SUA + Europa; bare zilnice
  Yahoo până la 28.10.2026, prețuri ajustate). Nicio descărcare nouă.
- Evenimentele: intrările misiunii 9 (`validation/work/events.parquet`), aceleași S0 (Open-ul ajustat al zilei de
  intrare) și aceeași zi a semnalului (motorul vede DOAR barele până la ea, inclusiv).
- **Setul principal: familia A** (intrări pseudoaleatoare, 7 952), fiindcă nu e condiționată de un semnal de preț.
- **Setul secundar (dacă timpul permite, raportat separat): familiile B și C** (după spargerea maximului / închiderea
  sub minimul de 20 de zile), deduplicate pe (instrument, zi de intrare) față de A.

## 3. Pragurile și orizonturile
- d ∈ {3%, 5%, 7,5%, 10%, 12,5%, 15%, 20%, 25%}; bariera = S0 × (1 − d). Pragurile ≥ 15% sunt „cozile”.
- H ∈ {60, 120, 250} de bare (zile de tranzacționare), bara de intrare inclusă.

## 4. Rezultatul real (fără parametri)
- **Intraday:** atins dacă min(Low ajustat) ≤ barieră pe barele intrare … intrare + H − 1 (un gap la deschidere sub
  barieră e atingere: Low ≤ Open). Low ajustat = Low × Adj Close / Close (`history_replay._adjusted_ohlc`).
- **Pe închideri:** atins dacă min(Adj Close) ≤ barieră pe aceleași bare.
- **Cenzurare:** o vedere al cărei orizont trece de ultima bară e exclusă, chiar dacă bariera fusese atinsă (altfel s-ar
  favoriza atingerile rapide); numărul cenzurat e raportat.

## 5. Predicțiile (motorul aplicației, nemodificat)
- `Simulator.run` cu configurația din `pipeline.build_configs` (ca în aplicație: `levels_mode="intraday"`, bootstrap
  `sampled`), S0 = `start_price`, un stop tehnic la 3% (ca să existe uniformele de atingere) și ținta foarte departe;
  un `PathAnalyzer` citește TOATE traiectoriile și, prin `touch_fn(ratio, levels=(None, 1 − d))` (aceleași uniforme și
  același mecanism ca stopul și închiderea forțată), calculează P(atins intraday) și P(atins pe închideri) pentru fiecare
  d și H. Nimic din simulare nu e reimplementat.
- Modele: GBM, bootstrap, GJR-GARCH(1,1)-t și **mediana celor trei** (convenția aplicației).
- Rulări: fereastra de calibrare 1, 3 și 5 ani cu deriva zero (implicitul aplicației); plus 5 ani cu deriva istorică,
  doar ca diagnostic (separă efectul derivei de lățimea cozilor).
- Semințe deterministe CRC32(simbol, familie, dată, fereastră, derivă), ca în misiunea 9.
- Numărul de traiectorii: cel mai mare din {1 000, 2 000, 3 000} pentru care setul principal încape în ~8 h pe acest
  calculator, măsurat în paralel pe 40 de evenimente (regula misiunii 9).

## 6. Metricile
Pe fiecare celulă (model × rulare × prag × orizont × mod intraday / pe închideri):
- frecvența realizată, predicția medie, diferența realizat − prezis (pp) și raportul realizat / prezis, cu IC 95% prin
  bootstrap pe clustere instrument × lună (1 000 de reeșantionări); n și n efectiv;
- Brier, scorul față de constanta = frecvența eșantionului (informativ), ECE (10 intervale egale), AUC (dacă
  probabilitățile ordonează instrumentele / momentele mai riscante), diagrama de fiabilitate pe decile (celulele
  principale);
- verificarea podului: (P intraday − P pe închideri) prezis față de realizat.
- **Predictorul principal:** mediana modelelor, fereastra de 5 ani, deriva zero, intraday.

## 7. Verdictul pe celulă (fixat acum)
- „date insuficiente”: sub 20 de atingeri reale SAU sub 20 de atingeri așteptate (n × predicția medie);
- „în limite”: IC 95% al diferenței conține 0;
- „abatere mică”: IC exclude 0, dar raportul realizat / prezis e între 0,8 și 1,25;
- **„subestimează”**: IC peste 0 și raportul ≥ 1,25 (motorul dă o probabilitate prea mică);
- **„supraestimează”**: IC sub 0 și raportul ≤ 0,8.
„Cât” = diferența în pp și raportul, cu IC.

## 8. Straturi (regimuri), toate cunoscute la intrare
Tipul (acțiune / ETF), regiunea, treimea de volatilitate (σ anuală pe 5 ani; limitele din setul principal), volatilitatea
recentă față de cea pe 5 ani (σ 63 de bare / σ 5 ani: < 0,8 liniștit, 0,8–1,25 normal, > 1,25 agitat), distanța față
de maximul pe 252 de bare (< 5%, 5–15%, > 15%), perioada (2016–2019, 2020, 2021, 2022, 2023–2026).

## 9. Limite știute dinainte
Survivorship bias (componența de azi); 2016–2026 predominant crescătoare, deci deriva zero va supraestima atingerile în
jos dacă tendința nu e modelată — de aceea rularea cu deriva istorică; evenimentele se suprapun în timp între
instrumente (piața); primul pas al simulării e o zi întreagă, deși intrarea e la Open; fără costuri (logica de marjă
depinde și de levier / marjă, aici doar bariera de preț).
