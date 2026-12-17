# Validarea predictivă a motorului quant_risk

Raport generat din cifre; rezultatele principale sunt pe **testul final**. Preînregistrarea (criteriile, împărțirea, regulile) e fixată la tag-ul `val-prereg`, înaintea oricărei date.

## Pe scurt

- Rezultatele de mai jos sunt pe **testul final (evaluat o singură dată)**: 7.635 de evenimente pe 103 instrumente; n efectiv (clustere instrument × lună) 6.104 la 60 de zile și 6.157 la 120 de zile.
- **Bine calibrat** (C1–C3 la ambele orizonturi): **NU**. **Util** (C4: BSS > 0 față de rata de bază din dezvoltare, la ambele orizonturi): **NU**. **Percentilele** (C5): **NU**.
- La 60 de zile: ținta a fost atinsă întâi în 40,0% din cazuri, motorul a prezis în medie 32,9% (realizat − prezis +7,1 pp, IC 95% +5,9 pp … +8,3 pp); stopul întâi: 59,2% realizat față de 66,3% prezis.
- La 120 de zile: ținta a fost atinsă întâi în 40,7% din cazuri, motorul a prezis în medie 33,2% (realizat − prezis +7,5 pp, IC 95% +6,2 pp … +8,7 pp); stopul întâi: 59,2% realizat față de 66,7% prezis.
- Discriminarea: AUC 0,483 la 60 de zile și 0,487 la 120 de zile (0,5 = nicio separare); 80% dintre predicții între 32,0% și 33,9% la 60 de zile; rezoluția Brier 0,0005 / 0,0001 față de incertitudinea 0,240 → probabilitățile nu separă evenimentele care ating ținta de cele care ating stopul.
- Scorul Brier relativ (BSS): față de rata de bază din dezvoltare -0,023 / -0,024, față de raportul geometric 1/3 -0,005 / -0,001 (60 / 120 de zile; sub 0 = mai slab decât reperul).
- Percentilele randamentului (amestecul modelelor, deriva zero): acoperirea P5–P95 92,5% / 91,5%, peste P95 6,4% / 7,7%, sub P5 1,1% / 0,9%, PIT mediu 0,608 / 0,658 (60 / 120 de zile).

## Diagnostic (scris după dezvoltare, înaintea testului final; niciun model schimbat)

**1. Cu deriva zero, probabilitatea e în esență un raport de distanțe.** Pentru un preț fără tendință (media constantă) și ieșirea exact la niveluri, P(țintă înainte de stop) = (S0 − stop) / (țintă − stop), adică 1/3 pentru stop la 1,5 ATR și țintă la 3 ATR, indiferent de instrument. Motorul reproduce aproape exact acest raport: pe dezvoltare, 80% dintre predicțiile principale stau între 30,1% și 33,8% la 60 de zile, iar media e 31,9% (bootstrap-ul coboară puțin sub 1/3 prin atingerile intraday eșantionate).

**2. Nicio discriminare, la niciun model.** AUC-ul stă între 0,49 și 0,53 pentru toate cele 80 de combinații model × derivă × fereastră × variantă × orizont, iar rezoluția Brier e de cel mult 0,0006 față de o incertitudine de 0,24. Nici deriva istorică (care face predicțiile să varieze între instrumente) nu ordonează rezultatele: AUC 0,509 / 0,502. Randamentul mediu prezis cu deriva istorică merge, pe decile, de la −0,8% la +17,5% la 120 de zile, iar cel realizat de la 2,9% la 9,6%, fără o ordine clară în afara decilei de sus: diferențele de derivă istorică între instrumente sunt în mare parte zgomot.

**3. Abaterea medie vine din direcția pieței, nu din lățime.** Realizat 39,5% față de 31,9% prezis la 60 de zile. Deriva istorică închide abaterea medie (+0,8 / +0,4 pp), cea moderată de +5% o înjumătățește (+4,5 / +4,2 pp). Frecvența realizată variază mult de la an la an (la 60 de zile: 28% în 2022, 33% în 2018, ~48% în 2017 și 2019), deci depinde de perioadă, nu de setup. Percentilele au lățimea aproape corectă (acoperirea P5–P95 87,5% / 85,8% față de 90%), dar sunt deplasate în jos: 7,4% / 10,4% dintre rezultate peste P95 față de 5,0% / 3,8% sub P5. Cu deriva istorică deplasarea se inversează (sub P5 7,3% / 7,5%, peste P95 3,8% / 4,3%). Aceeași concluzie ca backtestul din 2015–2026 descris în notele de dezvoltare (nepublicate), acum pe 103 instrumente.

**4. Nici semnalele mecanice nu au schimbat rezultatul real.** Ținta întâi la 60 de zile: 39,0% (aleator), 40,0% (spargere), 39,5% (sub minimul de 20 de zile). Diferențele vizibile în date sunt pe regiune (SUA 40,7%, Europa 36,7%) și pe volatilitate (41,8% la treimea cea mai liniștită, 37,3% la cea mai volatilă), ambele compatibile cu o tendință pozitivă comună, mai puternică în SUA în acești ani și cu mai multă greutate la instrumentele liniștite. Motorul cu deriva zero dă aceeași predicție celor trei treimi de volatilitate (32,1% / 31,8% / 31,7%).

**Ce înseamnă pentru aplicație (de decis de autor, nimic aplicat):** cu deriva implicită zero, P(țintă înainte de stop) din aplicație e un reper, nu o estimare a șansei unui setup anume; aplicația o etichetează deja „reper fără avantaj”. Hărțile de recalibrare potrivite pe dezvoltare pot muta media spre frecvența din 2016–2022, dar nu pot adăuga discriminare; pe test ajută doar dacă direcția pieței seamănă cu cea din dezvoltare. Sunt evaluate o singură dată, mai jos, și NU sunt aplicate în aplicație.

## Pe testul final (scris după evaluarea unică din 30.10.2026; niciun model schimbat)

**5. Testul confirmă diagnosticul.** Realizat 40,0% / 40,7% față de 32,9% / 33,2% prezis (+7,1 / +7,5 pp, la 60 / 120 de zile); 80% dintre predicții între 32,0% și 33,9% la 60 de zile. AUC-ul stă între 0,48 și 0,52 pe toate cele 80 de combinații, rezoluția e de cel mult 0,0006. BSS față de rata de bază din dezvoltare −0,023 / −0,024: frecvența constantă din 2016–2022 (37–41% după familie și variantă) a prezis mai bine decât motorul; față de constanta 1/3, −0,005 / −0,001, adică practic la egalitate cu ea.

**6. Deriva istorică: media mai aproape, tot fără discriminare.** Diferența realizat − prezis +1,9 / +2,3 pp, AUC 0,504 / 0,513, BSS −0,006 / −0,005. Observație în afara criteriilor (predictorul preînregistrat are deriva zero): percentilele cu deriva istorică ar fi trecut pragurile C5 pe ambele perioade (dezvoltare: acoperire 88,9% / 88,1%, PIT 0,482 / 0,474; test: 94,5% / 94,8%, PIT 0,525 / 0,543), iar cu deriva zero nu (test: acoperire 92,5% / 91,5%, dar PIT 0,608 / 0,658, cu 6,4% / 7,7% peste P95 și 1,1% / 0,9% sub P5). Backtestul din 2015–2026 din notele de dezvoltare (nepublicate) a arătat însă că deriva istorică e prea optimistă pe unele simboluri și instabilă de la an la an.

**7. Hărțile de recalibrare nu aduc câștig.** Izotonica potrivită pe dezvoltare mută media la −0,2 / +0,2 pp, cu BSS −0,002 / −0,002; Platt dă BSS 0,000 / 0,000 pentru că devine practic o constantă egală cu frecvența din dezvoltare (de aici și pantele ei instabile, −13,9 / +11,7). Ambele doar înlocuiesc 1/3 cu frecvența din 2016–2022, care s-a întâmplat să fie aproape de cea din test.

**8. Straturile.** Familiile la 60 de zile: 39,5% (aleator), 39,5% (spargere), 41,5% (sub minimul de 20 de zile). Diferența pe regiune de pe dezvoltare a dispărut (SUA 40,0%, Europa 40,0%); treimea cea mai liniștită rămâne cea mai mare (42,3% / 38,5% / 39,9%). Pe ani: 38,7% (2023) … 41,4% (2025); lunile noiembrie–decembrie 2022 au 47,4% pe 308 evenimente.

## Ce s-a testat

- **103 instrumente** (71 acțiuni mari, 32 ETF-uri; 72 SUA, 31 Europa), date zilnice Yahoo până la 28.10.2026.
- Evenimente mecanice long, intrare la deschiderea zilei de după semnal: A pseudoaleator, B spargerea maximului de 20 de zile, C închiderea sub minimul de 20 de zile; stop / țintă la 1,5 / 3 ATR (V1) și 1 / 2 ATR (V2); orizonturi de 60 și 120 de zile de tranzacționare.
- Dezvoltare: intrări 01.11.2016–31.10.2022 (11.639 de evenimente evaluabile la predictorul principal); test final: intrări din 01.11.2022 (7.635 de evenimente evaluabile).
- Motorul aplicației neschimbat (GBM, bootstrap, GJR-GARCH; ținta / stopul și în timpul zilei), calibrat DOAR pe barele de dinaintea intrării; probabilități brute, fără costuri.
- 3.000 de traiectorii pe model (eroarea Monte Carlo ~0,9 pp pe model la p ≈ 1/3).

## Criteriile preînregistrate (testul final, evaluat o singură dată)

| Criteriu | H60 | H120 |
|---|---|---|
| C1 calibrarea medie (±3 pp) | **NU** — ținta +7,1 pp, stopul -7,2 pp (prag ±3 pp) | **NU** — ținta +7,5 pp, stopul -7,5 pp (prag ±3 pp) |
| C2 panta 0,8–1,25 | **NU** — panta -0,72 (IC -1,52 … 0,09; prag 0,8–1,25) | **NU** — panta -1,14 (IC -2,83 … 0,54; prag 0,8–1,25) |
| C3 ECE ≤ 0,03 | **NU** — ECE 0,071 (prag 0,03) | **NU** — ECE 0,075 (prag 0,03) |
| C4 BSS > 0 față de rata de bază | **NU** — BSS -0,023 (IC -0,030 … -0,017) | **NU** — BSS -0,024 (IC -0,030 … -0,017) |
| C5 percentile (P5–P95 85–95%, PIT 0,45–0,55) | **NU** — acoperire P5–P95 92,5%, PIT mediu 0,608 | **NU** — acoperire P5–P95 91,5%, PIT mediu 0,658 |

Lacătul testului: evaluarea la 2026-10-30T09:43:43 (commit e6fd35c); evaluări terminate: 1.

## Criteriile pe dezvoltare (repetiție, nu rezultatul final)

| Criteriu | H60 | H120 |
|---|---|---|
| C1 calibrarea medie (±3 pp) | **NU** — ținta +7,6 pp, stopul -5,8 pp (prag ±3 pp) | **NU** — ținta +7,4 pp, stopul -6,8 pp (prag ±3 pp) |
| C2 panta 0,8–1,25 | **NU** — panta 0,05 (IC -0,08 … 0,19; prag 0,8–1,25) | **NU** — panta -0,10 (IC -0,35 … 0,16; prag 0,8–1,25) |
| C3 ECE ≤ 0,03 | **NU** — ECE 0,076 (prag 0,03) | **NU** — ECE 0,074 (prag 0,03) |
| C4 BSS > 0 față de rata de bază | **NU** — BSS -0,027 (IC -0,034 … -0,021) | **NU** — BSS -0,025 (IC -0,031 … -0,019) |
| C5 percentile (P5–P95 85–95%, PIT 0,45–0,55) | **NU** — acoperire P5–P95 87,5%, PIT mediu 0,577 | **NU** — acoperire P5–P95 85,8%, PIT mediu 0,606 |

## Scorurile predictorului principal — testul final

Predictorul principal: mediana celor trei modele, deriva zero, fereastra de 5 ani, varianta V1, toate familiile; rata de bază de referință vine din dezvoltare (pe familie, variantă, orizont).

| Mărime | H60 | H120 |
|---|---|---|
| Vederi evaluate / n efectiv (clustere instrument × lună) | 7.635 / 6.104 | 7.156 / 6.157 |
| Frecvența realizată a țintei întâi | 40,0% | 40,7% |
| Predicția medie | 32,9% | 33,2% |
| Realizat − prezis (IC 95%) | +7,1 pp (+5,9 pp … +8,3 pp) | +7,5 pp (+6,2 pp … +8,7 pp) |
| Stopul întâi: realizat − prezis | -7,2 pp | -7,5 pp |
| Brier | 0,2456 | 0,2472 |
| … fiabilitate / rezoluție / incertitudine | 0,0060 / 0,0005 / 0,2400 | 0,0057 / 0,0001 / 0,2414 |
| BSS față de rata de bază din dezvoltare (IC 95%) | -0,023 (-0,030 … -0,017) | -0,024 (-0,030 … -0,017) |
| BSS față de rata de bază a eșantionului (informativ) | -0,024 | -0,024 |
| BSS față de predicția geometrică 1/3 | -0,005 | -0,001 |
| Log-loss | 0,6855 | 0,6886 |
| AUC (informativ, în afara preînregistrării; 0,5 = nu ordonează) | 0,483 | 0,487 |
| ECE (10 intervale egale) | 0,071 | 0,075 |
| Panta de calibrare (IC 95%) | -0,72 (-1,52 … 0,09) | -1,14 (-2,83 … 0,54) |
| Interceptul (panta fixată la 1) | 0,308 | 0,323 |
| Brier multiclasă (țintă / stop / niciunul) | 0,4994 | 0,4948 |
| Claritatea: abaterea standard a predicțiilor | 0,014 | 0,007 |

![Diagrama de fiabilitate (benzi prin bootstrap pe clustere instrument × lună) și claritatea.](figures/reliability_test.png)

*Diagrama de fiabilitate (benzi prin bootstrap pe clustere instrument × lună) și claritatea.*

## Unde se potrivește și unde nu

![Realizat − prezis pe straturi (IC 95%).](figures/strata_test.png)

*Realizat − prezis pe straturi (IC 95%).*

| Strat | Orizont | n | n efectiv | Realizat | Prezis | Diferența (IC 95%) | ECE | BSS (dezv.) |
|---|---|---|---|---|---|---|---|---|
| toate: toate | H60 | 7.635 | 6.104 | 40,0% | 32,9% | +7,1 pp (+5,9 pp … +8,3 pp) | 0,071 | -0,023 |
| familie: pseudoaleator | H60 | 2.995 | 2.981 | 39,5% | 32,8% | +6,7 pp (+5,1 pp … +8,5 pp) | 0,067 | -0,022 |
| familie: spargere 20 de zile | H60 | 2.813 | 2.775 | 39,5% | 33,1% | +6,5 pp (+4,7 pp … +8,3 pp) | 0,065 | -0,019 |
| familie: revenire sub minimul de 20 de zile | H60 | 1.827 | 1.827 | 41,5% | 32,8% | +8,7 pp (+6,3 pp … +10,8 pp) | 0,088 | -0,032 |
| tip: etf | H60 | 2.433 | 2.007 | 41,7% | 33,0% | +8,7 pp (+6,5 pp … +10,9 pp) | 0,087 | -0,034 |
| tip: stock | H60 | 5.202 | 4.288 | 39,2% | 32,9% | +6,4 pp (+5,0 pp … +7,8 pp) | 0,064 | -0,018 |
| regiune: EU | H60 | 2.303 | 1.946 | 40,0% | 32,8% | +7,2 pp (+5,0 pp … +9,3 pp) | 0,072 | -0,022 |
| regiune: US | H60 | 5.332 | 4.269 | 40,0% | 32,9% | +7,1 pp (+5,6 pp … +8,6 pp) | 0,071 | -0,024 |
| regim: 1 vol. mică | H60 | 1.448 | 1.245 | 42,3% | 32,9% | +9,4 pp (+6,8 pp … +12,3 pp) | 0,094 | -0,037 |
| regim: 2 vol. medie | H60 | 1.837 | 1.473 | 38,5% | 32,9% | +5,7 pp (+3,1 pp … +8,1 pp) | 0,057 | -0,015 |
| regim: 3 vol. mare | H60 | 4.350 | 3.622 | 39,9% | 32,9% | +6,9 pp (+5,4 pp … +8,6 pp) | 0,069 | -0,022 |
| toate: toate | H120 | 7.156 | 6.157 | 40,7% | 33,2% | +7,5 pp (+6,2 pp … +8,7 pp) | 0,075 | -0,024 |
| familie: pseudoaleator | H120 | 2.804 | 2.628 | 40,4% | 33,2% | +7,1 pp (+5,2 pp … +9,0 pp) | 0,071 | -0,022 |
| familie: spargere 20 de zile | H120 | 2.637 | 2.462 | 40,7% | 33,3% | +7,4 pp (+5,4 pp … +9,2 pp) | 0,074 | -0,023 |
| familie: revenire sub minimul de 20 de zile | H120 | 1.715 | 1.715 | 41,5% | 33,2% | +8,3 pp (+5,9 pp … +10,5 pp) | 0,084 | -0,028 |
| tip: etf | H120 | 2.275 | 1.806 | 42,9% | 33,3% | +9,6 pp (+7,2 pp … +11,8 pp) | 0,096 | -0,036 |
| tip: stock | H120 | 4.881 | 3.891 | 39,7% | 33,2% | +6,5 pp (+4,9 pp … +7,9 pp) | 0,065 | -0,018 |
| regiune: EU | H120 | 2.163 | 1.785 | 40,8% | 33,1% | +7,7 pp (+5,6 pp … +10,0 pp) | 0,077 | -0,024 |
| regiune: US | H120 | 4.993 | 3.849 | 40,7% | 33,3% | +7,4 pp (+5,9 pp … +8,9 pp) | 0,074 | -0,024 |
| regim: 1 vol. mică | H120 | 1.310 | 1.097 | 44,1% | 33,3% | +10,8 pp (+8,0 pp … +13,8 pp) | 0,108 | -0,042 |
| regim: 2 vol. medie | H120 | 1.716 | 1.310 | 39,0% | 33,2% | +5,8 pp (+3,0 pp … +8,3 pp) | 0,058 | -0,015 |
| regim: 3 vol. mare | H120 | 4.130 | 3.330 | 40,4% | 33,2% | +7,2 pp (+5,5 pp … +8,8 pp) | 0,072 | -0,022 |

### Pe ani

| Strat | Orizont | n | n efectiv | Realizat | Prezis | Diferența (IC 95%) | ECE | BSS (dezv.) |
|---|---|---|---|---|---|---|---|---|
| an: 2022 | H60 | 308 | 308 | 47,4% | 32,5% | +14,9 pp (+9,5 pp … +20,8 pp) | 0,149 | -0,068 |
| an: 2023 | H60 | 2.038 | 1.609 | 38,7% | 33,1% | +5,6 pp (+3,1 pp … +7,9 pp) | 0,056 | -0,015 |
| an: 2024 | H60 | 2.042 | 1.680 | 39,5% | 33,2% | +6,3 pp (+4,1 pp … +8,7 pp) | 0,063 | -0,017 |
| an: 2025 | H60 | 1.993 | 1.524 | 41,4% | 32,7% | +8,6 pp (+6,4 pp … +11,2 pp) | 0,086 | -0,033 |
| an: 2026 | H60 | 1.254 | 1.061 | 39,0% | 32,4% | +6,6 pp (+3,5 pp … +9,3 pp) | 0,066 | -0,021 |
| an: 2022 | H120 | 308 | 308 | 47,7% | 33,2% | +14,5 pp (+9,2 pp … +20,3 pp) | 0,145 | -0,059 |
| an: 2023 | H120 | 2.038 | 1.616 | 39,0% | 33,3% | +5,7 pp (+3,2 pp … +8,0 pp) | 0,057 | -0,014 |
| an: 2024 | H120 | 2.042 | 1.656 | 39,8% | 33,3% | +6,5 pp (+4,4 pp … +8,9 pp) | 0,065 | -0,017 |
| an: 2025 | H120 | 1.993 | 1.588 | 42,2% | 33,2% | +9,0 pp (+6,8 pp … +11,6 pp) | 0,090 | -0,032 |
| an: 2026 | H120 | 775 | 640 | 41,4% | 33,1% | +8,3 pp (+4,4 pp … +12,0 pp) | 0,084 | -0,031 |

![Modelele, derivele și ferestrele (varianta V1).](figures/predictors_test.png)

*Modelele, derivele și ferestrele (varianta V1).*

### Modele, derive, ferestre, variante

| Strat | Orizont | n | n efectiv | Realizat | Prezis | Diferența (IC 95%) | ECE | BSS (dezv.) |
|---|---|---|---|---|---|---|---|---|
| predictor / rulare / variantă: bootstrap · w1_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 32,7% | +8,0 pp (+6,7 pp … +9,2 pp) | 0,083 | -0,033 |
| predictor / rulare / variantă: bootstrap · w1_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 32,2% | +7,8 pp (+6,6 pp … +9,0 pp) | 0,080 | -0,032 |
| predictor / rulare / variantă: bootstrap · w1_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,2% | +6,1 pp (+4,9 pp … +7,3 pp) | 0,064 | -0,018 |
| predictor / rulare / variantă: bootstrap · w1_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,1% | +5,8 pp (+4,7 pp … +6,9 pp) | 0,062 | -0,017 |
| predictor / rulare / variantă: bootstrap · w3_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 32,8% | +7,9 pp (+6,6 pp … +9,1 pp) | 0,079 | -0,028 |
| predictor / rulare / variantă: bootstrap · w3_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 32,3% | +7,7 pp (+6,5 pp … +8,9 pp) | 0,077 | -0,029 |
| predictor / rulare / variantă: bootstrap · w3_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,3% | +6,0 pp (+4,7 pp … +7,2 pp) | 0,060 | -0,015 |
| predictor / rulare / variantă: bootstrap · w3_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,2% | +5,7 pp (+4,6 pp … +6,8 pp) | 0,057 | -0,014 |
| predictor / rulare / variantă: bootstrap · w5_historical · V1 | H120 | 7.156 | 6.157 | 40,7% | 38,8% | +1,9 pp (+0,6 pp … +3,1 pp) | 0,023 | -0,005 |
| predictor / rulare / variantă: bootstrap · w5_historical · V1 | H60 | 7.635 | 6.104 | 40,0% | 38,3% | +1,7 pp (+0,5 pp … +3,0 pp) | 0,024 | -0,008 |
| predictor / rulare / variantă: bootstrap · w5_historical · V2 | H120 | 7.156 | 6.120 | 39,3% | 38,0% | +1,3 pp (+0,1 pp … +2,5 pp) | 0,013 | 0,001 |
| predictor / rulare / variantă: bootstrap · w5_historical · V2 | H60 | 7.635 | 6.930 | 38,9% | 37,9% | +1,0 pp (-0,1 pp … +2,1 pp) | 0,012 | 0,001 |
| predictor / rulare / variantă: bootstrap · w5_moderate · V1 | H120 | 7.156 | 6.157 | 40,7% | 35,8% | +5,0 pp (+3,7 pp … +6,2 pp) | 0,054 | -0,012 |
| predictor / rulare / variantă: bootstrap · w5_moderate · V1 | H60 | 7.635 | 6.104 | 40,0% | 35,2% | +4,8 pp (+3,6 pp … +6,0 pp) | 0,051 | -0,014 |
| predictor / rulare / variantă: bootstrap · w5_moderate · V2 | H120 | 7.156 | 6.120 | 39,3% | 35,6% | +3,7 pp (+2,4 pp … +4,9 pp) | 0,040 | -0,005 |
| predictor / rulare / variantă: bootstrap · w5_moderate · V2 | H60 | 7.635 | 6.930 | 38,9% | 35,5% | +3,4 pp (+2,3 pp … +4,5 pp) | 0,039 | -0,004 |
| predictor / rulare / variantă: bootstrap · w5_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 33,0% | +7,7 pp (+6,5 pp … +8,9 pp) | 0,077 | -0,027 |
| predictor / rulare / variantă: bootstrap · w5_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 32,5% | +7,5 pp (+6,3 pp … +8,7 pp) | 0,075 | -0,028 |
| predictor / rulare / variantă: bootstrap · w5_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,5% | +5,8 pp (+4,6 pp … +7,0 pp) | 0,058 | -0,014 |
| predictor / rulare / variantă: bootstrap · w5_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,4% | +5,5 pp (+4,4 pp … +6,7 pp) | 0,055 | -0,013 |
| predictor / rulare / variantă: garch · w1_zero · V1 | H120 | 6.951 | 5.505 | 40,7% | 33,2% | +7,6 pp (+6,3 pp … +8,8 pp) | 0,076 | -0,025 |
| predictor / rulare / variantă: garch · w1_zero · V1 | H60 | 7.299 | 5.604 | 40,0% | 32,8% | +7,2 pp (+5,9 pp … +8,5 pp) | 0,072 | -0,024 |
| predictor / rulare / variantă: garch · w1_zero · V2 | H120 | 6.951 | 5.590 | 39,4% | 32,8% | +6,6 pp (+5,2 pp … +7,9 pp) | 0,066 | -0,017 |
| predictor / rulare / variantă: garch · w1_zero · V2 | H60 | 7.299 | 5.893 | 39,1% | 32,8% | +6,3 pp (+5,1 pp … +7,6 pp) | 0,063 | -0,016 |
| predictor / rulare / variantă: garch · w3_zero · V1 | H120 | 7.018 | 5.680 | 40,9% | 33,3% | +7,7 pp (+6,4 pp … +8,9 pp) | 0,077 | -0,025 |
| predictor / rulare / variantă: garch · w3_zero · V1 | H60 | 7.474 | 6.160 | 40,1% | 32,9% | +7,2 pp (+6,0 pp … +8,4 pp) | 0,072 | -0,024 |
| predictor / rulare / variantă: garch · w3_zero · V2 | H120 | 7.018 | 6.272 | 39,2% | 32,9% | +6,4 pp (+5,2 pp … +7,6 pp) | 0,064 | -0,015 |
| predictor / rulare / variantă: garch · w3_zero · V2 | H60 | 7.474 | 6.415 | 38,9% | 32,8% | +6,1 pp (+4,8 pp … +7,2 pp) | 0,061 | -0,014 |
| predictor / rulare / variantă: garch · w5_historical · V1 | H120 | 7.057 | 5.585 | 40,7% | 39,6% | +1,0 pp (-0,3 pp … +2,3 pp) | 0,043 | -0,009 |
| predictor / rulare / variantă: garch · w5_historical · V1 | H60 | 7.516 | 5.515 | 39,9% | 39,2% | +0,7 pp (-0,6 pp … +1,9 pp) | 0,046 | -0,010 |
| predictor / rulare / variantă: garch · w5_historical · V2 | H120 | 7.057 | 5.905 | 39,3% | 37,2% | +2,1 pp (+0,8 pp … +3,4 pp) | 0,034 | -0,003 |
| predictor / rulare / variantă: garch · w5_historical · V2 | H60 | 7.516 | 6.349 | 39,0% | 37,2% | +1,8 pp (+0,6 pp … +3,0 pp) | 0,034 | -0,003 |
| predictor / rulare / variantă: garch · w5_moderate · V1 | H120 | 7.057 | 5.585 | 40,7% | 36,0% | +4,7 pp (+3,3 pp … +6,0 pp) | 0,051 | -0,011 |
| predictor / rulare / variantă: garch · w5_moderate · V1 | H60 | 7.516 | 5.515 | 39,9% | 35,6% | +4,3 pp (+3,0 pp … +5,6 pp) | 0,049 | -0,011 |
| predictor / rulare / variantă: garch · w5_moderate · V2 | H120 | 7.057 | 5.905 | 39,3% | 34,7% | +4,6 pp (+3,3 pp … +5,8 pp) | 0,049 | -0,007 |
| predictor / rulare / variantă: garch · w5_moderate · V2 | H60 | 7.516 | 6.349 | 39,0% | 34,7% | +4,3 pp (+3,1 pp … +5,5 pp) | 0,045 | -0,006 |
| predictor / rulare / variantă: garch · w5_zero · V1 | H120 | 7.057 | 5.585 | 40,7% | 33,3% | +7,4 pp (+6,1 pp … +8,7 pp) | 0,074 | -0,023 |
| predictor / rulare / variantă: garch · w5_zero · V1 | H60 | 7.516 | 5.515 | 39,9% | 32,9% | +7,1 pp (+5,7 pp … +8,3 pp) | 0,071 | -0,023 |
| predictor / rulare / variantă: garch · w5_zero · V2 | H120 | 7.057 | 5.905 | 39,3% | 32,8% | +6,4 pp (+5,2 pp … +7,7 pp) | 0,064 | -0,016 |
| predictor / rulare / variantă: garch · w5_zero · V2 | H60 | 7.516 | 6.349 | 39,0% | 32,8% | +6,1 pp (+4,9 pp … +7,4 pp) | 0,061 | -0,015 |
| predictor / rulare / variantă: gbm · w1_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 33,3% | +7,4 pp (+6,1 pp … +8,6 pp) | 0,074 | -0,023 |
| predictor / rulare / variantă: gbm · w1_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 33,1% | +6,9 pp (+5,8 pp … +8,1 pp) | 0,069 | -0,022 |
| predictor / rulare / variantă: gbm · w1_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,3% | +6,0 pp (+4,7 pp … +7,2 pp) | 0,060 | -0,013 |
| predictor / rulare / variantă: gbm · w1_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,3% | +5,6 pp (+4,5 pp … +6,8 pp) | 0,056 | -0,012 |
| predictor / rulare / variantă: gbm · w3_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 33,3% | +7,4 pp (+6,2 pp … +8,6 pp) | 0,074 | -0,023 |
| predictor / rulare / variantă: gbm · w3_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 33,1% | +6,9 pp (+5,8 pp … +8,2 pp) | 0,069 | -0,022 |
| predictor / rulare / variantă: gbm · w3_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,3% | +6,0 pp (+4,8 pp … +7,2 pp) | 0,061 | -0,014 |
| predictor / rulare / variantă: gbm · w3_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,2% | +5,7 pp (+4,6 pp … +6,8 pp) | 0,057 | -0,012 |
| predictor / rulare / variantă: gbm · w5_historical · V1 | H120 | 7.156 | 6.157 | 40,7% | 37,2% | +3,5 pp (+2,3 pp … +4,7 pp) | 0,037 | -0,006 |
| predictor / rulare / variantă: gbm · w5_historical · V1 | H60 | 7.635 | 6.104 | 40,0% | 37,0% | +3,0 pp (+1,8 pp … +4,2 pp) | 0,034 | -0,007 |
| predictor / rulare / variantă: gbm · w5_historical · V2 | H120 | 7.156 | 6.120 | 39,3% | 35,8% | +3,5 pp (+2,2 pp … +4,7 pp) | 0,035 | -0,003 |
| predictor / rulare / variantă: gbm · w5_historical · V2 | H60 | 7.635 | 6.930 | 38,9% | 35,8% | +3,1 pp (+2,0 pp … +4,2 pp) | 0,031 | -0,002 |
| predictor / rulare / variantă: gbm · w5_moderate · V1 | H120 | 7.156 | 6.157 | 40,7% | 35,0% | +5,7 pp (+4,4 pp … +6,9 pp) | 0,058 | -0,011 |
| predictor / rulare / variantă: gbm · w5_moderate · V1 | H60 | 7.635 | 6.104 | 40,0% | 34,8% | +5,2 pp (+4,0 pp … +6,4 pp) | 0,053 | -0,011 |
| predictor / rulare / variantă: gbm · w5_moderate · V2 | H120 | 7.156 | 6.120 | 39,3% | 34,3% | +4,9 pp (+3,7 pp … +6,2 pp) | 0,050 | -0,007 |
| predictor / rulare / variantă: gbm · w5_moderate · V2 | H60 | 7.635 | 6.930 | 38,9% | 34,3% | +4,6 pp (+3,4 pp … +5,7 pp) | 0,046 | -0,006 |
| predictor / rulare / variantă: gbm · w5_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 33,3% | +7,4 pp (+6,2 pp … +8,6 pp) | 0,074 | -0,024 |
| predictor / rulare / variantă: gbm · w5_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 33,1% | +6,9 pp (+5,7 pp … +8,1 pp) | 0,069 | -0,022 |
| predictor / rulare / variantă: gbm · w5_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,2% | +6,1 pp (+4,8 pp … +7,3 pp) | 0,061 | -0,014 |
| predictor / rulare / variantă: gbm · w5_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,2% | +5,7 pp (+4,7 pp … +6,9 pp) | 0,057 | -0,012 |
| predictor / rulare / variantă: median · w1_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 33,2% | +7,5 pp (+6,3 pp … +8,8 pp) | 0,076 | -0,024 |
| predictor / rulare / variantă: median · w1_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 32,9% | +7,1 pp (+6,0 pp … +8,4 pp) | 0,072 | -0,023 |
| predictor / rulare / variantă: median · w1_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,1% | +6,2 pp (+4,9 pp … +7,4 pp) | 0,062 | -0,014 |
| predictor / rulare / variantă: median · w1_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,1% | +5,8 pp (+4,7 pp … +7,0 pp) | 0,059 | -0,013 |
| predictor / rulare / variantă: median · w3_zero · V1 | H120 | 7.156 | 6.157 | 40,7% | 33,2% | +7,5 pp (+6,2 pp … +8,7 pp) | 0,075 | -0,024 |
| predictor / rulare / variantă: median · w3_zero · V1 | H60 | 7.635 | 6.104 | 40,0% | 32,9% | +7,1 pp (+6,0 pp … +8,4 pp) | 0,071 | -0,024 |
| predictor / rulare / variantă: median · w3_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,1% | +6,1 pp (+4,9 pp … +7,4 pp) | 0,061 | -0,015 |
| predictor / rulare / variantă: median · w3_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,1% | +5,8 pp (+4,7 pp … +6,9 pp) | 0,058 | -0,013 |
| predictor / rulare / variantă: median · w5_historical · V1 | H120 | 7.156 | 6.157 | 40,7% | 38,4% | +2,3 pp (+1,1 pp … +3,5 pp) | 0,026 | -0,005 |
| predictor / rulare / variantă: median · w5_historical · V1 | H60 | 7.635 | 6.104 | 40,0% | 38,1% | +1,9 pp (+0,8 pp … +3,2 pp) | 0,026 | -0,006 |
| predictor / rulare / variantă: median · w5_historical · V2 | H120 | 7.156 | 6.120 | 39,3% | 36,9% | +2,3 pp (+1,1 pp … +3,6 pp) | 0,024 | -0,001 |
| predictor / rulare / variantă: median · w5_historical · V2 | H60 | 7.635 | 6.930 | 38,9% | 36,9% | +2,0 pp (+0,9 pp … +3,1 pp) | 0,022 | -0,001 |
| predictor / rulare / variantă: median · w5_moderate · V1 | H120 | 7.156 | 6.157 | 40,7% | 35,6% | +5,1 pp (+3,9 pp … +6,4 pp) | 0,054 | -0,010 |
| predictor / rulare / variantă: median · w5_moderate · V1 | H60 | 7.635 | 6.104 | 40,0% | 35,2% | +4,8 pp (+3,6 pp … +6,0 pp) | 0,051 | -0,011 |
| predictor / rulare / variantă: median · w5_moderate · V2 | H120 | 7.156 | 6.120 | 39,3% | 34,8% | +4,5 pp (+3,2 pp … +5,7 pp) | 0,046 | -0,006 |
| predictor / rulare / variantă: median · w5_moderate · V2 | H60 | 7.635 | 6.930 | 38,9% | 34,8% | +4,1 pp (+3,0 pp … +5,2 pp) | 0,043 | -0,005 |
| predictor / rulare / variantă: median · w5_zero · V2 | H120 | 7.156 | 6.120 | 39,3% | 33,1% | +6,1 pp (+4,9 pp … +7,4 pp) | 0,061 | -0,015 |
| predictor / rulare / variantă: median · w5_zero · V2 | H60 | 7.635 | 6.930 | 38,9% | 33,1% | +5,8 pp (+4,7 pp … +6,9 pp) | 0,058 | -0,013 |

## Percentilele randamentului la orizont

| Predictor | Rulare | Orizont | n | Acoperire P5–P95 | peste P95 | sub P5 | PIT mediu |
|---|---|---|---|---|---|---|---|
| amestec | w5_historical | H120 | 7.156 | 94,8% | 3,2% | 2,0% | 0,543 |
| bootstrap | w5_historical | H120 | 7.156 | 93,9% | 3,7% | 2,4% | 0,544 |
| garch | w5_historical | H120 | 7.057 | 94,0% | 4,0% | 2,0% | 0,533 |
| gbm | w5_historical | H120 | 7.156 | 95,3% | 2,7% | 2,1% | 0,550 |
| amestec | w5_moderate | H120 | 7.156 | 93,4% | 5,3% | 1,3% | 0,607 |
| bootstrap | w5_moderate | H120 | 7.156 | 93,0% | 5,6% | 1,4% | 0,607 |
| garch | w5_moderate | H120 | 7.057 | 91,9% | 6,8% | 1,3% | 0,603 |
| gbm | w5_moderate | H120 | 7.156 | 94,5% | 4,4% | 1,2% | 0,611 |
| amestec | w5_zero | H120 | 7.156 | 91,5% | 7,7% | 0,9% | 0,658 |
| bootstrap | w5_zero | H120 | 7.156 | 90,9% | 8,1% | 1,0% | 0,659 |
| garch | w5_zero | H120 | 7.057 | 89,1% | 10,0% | 0,9% | 0,657 |
| gbm | w5_zero | H120 | 7.156 | 92,9% | 6,3% | 0,8% | 0,659 |
| amestec | w5_historical | H60 | 7.635 | 94,5% | 3,4% | 2,1% | 0,525 |
| bootstrap | w5_historical | H60 | 7.635 | 93,7% | 3,9% | 2,4% | 0,526 |
| garch | w5_historical | H60 | 7.516 | 93,3% | 4,4% | 2,2% | 0,517 |
| gbm | w5_historical | H60 | 7.635 | 94,8% | 3,1% | 2,1% | 0,533 |
| amestec | w5_moderate | H60 | 7.635 | 93,8% | 4,8% | 1,3% | 0,570 |
| bootstrap | w5_moderate | H60 | 7.635 | 93,1% | 5,5% | 1,5% | 0,570 |
| garch | w5_moderate | H60 | 7.516 | 92,2% | 6,3% | 1,5% | 0,566 |
| gbm | w5_moderate | H60 | 7.635 | 94,7% | 4,1% | 1,2% | 0,575 |
| amestec | w5_zero | H60 | 7.635 | 92,5% | 6,4% | 1,1% | 0,608 |
| bootstrap | w5_zero | H60 | 7.635 | 91,9% | 7,0% | 1,1% | 0,608 |
| garch | w5_zero | H60 | 7.516 | 90,7% | 8,3% | 1,0% | 0,605 |
| gbm | w5_zero | H60 | 7.635 | 93,5% | 5,5% | 1,0% | 0,610 |

![Histograma PIT (uniformă = calibrată).](figures/pit_test.png)

*Histograma PIT (uniformă = calibrată).*

## Randamentul mediu prezis față de cel realizat

![Deriva istorică (singura care dă predicții diferite de zero); decile, IC prin bootstrap pe clustere.](figures/mean_return_test.png)

*Deriva istorică (singura care dă predicții diferite de zero); decile, IC prin bootstrap pe clustere.*

## Recalibrare opțională (potrivită pe dezvoltare, evaluată pe test)

| Orizont | Harta (potrivită pe dezvoltare) | Diferența realizat − prezis | ECE | Panta | Brier | BSS (dezv.) |
|---|---|---|---|---|---|---|
| H60 | fără | +7,1 pp | 0,071 | -0,72 | 0,2456 | -0,023 |
| H60 | izotonică | -0,2 pp | 0,021 | -1,15 | 0,2406 | -0,002 |
| H60 | Platt | +0,4 pp | 0,004 | -13,94 | 0,2400 | 0,000 |
| H120 | fără | +7,5 pp | 0,075 | -1,14 | 0,2472 | -0,024 |
| H120 | izotonică | +0,2 pp | 0,015 | -1,11 | 0,2420 | -0,002 |
| H120 | Platt | +0,6 pp | 0,006 | 11,70 | 0,2414 | 0,000 |

Hărțile NU sunt aplicate în aplicație; decizia aparține autorului.

## Extra: clasificarea la pragul 1/3 (nu e metrica principală)

| Orizont | Prag | Pozitive prezise | Precizie | Sensibilitate | Acuratețe | Rata de bază |
|---|---|---|---|---|---|---|
| H60 | P(țintă întâi) ≥ 1/3 | 37,5% | 38,9% | 36,4% | 51,7% | 40,0% |
| H120 | P(țintă întâi) ≥ 1/3 | 46,1% | 39,9% | 45,1% | 49,9% | 40,7% |

## Limite

- **Survivorship bias:** universul e ales după componența de azi; instrumentele delistate sau prăbușite lipsesc.
- **Dependență:** evenimentele se suprapun în timp între instrumente și familii; intervalele folosesc bootstrap pe clustere instrument × lună, dar corelația între instrumente în aceeași lună (piața) nu e eliminată complet.
- **Reguli mecanice:** setup-urile utilizatorului (discreționare) pot avea altă calibrare.
- **Regimuri:** 2016–2026 conține o piață predominant crescătoare cu câteva crize scurte; alte regimuri pot da alte rezultate.
- **Orizonturi și instrumente:** doar 60 și 120 de zile, bare zilnice, long, acțiuni și ETF-uri mari.
- **Netestat aici:** costurile, spread-ul, finanțarea și închiderea forțată CFD, dimensionarea, dividendele în numerar, intrările short.
- **Intrarea la deschidere:** simularea pornește de la S0 = Open-ul zilei de intrare, dar primul pas e tratat ca o zi întreagă de volatilitate (aproximare).
- Nicio afirmație de tip „validat definitiv”: rezultatul spune cum s-au comportat probabilitățile pe aceste evenimente, în această perioadă.

## Abateri de la preînregistrare

- Numărul de traiectorii: prima estimare (un singur proces, eficiență paralelă presupusă 80%) indica 5 000; măsurarea paralelă pe 400 de evenimente a arătat ~16 h pe acest procesor (i7-1255U, nuclee hibride, 15 W), deci, după aceeași regulă (cel mai mare număr care încape în ~10 h), 3 000. Decizie luată din timp, înaintea oricărei predicții folosite în rezultate.
- ROG.SW nu a returnat date la Yahoo (două încercări) → scos prin filtrul de date; universul final are 103 instrumente.

## Paragraf propus pentru „Despre și limite” (de aprobat de autor)

> **Cât de bine prezice motorul „ținta înainte de stop”.** Am comparat probabilitățile motorului cu rezultatul real a 7.635 de setup-uri mecanice (long, stop / țintă la 1,5 / 3 ATR) pe 103 acțiuni și ETF-uri mari din SUA și Europa, cu parametrii estimați doar din trecut. Pe ultimii patru ani (intrări din 01.11.2022, evaluați o singură dată), ținta a fost atinsă întâi în 40,7% din cele 7.156 de setup-uri cu 120 de zile de tranzacționare complete; motorul, cu deriva zero, a prezis în medie 33,2%. Probabilitățile au fost aproape aceleași pentru toate setup-urile și nu le-au deosebit pe cele care au atins ținta de cele care au atins stopul (AUC 0,49; 0,5 = nicio separare): folosește-le ca reper, nu ca semnal de calitate a setup-ului. Calibrarea a fost în afara pragurilor fixate dinainte. Testul nu acoperă costurile, setup-urile discreționare, instrumentele delistate și alte perioade de piață.

> **How well the engine predicts “target before stop”.** We compared the engine's probabilities with the actual outcome of 7,635 mechanical setups (long, stop / target at 1.5 / 3 ATR) on 103 large US and European stocks and ETFs, with parameters estimated from the past only. Over the last four years (entries from 1 Nov 2022, evaluated once), the target was hit first in 40.7% of the 7,156 setups with 120 complete trading days; the engine, with zero drift, predicted 33.2% on average. The probabilities were almost the same for every setup and did not tell apart the ones that hit the target from the ones that hit the stop (AUC 0.49; 0.5 = no separation): use them as a reference point, not as a signal of setup quality. Calibration was outside the thresholds fixed in advance. The test does not cover costs, discretionary setups, delisted instruments or other market periods.

## Reproducere

```
python validation/data.py            # datele (o dată, cu rețea)
python validation/events.py          # evenimentele și rezultatul real
python validation/timing.py          # cronometrarea (alegerea traiectoriilor)
python validation/predict.py --paths 3000 --workers 10 --split dev
python validation/predict.py --paths 3000 --workers 10 --split test
python validation/evaluate.py --split dev
python validation/evaluate.py --split test --final   # O SINGURĂ DATĂ
python validation/report.py
python validation/run_smoke.py       # verificarea rapidă după o schimbare de model (300 de evenimente, ~1 min)
```
