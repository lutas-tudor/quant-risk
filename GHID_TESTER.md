# Ghid pentru tester — quant_risk Beta 0.9.5

> **Nu este sfat financiar.** Programul arată scenarii statistice din prețurile trecute. Nu face recomandări.
> English: [GHID_TESTER.en.md](GHID_TESTER.en.md). Ghidul descrie pachetul Windows; dintr-o clonă git vezi [README.ro.md](README.ro.md).

## 1. Pornire: un singur dublu-click

1. **Dezarhivează** `quant_risk_beta_0.9.5_pilot.zip`: clic dreapta pe fișier → **„Extrage tot...”**. Nu porni nimic
   direct din arhivă. Un loc bun: Descărcări sau `C:\quant_risk`. Evită „Program Files” și folderele OneDrive.
   Opțional, verifică suma de control: `certutil -hashfile quant_risk_beta_0.9.5_pilot.zip SHA256` (identică cu
   fișierul `.sha256` primit odată cu arhiva).
2. Deschide folderul extras și dă **dublu-click pe `START_AICI.bat`** (lângă el e doar `CITESTE_ma.txt`).
3. Dacă apare „Windows a protejat computerul” (SmartScreen), apasă **„Mai multe informații” → „Rulează oricum”**.
   Programul nu e semnat digital, de aceea apare mesajul.
4. **Prima dată, așteaptă 2–10 minute** (circa 2 minute pe o conexiune rapidă). Programul își descarcă Python 3.12 (dacă
   lipsește, circa 21 MB) și pachetele (circa 155 MB), în `%LOCALAPPDATA%\qr` (o cale scurtă; datele tale rămân în `data`), fără drepturi de administrator. Fereastra neagră arată
   progresul, în română și în engleză până alegi limba. Pornirile următoare durează câteva secunde.
5. Se deschide o pagină în browser (`localhost`, pe calculatorul tău; **prima deschidere poate dura circa un minut**).
   **Fereastra neagră rămâne deschisă** cât lucrezi. Testat de autor pe Windows 10 și 11; neverificate încă:
   antivirusul și proxy-ul unei firme, SmartScreen pe un zip de pe internet și Smart App Control activ.

## 2. Limba, apoi asistentul (5 minute)

- **Limba**, apoi **Început rapid** (fără date de broker incluse): moneda contului (**deocamdată calculele reale merg
  doar cu cont în EUR; în alte monede poți rula demo-ul**), capitalul (opțional) și „Început rapid → prima analiză”.
  Moneda contului tău de tranzacționare, nu a acțiunilor pe care le analizezi. Acțiunile în USD, GBP, CHF sunt
  convertite automat. Costurile (spread, swap, comision) le introduci în Setări → Costuri per tip de instrument sau
  în „Analiză”; pragurile de marjă (doar CFD) au valori implicite, marcate „implicit generic — verifică la broker”.
  **Prima analiză:** prețul de acum e lângă intrare; „La piață” (implicit) sau „Ordin limită”; doar poziții long.
  **Configurare completă** (XTB cu PDF-urile tale, alt broker, doar demo): butonul de sub „Început rapid” sau
  Setări → Broker; acolo și profilul primit (.zip). Scurtătura: Setări → Scurtături.
  **„Unde găsesc asta?”** sub fiecare valoare din contul tău: unde o vezi la broker și ce face raportul fără ea.

## 3. Cât durează o analiză și cum o oprești

- **„rapid”:** circa 40 de secunde, estimare grosieră (prima opțiune). Prima analiză a unui simbol durează 1–2 minute
  (se descarcă istoricul prețurilor). **„precis”:** 2–3 minute, pentru decizii. **Demo-ul:** circa 10 secunde.
- **„Pe scurt”** (cu un grafic), **„Simplu / Detaliat”**; în antet, **„Sume afișate în”**: EUR sau moneda acțiunii.
- **P(țintă înainte de stop)** e un reper geometric: la derivă zero depinde aproape numai de unde ai pus ținta și
  stopul; testul istoric (M9) n-a găsit că separă setup-urile bune de cele proaste; în test toate setup-urile aveau
  aceeași geometrie (stop 1,5 ATR, țintă 3 ATR), deci cifra a variat puțin, iar testul nu spune nimic despre
  setup-uri cu geometrii diferite (detalii în „Despre și limite”). „±” de lângă cifre e doar eroarea Monte Carlo.
- Analiza rulează în fundal: poți folosi celelalte tab-uri și butoane; **„Anulează”** (sus) o oprește. Dacă reîncarci
  pagina (F5) în timpul unei analize, aceasta continuă și raportul se scrie pe disc, dar pagina nu o mai urmărește.

Pornit din `START_AICI.bat`, programul se oprește când **închizi fereastra de comandă** (cea neagră) sau cu Ctrl+C în
ea. Pornit din scurtătura „quant_risk”, se deschide într-o fereastră proprie (Edge sau Chrome, fără fereastra neagră) și
se oprește când **închizi acea fereastră**. Lista, profilul și setările rămân în folderul `data`.

## 4. Trei teste cu acțiunile tale

1. **Un setup real.** La Listă, adaugă un simbol pe care îl urmărești (ex. `SAP.DE`, `AAPL.US`): prețul de acum apare
   lângă intrare; alege „La piață” sau „Ordin limită”, apoi ținta și stopul. O intrare la peste 1% de prețul de acum nu
   e refuzată: aplicația te întreabă cum s-o analizeze. Apoi, la Analiză, apasă „Analizează elementul ales”. „Pe scurt”
   spune același lucru ca cifrele? Ce nu e clar?
2. **Comparația cu platforma brokerului.** Pentru același instrument, compară cu platforma spread-ul, swap-ul (la CFD)
   și comisionul. Poți da și Bid / Ask din platformă în pagina „Analiză”. Notează orice diferență.
3. **O intrare greșită, intenționat.** De exemplu: stop peste intrare, țintă sub intrare, capital 0 sau un simbol
   inexistent. Ai primit un mesaj clar, care spune ce să faci? Ai văzut vreun text tehnic de eroare?

## 5. Când ceva nu merge

- **Citește mesajul din fereastra neagră.** De obicei spune să verifici internetul și să pornești din nou
  `START_AICI.bat`. Ce s-a descărcat deja se păstrează.
- **Verificarea calculatorului:** în folderul cu `START_AICI.bat`, clic în bara de adrese, scrie `cmd`, Enter, apoi
  rulează `START_AICI.bat --doctor`; într-un issue poți copia rânduri din `doctor.txt` (fără numele tău, fără căi).
- **Smart App Control (Windows 11)** poate bloca pachetele Python nesemnate: `doctor.txt` spune dacă e activ și ce faci.
- **Jurnalul instalării:** `data\logs\install.log`.
- **O versiune nouă:** dezarhiveaz-o lângă cea veche. Asistentul îți propune „Folosește datele din versiunea
  anterioară” și le copiază doar cu confirmarea ta.

## 6. Ce raportezi

- Pentru fiecare problemă, completează **`SABLON_FEEDBACK.md`** (din folderul `program`, punctele A–H). Fără sume, fără
  date de cont.
- În repo-ul public, pentru o problemă **deschide un issue** (**GitHub → quant-risk → Issues**) și descrie ce ai făcut,
  fără pachetul de feedback (tab-ul „Feedback” nu-l generează): un issue e un loc public, fără sume sau date de cont.
- Orice „traceback” sau pagină albă e o problemă gravă: spune exact ce ai apăsat înainte.
