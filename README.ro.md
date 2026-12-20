# quant-risk — Beta 0.9.5

Un calculator local de risc pentru **un singur setup** (simbol, intrare, țintă, stop, capital): cât de des a atins
prețul ținta sau stopul în mii de scenarii simulate și în istoria reală a aceluiași simbol, și ce rămâne după
costurile brokerului. Aplicația se numește `quant_risk`. Interfața, rapoartele și promptul sunt în română și în
engleză. **Documentația completă e în engleză: [README.md](README.md).**

> **Nu e sfat financiar și nici semnal de tranzacționare.** Programul descrie scenarii statistice calculate din
> prețurile trecute; nu recomandă, nu prezice, vine fără nicio garanție ([LICENSE](LICENSE)) și poate greși. Decizia
> și riscul sunt ale tale. Proiectul nu e afiliat cu XTB, Yahoo, TradingView sau altă firmă numită aici și nu e
> aprobat sau sponsorizat de ele; numele lor sunt mărci ale proprietarilor ([docs/BROKERS.md](docs/BROKERS.md)).

**Starea proiectului:** un proiect personal, făcut și întreținut în timpul liber. Problemele raportate și propunerile
sunt binevenite, dar răspunsurile vin când am timp. Nu există suport și nici un calendar al versiunilor. Pentru o
problemă, deschide un issue și descrie ce ai făcut, fără pachet de feedback.

## Pe scurt

- **Ce e:** trei modele de simulare (GBM, bootstrap pe blocuri, GJR-GARCH-t), rejucarea aceluiași setup pe istoricul
  real, costurile brokerului (spread, comision, swap la CFD, conversie, taxe), marja și închiderea forțată la CFD. Un
  raport HTML și un prompt cu aceleași cifre, pe care îl lipești tu într-un asistent AI; programul nu apelează niciun
  model AI și niciun API plătit.
- **Ce nu e:** un semnal de cumpărare / vânzare, o prognoză, o platformă de tranzacționare (nu se conectează la
  broker și nu plasează ordine) sau un program de portofoliu.
- **P(țintă înainte de stop) e un reper geometric**, fără avantaj, nu o prognoză: cu deriva zero depinde aproape doar
  de unde pui ținta și stopul. Testul istoric (M9: 7.635 de setup-uri mecanice la 60 de zile, 7.156 la 120 de zile, pe
  103 acțiuni și ETF-uri, intrări din
  01.11.2022) n-a găsit că separă setup-urile bune de cele proaste (AUC 0,49 la 120 de zile și 0,48 la 60; 0,5 = nicio
  separare); toate setup-urile au avut aceeași geometrie (stop 1,5 ATR, țintă 3 ATR), deci testul nu spune nimic
  despre alte geometrii. La 120 de zile ținta a fost atinsă prima în 40,7% din cazuri, față de 33,2% prezis.

## Limitări

- Un singur instrument, o singură poziție, **doar long**.
- **Calculele reale (nete) doar cu un cont în EUR**, deocamdată; cu un cont în altă monedă poți rula demo-ul.
- **Windows întâi:** instalatorul, scurtătura și fereastra aplicației sunt pentru Windows; Linux doar într-un job CI
  experimental, neverificat de autor; macOS netestat. Lista completă: [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## Pornire (Windows)

Instalezi [uv](https://docs.astral.sh/uv/) (după instalare deschizi o fereastră nouă de terminal, ca să fie văzut noul
PATH), clonezi sau descarci repo-ul, apoi dublu-click pe `START_AICI.bat`:
prima pornire pregătește Python 3.12 și pachetele (circa 155 MB, plus circa 21 MB pentru Python dacă lipsește; de
obicei 2–10 minute) și deschide aplicația în browser, doar local. Dintr-o clonă, totul rămâne în folderul repo-ului
(`.venv`, `.python`, `.uv-cache`, datele în `data/`, toate ignorate de git). Primul ecran e „Început rapid”: moneda
contului, capitalul (opțional), apoi prima analiză; costurile le introduci în Setări sau în „Analiză”, fiecare câmp cu
„Unde găsesc asta?”. Testat de autor pe Windows 10 și 11; neverificat încă: antivirusul și proxy-ul unei firme,
SmartScreen pe un zip de pe internet și Smart App Control activ. Pentru dezvoltatori (uv, testele, ruff): [README.md](README.md)
și [CONTRIBUTING.md](CONTRIBUTING.md).

## Prima analiză

Pe date sintetice, fără internet:
`.venv\Scripts\python analyze.py DEMO.DE --csv-dir samples --target 95 --stop 80 --instrument shares --spread-pct 0.001 --fast --lang ro --open`

Pe un simbol real (istoricul se descarcă o dată; ținta și stopul ca fracții din prețul de start, deci merge la orice
preț al zilei):
`.venv\Scripts\python analyze.py SAP.DE --target-pct 0.12 --stop-pct 0.06 --capital 10000 --instrument shares --fast --lang ro --open`
(fără `--entry` pornește de la ultima închidere; cu o intrare a ta sub prețul pieței adaugă `--entry X --entry-mode limit`).

## Date, confidențialitate, brokeri

- **Prețurile vin de la Yahoo Finance prin biblioteca `yfinance`**, descărcate pe calculatorul tău (`data/cache`),
  pentru uz personal, după termenii sursei. Repo-ul nu conține și nu redistribuie date de piață: singura serie de
  prețuri din el, `samples/DEMO.DE.csv`, e sintetică.
- **Totul se calculează local.** Cererile de rețea ale programului: descărcările de la Yahoo, instalarea Python-ului
  și a pachetelor, testul de conexiune din `START_AICI.bat --doctor`. Fără telemetrie, fără cont, fără cheie de API
  ([SECURITY.md](SECURITY.md)).
- **XTB (compatibilitate):** un importator citește PDF-urile XTB pe care **tu** le descarci din contul tău și le
  păstrezi local. Repo-ul nu conține documente, tabele sau valori XTB. Alt broker:
  [docs/importator.md](docs/importator.md). Detalii: [docs/BROKERS.md](docs/BROKERS.md).

## Documentație

- [docs/TEHNIC.md](docs/TEHNIC.md) — referința tehnică completă (toate modulele și opțiunile, în română).
- [GHID_TESTER.md](GHID_TESTER.md) — ghidul de o pagină pentru pachetul Windows.
- [docs/METHODOLOGY.md](docs/METHODOLOGY.md), [docs/LIMITATIONS.md](docs/LIMITATIONS.md),
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md) — metoda, limitele,
  structura și licențele terților (în engleză).
- Vulnerabilități: raportare privată prin GitHub ([SECURITY.md](SECURITY.md)), fără date personale.

Licența: MIT ([LICENSE](LICENSE)).
