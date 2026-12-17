# validation/ — validarea predictivă a motorului (misiunea 9)

Separată de aplicație: nu intră în pachetul pentru testeri (`tools/make_dist.py` o scoate), nu intră în suita de teste
a aplicației (`pytest.ini`: `testpaths = tests`) și nu schimbă nicio cifră a aplicației. Folosește motorul existent
(`simulation`, `pipeline.build_configs`, `levels_grid`, `history_replay`, `instrument.execute_paths`,
`level_context`, `data_manager`) fără să-l modifice.

| Fișier | Rol |
|---|---|
| `PREREGISTRATION.md` | regulile, metricile și criteriile, fixate înaintea datelor (tag `val-prereg`) |
| `universe.csv` | cei 104 candidați (simbol, tip, regiune) |
| `vconfig.py` | constantele din preînregistrare |
| `data.py` | descărcarea prin `DataManager` în `validation/data/` (ignorat de git) + raportul de calitate |
| `events.py` | evenimentele mecanice și rezultatul real (convențiile rejucării) |
| `timing.py` | cronometrarea pentru alegerea numărului de traiectorii |
| `predict.py` | predicțiile walk-forward (procese paralele, puncte de control, reluare) |
| `metrics.py` | Brier / Murphy / BSS / ECE / panta / PIT / bootstrap pe clustere / recalibrare |
| `evaluate.py` | metricile pe dezvoltare și, o singură dată, pe testul final (lacăt) |
| `report.py` | `out/VALIDARE.md` și `out/validare.html` |
| `run_smoke.py` | verificarea rapidă (300 de evenimente, ~1 min cu 6 procese) după o schimbare de model; cade dacă predicția medie se mută cu peste 3 pp față de `out/smoke_reference.json` |
| `BARRIER_PREREGISTRATION.md` | misiunea 10: calibrarea P(atinge o barieră în jos), fixată înaintea predicțiilor (tag `m10-prereg`) |
| `barrier_events.py` | rezultatul real al barierelor (Low ajustat intraday, Adj Close pe închideri) și regimurile la intrare |
| `barrier_predict.py` | P(atinge) prin `touch_fn` al aplicației (același mecanism ca stopul și închiderea forțată), reluabil; din misiunea 11 doar analizorul (`analysis_only`), pe blocuri de 64 de rânduri — aceleași valori, bit cu bit |
| `barrier_evaluate.py` | raport realizat / prezis cu IC pe clustere, verdictul preînregistrat, straturi, pod, fiabilitate; din misiunea 12 și `small_probabilities.csv` (frecvența realizată pe intervale de probabilitate prezisă, sursa notei din aplicație) |
| `holdout_proposal.py` | misiunile 12 / 12.1: lista ORDONATĂ a setului de rezervă (108 candidați pentru 50, ordinea SHA-256 a simbolului; criteriile universului, lichiditatea ≥ minimul acțiunilor din univers, ETF-uri doar din SUA, cele pe același indice excluse; fără prețuri) → `out/m12_holdout_propunere.csv` + `out/m12_holdout_excluse.csv`; înghețată la tag-ul `m12-2-holdout` (înainte `m12-1-holdout`) |
| `barrier_report.py` | `out/BARIERE.md` și `out/bariere.html` (diagnosticul scris de mână: `out/barrier/notes.md`) |
| `tests/` | testele validării (date sintetice): `python -m pytest validation/tests -q` |

The tags `val-prereg` and `m10-prereg` exist only in the private development repository; see `docs/METHODOLOGY.md`.

Ordinea rulării și comenzile: `out/VALIDARE.md`, secțiunea „Reproducere”. Datele descărcate (`validation/data/`) și
fișierele intermediare (`validation/work/`: evenimente, predicții, jurnale) nu intră în git; în git stau codul,
preînregistrarea și rapoartele din `validation/out/`.

Disciplina testului final: `evaluate.py --split test --final` scrie `out/final_test.lock`; o a doua evaluare e
refuzată, iar dacă e forțată apare în raport. O schimbare de model după evaluarea testului invalidează acel test.

**Starea (30.10.2026):** testul final a fost evaluat o dată (lacătul: o evaluare terminată). Rezultatul, pe scurt:
probabilitatea „țintă înainte de stop” cu deriva zero nu a deosebit setup-urile (AUC 0,48–0,52) și a fost cu ~7 pp sub
frecvența reală; criteriile C1–C5 nu au trecut. Detalii și limite: `out/VALIDARE.md` / `out/validare.html`.

**Barierele în jos (misiunea 10, 30.10.2026):** pe 7 952 de intrări, cu deriva zero motorul supraestimează atingerea
(realizat / prezis ×0,70–0,90); cu deriva istorică cozile sunt mai groase decât cele simulate (×1,04–1,46), iar
probabilitățile mici sunt prea mici (−20% / 120 de zile: 1,2% prezis → 5,7% realizat). Pe modele, ferestre, regimuri și
cu cât: `out/BARIERE.md` / `out/bariere.html`.
