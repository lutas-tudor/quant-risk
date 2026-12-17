# Cont în USD — proiectare (misiunea 5, etapa 4.5; NEIMPLEMENTAT)

Astăzi programul presupune un cont în EUR: `fx.fx_for` refuză alt cont (`FxError`), toate sumele (capital, risc,
costuri, marjă, EV) sunt în EUR, iar `ExecutionPlan.fx_rate` = câți EUR valorează 1 unitate din moneda
instrumentului. Documentul descrie ce trebuie schimbat pentru un cont în USD. Nu e o promisiune de implementare.

## 1. De unde vine moneda contului
- `brokers/<nume>/profile.toml` `[profile] account_currency` există deja (validat: 3 litere). Un cont XTB în USD ar fi
  un al doilea profil (ex. `brokers/xtb-usd/`), pentru că tarifele diferă pe moneda contului (taxa de conversie se
  aplică altor instrumente). Alternativ: `platform.toml [confirmed] account_currency = "USD"`, confirmat de utilizator,
  cu prioritate față de profil (aceeași regulă ca levierul: o valoare într-un singur loc, altfel eroare).
- Fără profil de broker: `--account-currency USD` pe linia de comandă, `AnalysisParams.account_currency` în aplicație.

## 2. `fx.py`
- `ACCOUNT_CURRENCY` devine un parametru (implicit EUR). `fx_for(symbol, manager, manual, account)` caută perechea
  `<instrument><cont>=X` (ex. `EURUSD=X` pentru SAP.DE într-un cont USD, `GBPUSD=X` pentru VOD.L, cu pence × 0,01).
- Instrumentele în moneda contului (acțiunile americane) nu se mai convertesc (`fx = None`, ca EUR azi).
- `FX_RISK_NOTE`, `fx_notice`, `fx_scope_line`, `fx_sensitivity` folosesc `fx.quote` (deja parametrizat), deci textul
  „EURUSD +10%” devine „USDEUR +10%” fără alte schimbări.

## 3. `broker.py`
- `[fx_fee]` se aplică dacă moneda instrumentului ≠ moneda contului (regula există; doar comparația folosește
  `account_currency` din profil în loc de EUR).
- Comisioanele și plafoanele în moneda contului (`monthly_free_turnover`, `min`, `min_above`): câmpurile se interpretează
  în moneda profilului; pentru un profil EUR folosit cu un cont USD → eroare clară (nu conversie implicită).
- Taxele fixe în altă monedă (PTM în GBP) se convertesc cu același curs (astăzi: comparate cu valoarea în EUR,
  aproximare documentată).

## 4. `instrument.py` / `pipeline.py`
- `NOMINAL_CAPITAL` și textele „EUR” devin `f"{account}"`: `fmt` pentru sume primește moneda contului
  (`ExecutionPlan.account_currency`). Toate calculele rămân identice (sunt în „moneda contului”), se schimbă doar
  eticheta și cursul.
- `entry_cash`, `max_affordable_units`, `capital_limited_notice` nu se schimbă (lucrează în moneda contului).
- Dividendele: reținerea (`WithholdingRate`) se aplică pe dividend în moneda instrumentului × curs (deja așa).

## 5. Ce trebuie testat la implementare
- Cont USD + AAPL: `fx = None`, sume identice bit cu bit cu un cont EUR + AAPL convertit cu cursul 1.
- Cont USD + SAP.DE: perechea `EURUSD=X`; dimensionarea în USD; conversia din profil pe valoare (acțiuni) / pe rezultat (CFD).
- Profil EUR + cont USD → eroare clară despre plafoanele de comision.
- Textele: nicio apariție „EUR” pentru sume într-un raport cu cont USD (test pe raport și prompt).

## 6. De confirmat înainte
- Tarifele XTB pentru un cont în USD (documentul de comisioane dat pentru contul în EUR poate să nu fie același).
