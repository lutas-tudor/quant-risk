# Profilul altui broker: importatorul și verificarea

Programul nu are valorile niciunui broker scrise în cod. Costurile vin din trei fișiere, în folderul profilului: în pachet `data\brokers\<numele_tău>\` (folderul `data` de lângă `START_AICI.bat`; aici îl caută aplicația), în clona git `brokers/<numele_tău>/`. Comenzile de mai jos se rulează din folderul `program`:

Dintr-o clonă git (fără folderul `program`) comenzile se rulează din folderul repo-ului, cu `data\brokers\<numele_tău>\` în loc de `..\data\brokers\<numele_tău>\` dacă pornești aplicația cu `START_AICI.bat`, sau `brokers\<numele_tău>\` dacă o pornești direct (`streamlit run app.py`).

| Fișier | Ce conține | Cine îl scrie |
|---|---|---|
| `profile.toml` | moneda contului, comisioane, taxa de conversie, taxe, documentele-sursă | asistentul (`profile_wizard.py`), apoi tu |
| `platform.toml` | levierul, închiderea forțată și avertizarea de marjă văzute în platformă | asistentul |
| `instruments.csv` | pe instrument: spread minim, swap long/short, valoare minimă, lot, program | importatorul (din PDF / CSV / Excel) |

## 1. Creează profilul (o singură dată)

```powershell
.\run_python.bat profile_wizard.py
```

Asistentul întreabă doar ce lipsește. Un răspuns lăsat gol rămâne necunoscut: nu se inventează nimic, iar raportul îl marchează „neconfirmat”. Întreabă:
- moneda contului;
- levierul CFD;
- închiderea forțată;
- avertizarea de marjă;
- comisioanele;
- taxa de conversie;
- spread-ul minim la CFD.

Pornește din `brokers/_template/` (doar câmpuri goale). În aplicație: Setări → „Profil de broker nou (asistent)”.

## 2. Importă tabelul de instrumente

### a) CSV sau Excel (orice broker): `brokers.importers.generic_csv`

```powershell
.\run_python.bat -m brokers.importers.generic_csv tabelul_brokerului.csv --mapping mapping.toml --out ..\data\brokers\numele_tau\instruments.csv
```

`mapping.toml` spune ce coloană din fișierul brokerului corespunde fiecărui câmp standard. Exemple:
- `brokers/example/mapping.toml` — românește, separator „;”, procente cu virgulă;
- `samples/other_broker/mapping.toml` — engleză, separator „,”, puncte de bază (cu `samples/other_broker/specs.csv`).

| Câmp standard | Ce e | Unități |
|---|---|---|
| `symbol` (obligatoriu) | simbolul (stil XTB `SAP.DE`, Yahoo sau cu `symbol_suffix`) | — |
| `kind` (obligatoriu, de obicei în `[constants]`) | `cfd`, `shares` sau `etf` | — |
| `currency` | moneda instrumentului | 3 litere |
| `spread_floor_pct` | spread-ul minim / markup-ul inclus în spread | `unit = "percent"`, `"bp"` sau `"fraction"` |
| `swap_long_daily_pct`, `swap_short_daily_pct` | finanțarea pe zi, cu semnul brokerului (negativ = cost) | la fel |
| `min_trade_value`, `lot_size` | valoarea minimă, pasul cantității | număr (se acceptă „45 EUR”) |
| `shortable`, `close_only` | da / nu | `{ column = …, true = ["Da"], false = ["Nu"] }` |
| `hours`, `description`, `category` | text | — |

Opțiuni utile:
- `[source]` dă `delimiter`, `decimal`, `encoding`, `skip_rows`, iar la Excel `sheet`;
- `scale = -1` inversează semnul, dacă brokerul dă costul swap-ului pozitiv;
- `--merge` păstrează rândurile deja importate.

Rândurile invalide sunt raportate cu numărul lor și NU se scriu.

### b) PDF-urile XTB: `brokers.importers.xtb_pdf`

```powershell
.\run_python.bat -m brokers.importers.xtb_pdf --specs specificatii.pdf --swaps swapuri.pdf --fees comisioane.pdf --out ..\data\brokers\xtb
```

Importatorul recunoaște tipul fiecărui PDF după text. Raportul lui e în `data\brokers\xtb\import_report.txt`. Un `profile.toml` scris de mână nu e suprascris. Pentru PDF-urile altui broker nu există importator: exportă tabelul în CSV sau Excel și folosește varianta a).

## 3. Verifică rezultatul

```powershell
.\run_python.bat -m brokers.check numele_tau
```

Scrie în consolă și în `data\brokers\numele_tau\CHECK.md`:
- câte instrumente pe tip și categorie;
- câmpurile lipsă și vechimea documentelor;
- swap-urile ieșite din comun;
- instrumentele cu swap 0;
- CFD-urile pe acțiuni fără spread minim.

Codul de ieșire e diferit de 0 doar la erori de structură; datele vechi sau lipsă sunt informații de verificat. În clona git (testele nu sunt în pachet), testul `tests/test_profile_wizard.py::test_import_other_broker_csv_into_a_wizard_profile_and_check_it` face exact acești pași pe acest broker fictiv.

## Ce nu face importatorul

- Nu citește automat taxele (FTT, timbru), reținerile pe dividende și plafoanele de comision. Se scriu în `profile.toml` sau `platform.toml`, cu sursa; vezi `brokers/example/profile.toml`.
- Nu ghicește un spread lipsă. Fără valoare, raportul spune că cifrele nete sunt optimiste și cere bid/ask sau `--spread-pct`.
