# De verificat de un vorbitor nativ de engleză (quant_risk 0.9.5)

Textul englez (`locales/en.json`, `README.en.md`, `GHID_TESTER.en.md`, partea engleză din `CITESTE_ma.txt` și
`SABLON_FEEDBACK.md`) a fost scris de autor cu ajutor automat. Nu a fost citit încă de un vorbitor nativ. Lista de mai
jos spune unde să se uite întâi. Termenii urmează [locales/glosar.md](../locales/glosar.md); o schimbare de termen se
face întâi în glosar, apoi în catalog (testele verifică doar că cele două cataloage au aceleași chei și parametri).

## 1. Termeni financiari cu îndoieli (marcați **(?)** în glosar)

| Termen folosit | Întrebarea |
|---|---|
| margin call warning | XTB numește pragul „margin call”; „margin call level” ar fi mai natural? |
| forced close-out (stop out) | „stop-out” e termenul brokerilor de CFD; „forced close-out” e clar pentru un începător? |
| real shares (cash equity) | în opoziție cu CFD: „real shares”, „physical shares” sau „cash equities”? |
| break-even threshold | pentru P(target before stop): „break-even hit rate” ar fi mai precis? |

Când profilul de broker activ are etichete în engleză (`[labels.en]`, vezi glosarul, „Etichetele brokerului”),
aplicația, raportul și promptul folosesc eticheta brokerului în locul acestor termeni; întrebările de mai sus rămân
pentru termenii generici (profil fără etichete). Pentru XTB, etichetele din xStation nu au fost încă date.

## 2. Fraze de citit în context

- **„In plain words”** (`plain.*`): propozițiile trebuie să sune firesc pentru un începător, fără jargon; în special
  „Out of 100 simulated scenarios over 1 year, about 25 reach the target before the stop.” și „To break even after
  costs, at least 38 in 100 scenarios would need to reach the target first.”
- **Avertismentele** (`alerts.*`, `pipeline.*`, `instrument.*`): sunt lungi și precise; verifică dacă se înțeleg la prima
  citire, mai ales cele marcate „blocks the decision”.
- **Prima pornire** (`app.language_page.*`) și **asistentul de broker** (`app.wizard_*`, `wizard.*`).
- **Mesajele de instalare** (`installer.*`, `START_AICI.bat`): cititorul nu e tehnic.
- **Ajutorul din linia de comandă** (`analyze.build_parser.*`, `scan.build_parser.*`): stil scurt, ca la argparse.
- **Nota despre probabilitățile mici** (`tail_note.*`, din 0.9.5, refăcută în 12.1): ultima propoziție „The real
  risk is probably higher than the figure shown; treat it as a minimum, not as a guarantee that the risk is small.”
  și propoziția din „In plain words” (date de autor, cuvânt cu cuvânt); fraza fără cifre „The historical calibration
  does not cover this case; small … probabilities may be underestimated.” și varianta ei simplă („… small chances of
  the stop may in reality be higher.”); listele de mecanisme („stop, margin-warning or forced close-out
  probabilities”); „about 4–7 happened (2020 included)”; paragraful din „About and limits” (`tail_note.about_*`,
  `about_2020`, `about_domain`) e lung: verifică dacă se
  citește dintr-o suflare.

- **Decizia blocată în „In plain words”** (`plain.blocked`, `plain.blocked_many`, `plain.blocked_reason.*`, din
  12.3): „The decision is blocked (A1, at the top): with no stop, the loss is unlimited and the exposure is the
  program's choice, not sized by risk.” — motivele trebuie să fie simple și fără sfat; plus nivelurile lipsă
  (`plain.levels_no_target`, `plain.levels_none`) și „To cover the average costs over 1 year, the price would need to
  rise by about 8%.” (`plain.cost_move`).
- **Break-even** (din 12.3, refăcut în 12.4): „Break-even without financing over the horizon”
  (`app.render_analysis.break_even_dupa`) și o singură listă „with financing and all average costs up to the exit
  (spread, swap and other costs, including the dividend withholding; the same simulated exits as the EV), by horizon”
  (`instrument.position_lines.cu_finantarea_pe`, `app.render_analysis.cost_move`, `analyze.main.cost_move`).
- **Asistentul de broker, confirmarea** (din 12.4): tabelul „From the documents / Already confirmed / Entered now”
  (`app.wizard_confirm.*`), bifa „I confirm the change: … from 130% to 100%”, mesajul „You are changing values you
  confirmed before: …” (`wizard.confirmation.unconfirmed_changes`), suprapunerile cu documentele
  (`app.wizard_check.overlaps`, lung) și mesajele despre arhiva documentelor (`wizard.store_uploads.*`).
- **Unealta de curățare** (`cleanup.*`, `tools/cleanup_xtb_sources.py`): stil de linie de comandă.
- **Orizonturile în cuvinte** (`plain.horizon.*`, din 12.4): „120 days”, „about 6 months”, „about 3 weeks”.
- **Misiunea 41, capitalul**: nota „Capital: … Change it in the “Settings” tab, “Analysis” section, “Capital” field (…;
  empty field = example account …)” (`services.capital_line.*`) și avertismentul „Very large capital: … — check the
  number of zeros; the position size and the net figures start from this amount.” (`validation.capital_warning`), cu
  forma scurtă din nota capitalului „Very large capital: check the zeros.” (`validation.capital_warning_short`).
- **Misiunea 41, limba rezultatului**: „The result is in Romanian. Run it again to see it in English.” (`app.lang_band`,
  `app.lang_in.*`), butonul „Run again in English” (`app.lang_rerun`), „outdated: the result is in Romanian”
  (`app.page_analysis.batch_outdated_lang`); sursele profilului (`broker.source.*`), mai ales „confirmed by the user in
  their own account, the broker wizard”.
- **Misiunea 41, formularul și „Comparare”**: „The levels above are the ones written for SAP.DE; the price of CSPX.L is
  786.42 USD — check them.” (`app.levels.levels_for_other`), coloanele „Currency” (`col.currency`) și „P(target first) %”
  (`col.target_first_short`).
- **Misiunea 43, mesajul ambiguu**: „“1,500” can be 1500 (the comma as a thousands separator) or 1.5 (the comma as a
  decimal point): write 1500 or 1.5” (`i18n.parse_number.ambiguous`).
- **Misiunea 43, E3**: „Replay step: the saved value 100 is not accepted; the value must be between 1 and 60” și
  variantele (`services.read_number.*_saved`), secțiunea în mesajul porții „(“Advanced” → Calibration)”
  (`app.fields.in_section`), sursa profilului din asistentul de costuri „entered by the user in the broker wizard”
  (`broker.source.wizard_costs`).
- **Misiunea 42, câmpurile numerice**: „Capital: you wrote -100; the value must be greater than 0” și variantele
  (`services.read_number.*`: between, at least, at most, whole number), ecoul „Read: 20,000.50”.
- **Misiunea 41, E4**: „You gave the file TST.DE.csv, but the run uses the Yahoo Finance prices saved on … (not expired
  yet); the file was not read. To use the file: run again with --refresh (reads your file).” (`data_manager.csv_unread`,
  `hint.csv_unread.*`), nota tabelului EV „“—” in the net threshold and P(expiry) columns …” (`expectancy.note_closeout*`),
  „the level cannot be reached” (`instrument.at.nu_poate_fi`), bootstrap-ul la acțiuni „is missed by the exit at the stop”.

## 3. Ce rămâne în română intenționat

- Numele fișierelor: `START_AICI.bat` („start here”), `CITESTE_ma.txt` („read me”), `GHID_TESTER.md`,
  `SABLON_FEEDBACK.md` (ar trebui redenumite doar odată cu instalatorul și testele).
- Textul importat din documentele XTB în română (numele taxelor, condițiile, notele din `brokers/xtb/`): sunt datele
  brokerului, nu textul programului.
- Documentația tehnică (`docs/TEHNIC.md`, `docs/importator.md`, `docs/cont_usd.md`, `CHANGELOG.md`).

## 4. Cum se raportează

Pentru fiecare frază: cheia din `locales/en.json` (sau fișierul), textul actual și propunerea. O propoziție din „In
plain words” trebuie să rămână sub 25 de cuvinte (testul o verifică).
