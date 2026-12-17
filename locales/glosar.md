# Glosar RO ↔ EN (quant_risk)

Termenii financiari și ai programului, cu forma folosită în `en.json`. Regula: engleza din finanțe, nu traducerea
cuvânt cu cuvânt. Un termen nou se adaugă aici înainte de a fi folosit în catalog. Rândurile marcate cu **(?)** sunt
pe lista „De verificat de un vorbitor nativ de engleză” (`docs/de_verificat_en.md`).

## Tranzacția

| Română | English | Note |
|---|---|---|
| țintă | target (profit target) | „take-profit” doar când e vorba de ordin |
| stop | stop (stop-loss) | „stop-loss” la prima apariție într-o pagină |
| ținta înainte de stop / ținta întâi | target hit before the stop / target first | P(țintă înainte de stop) = P(target before stop) |
| prețul de intrare | entry price | |
| prețul de start S0 | starting price S0 | prețul de la care pornesc simularea, R și dimensionarea; nu „start price” |
| intrare la piață / ordin limită | market entry / limit order | |
| ține până la orizont | hold to horizon | |
| orizont | horizon | 1m / 3m / 6m / 1y / 2y rămân la fel |
| expirare (la orizont) | expiry (at the horizon) | „ieșire la orizont” = exit at the horizon |
| gap | gap | |
| alunecare | slippage | |
| poziție | position | |
| dimensionare (după risc) | position sizing (risk-based) | |
| buget de risc | risk budget | |
| riscul la stop (1 R) | risk at the stop (1 R) | R rămâne R |
| cantitate | quantity / units | „units” pentru CFD, „shares” pentru acțiuni |
| valoarea poziției / valoare nominală | position value / notional | |
| capital angajat | capital committed | |
| cont exemplu | example account | nu „sample account” (sample data = date de probă) |
| limitat de capital | capped by capital | |

## Costuri și broker

| Română | English | Note |
|---|---|---|
| spread | spread | spread-ul complet bid–ask |
| markup (inclus în spread) | markup | |
| minimul brokerului (spread) | broker's minimum spread | |
| comision | commission | |
| plafon lunar de rulaj | monthly turnover allowance | rulaj = turnover |
| swap / finanțare overnight | overnight financing (swap) | „swap” singur doar în tabele |
| taxa de conversie valutară | currency conversion fee | |
| reținere la sursă (dividende) | withholding tax | |
| taxa pe tranzacții financiare (FTT) | financial transaction tax (FTT) | |
| levier | leverage | |
| marjă / marja inițială | margin / initial margin | |
| avertizare de marjă | margin call warning **(?)** | XTB: „margin call” |
| închidere forțată | forced close-out (stop out) **(?)** | „close-out” în tabele |
| prag de închidere forțată | close-out level | |
| doar închidere (instrument) | close-only | |
| profil de broker | broker profile | |
| documentele brokerului | broker documents | |
| neconfirmat în documente | not confirmed in the documents | |
| confirmat în platformă | confirmed in the platform | |
| proveniență (a unui cost) | source | „origin” în tabelul de proveniență |
| acțiuni reale | real shares (cash equity) **(?)** | în opoziție cu CFD |

## Etichetele brokerului (doar engleză)

Termenii de mai sus sunt GENERICI. Când profilul de broker activ are secțiunea `[labels.en]` (în `platform.toml` =
etichete văzute în platformă, au prioritate; sau în `profile.toml` = din documente), aplicația, raportul, promptul și
consola folosesc în engleză eticheta brokerului în locul termenului generic (`broker.LABEL_TERMS`). Româna nu se
schimbă. Fiecare secțiune are `source` (unde au fost văzute etichetele).

| Cheie | Termen generic (EN) | Eticheta brokerului |
|---|---|---|
| `margin_level` | margin level (equity / marjă) | din profil |
| `margin_call` | margin call warning **(?)** | din profil |
| `stop_out` | forced close-out **(?)** | din profil |
| `real_shares` | real shares **(?)** | din profil |

**XTB:** etichetele din xStation (engleză) nu sunt în documentele de pe disc și nu au fost încă date, deci profilul
XTB folosește termenii generici până la completarea lui `brokers/xtb/platform.toml`:

```toml
[labels.en]
source = "xStation 5, <data>"
margin_level = "<eticheta pentru nivelul de marjă>"
margin_call = "<eticheta pentru avertizarea de marjă>"
stop_out = "<eticheta pentru închiderea forțată>"
real_shares = "<eticheta pentru acțiunile reale (vs CFD)>"
```

## Rezultate și statistică

| Română | English | Note |
|---|---|---|
| valoarea așteptată (EV) | expected value (EV) | EV net = net EV |
| prag de echilibru | break-even threshold **(?)** | pentru P(țintă înainte de stop): break-even hit rate |
| break-even (preț) | break-even (price) | |
| break-even fără finanțare pe orizont | break-even without financing over the horizon | doar intrarea și ieșirea (12.3) |
| mișcarea care acoperă costurile medii | price move that covers the average costs | spread + swap + alte costuri, ca EV (12.3) |
| derivă | drift | |
| derivă zero | zero drift | „reper fără avantaj” = no-edge baseline |
| deriva de echilibru | break-even drift | creșterea anuală la care EV net = 0 |
| rata fără risc | risk-free rate | |
| traiectorie (simulată) | (simulated) path | |
| traiectorii pe model | paths per model | |
| eroare Monte Carlo | Monte Carlo error | |
| estimare grosieră | rough estimate | |
| P(pierdere) | P(loss) | |
| rezultat brut / net | gross / net result | |
| mediana modelelor | median across models | nu „median of the models” |
| acoperire (P5–P95) | coverage (P5–P95) | |
| calibrare | calibration | |
| testul istoric (al calibrării) | historical test | misiunea 10; nu „backtest” (acela e walk-forward-ul din `backtest.py`) |
| probabilitățile mici (sub 5%) | small probabilities (below 5%) | nota din misiunea 12, titlul „Probabilitățile mici” / “Small probabilities” |
| prezis / realizat | predicted / realised | „realised” cu „s”, ca în restul catalogului |
| frecvența reală | real frequency | |
| un minim (nu o garanție că riscul e mic) | a minimum (not a guarantee that the risk is small) | ultima propoziție a notei (misiunea 12.1; înainte „limită de jos”) |
| domeniul testului | the test's domain | bariere fixe la 10–25% sub preț, 60–250 de zile, setările implicite (misiunea 12.1) |
| frecvența atingerilor | touch frequency | „touch frequency was overestimated” |
| în afara testului (istoric) | not covered by the test | trimiterea scurtă fără cifre |
| supraestimat / subestimat | overestimated / underestimated | |
| IC 95% / n efectiv | 95% CI / effective n | |
| atingerile adânci | deep touches | barierele de cel puțin 10–15% sub preț |
| sensibilitate (la derivă) | sensitivity (to drift) | |
| volatilitate | volatility | σ rămâne σ |
| fereastra de risc | risk window | |
| drawdown maxim (MDD) | maximum drawdown (MDD) | |
| pod brownian | Brownian bridge | |
| pe închideri | on closes | „daily closes” la prima apariție |
| intraday | intraday | |
| rejucare istorică | historical replay | nu „history replay” |
| sub-perioadă | sub-period | |
| bare | bars | „bară” = o observație |
| sămânță | seed | |

## Program și interfață

| Română | English | Note |
|---|---|---|
| Listă / Lista de urmărire | List (tab) / Watchlist (page title) | |
| Analiză | Analysis | |
| Comparare | Compare | |
| Istoric | History | |
| Calibrare | Calibration | |
| Setări | Settings | |
| Despre și limite | About and limits | numele tab-ului, citat și în texte |
| asistentul de broker | broker wizard | |
| avertisment | warning | |
| blochează decizia / înșală / informativ | blocks the decision / may mislead / informational | gravitățile avertismentelor |
| Ce trebuie să fie adevărat | What must be true | |
| Baza calculului | Basis of the calculation | |
| Pe scurt | In plain words | |
| Simplu / Detaliat | Simple / Detailed | |
| date / calculat / presupus | data / computed / assumed | etichetele antetului |
| rapid / precis | fast / precise | vitezele analizei |
| nu este sfat financiar | not financial advice | |
| pachet de feedback | feedback pack | |
| date de probă | sample data | demo-ul |
| Ce înseamnă? | What does it mean? | glosarul din „Pe scurt” |
| scenariu simulat | simulated scenario | „din 100 de scenarii” = out of / in 100 scenarios |
| limba promptului | prompt language | |
