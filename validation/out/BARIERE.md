# Calibrarea probabilității de atingere a unei bariere în jos

Raport generat din cifre. Preînregistrarea (`validation/BARRIER_PREREGISTRATION.md`, tag `m10-prereg`) a fixat pragurile, orizonturile, metricile și regula verdictului înaintea oricărei predicții. Aceasta e calibrarea logicii de stop, avertizare de marjă și închidere forțată din aplicație: toate trei sunt o barieră de preț verificată cu același mecanism de atingere (pod brownian între închideri la GBM și GJR-GARCH, Low-ul zilei eșantionate la bootstrap).

## Pe scurt

- **7.952 de intrări** pseudoaleatoare pe 103 instrumente; pe celula de referință (−10%, 120 de zile) n = 7.572, n efectiv 6.650 (clustere instrument × lună). Fiecare celulă: 8 praguri × 3 orizonturi × intraday / pe închideri.
- **60 de zile**, realizat / prezis (mediana modelelor, 5 ani, derivă zero, intraday): −3%: 67,2% / 75,1% (×0,90); −5%: 51,6% / 61,0% (×0,85); −7,5%: 37,1% / 45,8% (×0,81); −10%: 26,4% / 33,5% (×0,79); −12,5%: 19,1% / 24,0% (×0,79); −15%: 13,4% / 16,9% (×0,79); −20%: 6,9% / 8,1% (×0,85); −25%: 4,0% / 3,7% (×1,07).
- **120 de zile**, realizat / prezis (mediana modelelor, 5 ani, derivă zero, intraday): −3%: 74,2% / 82,4% (×0,90); −5%: 61,3% / 71,9% (×0,85); −7,5%: 48,2% / 59,8% (×0,81); −10%: 38,0% / 48,8% (×0,78); −12,5%: 30,1% / 39,2% (×0,77); −15%: 23,0% / 31,0% (×0,74); −20%: 13,9% / 18,7% (×0,74); −25%: 8,4% / 10,7% (×0,78).
- **250 de zile**, realizat / prezis (mediana modelelor, 5 ani, derivă zero, intraday): −3%: 79,5% / 87,9% (×0,90); −5%: 69,4% / 80,6% (×0,86); −7,5%: 59,0% / 71,7% (×0,82); −10%: 50,0% / 63,2% (×0,79); −12,5%: 42,7% / 55,1% (×0,78); −15%: 35,9% / 47,6% (×0,75); −20%: 24,4% / 34,5% (×0,71); −25%: 16,8% / 24,1% (×0,70).
- **GBM** (5 ani, derivă zero, intraday) — praguri sub 15%: 8 supraestimează, 7 abatere mică (din 15 celule: 5 praguri × 3 orizonturi); cozile (≥ 15%): 7 supraestimează, 2 abatere mică (din 9 celule).
- **bootstrap** (5 ani, derivă zero, intraday) — praguri sub 15%: 5 supraestimează, 10 abatere mică (din 15 celule: 5 praguri × 3 orizonturi); cozile (≥ 15%): 6 supraestimează, 2 abatere mică, 1 în limite (din 9 celule).
- **GJR-GARCH** (5 ani, derivă zero, intraday) — praguri sub 15%: 15 abatere mică (din 15 celule: 5 praguri × 3 orizonturi); cozile (≥ 15%): 6 supraestimează, 3 abatere mică (din 9 celule).
- **mediana modelelor** (5 ani, derivă zero, intraday) — praguri sub 15%: 6 supraestimează, 9 abatere mică (din 15 celule: 5 praguri × 3 orizonturi); cozile (≥ 15%): 7 supraestimează, 1 abatere mică, 1 în limite (din 9 celule).
- Fereastra **1 an, derivă zero** (mediana): cozile 6 supraestimează, 2 abatere mică, 1 în limite; corpul 1 supraestimează, 14 abatere mică.
- Fereastra **3 ani, derivă zero** (mediana): cozile 7 supraestimează, 1 abatere mică, 1 în limite; corpul 6 supraestimează, 9 abatere mică.
- Deriva istorică (diagnostic) la −10% / 120 de zile: prezis 37,4% față de 48,8% cu deriva zero; realizat 38,0% (×1,02 față de ×0,78). Cozile cu deriva istorică: 1 subestimează, 6 abatere mică, 2 în limite.
- Atingerea între închideri (−10%, 120 de zile, mediana): prezisă +4,0 pp față de închideri, realizată +3,7 pp (diferența −0,3 pp, IC −0,7 pp … +0,2 pp).
- Regimurile în care mediana subestimează cozile (≥ 15%, 5 ani, intraday): perioada: 2020, −25% la 60 de zile 19,6% față de 4,2% (×4,70); perioada: 2020, −20% la 60 de zile 23,8% față de 8,5% (×2,81); volatilitate (5 ani): 1 mică, −20% la 60 de zile 4,3% față de 1,6% (×2,67); volatilitate (5 ani): 1 mică, −25% la 120 de zile 5,5% față de 2,2% (×2,44).
- Regimurile în care mediana supraestimează cozile: perioada: 2023–2026, −25% la 250 de zile 9,3% față de 29,9% (×0,31); perioada: 2023–2026, −25% la 120 de zile 5,1% față de 13,8% (×0,37); perioada: 2023–2026, −20% la 250 de zile 15,4% față de 40,7% (×0,38); perioada: 2021, −20% la 60 de zile 3,3% față de 8,4% (×0,39).

## Diagnosticul (scris după evaluare, 30.10.2026; niciun model schimbat)

**1. Cu setările aplicației (derivă zero), motorul SUPRAESTIMEAZĂ în medie atingerea barierelor în jos, nu o subestimează.** Mediana modelelor, fereastra de 5 ani, intraday: raportul realizat / prezis e ×0,77–0,90 sub −15% și ×0,70–0,85 în cozi (−15% … −25%), cu o singură excepție: −25% la 60 de zile, ×1,07 (în limite). În puncte procentuale, cel mult −13,2 pp (−10% la 250 de zile: 50,0% realizat față de 63,2% prezis); −10% la 120 de zile: 38,0% față de 48,8%; −20% la 250 de zile: 24,4% față de 34,5%.

**2. Aproape toată abaterea vine din derivă, nu din lățimea cozilor.** Cu deriva istorică (diagnostic, același motor, aceleași șocuri), corpul ajunge la ×0,98–1,09, iar cozile trec PESTE 1 și cresc cu adâncimea: la 60 de zile ×1,05 / ×1,16 / ×1,46 la −15% / −20% / −25%; la 120 de zile ×1,04 / ×1,09 / ×1,18; la 250 de zile ×1,11 / ×1,12 / ×1,16. Odată scoasă direcția, cozile reale sunt deci mai groase decât cele simulate cu 4–18% în general și cu 46% la −25% în 60 de zile (4,0% realizat față de 2,7% prezis, singura celulă „subestimează” după regula preînregistrată; restul cozilor: abatere mică sau în limite). Același semn apare și cu deriva zero: raportul urcă de la ×0,79 (−15%) la ×1,07 (−25%) la 60 de zile.

**3. Pe modele.** Cu deriva zero, GJR-GARCH e cel mai aproape (corp ×0,82–0,93, cozi ×0,73–0,85), GBM cel mai departe (corp ×0,73–0,90, cozi ×0,66–1,18), bootstrap între ele (×0,77–0,90 / ×0,71–1,01). Cu deriva istorică forma diferă: GBM are cozile cele mai subțiri pe termen scurt (−25% la 60 de zile ×1,77: o distribuție normală fără salturi), bootstrap ×1,04–1,30 în cozi, GJR-GARCH are forma cea mai plată în adâncime (×1,00–1,17 în cozi, fără creștere cu pragul la 60 de zile), dar un nivel puțin prea mic peste tot (corp ×1,05–1,16).

**4. Pe fereastra de calibrare (1, 3, 5 ani) diferențele sunt mici față de efectul derivei.** Mediana, cozi: 1 an ×0,73–1,00, 3 ani ×0,69–1,02, 5 ani ×0,70–1,07; corpul ×0,80–0,91 la 1 an și ×0,76–0,90 la 3 și 5 ani. Fereastra de un an supraestimează puțin mai puțin la orizonturile lungi (−25% la 250 de zile: ×0,73 față de ×0,69–0,70); 3 ani și 5 ani dau aproape aceleași cifre. GJR-GARCH pe 1 an nu are nicio celulă „supraestimează” (×0,81–1,03).

**5. Unde mediana SUBESTIMEAZĂ cozile (realul mai des decât prezisul), pe regimuri cunoscute la intrare (5 ani, derivă zero, intraday):**

- 2020 (prăbușirea din martie): −15% la 60 de zile 30,0% față de 17,5% (×1,72); −25% la 60 de zile 19,6% față de 4,2% (×4,70); −25% la 120 de zile 20,9% față de 11,2% (×1,87).
- Instrumentele cu volatilitatea cea mai mică (treimea de jos pe 5 ani): −15% la 60 de zile 7,2% față de 5,5% (×1,32); −25% la 120 de zile 5,5% față de 2,2% (×2,44); −25% la 250 de zile 11,7% față de 9,0% (×1,30); la 60 de zile −25% e 3,1% față de 0,5% (sub 20 de atingeri așteptate, deci „date insuficiente”).
- Aproape de maximul pe un an (< 5% sub el): −25% la 60 de zile 3,8% față de 2,6% (×1,45); treimea de volatilitate medie: −25% la 60 de zile 3,4% față de 2,2% (×1,52); 2016–2019: −25% la 120 de zile 7,9% față de 6,1% (×1,28).

**6. Unde supraestimează cel mai mult:** 2023–2026 (cozi ×0,31–0,56; −25% la 250 de zile 9,3% față de 29,9%), treimea de volatilitate mare (−25% la 250 de zile 22,1% față de 40,0%, ×0,55), volatilitatea recentă agitată (> 1,25 × cea pe 5 ani) la orizonturi lungi (−25% la 250 de zile 11,1% față de 24,2%, ×0,46; la 60 de zile mai aproape, ×0,78–0,83) și volatilitatea recentă liniștită (cozi ×0,64–0,71 la 120 și 250 de zile). Cea mai apropiată categorie e volatilitatea recentă normală (×0,80–0,90; −25% la 60 de zile în limite).

**7. Probabilitățile sunt prea împrăștiate: prea mici când sunt mici, prea mari când sunt mari.** Diagramele de fiabilitate, −20%: la 120 de zile decila cu predicția cea mai mică are 1,2% prezis și 5,7% realizat (IC 4,0–7,5%), decila cea mai mare 41,7% prezis și 27,1% realizat; la 60 de zile 0,1% prezis → 2,4% realizat și 1,1% → 4,8%; la 250 de zile 5,7% → 11,5%. Punctul în care prezisul egalează realizatul e în jur de 10% (−20%, 120 de zile). Ordonarea e totuși informativă: AUC 0,57–0,65 la toate modelele și orizonturile (spre deosebire de P(țintă înainte de stop) din misiunea 9, AUC ~0,5).

**8. Podul brownian (atingerea între închideri) e corect la barierele de la −10% în jos și puțin prea mic la −5%.** Mediana, 120 de zile: creșterea intraday prezisă +4,0 pp față de +3,7 pp realizat la −10% (IC al diferenței conține 0), corectă și la −15% și −25%; la −5% +4,5 pp față de +5,6 pp (prea mică cu 1,1 pp). Pe modele: GBM prea mică la −5% cu 2,0 pp, bootstrap (Low-ul eșantionat) prea mare cu 0,8 pp la −10% și −15%. Ipoteza din notele de dezvoltare (nepublicate) („podul brownian probabil subestimează ușor”) se confirmă doar la barierele apropiate.

**9. Pentru marjă, avertizare și închiderea forțată.** P(închidere forțată) și P(avertizare) din aplicație sunt P(atinge x*), măsurate aici. În medie, pe acest univers și în această perioadă, sunt prea mari pentru barierele de la −10% în jos (realizatul a fost ×0,70–0,85 din cât s-ar fi afișat, cu excepția lui −25% la 60 de zile), deci prudente. Prudența dispare însă exact acolo unde stau de obicei aceste praguri: o probabilitate afișată mică (≈ 1–5%) pentru o barieră adâncă s-a realizat de 2–5 ori mai des (la 60 de zile chiar 0,1% prezis → 2,4% realizat), la fel în prăbușiri de tip 2020 (×1,7–4,7) și la instrumentele liniștite. Neverificate aici: finanțarea și costurile care mută x* în timp, cripto, valutele, short-ul. Modelele implicite NU au fost schimbate.

## Abateri de la preînregistrare

- **Rulare tehnică pe 400 de evenimente după fixarea preînregistrării:** cele 400 de evenimente ale cronometrării (din setul principal) au trecut prin evaluare și raport ca verificare a lanțului, deci tiparul general (supraestimare cu deriva zero) era vizibil înaintea rulării complete. După ea nu s-a schimbat nimic din preînregistrare, din cod sau din parametri: predicțiile rulării complete sunt exact cele ale codului de la `m10-e1` (punctul de mai jos).
- **Verificarea podului** e afișată la 120 de zile (preînregistrarea nu fixa orizontul); **straturile** sunt calculate doar pentru predictorul principal (5 ani, derivă zero, mediana modelelor).
- **Setul secundar (familiile B și C) nu a fost rulat:** ~9,5 h la 3 000 de traiectorii; preînregistrarea îl lăsa „dacă timpul permite”, iar intrările după semnal au fost studiate în misiunea 9. Comanda e în „Reproducere” (`--set secundar`).

## Starea codului folosit

- Predicțiile: 7 952 de intrări × 4 rulări × 3 modele, 3 000 de traiectorii pe model, 10 procese, 199 de blocuri, 0 erori, 5,59 h (30.10.2026, 11:07–16:43), codul de la tag-ul `m10-e1` (00aa013).
- În timpul rulării, ramura din folderul proiectului a fost schimbată pe `master` și înapoi (13:11:34–13:54:58, după `git reflog`). Verificat după aceea: procesul principal și cei 10 lucrători au rulat neîntrerupt din 11:07 (niciun proces repornit, deci codul era încărcat înainte de schimbare); `master` diferea de `m10-e1` doar prin cele 6 fișiere ale misiunii 10 (adăugate, nu modificate), niciun modul al motorului; toate cele 79 de fișiere din `validation/` au aceleași hash-uri ca la `m10-e1`; jurnalul nu are erori; cele 20 de blocuri scrise în acel interval (70–89) și cele calculate parțial în el (80–99) sunt complete și valide, iar câte un eveniment din fiecare bloc 70–99 (plus două blocuri martor) recalculat cu codul curent dă exact aceleași valori (8 952 de valori, diferența maximă 0). Niciun bloc nu a fost refăcut.

## Regula verdictului (preînregistrată)

- **subestimează** (↑): IC 95% al diferenței realizat − prezis peste 0 și raportul realizat / prezis ≥ 1,25 — motorul dă o probabilitate prea mică, deci cozile reale sunt mai groase;
- **supraestimează** (↓): IC sub 0 și raportul ≤ 0,80;
- **abatere mică** (·): IC exclude 0, dar raportul e între cele două praguri; **în limite**: IC conține 0;
- **date insuficiente** (?): sub 20 de atingeri reale sau așteptate.

## Predictorul principal: mediana modelelor, 5 ani, derivă zero, intraday

| Scădere | 60 de zile: realizat / prezis | 120 de zile: realizat / prezis | 250 de zile: realizat / prezis | H60: raport (IC 95%) · verdict | H120: raport (IC 95%) · verdict | H250: raport (IC 95%) · verdict |
|---|---|---|---|---|---|---|
| −3% | 67,2% / 75,1% | 74,2% / 82,4% | 79,5% / 87,9% | ×0,90 (0,88…0,91) · abatere mică | ×0,90 (0,89…0,91) · abatere mică | ×0,90 (0,89…0,92) · abatere mică |
| −5% | 51,6% / 61,0% | 61,3% / 71,9% | 69,4% / 80,6% | ×0,85 (0,83…0,86) · abatere mică | ×0,85 (0,84…0,87) · abatere mică | ×0,86 (0,85…0,88) · abatere mică |
| −7,5% | 37,1% / 45,8% | 48,2% / 59,8% | 59,0% / 71,7% | ×0,81 (0,79…0,83) · abatere mică | ×0,81 (0,79…0,83) · abatere mică | ×0,82 (0,81…0,84) · abatere mică |
| −10% | 26,4% / 33,5% | 38,0% / 48,8% | 50,0% / 63,2% | ×0,79 (0,76…0,82) · supraestimează | ×0,78 (0,76…0,80) · supraestimează | ×0,79 (0,77…0,81) · supraestimează |
| −12,5% | 19,1% / 24,0% | 30,1% / 39,2% | 42,7% / 55,1% | ×0,79 (0,75…0,84) · supraestimează | ×0,77 (0,74…0,80) · supraestimează | ×0,78 (0,75…0,80) · supraestimează |
| −15% | 13,4% / 16,9% | 23,0% / 31,0% | 35,9% / 47,6% | ×0,79 (0,74…0,84) · supraestimează | ×0,74 (0,71…0,77) · supraestimează | ×0,75 (0,73…0,78) · supraestimează |
| −20% | 6,9% / 8,1% | 13,9% / 18,7% | 24,4% / 34,5% | ×0,85 (0,78…0,93) · abatere mică | ×0,74 (0,70…0,79) · supraestimează | ×0,71 (0,67…0,74) · supraestimează |
| −25% | 4,0% / 3,7% | 8,4% / 10,7% | 16,8% / 24,1% | ×1,07 (0,95…1,19) · în limite | ×0,78 (0,72…0,85) · supraestimează | ×0,70 (0,66…0,74) · supraestimează |

![Frecvența realizată (intraday) și predicțiile fiecărui model, scară log.](figures/barrier_levels_principal.png)

*Frecvența realizată (intraday) și predicțiile fiecărui model, scară log.*

## Pe modele (fereastra de 5 ani, derivă zero, intraday)

![Raportul realizat / prezis; banda gri = 0,8–1,25; umbra = IC 95% al medianei.](figures/barrier_ratio_model_principal.png)

*Raportul realizat / prezis; banda gri = 0,8–1,25; umbra = IC 95% al medianei.*

### 60 de zile

| Model · rulare | −3% | −5% | −7,5% | −10% | −12,5% | −15% | −20% | −25% |
|---|---|---|---|---|---|---|---|---|
| GBM · 5 ani, derivă zero | ×0,87· | ×0,81· | ×0,76↓ | ×0,73↓ | ×0,74↓ | ×0,74↓ | ×0,84· | ×1,18· |
| bootstrap · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,82· | ×0,80↓ | ×0,81· | ×0,80· | ×0,85· | ×1,01 |
| GJR-GARCH · 5 ani, derivă zero | ×0,93· | ×0,90· | ×0,87· | ×0,85· | ×0,84· | ×0,82· | ×0,79↓ | ×0,85· |
| mediana modelelor · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,79↓ | ×0,79↓ | ×0,79↓ | ×0,85· | ×1,07 |

### 120 de zile

| Model · rulare | −3% | −5% | −7,5% | −10% | −12,5% | −15% | −20% | −25% |
|---|---|---|---|---|---|---|---|---|
| GBM · 5 ani, derivă zero | ×0,89· | ×0,83· | ×0,78↓ | ×0,75↓ | ×0,73↓ | ×0,70↓ | ×0,70↓ | ×0,76↓ |
| bootstrap · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,78↓ | ×0,77↓ | ×0,75↓ | ×0,75↓ | ×0,79↓ |
| GJR-GARCH · 5 ani, derivă zero | ×0,93· | ×0,90· | ×0,86· | ×0,84· | ×0,83· | ×0,79↓ | ×0,77↓ | ×0,77↓ |
| mediana modelelor · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,78↓ | ×0,77↓ | ×0,74↓ | ×0,74↓ | ×0,78↓ |

### 250 de zile

| Model · rulare | −3% | −5% | −7,5% | −10% | −12,5% | −15% | −20% | −25% |
|---|---|---|---|---|---|---|---|---|
| GBM · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,77↓ | ×0,75↓ | ×0,73↓ | ×0,68↓ | ×0,66↓ |
| bootstrap · 5 ani, derivă zero | ×0,90· | ×0,86· | ×0,82· | ×0,79↓ | ×0,78↓ | ×0,75↓ | ×0,71↓ | ×0,71↓ |
| GJR-GARCH · 5 ani, derivă zero | ×0,92· | ×0,89· | ×0,86· | ×0,84· | ×0,82· | ×0,80· | ×0,75↓ | ×0,73↓ |
| mediana modelelor · 5 ani, derivă zero | ×0,90· | ×0,86· | ×0,82· | ×0,79↓ | ×0,78↓ | ×0,75↓ | ×0,71↓ | ×0,70↓ |

## Pe fereastra de calibrare (1, 3, 5 ani) și cu deriva istorică

![Mediana modelelor pe ferestre; deriva istorică = diagnostic.](figures/barrier_ratio_window_principal.png)

*Mediana modelelor pe ferestre; deriva istorică = diagnostic.*

### 60 de zile

| Model · rulare | −3% | −5% | −7,5% | −10% | −12,5% | −15% | −20% | −25% |
|---|---|---|---|---|---|---|---|---|
| GBM · 1 an, derivă zero | ×0,89· | ×0,85· | ×0,81· | ×0,78↓ | ×0,79↓ | ×0,78↓ | ×0,83· | ×1,00 |
| GBM · 3 ani, derivă zero | ×0,87· | ×0,82· | ×0,77↓ | ×0,74↓ | ×0,74↓ | ×0,74↓ | ×0,81· | ×1,08 |
| GBM · 5 ani, derivă zero | ×0,87· | ×0,81· | ×0,76↓ | ×0,73↓ | ×0,74↓ | ×0,74↓ | ×0,84· | ×1,18· |
| GBM · 5 ani, derivă istorică | ×0,95· | ×0,93· | ×0,93· | ×0,94· | ×0,98 | ×1,02 | ×1,22· | ×1,77↑ |
| bootstrap · 1 an, derivă zero | ×0,91· | ×0,86· | ×0,83· | ×0,82· | ×0,83· | ×0,83· | ×0,87· | ×1,00 |
| bootstrap · 3 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,79↓ | ×0,79↓ | ×0,78↓ | ×0,82· | ×0,96 |
| bootstrap · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,82· | ×0,80↓ | ×0,81· | ×0,80· | ×0,85· | ×1,01 |
| bootstrap · 5 ani, derivă istorică | ×1,00 | ×1,00 | ×1,00 | ×1,01 | ×1,04 | ×1,05 | ×1,12· | ×1,30↑ |
| GJR-GARCH · 1 an, derivă zero | ×0,93· | ×0,90· | ×0,88· | ×0,87· | ×0,89· | ×0,88· | ×0,90· | ×1,03 |
| GJR-GARCH · 3 ani, derivă zero | ×0,93· | ×0,90· | ×0,87· | ×0,85· | ×0,84· | ×0,82· | ×0,81· | ×0,88· |
| GJR-GARCH · 5 ani, derivă zero | ×0,93· | ×0,90· | ×0,87· | ×0,85· | ×0,84· | ×0,82· | ×0,79↓ | ×0,85· |
| GJR-GARCH · 5 ani, derivă istorică | ×1,05· | ×1,06· | ×1,06· | ×1,06· | ×1,06· | ×1,04 | ×1,00 | ×1,05 |
| mediana modelelor · 1 an, derivă zero | ×0,91· | ×0,86· | ×0,83· | ×0,81· | ×0,82· | ×0,81· | ×0,85· | ×1,00 |
| mediana modelelor · 3 ani, derivă zero | ×0,89· | ×0,84· | ×0,80· | ×0,78↓ | ×0,79↓ | ×0,78↓ | ×0,83· | ×1,02 |
| mediana modelelor · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,79↓ | ×0,79↓ | ×0,79↓ | ×0,85· | ×1,07 |
| mediana modelelor · 5 ani, derivă istorică | ×0,99 | ×0,98 | ×0,99 | ×1,00 | ×1,03 | ×1,05 | ×1,16· | ×1,46↑ |

### 120 de zile

| Model · rulare | −3% | −5% | −7,5% | −10% | −12,5% | −15% | −20% | −25% |
|---|---|---|---|---|---|---|---|---|
| GBM · 1 an, derivă zero | ×0,90· | ×0,86· | ×0,81· | ×0,79↓ | ×0,78↓ | ×0,75↓ | ×0,75↓ | ×0,77↓ |
| GBM · 3 ani, derivă zero | ×0,89· | ×0,83· | ×0,78↓ | ×0,75↓ | ×0,73↓ | ×0,70↓ | ×0,70↓ | ×0,74↓ |
| GBM · 5 ani, derivă zero | ×0,89· | ×0,83· | ×0,78↓ | ×0,75↓ | ×0,73↓ | ×0,70↓ | ×0,70↓ | ×0,76↓ |
| GBM · 5 ani, derivă istorică | ×0,98· | ×0,96· | ×0,96· | ×0,97 | ×1,00 | ×1,00 | ×1,08· | ×1,24· |
| bootstrap · 1 an, derivă zero | ×0,91· | ×0,86· | ×0,83· | ×0,81· | ×0,81· | ×0,79↓ | ×0,80↓ | ×0,83· |
| bootstrap · 3 ani, derivă zero | ×0,90· | ×0,85· | ×0,80· | ×0,78↓ | ×0,76↓ | ×0,74↓ | ×0,73↓ | ×0,76↓ |
| bootstrap · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,78↓ | ×0,77↓ | ×0,75↓ | ×0,75↓ | ×0,79↓ |
| bootstrap · 5 ani, derivă istorică | ×1,01 | ×1,00 | ×1,01 | ×1,02 | ×1,05· | ×1,04· | ×1,09· | ×1,16· |
| GJR-GARCH · 1 an, derivă zero | ×0,93· | ×0,89· | ×0,86· | ×0,85· | ×0,85· | ×0,83· | ×0,84· | ×0,87· |
| GJR-GARCH · 3 ani, derivă zero | ×0,93· | ×0,89· | ×0,86· | ×0,84· | ×0,82· | ×0,79↓ | ×0,77↓ | ×0,77↓ |
| GJR-GARCH · 5 ani, derivă zero | ×0,93· | ×0,90· | ×0,86· | ×0,84· | ×0,83· | ×0,79↓ | ×0,77↓ | ×0,77↓ |
| GJR-GARCH · 5 ani, derivă istorică | ×1,05· | ×1,07· | ×1,08· | ×1,09· | ×1,11· | ×1,08· | ×1,06· | ×1,05 |
| mediana modelelor · 1 an, derivă zero | ×0,91· | ×0,87· | ×0,83· | ×0,80· | ×0,80↓ | ×0,77↓ | ×0,77↓ | ×0,79↓ |
| mediana modelelor · 3 ani, derivă zero | ×0,90· | ×0,85· | ×0,80· | ×0,78↓ | ×0,76↓ | ×0,74↓ | ×0,73↓ | ×0,76↓ |
| mediana modelelor · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,78↓ | ×0,77↓ | ×0,74↓ | ×0,74↓ | ×0,78↓ |
| mediana modelelor · 5 ani, derivă istorică | ×1,00 | ×1,00 | ×1,00 | ×1,02 | ×1,04· | ×1,04 | ×1,09· | ×1,18· |

### 250 de zile

| Model · rulare | −3% | −5% | −7,5% | −10% | −12,5% | −15% | −20% | −25% |
|---|---|---|---|---|---|---|---|---|
| GBM · 1 an, derivă zero | ×0,91· | ×0,87· | ×0,83· | ×0,81· | ×0,79↓ | ×0,77↓ | ×0,73↓ | ×0,72↓ |
| GBM · 3 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,77↓ | ×0,75↓ | ×0,73↓ | ×0,67↓ | ×0,66↓ |
| GBM · 5 ani, derivă zero | ×0,90· | ×0,85· | ×0,81· | ×0,77↓ | ×0,75↓ | ×0,73↓ | ×0,68↓ | ×0,66↓ |
| GBM · 5 ani, derivă istorică | ×0,99 | ×1,00 | ×1,01 | ×1,03· | ×1,06· | ×1,08· | ×1,10· | ×1,17· |
| bootstrap · 1 an, derivă zero | ×0,91· | ×0,87· | ×0,84· | ×0,82· | ×0,81· | ×0,80↓ | ×0,77↓ | ×0,77↓ |
| bootstrap · 3 ani, derivă zero | ×0,90· | ×0,86· | ×0,82· | ×0,79↓ | ×0,77↓ | ×0,75↓ | ×0,70↓ | ×0,69↓ |
| bootstrap · 5 ani, derivă zero | ×0,90· | ×0,86· | ×0,82· | ×0,79↓ | ×0,78↓ | ×0,75↓ | ×0,71↓ | ×0,71↓ |
| bootstrap · 5 ani, derivă istorică | ×1,01· | ×1,02· | ×1,04· | ×1,06· | ×1,09· | ×1,11· | ×1,13· | ×1,17· |
| GJR-GARCH · 1 an, derivă zero | ×0,92· | ×0,89· | ×0,87· | ×0,86· | ×0,85· | ×0,84· | ×0,82· | ×0,81· |
| GJR-GARCH · 3 ani, derivă zero | ×0,92· | ×0,89· | ×0,86· | ×0,83· | ×0,82· | ×0,80↓ | ×0,75↓ | ×0,73↓ |
| GJR-GARCH · 5 ani, derivă zero | ×0,92· | ×0,89· | ×0,86· | ×0,84· | ×0,82· | ×0,80· | ×0,75↓ | ×0,73↓ |
| GJR-GARCH · 5 ani, derivă istorică | ×1,05· | ×1,08· | ×1,11· | ×1,13· | ×1,16· | ×1,17· | ×1,14· | ×1,13· |
| mediana modelelor · 1 an, derivă zero | ×0,91· | ×0,87· | ×0,84· | ×0,82· | ×0,80· | ×0,79↓ | ×0,74↓ | ×0,73↓ |
| mediana modelelor · 3 ani, derivă zero | ×0,90· | ×0,86· | ×0,82· | ×0,79↓ | ×0,77↓ | ×0,75↓ | ×0,70↓ | ×0,69↓ |
| mediana modelelor · 5 ani, derivă zero | ×0,90· | ×0,86· | ×0,82· | ×0,79↓ | ×0,78↓ | ×0,75↓ | ×0,71↓ | ×0,70↓ |
| mediana modelelor · 5 ani, derivă istorică | ×1,01 | ×1,02· | ×1,04· | ×1,06· | ×1,09· | ×1,11· | ×1,12· | ×1,16· |

## Doar pe închideri (fără atingerile din timpul zilei)

Aceeași comparație, cu bariera verificată doar la închideri, în realitate și în simulare.

| Scădere | 60 de zile: realizat / prezis | 120 de zile: realizat / prezis | 250 de zile: realizat / prezis | H60: raport (IC 95%) · verdict | H120: raport (IC 95%) · verdict | H250: raport (IC 95%) · verdict |
|---|---|---|---|---|---|---|
| −3% | 60,0% / 69,0% | 68,1% / 78,0% | 74,6% / 84,9% | ×0,87 (0,85…0,89) · abatere mică | ×0,87 (0,86…0,89) · abatere mică | ×0,88 (0,87…0,89) · abatere mică |
| −5% | 45,7% / 55,3% | 55,7% / 67,4% | 65,1% / 77,4% | ×0,83 (0,81…0,85) · abatere mică | ×0,83 (0,81…0,84) · abatere mică | ×0,84 (0,83…0,86) · abatere mică |
| −7,5% | 32,4% / 40,9% | 43,6% / 55,4% | 54,9% / 68,4% | ×0,79 (0,76…0,82) · supraestimează | ×0,79 (0,77…0,81) · supraestimează | ×0,80 (0,78…0,82) · abatere mică |
| −10% | 22,9% / 29,5% | 34,4% / 44,8% | 46,3% / 59,9% | ×0,78 (0,74…0,81) · supraestimează | ×0,77 (0,74…0,79) · supraestimează | ×0,77 (0,75…0,79) · supraestimează |
| −12,5% | 16,3% / 20,8% | 26,7% / 35,7% | 39,4% / 52,0% | ×0,78 (0,74…0,83) · supraestimează | ×0,75 (0,72…0,78) · supraestimează | ×0,76 (0,73…0,78) · supraestimează |
| −15% | 11,2% / 14,5% | 20,3% / 28,1% | 32,8% / 44,7% | ×0,77 (0,72…0,83) · supraestimează | ×0,72 (0,69…0,76) · supraestimează | ×0,74 (0,71…0,76) · supraestimează |
| −20% | 5,6% / 6,8% | 11,9% / 16,7% | 21,7% / 32,2% | ×0,83 (0,74…0,91) · abatere mică | ×0,71 (0,66…0,76) · supraestimează | ×0,67 (0,64…0,70) · supraestimează |
| −25% | 3,3% / 3,1% | 7,1% / 9,5% | 14,9% / 22,3% | ×1,08 (0,94…1,22) · în limite | ×0,75 (0,68…0,82) · supraestimează | ×0,67 (0,62…0,71) · supraestimează |

## Atingerea între închideri: prezisă față de realizată

Cât adaugă verificarea intraday față de închideri: în simulare (podul brownian / Low-ul eșantionat) și în realitate (Low-ul zilei), pe aceleași evenimente.

| Model | Scădere | Prezis: pe închideri → intraday | Realizat: pe închideri → intraday | Creșterea intraday: prezisă / realizată | Diferența (IC 95%) |
|---|---|---|---|---|---|
| GBM | −5% | 69,9% → 73,5% | 55,7% → 61,3% | +3,6 pp / +5,6 pp | +2,0 pp (+1,5 pp … +2,5 pp) |
| GBM | −10% | 48,0% → 51,0% | 34,4% → 38,0% | +3,0 pp / +3,7 pp | +0,6 pp (+0,2 pp … +1,1 pp) |
| GBM | −15% | 30,6% → 32,9% | 20,3% → 23,0% | +2,3 pp / +2,7 pp | +0,5 pp (+0,1 pp … +0,8 pp) |
| GBM | −25% | 10,0% → 11,0% | 7,1% → 8,4% | +1,0 pp / +1,3 pp | +0,3 pp (+0,0 pp … +0,6 pp) |
| bootstrap | −5% | 67,0% → 71,8% | 55,7% → 61,3% | +4,9 pp / +5,6 pp | +0,7 pp (+0,2 pp … +1,3 pp) |
| bootstrap | −10% | 44,1% → 48,6% | 34,4% → 38,0% | +4,5 pp / +3,7 pp | −0,8 pp (−1,2 pp … −0,4 pp) |
| bootstrap | −15% | 27,2% → 30,8% | 20,3% → 23,0% | +3,6 pp / +2,7 pp | −0,8 pp (−1,2 pp … −0,4 pp) |
| bootstrap | −25% | 9,1% → 10,6% | 7,1% → 8,4% | +1,5 pp / +1,3 pp | −0,2 pp (−0,5 pp … +0,0 pp) |
| GJR-GARCH | −5% | 64,2% → 68,7% | 55,9% → 61,5% | +4,4 pp / +5,6 pp | +1,1 pp (+0,6 pp … +1,7 pp) |
| GJR-GARCH | −10% | 41,9% → 45,4% | 34,4% → 38,1% | +3,6 pp / +3,7 pp | +0,2 pp (−0,3 pp … +0,6 pp) |
| GJR-GARCH | −15% | 26,3% → 28,9% | 20,2% → 22,9% | +2,6 pp / +2,7 pp | +0,2 pp (−0,2 pp … +0,5 pp) |
| GJR-GARCH | −25% | 9,8% → 11,0% | 7,1% → 8,4% | +1,1 pp / +1,3 pp | +0,1 pp (−0,1 pp … +0,4 pp) |
| mediana modelelor | −5% | 67,4% → 71,9% | 55,7% → 61,3% | +4,5 pp / +5,6 pp | +1,1 pp (+0,6 pp … +1,6 pp) |
| mediana modelelor | −10% | 44,8% → 48,8% | 34,4% → 38,0% | +4,0 pp / +3,7 pp | −0,3 pp (−0,7 pp … +0,2 pp) |
| mediana modelelor | −15% | 28,1% → 31,0% | 20,3% → 23,0% | +3,0 pp / +2,7 pp | −0,2 pp (−0,6 pp … +0,2 pp) |
| mediana modelelor | −25% | 9,5% → 10,7% | 7,1% → 8,4% | +1,2 pp / +1,3 pp | +0,0 pp (−0,2 pp … +0,3 pp) |

## Pe regimuri (mediana modelelor, 5 ani, derivă zero, intraday)

![Bariera −10% la 120 de zile.](figures/barrier_strata_principal_100_H120.png)

*Bariera −10% la 120 de zile.*

![Bariera −20% la 250 de zile.](figures/barrier_strata_principal_200_H250.png)

*Bariera −20% la 250 de zile.*

### 60 de zile

| Regim | Scădere | n | Realizat | Prezis | Raport (IC 95%) | Verdict |
|---|---|---|---|---|---|---|
| tip: ETF | −5% | 2.444 | 39,3% | 48,3% | ×0,81 (0,77…0,85) | abatere mică |
| tip: ETF | −10% | 2.444 | 16,5% | 21,5% | ×0,77 (0,70…0,84) | supraestimează |
| tip: ETF | −15% | 2.444 | 7,0% | 8,9% | ×0,78 (0,66…0,91) | supraestimează |
| tip: ETF | −25% | 2.444 | 2,2% | 1,6% | ×1,36 (0,96…1,73) | în limite |
| tip: acțiuni | −5% | 5.319 | 57,3% | 66,8% | ×0,86 (0,84…0,88) | abatere mică |
| tip: acțiuni | −10% | 5.319 | 31,0% | 39,1% | ×0,79 (0,76…0,83) | supraestimează |
| tip: acțiuni | −15% | 5.319 | 16,3% | 20,6% | ×0,79 (0,74…0,84) | supraestimează |
| tip: acțiuni | −25% | 5.319 | 4,8% | 4,7% | ×1,02 (0,90…1,15) | în limite |
| regiune: EU | −5% | 2.363 | 56,2% | 66,9% | ×0,84 (0,81…0,87) | abatere mică |
| regiune: EU | −10% | 2.363 | 30,4% | 39,0% | ×0,78 (0,73…0,83) | supraestimează |
| regiune: EU | −15% | 2.363 | 16,0% | 20,4% | ×0,78 (0,70…0,87) | supraestimează |
| regiune: EU | −25% | 2.363 | 5,0% | 4,5% | ×1,10 (0,90…1,33) | în limite |
| regiune: US | −5% | 5.400 | 49,6% | 58,4% | ×0,85 (0,83…0,87) | abatere mică |
| regiune: US | −10% | 5.400 | 24,7% | 31,1% | ×0,79 (0,75…0,83) | supraestimează |
| regiune: US | −15% | 5.400 | 12,2% | 15,4% | ×0,79 (0,73…0,86) | supraestimează |
| regiune: US | −25% | 5.400 | 3,5% | 3,4% | ×1,05 (0,90…1,22) | în limite |
| volatilitate (5 ani): 1 mică | −5% | 2.584 | 36,8% | 45,8% | ×0,80 (0,76…0,84) | abatere mică |
| volatilitate (5 ani): 1 mică | −10% | 2.584 | 15,9% | 17,4% | ×0,91 (0,83…1,01) | în limite |
| volatilitate (5 ani): 1 mică | −15% | 2.584 | 7,2% | 5,5% | ×1,32 (1,11…1,51) | subestimează |
| volatilitate (5 ani): 1 mică | −25% | 2.584 | 3,1% | 0,5% | ×6,70 (5,21…8,29) | date insuficiente |
| volatilitate (5 ani): 2 medie | −5% | 2.601 | 53,8% | 63,8% | ×0,84 (0,81…0,87) | abatere mică |
| volatilitate (5 ani): 2 medie | −10% | 2.601 | 25,8% | 34,3% | ×0,75 (0,70…0,80) | supraestimează |
| volatilitate (5 ani): 2 medie | −15% | 2.601 | 12,1% | 15,6% | ×0,78 (0,69…0,86) | supraestimează |
| volatilitate (5 ani): 2 medie | −25% | 2.601 | 3,4% | 2,2% | ×1,52 (1,20…1,86) | subestimează |
| volatilitate (5 ani): 3 mare | −5% | 2.578 | 64,3% | 73,4% | ×0,88 (0,85…0,90) | abatere mică |
| volatilitate (5 ani): 3 mare | −10% | 2.578 | 37,6% | 49,0% | ×0,77 (0,73…0,81) | supraestimează |
| volatilitate (5 ani): 3 mare | −15% | 2.578 | 20,8% | 29,7% | ×0,70 (0,64…0,76) | supraestimează |
| volatilitate (5 ani): 3 mare | −25% | 2.578 | 5,5% | 8,5% | ×0,65 (0,54…0,75) | supraestimează |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −5% | 1.020 | 54,3% | 61,6% | ×0,88 (0,84…0,93) | abatere mică |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −10% | 1.020 | 28,6% | 34,7% | ×0,83 (0,74…0,90) | abatere mică |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −15% | 1.020 | 14,6% | 17,9% | ×0,81 (0,69…0,94) | abatere mică |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −25% | 1.020 | 3,5% | 4,2% | ×0,83 (0,56…1,11) | în limite |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −5% | 3.005 | 47,5% | 60,1% | ×0,79 (0,76…0,82) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −10% | 3.005 | 23,0% | 32,6% | ×0,71 (0,66…0,75) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −15% | 3.005 | 11,8% | 16,3% | ×0,72 (0,65…0,79) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −25% | 3.005 | 4,1% | 3,6% | ×1,14 (0,91…1,37) | în limite |
| volatilitate recentă / 5 ani: normală | −5% | 3.738 | 54,3% | 61,6% | ×0,88 (0,86…0,91) | abatere mică |
| volatilitate recentă / 5 ani: normală | −10% | 3.738 | 28,5% | 34,0% | ×0,84 (0,79…0,88) | abatere mică |
| volatilitate recentă / 5 ani: normală | −15% | 3.738 | 14,3% | 17,1% | ×0,83 (0,77…0,91) | abatere mică |
| volatilitate recentă / 5 ani: normală | −25% | 3.738 | 4,0% | 3,7% | ×1,09 (0,91…1,26) | în limite |
| distanța față de maximul pe un an: 5–15% sub maxim | −5% | 2.614 | 52,2% | 62,4% | ×0,84 (0,80…0,87) | abatere mică |
| distanța față de maximul pe un an: 5–15% sub maxim | −10% | 2.614 | 26,1% | 34,0% | ×0,77 (0,71…0,82) | supraestimează |
| distanța față de maximul pe un an: 5–15% sub maxim | −15% | 2.614 | 12,3% | 16,8% | ×0,73 (0,65…0,81) | supraestimează |
| distanța față de maximul pe un an: 5–15% sub maxim | −25% | 2.614 | 3,1% | 3,5% | ×0,86 (0,67…1,08) | în limite |
| distanța față de maximul pe un an: < 5% sub maxim | −5% | 3.522 | 45,5% | 56,2% | ×0,81 (0,78…0,84) | abatere mică |
| distanța față de maximul pe un an: < 5% sub maxim | −10% | 3.522 | 21,3% | 28,8% | ×0,74 (0,70…0,79) | supraestimează |
| distanța față de maximul pe un an: < 5% sub maxim | −15% | 3.522 | 10,5% | 13,5% | ×0,78 (0,70…0,86) | supraestimează |
| distanța față de maximul pe un an: < 5% sub maxim | −25% | 3.522 | 3,8% | 2,6% | ×1,45 (1,20…1,72) | subestimează |
| distanța față de maximul pe un an: > 15% sub maxim | −5% | 1.627 | 64,0% | 69,2% | ×0,92 (0,89…0,96) | abatere mică |
| distanța față de maximul pe un an: > 15% sub maxim | −10% | 1.627 | 38,0% | 43,1% | ×0,88 (0,83…0,94) | abatere mică |
| distanța față de maximul pe un an: > 15% sub maxim | −15% | 1.627 | 21,3% | 24,4% | ×0,87 (0,78…0,96) | abatere mică |
| distanța față de maximul pe un an: > 15% sub maxim | −25% | 1.627 | 5,8% | 6,4% | ×0,91 (0,72…1,10) | în limite |
| perioada: 2016–2019 | −5% | 2.545 | 41,8% | 56,2% | ×0,74 (0,71…0,78) | supraestimează |
| perioada: 2016–2019 | −10% | 2.545 | 18,9% | 27,2% | ×0,69 (0,63…0,76) | supraestimează |
| perioada: 2016–2019 | −15% | 2.545 | 7,9% | 11,6% | ×0,68 (0,58…0,78) | supraestimează |
| perioada: 2016–2019 | −25% | 2.545 | 1,6% | 1,6% | ×1,02 (0,68…1,38) | în limite |
| perioada: 2020 | −5% | 764 | 64,5% | 61,3% | ×1,05 (1,00…1,11) | abatere mică |
| perioada: 2020 | −10% | 764 | 40,8% | 34,2% | ×1,19 (1,09…1,30) | abatere mică |
| perioada: 2020 | −15% | 764 | 30,0% | 17,5% | ×1,72 (1,50…1,94) | subestimează |
| perioada: 2020 | −25% | 764 | 19,6% | 4,2% | ×4,70 (3,87…5,62) | subestimează |
| perioada: 2021 | −5% | 769 | 50,6% | 60,5% | ×0,84 (0,77…0,89) | abatere mică |
| perioada: 2021 | −10% | 769 | 22,5% | 33,1% | ×0,68 (0,59…0,78) | supraestimează |
| perioada: 2021 | −15% | 769 | 9,5% | 17,0% | ×0,56 (0,44…0,68) | supraestimează |
| perioada: 2021 | −25% | 769 | 1,3% | 4,1% | ×0,32 (0,13…0,54) | date insuficiente |
| perioada: 2022 | −5% | 823 | 71,7% | 63,6% | ×1,13 (1,08…1,17) | abatere mică |
| perioada: 2022 | −10% | 823 | 45,2% | 37,5% | ×1,21 (1,10…1,30) | abatere mică |
| perioada: 2022 | −15% | 823 | 25,0% | 20,4% | ×1,23 (1,08…1,38) | abatere mică |
| perioada: 2022 | −25% | 823 | 5,0% | 5,3% | ×0,94 (0,66…1,25) | în limite |
| perioada: 2023–2026 | −5% | 2.862 | 51,4% | 64,5% | ×0,80 (0,77…0,82) | supraestimează |
| perioada: 2023–2026 | −10% | 2.862 | 24,9% | 38,0% | ×0,66 (0,61…0,70) | supraestimează |
| perioada: 2023–2026 | −15% | 2.862 | 11,5% | 20,5% | ×0,56 (0,51…0,62) | supraestimează |
| perioada: 2023–2026 | −25% | 2.862 | 2,3% | 4,9% | ×0,47 (0,36…0,59) | supraestimează |

### 120 de zile

| Regim | Scădere | n | Realizat | Prezis | Raport (IC 95%) | Verdict |
|---|---|---|---|---|---|---|
| tip: ETF | −5% | 2.379 | 49,3% | 60,8% | ×0,81 (0,78…0,84) | abatere mică |
| tip: ETF | −10% | 2.379 | 26,8% | 35,3% | ×0,76 (0,71…0,82) | supraestimează |
| tip: ETF | −15% | 2.379 | 14,6% | 19,3% | ×0,76 (0,69…0,84) | supraestimează |
| tip: ETF | −25% | 2.379 | 4,6% | 5,2% | ×0,90 (0,71…1,08) | în limite |
| tip: acțiuni | −5% | 5.193 | 66,8% | 77,0% | ×0,87 (0,85…0,88) | abatere mică |
| tip: acțiuni | −10% | 5.193 | 43,2% | 55,0% | ×0,79 (0,76…0,81) | supraestimează |
| tip: acțiuni | −15% | 5.193 | 26,8% | 36,4% | ×0,74 (0,70…0,77) | supraestimează |
| tip: acțiuni | −25% | 5.193 | 10,1% | 13,3% | ×0,76 (0,69…0,83) | supraestimează |
| regiune: EU | −5% | 2.306 | 66,1% | 77,1% | ×0,86 (0,83…0,88) | abatere mică |
| regiune: EU | −10% | 2.306 | 42,9% | 54,9% | ×0,78 (0,74…0,82) | supraestimează |
| regiune: EU | −15% | 2.306 | 27,0% | 36,4% | ×0,74 (0,69…0,80) | supraestimează |
| regiune: EU | −25% | 2.306 | 10,8% | 13,2% | ×0,82 (0,71…0,92) | abatere mică |
| regiune: US | −5% | 5.266 | 59,2% | 69,7% | ×0,85 (0,83…0,87) | abatere mică |
| regiune: US | −10% | 5.266 | 35,9% | 46,1% | ×0,78 (0,75…0,81) | supraestimează |
| regiune: US | −15% | 5.266 | 21,3% | 28,7% | ×0,74 (0,70…0,78) | supraestimează |
| regiune: US | −25% | 5.266 | 7,3% | 9,7% | ×0,76 (0,69…0,85) | supraestimează |
| volatilitate (5 ani): 1 mică | −5% | 2.525 | 47,7% | 59,0% | ×0,81 (0,78…0,85) | abatere mică |
| volatilitate (5 ani): 1 mică | −10% | 2.525 | 26,2% | 31,7% | ×0,83 (0,77…0,89) | abatere mică |
| volatilitate (5 ani): 1 mică | −15% | 2.525 | 14,2% | 14,9% | ×0,96 (0,86…1,05) | în limite |
| volatilitate (5 ani): 1 mică | −25% | 2.525 | 5,5% | 2,2% | ×2,44 (2,01…2,86) | subestimează |
| volatilitate (5 ani): 2 medie | −5% | 2.544 | 64,0% | 74,9% | ×0,85 (0,83…0,88) | abatere mică |
| volatilitate (5 ani): 2 medie | −10% | 2.544 | 39,0% | 51,1% | ×0,76 (0,73…0,80) | supraestimează |
| volatilitate (5 ani): 2 medie | −15% | 2.544 | 22,8% | 31,5% | ×0,73 (0,67…0,78) | supraestimează |
| volatilitate (5 ani): 2 medie | −25% | 2.544 | 7,8% | 8,8% | ×0,89 (0,76…1,03) | în limite |
| volatilitate (5 ani): 3 mare | −5% | 2.503 | 72,2% | 82,0% | ×0,88 (0,86…0,90) | abatere mică |
| volatilitate (5 ani): 3 mare | −10% | 2.503 | 49,0% | 63,8% | ×0,77 (0,74…0,80) | supraestimează |
| volatilitate (5 ani): 3 mare | −15% | 2.503 | 32,0% | 46,9% | ×0,68 (0,65…0,72) | supraestimează |
| volatilitate (5 ani): 3 mare | −25% | 2.503 | 11,9% | 21,3% | ×0,56 (0,50…0,62) | supraestimează |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −5% | 970 | 60,5% | 71,8% | ×0,84 (0,80…0,89) | abatere mică |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −10% | 970 | 37,5% | 49,1% | ×0,76 (0,70…0,83) | supraestimează |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −15% | 970 | 22,9% | 31,6% | ×0,72 (0,64…0,80) | supraestimează |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −25% | 970 | 7,0% | 11,3% | ×0,62 (0,48…0,75) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −5% | 2.984 | 58,2% | 71,6% | ×0,81 (0,79…0,84) | abatere mică |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −10% | 2.984 | 34,7% | 48,2% | ×0,72 (0,68…0,76) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −15% | 2.984 | 20,0% | 30,5% | ×0,66 (0,61…0,71) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −25% | 2.984 | 7,4% | 10,6% | ×0,70 (0,60…0,81) | supraestimează |
| volatilitate recentă / 5 ani: normală | −5% | 3.618 | 64,0% | 72,2% | ×0,89 (0,87…0,91) | abatere mică |
| volatilitate recentă / 5 ani: normală | −10% | 3.618 | 40,9% | 49,2% | ×0,83 (0,80…0,87) | abatere mică |
| volatilitate recentă / 5 ani: normală | −15% | 3.618 | 25,5% | 31,3% | ×0,81 (0,77…0,86) | abatere mică |
| volatilitate recentă / 5 ani: normală | −25% | 3.618 | 9,6% | 10,7% | ×0,89 (0,80…0,99) | abatere mică |
| distanța față de maximul pe un an: 5–15% sub maxim | −5% | 2.557 | 61,8% | 73,4% | ×0,84 (0,82…0,87) | abatere mică |
| distanța față de maximul pe un an: 5–15% sub maxim | −10% | 2.557 | 37,6% | 49,7% | ×0,76 (0,72…0,79) | supraestimează |
| distanța față de maximul pe un an: 5–15% sub maxim | −15% | 2.557 | 21,7% | 31,3% | ×0,69 (0,64…0,75) | supraestimează |
| distanța față de maximul pe un an: 5–15% sub maxim | −25% | 2.557 | 7,3% | 10,4% | ×0,70 (0,60…0,80) | supraestimează |
| distanța față de maximul pe un an: < 5% sub maxim | −5% | 3.432 | 56,8% | 67,8% | ×0,84 (0,81…0,86) | abatere mică |
| distanța față de maximul pe un an: < 5% sub maxim | −10% | 3.432 | 33,7% | 43,8% | ×0,77 (0,73…0,80) | supraestimează |
| distanța față de maximul pe un an: < 5% sub maxim | −15% | 3.432 | 20,0% | 26,5% | ×0,75 (0,70…0,81) | supraestimează |
| distanța față de maximul pe un an: < 5% sub maxim | −25% | 3.432 | 7,7% | 8,3% | ×0,93 (0,82…1,05) | în limite |
| distanța față de maximul pe un an: > 15% sub maxim | −5% | 1.583 | 70,2% | 78,6% | ×0,89 (0,86…0,92) | abatere mică |
| distanța față de maximul pe un an: > 15% sub maxim | −10% | 1.583 | 48,1% | 58,2% | ×0,83 (0,78…0,87) | abatere mică |
| distanța față de maximul pe un an: > 15% sub maxim | −15% | 1.583 | 31,6% | 40,5% | ×0,78 (0,72…0,84) | supraestimează |
| distanța față de maximul pe un an: > 15% sub maxim | −25% | 1.583 | 11,7% | 16,6% | ×0,71 (0,60…0,81) | supraestimează |
| perioada: 2016–2019 | −5% | 2.545 | 54,2% | 68,0% | ×0,80 (0,77…0,83) | supraestimează |
| perioada: 2016–2019 | −10% | 2.545 | 32,6% | 42,7% | ×0,76 (0,72…0,81) | supraestimează |
| perioada: 2016–2019 | −15% | 2.545 | 19,5% | 24,3% | ×0,80 (0,74…0,87) | abatere mică |
| perioada: 2016–2019 | −25% | 2.545 | 7,9% | 6,1% | ×1,28 (1,10…1,48) | subestimează |
| perioada: 2020 | −5% | 764 | 68,3% | 72,1% | ×0,95 (0,90…1,00) | abatere mică |
| perioada: 2020 | −10% | 764 | 46,1% | 49,3% | ×0,93 (0,86…1,01) | în limite |
| perioada: 2020 | −15% | 764 | 33,9% | 31,7% | ×1,07 (0,96…1,19) | în limite |
| perioada: 2020 | −25% | 764 | 20,9% | 11,2% | ×1,87 (1,57…2,19) | subestimează |
| perioada: 2021 | −5% | 769 | 63,6% | 72,0% | ×0,88 (0,83…0,93) | abatere mică |
| perioada: 2021 | −10% | 769 | 39,0% | 48,8% | ×0,80 (0,72…0,88) | supraestimează |
| perioada: 2021 | −15% | 769 | 22,0% | 31,3% | ×0,70 (0,61…0,80) | supraestimează |
| perioada: 2021 | −25% | 769 | 6,5% | 11,4% | ×0,57 (0,42…0,73) | supraestimează |
| perioada: 2022 | −5% | 823 | 78,7% | 74,0% | ×1,06 (1,02…1,10) | abatere mică |
| perioada: 2022 | −10% | 823 | 56,5% | 52,4% | ×1,08 (1,01…1,14) | abatere mică |
| perioada: 2022 | −15% | 823 | 36,2% | 35,2% | ×1,03 (0,93…1,13) | în limite |
| perioada: 2022 | −25% | 823 | 10,8% | 13,9% | ×0,78 (0,63…0,95) | supraestimează |
| perioada: 2023–2026 | −5% | 2.671 | 59,9% | 75,0% | ×0,80 (0,77…0,82) | supraestimează |
| perioada: 2023–2026 | −10% | 2.671 | 35,0% | 53,4% | ×0,65 (0,62…0,69) | supraestimează |
| perioada: 2023–2026 | −15% | 2.671 | 19,5% | 35,9% | ×0,54 (0,50…0,59) | supraestimează |
| perioada: 2023–2026 | −25% | 2.671 | 5,1% | 13,8% | ×0,37 (0,31…0,43) | supraestimează |

### 250 de zile

| Regim | Scădere | n | Realizat | Prezis | Raport (IC 95%) | Verdict |
|---|---|---|---|---|---|---|
| tip: ETF | −5% | 2.246 | 59,8% | 71,4% | ×0,84 (0,81…0,87) | abatere mică |
| tip: ETF | −10% | 2.246 | 40,0% | 50,3% | ×0,80 (0,75…0,84) | supraestimează |
| tip: ETF | −15% | 2.246 | 27,4% | 34,0% | ×0,81 (0,74…0,87) | abatere mică |
| tip: ETF | −25% | 2.246 | 10,4% | 13,9% | ×0,75 (0,65…0,87) | supraestimează |
| tip: acțiuni | −5% | 4.896 | 73,9% | 84,8% | ×0,87 (0,86…0,89) | abatere mică |
| tip: acțiuni | −10% | 4.896 | 54,6% | 69,1% | ×0,79 (0,77…0,81) | supraestimează |
| tip: acțiuni | −15% | 4.896 | 39,8% | 53,9% | ×0,74 (0,71…0,77) | supraestimează |
| tip: acțiuni | −25% | 4.896 | 19,7% | 28,8% | ×0,68 (0,64…0,73) | supraestimează |
| regiune: EU | −5% | 2.173 | 74,1% | 84,9% | ×0,87 (0,85…0,90) | abatere mică |
| regiune: EU | −10% | 2.173 | 55,0% | 69,2% | ×0,80 (0,76…0,83) | supraestimează |
| regiune: EU | −15% | 2.173 | 40,8% | 54,0% | ×0,76 (0,72…0,80) | supraestimează |
| regiune: EU | −25% | 2.173 | 20,8% | 29,0% | ×0,72 (0,65…0,79) | supraestimează |
| regiune: US | −5% | 4.969 | 67,4% | 78,8% | ×0,86 (0,84…0,87) | abatere mică |
| regiune: US | −10% | 4.969 | 47,9% | 60,6% | ×0,79 (0,76…0,81) | supraestimează |
| regiune: US | −15% | 4.969 | 33,7% | 44,8% | ×0,75 (0,72…0,78) | supraestimează |
| regiune: US | −25% | 4.969 | 15,0% | 22,0% | ×0,68 (0,63…0,74) | supraestimează |
| volatilitate (5 ani): 1 mică | −5% | 2.377 | 59,2% | 70,1% | ×0,84 (0,81…0,87) | abatere mică |
| volatilitate (5 ani): 1 mică | −10% | 2.377 | 40,8% | 47,4% | ×0,86 (0,82…0,91) | abatere mică |
| volatilitate (5 ani): 1 mică | −15% | 2.377 | 27,9% | 29,7% | ×0,94 (0,87…1,01) | în limite |
| volatilitate (5 ani): 1 mică | −25% | 2.377 | 11,7% | 9,0% | ×1,30 (1,16…1,47) | subestimează |
| volatilitate (5 ani): 2 medie | −5% | 2.418 | 71,9% | 83,4% | ×0,86 (0,84…0,89) | abatere mică |
| volatilitate (5 ani): 2 medie | −10% | 2.418 | 51,4% | 66,3% | ×0,78 (0,74…0,81) | supraestimează |
| volatilitate (5 ani): 2 medie | −15% | 2.418 | 36,5% | 49,8% | ×0,73 (0,69…0,77) | supraestimează |
| volatilitate (5 ani): 2 medie | −25% | 2.418 | 16,5% | 23,5% | ×0,70 (0,64…0,78) | supraestimează |
| volatilitate (5 ani): 3 mare | −5% | 2.347 | 77,2% | 88,3% | ×0,87 (0,85…0,89) | abatere mică |
| volatilitate (5 ani): 3 mare | −10% | 2.347 | 57,9% | 76,1% | ×0,76 (0,73…0,79) | supraestimează |
| volatilitate (5 ani): 3 mare | −15% | 2.347 | 43,3% | 63,5% | ×0,68 (0,65…0,72) | supraestimează |
| volatilitate (5 ani): 3 mare | −25% | 2.347 | 22,1% | 40,0% | ×0,55 (0,51…0,60) | supraestimează |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −5% | 912 | 66,3% | 80,0% | ×0,83 (0,79…0,87) | abatere mică |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −10% | 912 | 43,9% | 62,8% | ×0,70 (0,65…0,75) | supraestimează |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −15% | 912 | 28,6% | 47,5% | ×0,60 (0,54…0,66) | supraestimează |
| volatilitate recentă / 5 ani: agitată (> 1,25) | −25% | 912 | 11,1% | 24,2% | ×0,46 (0,37…0,54) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −5% | 2.860 | 67,1% | 80,8% | ×0,83 (0,81…0,85) | abatere mică |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −10% | 2.860 | 47,3% | 63,2% | ×0,75 (0,72…0,78) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −15% | 2.860 | 33,7% | 47,6% | ×0,71 (0,67…0,75) | supraestimează |
| volatilitate recentă / 5 ani: liniștită (< 0,8) | −25% | 2.860 | 15,6% | 24,2% | ×0,64 (0,59…0,71) | supraestimează |
| volatilitate recentă / 5 ani: normală | −5% | 3.370 | 72,2% | 80,6% | ×0,90 (0,88…0,91) | abatere mică |
| volatilitate recentă / 5 ani: normală | −10% | 3.370 | 54,0% | 63,3% | ×0,85 (0,83…0,88) | abatere mică |
| volatilitate recentă / 5 ani: normală | −15% | 3.370 | 39,7% | 47,7% | ×0,83 (0,80…0,87) | abatere mică |
| volatilitate recentă / 5 ani: normală | −25% | 3.370 | 19,3% | 24,0% | ×0,80 (0,74…0,87) | abatere mică |
| distanța față de maximul pe un an: 5–15% sub maxim | −5% | 2.405 | 71,0% | 82,1% | ×0,86 (0,84…0,89) | abatere mică |
| distanța față de maximul pe un an: 5–15% sub maxim | −10% | 2.405 | 50,2% | 64,5% | ×0,78 (0,74…0,81) | supraestimează |
| distanța față de maximul pe un an: 5–15% sub maxim | −15% | 2.405 | 35,1% | 48,4% | ×0,73 (0,68…0,77) | supraestimează |
| distanța față de maximul pe un an: 5–15% sub maxim | −25% | 2.405 | 16,6% | 24,0% | ×0,69 (0,63…0,76) | supraestimează |
| distanța față de maximul pe un an: < 5% sub maxim | −5% | 3.228 | 65,7% | 77,1% | ×0,85 (0,83…0,87) | abatere mică |
| distanța față de maximul pe un an: < 5% sub maxim | −10% | 3.228 | 47,1% | 58,5% | ×0,80 (0,77…0,84) | abatere mică |
| distanța față de maximul pe un an: < 5% sub maxim | −15% | 3.228 | 33,6% | 42,6% | ×0,79 (0,75…0,83) | supraestimează |
| distanța față de maximul pe un an: < 5% sub maxim | −25% | 3.228 | 14,9% | 20,0% | ×0,74 (0,68…0,81) | supraestimează |
| distanța față de maximul pe un an: > 15% sub maxim | −5% | 1.509 | 74,8% | 85,8% | ×0,87 (0,85…0,90) | abatere mică |
| distanța față de maximul pe un an: > 15% sub maxim | −10% | 1.509 | 56,1% | 71,3% | ×0,79 (0,75…0,82) | supraestimează |
| distanța față de maximul pe un an: > 15% sub maxim | −15% | 1.509 | 41,9% | 57,2% | ×0,73 (0,68…0,78) | supraestimează |
| distanța față de maximul pe un an: > 15% sub maxim | −25% | 1.509 | 21,0% | 33,0% | ×0,64 (0,57…0,70) | supraestimează |
| perioada: 2016–2019 | −5% | 2.545 | 65,8% | 77,5% | ×0,85 (0,82…0,87) | abatere mică |
| perioada: 2016–2019 | −10% | 2.545 | 50,3% | 57,9% | ×0,87 (0,83…0,91) | abatere mică |
| perioada: 2016–2019 | −15% | 2.545 | 37,7% | 40,8% | ×0,93 (0,88…0,98) | abatere mică |
| perioada: 2016–2019 | −25% | 2.545 | 19,7% | 16,9% | ×1,16 (1,07…1,26) | abatere mică |
| perioada: 2020 | −5% | 764 | 70,9% | 80,9% | ×0,88 (0,84…0,92) | abatere mică |
| perioada: 2020 | −10% | 764 | 48,2% | 63,7% | ×0,76 (0,70…0,82) | supraestimează |
| perioada: 2020 | −15% | 764 | 35,9% | 48,3% | ×0,74 (0,67…0,82) | supraestimează |
| perioada: 2020 | −25% | 764 | 21,6% | 24,6% | ×0,88 (0,75…1,01) | în limite |
| perioada: 2021 | −5% | 769 | 78,7% | 81,1% | ×0,97 (0,93…1,01) | în limite |
| perioada: 2021 | −10% | 769 | 62,7% | 63,8% | ×0,98 (0,93…1,04) | în limite |
| perioada: 2021 | −15% | 769 | 50,7% | 48,5% | ×1,04 (0,97…1,13) | în limite |
| perioada: 2021 | −25% | 769 | 24,1% | 25,4% | ×0,95 (0,83…1,08) | în limite |
| perioada: 2022 | −5% | 823 | 81,2% | 82,3% | ×0,99 (0,95…1,02) | în limite |
| perioada: 2022 | −10% | 823 | 61,6% | 66,4% | ×0,93 (0,87…0,98) | abatere mică |
| perioada: 2022 | −15% | 823 | 42,2% | 51,9% | ×0,81 (0,74…0,88) | abatere mică |
| perioada: 2022 | −25% | 823 | 16,6% | 28,8% | ×0,58 (0,49…0,68) | supraestimează |
| perioada: 2023–2026 | −5% | 2.241 | 65,5% | 83,3% | ×0,79 (0,76…0,81) | supraestimează |
| perioada: 2023–2026 | −10% | 2.241 | 41,8% | 67,7% | ×0,62 (0,59…0,65) | supraestimează |
| perioada: 2023–2026 | −15% | 2.241 | 26,4% | 53,3% | ×0,50 (0,46…0,53) | supraestimează |
| perioada: 2023–2026 | −25% | 2.241 | 9,3% | 29,9% | ×0,31 (0,26…0,35) | supraestimează |

## Diagramele de fiabilitate

![Decile ale predicției (5 ani, derivă zero, intraday), 120 de zile; benzile = IC 95% al medianei.](figures/barrier_reliability_principal_H120.png)

*Decile ale predicției (5 ani, derivă zero, intraday), 120 de zile; benzile = IC 95% al medianei.*

![La fel, 250 de zile.](figures/barrier_reliability_principal_H250.png)

*La fel, 250 de zile.*

## Probabilitățile mici: frecvența realizată pe intervale de probabilitate prezisă

Adăugat în misiunea 12 (31.10.2026) din aceleași predicții, fără predicții noi. Predictorul aplicației (mediana modelelor, fereastra de 5 ani, derivă zero, intraday — setările implicite), barierele de cel puțin 10% (−10%, −12,5%, −15%, −20%, −25%), orizonturile 60, 120 și 250 de zile. Un rând = o intrare la un prag și un orizont, cu probabilitatea prezisă în interval; aceeași intrare poate apărea la mai multe praguri și orizonturi, de aceea IC 95% și n efectiv vin din bootstrap pe clustere instrument × lună (toate rândurile unui cluster împreună). Aceeași perioadă (2016–2026), aceleași instrumente și aceleași limite ca restul raportului.

| Probabilitate prezisă | Orizont | n (intrări distincte) | n efectiv | Prezis (media) | Realizat (IC 95%) | Raport (IC 95%) |
|---|---|---|---|---|---|---|
| sub 5% | 60–250 de zile (comasat) | 17.195 (5.679) | 4.448 | 1,7% | 4,6% (4,0%…5,1%) | ×2,67 (2,33…3,01) |
| sub 5% | 60 de zile | 11.159 (5.679) | 4.481 | 1,8% | 3,8% (3,2%…4,3%) | ×2,12 (1,82…2,44) |
| sub 5% | 120 de zile | 4.381 (2.396) | 2.474 | 1,7% | 5,7% (4,9%…6,6%) | ×3,31 (2,82…3,86) |
| sub 5% | 250 de zile | 1.655 (666) | 718 | 1,2% | 7,1% (5,3%…8,9%) | ×5,73 (4,31…7,21) |
| 5–10% | 60–250 de zile (comasat) | 9.318 (6.182) | 5.163 | 7,4% | 7,9% (7,2%…8,7%) | ×1,08 (0,98…1,17) |
| 5–10% | 60 de zile | 5.255 (5.080) | 4.099 | 7,3% | 6,7% (6,0%…7,5%) | ×0,92 (0,82…1,03) |
| 5–10% | 120 de zile | 3.195 (3.159) | 2.989 | 7,4% | 8,7% (7,7%…9,7%) | ×1,17 (1,03…1,31) |
| 5–10% | 250 de zile | 868 (868) | 760 | 7,4% | 12,6% (10,2%…14,9%) | ×1,69 (1,38…2,00) |
| 10–20% | 60–250 de zile (comasat) | 16.900 (7.404) | 7.289 | 14,9% | 12,8% (12,0%…13,6%) | ×0,86 (0,81…0,91) |
| 10–20% | 60 de zile | 7.963 (6.806) | 5.191 | 14,7% | 11,9% (11,0%…12,7%) | ×0,81 (0,75…0,87) |
| 10–20% | 120 de zile | 6.183 (5.683) | 4.328 | 15,0% | 12,3% (11,3%…13,3%) | ×0,82 (0,76…0,89) |
| 10–20% | 250 de zile | 2.754 (2.680) | 2.227 | 15,5% | 16,6% (14,9%…18,1%) | ×1,07 (0,96…1,17) |

Pe modele (comasat pe orizonturi):

| Model | Probabilitate prezisă | n | n efectiv | Prezis (media) | Realizat (IC 95%) | Raport |
|---|---|---|---|---|---|---|
| GBM | sub 5% | 18.541 | 4.894 | 1,5% | 4,6% (4,1%…5,3%) | ×3,18 |
| GBM | 5–10% | 8.049 | 5.245 | 7,4% | 8,9% (8,2%…9,7%) | ×1,21 |
| GBM | 10–20% | 14.977 | 6.711 | 14,9% | 12,6% (11,7%…13,3%) | ×0,84 |
| bootstrap | sub 5% | 16.518 | 4.431 | 1,7% | 4,6% (4,0%…5,3%) | ×2,62 |
| bootstrap | 5–10% | 10.017 | 5.504 | 7,4% | 7,8% (7,1%…8,5%) | ×1,05 |
| bootstrap | 10–20% | 17.366 | 7.762 | 14,9% | 12,6% (11,9%…13,4%) | ×0,85 |
| GJR-GARCH | sub 5% | 15.232 | 4.501 | 2,0% | 4,0% (3,4%…4,6%) | ×2,03 |
| GJR-GARCH | 5–10% | 10.570 | 5.411 | 7,4% | 8,6% (8,0%…9,4%) | ×1,17 |
| GJR-GARCH | 10–20% | 18.860 | 6.883 | 14,9% | 13,7% (12,9%…14,5%) | ×0,92 |
| mediana modelelor | sub 5% | 17.195 | 4.448 | 1,7% | 4,6% (4,0%…5,1%) | ×2,67 |
| mediana modelelor | 5–10% | 9.318 | 5.163 | 7,4% | 7,9% (7,2%…8,7%) | ×1,08 |
| mediana modelelor | 10–20% | 16.900 | 7.289 | 14,9% | 12,8% (12,0%…13,6%) | ×0,86 |

Fără 2020 (misiunea 12.2, aceleași predicții, aceeași funcție pe rândurile din afara lui 2020; clusterele subsetului). Intervalul „sub 5%”, predictorul aplicației; prima coloană = cifrele cu 2020, cele din tabelul de mai sus. Fără 2020, la 60 de zile probabilitățile mici nu au fost subestimate; la 120 și 250 de zile au fost.

| Orizont | Cu 2020: prezis / realizat (IC 95%) | Fără 2020: n (intrări) | n efectiv | Prezis (media) | Realizat (IC 95%) | Raport (IC 95%) |
|---|---|---|---|---|---|---|
| 60 de zile | 1,8% / 3,8% (3,2%…4,3%) | 10.172 (5.146) | 6.018 | 1,7% | 1,3% (1,0%…1,6%) | ×0,74 (0,60…0,91) |
| 120 de zile | 1,7% / 5,7% (4,9%…6,6%) | 4.032 (2.213) | 2.495 | 1,7% | 3,5% (2,8%…4,2%) | ×2,02 (1,61…2,43) |
| 250 de zile | 1,2% / 7,1% (5,3%…8,9%) | 1.502 (605) | 627 | 1,2% | 6,4% (4,5%…8,4%) | ×5,14 (3,70…6,66) |
| 60–250 de zile (comasat) | 1,7% / 4,6% (4,0%…5,1%) | 15.706 (5.146) | 5.647 | 1,7% | 2,3% (2,0%…2,7%) | ×1,39 (1,17…1,63) |

## Ordonarea (AUC) și scorul Brier

| Model | Orizont | AUC la −5% / −10% / −20% | BSS față de constanta eșantionului −5% / −10% / −20% |
|---|---|---|---|
| GBM | 60 de zile | 0,647 / 0,647 / 0,639 | 0,016 / −0,012 / −0,016 |
| GBM | 120 de zile | 0,641 / 0,627 / 0,624 | 0,001 / −0,035 / −0,056 |
| GBM | 250 de zile | 0,618 / 0,593 / 0,591 | −0,017 / −0,067 / −0,111 |
| bootstrap | 60 de zile | 0,641 / 0,648 / 0,642 | 0,037 / 0,022 / 0,003 |
| bootstrap | 120 de zile | 0,635 / 0,630 / 0,632 | 0,014 / −0,004 / −0,022 |
| bootstrap | 250 de zile | 0,617 / 0,600 / 0,602 | −0,009 / −0,042 / −0,070 |
| GJR-GARCH | 60 de zile | 0,635 / 0,645 / 0,649 | 0,050 / 0,030 / −0,022 |
| GJR-GARCH | 120 de zile | 0,622 / 0,616 / 0,619 | 0,030 / 0,008 / −0,026 |
| GJR-GARCH | 250 de zile | 0,596 / 0,578 / 0,570 | 0,008 / −0,031 / −0,068 |
| mediana modelelor | 60 de zile | 0,647 / 0,651 / 0,643 | 0,038 / 0,020 / 0,001 |
| mediana modelelor | 120 de zile | 0,640 / 0,632 / 0,630 | 0,016 / −0,005 / −0,027 |
| mediana modelelor | 250 de zile | 0,619 / 0,598 / 0,596 | −0,006 / −0,044 / −0,078 |

## Ce înseamnă pentru marjă și închiderea forțată

- În aplicație, avertizarea de marjă și închiderea forțată CFD sunt praguri de equity care, la o poziție dată, devin o barieră de preț sub intrare (`instrument._margin_barrier_touch`: x* = (valoare − parte fixă) / (valoare × (1 − nivel / levier))); P(închidere forțată) e deci P(atinge x*), adică exact mărimea măsurată aici.
- Raportul realizat / prezis de la scăderea x* și orizontul tranzacției arată în ce direcție greșește probabilitatea de închidere forțată afișată de aplicație pentru instrumente și perioade ca acestea.
- Nu sunt testate aici: finanțarea și costurile care mută x* în timp, levierul și marja reale, instrumentele mici, cripto, valutele și short-ul.

## Limite

- **Survivorship bias:** universul e componența de azi; instrumentele delistate sau prăbușite lipsesc, deci frecvența reală a scăderilor mari e probabil subestimată în eșantion.
- **Un singur regim dominant:** 2016–2026 predominant crescătoare (cu 2020 și 2022); deriva zero face motorul pesimist pe direcție, ceea ce împinge spre „supraestimează” la barierele în jos — rularea cu deriva istorică separă efectul.
- **Dependență:** intrările se suprapun în timp între instrumente; IC folosesc clustere instrument × lună, dar corelația din aceeași lună (piața) nu e eliminată complet.
- **Intrarea la Open:** primul pas al simulării e o zi întreagă.
- Nicio afirmație de tip „validat definitiv”.

## Reproducere

```
python validation/barrier_events.py                       # rezultatul real (fără rețea)
python validation/barrier_predict.py --paths 3000 --workers 10 --set principal   # predicțiile (reluabil; ~5,6 h)
python validation/barrier_evaluate.py --set principal     # metricile (~5 min)
python validation/barrier_report.py                       # acest raport
python -m pytest validation/tests -q
```
