"""analyze.py — analiză completă dintr-o comandă: simbol → raport HTML cu simulări + prompt.

Exemple (PowerShell, cu mediul virtual activ)::

    python analyze.py AAPL.US
    python analyze.py AAPL.US --entry 230 --target 280 --stop 205 --capital 10000 --risk 0.01 --open
    python analyze.py SAP.DE --horizons 3m,6m,1y --models gbm,garch --drift risk_free --rf 0.03
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import logging
import re
import sys
import webbrowser
from pathlib import Path
from typing import Callable, Sequence

import datahome
import demo
import run_archive
import symbol_links
import i18n
from console import ensure_utf8_stdio, log_error_to_file, setup_file_log
from sanitize import register_symbols
from input_checks import check_capital, check_fraction, check_levels, problems
from data_manager import SUPPORTED_INTERVALS, DataManagerError
from history_replay import DEFAULT_STEP, recent_lines
import broker
from broker import DEFAULT_BROKERS_DIR, ResolvedInstrument, cost_banner_lines, instrument_for_args, load_broker
from cost_checks import spread_floor_lines
from display_currency import reason_text as display_reason
import currency
from currency import resolve_currency
from fx import ACCOUNT_CURRENCY, FX_FRESH_DAYS, fx_for, fx_sensitivity, fx_sensitivity_lines
from quotes import make_quote, spread_from_quote
from vol_check import vol_sensitivity_lines
from instrument import InstrumentConfig, add_instrument_args, symbol_notes, toml_section_values, where_text
from shares_compare import SharesVariant, apply_spread_inputs, shares_variant
from shares_compare import comparison_lines as shares_lines
from journal import default_db
from level_modes import closeout_lines_for, mode_label, mode_lines, mode_rows, replay_mode_lines, replay_pair
from pipeline import (AnalysisResult, build_configs, build_data_manager, periods_per_year_for, relative_levels,
                      run_full_analysis)
from prompt_generator import PromptConfig
from risk_engine import RiskEngineError, extract_close
from breakeven_drift import breakeven_lines
from expectancy import expectancy, horizon_threshold_sentence
from sensitivity import closeout_at, sensitivity_lines
from simulation import DECISION_PATHS, DEFAULT_HORIZONS, DEFAULT_MODERATE_DRIFT, LEVELS_MODES, MODEL_ORDER, ROUGH_PATHS, SimulationError
from sizing import TradeLevels
from i18n import horizon_label, num, pct, t as _t

#: Zilele de tranzacționare pe an pentru eticheta ``Nd`` până la configurare (``pipeline.day_horizons`` le face ``N`` bare la
#: barele pe an ale instrumentului).
DAYS_PER_YEAR = 252
#: Limitele orizonturilor (misiunea 15, A13-26): sub 5 bare simularea nu descrie o deținere de săptămâni sau luni; peste
#: 5 ani memoria crește liniar cu numărul de pași (30 de ani depășeau 3,8 GB) și modelele n-au fost verificate.
MIN_HORIZON_BARS = 5
MAX_HORIZON_YEARS = 5.0
#: Opțiunile ale căror valori pot începe cu „-” (``--horizons -1m``): argparse le-ar lua drept opțiuni.
DASH_VALUE_OPTIONS = ("--horizons", "--focus", "--replay-horizon")


def join_dash_values(argv: Sequence[str] | None, options: Sequence[str] = DASH_VALUE_OPTIONS) -> list[str]:
    """``["--horizons", "-1m"]`` → ``["--horizons=-1m"]``, ca valoarea negativă să ajungă la validare (mesaj clar) în
    loc de eroarea argparse „expected one argument”."""
    args = list(sys.argv[1:] if argv is None else argv)
    out: list[str] = []
    i = 0
    while i < len(args):
        if args[i] in options and i + 1 < len(args) and re.fullmatch(r"-[\d.].*", args[i + 1]):
            out.append(f"{args[i]}={args[i + 1]}")
            i += 2
            continue
        out.append(args[i])
        i += 1
    return out


def parse_horizons(text: str) -> dict[str, float]:
    """``"3m,1y,18m,120d"`` → ``{"3m": 0.25, "1y": 1.0, "18m": 1.5, "120d": 120 / 252}`` (sufixe: m = luni, y = ani,
    d = zile de tranzacționare, adică bare: ``120d`` = 120 de bare la orice instrument, vezi
    :func:`pipeline.day_horizons`). Etichetele în zile și fracțiunile (``0.4762y``) sunt :class:`i18n.HorizonLabel`:
    în text apar în cuvinte („120 de zile”, „cam 6 luni”). Limitele: cel puțin :data:`MIN_HORIZON_BARS` bare, cel mult
    :data:`MAX_HORIZON_YEARS` ani (misiunea 15, A13-26)."""
    out: dict[str, float] = {}
    for token in (t.strip().lower() for t in text.split(",") if t.strip()):
        try:
            value, unit = float(token[:-1]), token[-1]
        except ValueError as exc:
            raise ValueError(_t("analyze.parse_horizons.orizont_invalid_ex", token=token)) from exc
        if unit not in "myd" or (unit == "d" and not value.is_integer()):
            raise ValueError(_t("analyze.parse_horizons.orizont_invalid_ex", token=token))
        if value <= 0:
            raise ValueError(_t("analyze.parse_horizons.not_positive", token=token))
        years = value / 12 if unit == "m" else value / DAYS_PER_YEAR if unit == "d" else value
        if years * DAYS_PER_YEAR < MIN_HORIZON_BARS - 1e-9:  # misiunea 15 (A13-26): limitele, cu mesaj
            raise ValueError(_t("analyze.parse_horizons.too_short", token=token, bars=MIN_HORIZON_BARS))
        if years > MAX_HORIZON_YEARS + 1e-9:
            raise ValueError(_t("analyze.parse_horizons.too_long", token=token, years=MAX_HORIZON_YEARS))
        out[horizon_label(token)] = years
    if not out:
        raise ValueError(_t("analyze.parse_horizons.niciun_orizont_dat"))
    return out


def parse_models(text: str) -> tuple[str, ...]:
    """``"gbm, garch"`` → ``("gbm", "garch")`` (validarea numelor o face ``SimulationConfig``)."""
    return tuple(m.strip() for m in text.split(",") if m.strip())


def notional_from_args(args: argparse.Namespace, leverage: float) -> float | None:
    """Expunerea explicită (EUR): ``--notional`` sau ``--margin`` × levier; ``None`` dacă lipsesc amândouă."""
    if getattr(args, "notional", None) is not None:
        return float(args.notional)
    if getattr(args, "margin", None) is not None:
        return float(args.margin) * leverage
    return None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=_t("analyze.build_parser.raport_de_simulari"))
    p.add_argument("symbol", help=_t("analyze.build_parser.simbol_ex_aapl"))
    p.add_argument("--entry", type=float, help=_t("analyze.build_parser.pret_de_intrare"))
    p.add_argument("--entry-mode", choices=("market", "limit"), default=None,
                   help=_t("analyze.build_parser.market_intrare_acum"))
    # misiunea 29: ținta / stopul și ca fracții față de prețul de start — un exemplu care nu depinde de prețul zilei
    target = p.add_mutually_exclusive_group()
    target.add_argument("--target", type=float, help=_t("analyze.build_parser.tinta_de_profit"))
    target.add_argument("--target-pct", type=float, default=None, help=_t("analyze.build_parser.target_pct"))
    stop = p.add_mutually_exclusive_group()
    stop.add_argument("--stop", type=float, help=_t("analyze.build_parser.nivel_de_stop"))
    stop.add_argument("--stop-pct", type=float, default=None, help=_t("analyze.build_parser.stop_pct"))
    p.add_argument("--capital", type=float, help=_t("analyze.build_parser.capital_pentru_dimension")
                   + where_text("capital"))
    p.add_argument("--risk", type=float, default=0.01, help=_t("analyze.build_parser.fractia_din_capital"))
    exposure = p.add_mutually_exclusive_group()
    exposure.add_argument("--notional", type=float, default=None,
                          help=_t("analyze.build_parser.expunerea_pozitiei_in"))
    exposure.add_argument("--allocation-pct", type=float, default=None,
                          help=_t("analyze.build_parser.fara_stop_fractia"))
    exposure.add_argument("--margin", type=float, default=None,
                          help=_t("analyze.build_parser.marja_pe_care"))
    p.add_argument("--max-position", type=float, default=1.0, help=_t("analyze.build_parser.plafon_valoare_pozitie"))
    p.add_argument("--lot-size", type=float, default=None,
                   help=_t("analyze.build_parser.pasul_de_cantitate") + where_text("lot_step"))
    p.add_argument("--horizons", default=",".join(DEFAULT_HORIZONS), help=_t("analyze.build_parser.ex_1m_3m"))
    p.add_argument("--models", default=",".join(MODEL_ORDER), help=_t("analyze.build_parser.subset_din",
                                                                      model_order=','.join(MODEL_ORDER)))
    p.add_argument("--paths", type=int, default=DECISION_PATHS,
                   help=_t("analyze.build_parser.traiectorii_per_model", decision_paths=DECISION_PATHS))
    p.add_argument("--fast", action="store_true",
                   help=_t("analyze.build_parser.estimare_grosiera_rapida", rough_paths=ROUGH_PATHS))
    p.add_argument("--calibration-years", type=float, default=5.0)
    p.add_argument("--window-bars", type=int, default=None,
                   help=_t("analyze.build_parser.fereastra_pentru_metrici"))
    p.add_argument("--confidence", type=float, default=0.95,
                   help=_t("analyze.build_parser.nivelul_de_incredere"))
    p.add_argument("--drift", choices=("zero", "historical", "risk_free"), default="zero")
    p.add_argument("--shares-spread-pct", type=float, default=None,
                   help=_t("analyze.build_parser.spreadul_actiunii_reale") + where_text("shares_spread"))
    p.add_argument("--bid", type=float, default=None,
                   help=_t("analyze.build_parser.cotatia_sell_bid") + where_text("bid_ask"))
    p.add_argument("--ask", type=float, default=None, help=_t("analyze.build_parser.cotatia_buy_ask")
                   + where_text("bid_ask"))
    p.add_argument("--shares-bid", type=float, default=None,
                   help=_t("analyze.build_parser.cotatia_sell_a") + where_text("bid_ask"))
    p.add_argument("--shares-ask", type=float, default=None, help=_t("analyze.build_parser.cotatia_buy_a")
                   + where_text("bid_ask"))
    p.add_argument("--quote-currency", default=None, metavar="GBp|GBP|USD|EUR",
                   help=_t("analyze.build_parser.quote_currency"))
    p.add_argument("--fx-rate", type=float, default=None,
                   help=_t("analyze.build_parser.cursul_pentru_sumele") + where_text("fx_rate"))
    p.add_argument("--fx-fresh-days", type=int, default=FX_FRESH_DAYS,  # misiunea 22 (E2): pragul din configurare
                   help=_t("instrument.args.fx_fresh_days", default=FX_FRESH_DAYS))
    p.add_argument("--display-currency", choices=("account", "instrument"), default="account",  # misiunea 27
                   help=_t("analyze.build_parser.display_currency"))
    p.add_argument("--dividend-yield-pct", type=float, default=None,
                   help=_t("analyze.build_parser.randamentul_din_dividend"))
    p.add_argument("--compare-shares", action=argparse.BooleanOptionalAction, default=None,
                   help=_t("analyze.build_parser.compara_cfd_ul"))
    p.add_argument("--levels-mode", choices=LEVELS_MODES, default="intraday",
                   help=_t("analyze.build_parser.cum_se_verifica"))
    p.add_argument("--rf", type=float, default=0.0, help=_t("analyze.build_parser.rata_fara_risc"))
    p.add_argument("--interval", choices=SUPPORTED_INTERVALS, default="1d")
    p.add_argument("--periods", type=int, default=None, help=_t("analyze.build_parser.bare_pe_an"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--notes", default=None, help=_t("analyze.build_parser.teza_context_apare"))
    p.add_argument("--focus", default="1y", help=_t("analyze.build_parser.orizontul_principal_in"))
    p.add_argument("--out-dir", default=str(datahome.reports_dir()))
    p.add_argument("--cache-dir", default=str(datahome.cache_dir()))
    p.add_argument("--csv-dir", default=None, help=_t("analyze.build_parser.director_cu_simbol"))
    p.add_argument("--refresh", action="store_true", help=_t("analyze.build_parser.forteaza_re_descarcarea"))
    p.add_argument("--open", action="store_true", help=_t("analyze.build_parser.deschide_raportul_in"))
    p.add_argument("--no-clipboard", action="store_true", help=_t("analyze.build_parser.nu_copia_promptul"))
    db = default_db()
    p.add_argument("--journal-db", default=str(db), help=_t("analyze.build_parser.jurnalul_analizelor_impl",
                                                            default_db=db))
    p.add_argument("--no-journal", action="store_true", help=_t("analyze.build_parser.nu_salva_analiza"))
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--drift-moderate", type=float, default=DEFAULT_MODERATE_DRIFT,
                   help=_t("analyze.build_parser.cresterea_anuala_a", default_moderate_drift=DEFAULT_MODERATE_DRIFT,
                           p1=DEFAULT_MODERATE_DRIFT * 100))
    p.add_argument("--no-bootstrap-check", action="store_true",
                   help=_t("analyze.build_parser.fara_verificarile_bootst"))
    p.add_argument("--bootstrap-excursion", choices=("sampled", "bridge"), default="sampled",
                   help=_t("analyze.build_parser.bootstrap_nivelurile_int"))
    p.add_argument("--levels-grid", action="store_true",
                   help=_t("analyze.build_parser.grila_de_niveluri"))
    p.add_argument("--grid-stops", default=None, help=_t("analyze.build_parser.stopurile_grilei_multipl"))
    p.add_argument("--grid-r", default=None, help=_t("analyze.build_parser.tintele_grilei_multipli"))
    p.add_argument("--no-sensitivity", action="store_true",
                   help=_t("analyze.build_parser.fara_scenariile_de"))
    p.add_argument("--no-replay", action="store_true",
                   help=_t("analyze.build_parser.nu_rejuca_setup"))
    p.add_argument("--replay-step", type=int, default=DEFAULT_STEP,
                   help=_t("analyze.build_parser.rejucare_o_intrare", default_step=DEFAULT_STEP))
    p.add_argument("--replay-horizon", default=None,
                   help=_t("analyze.build_parser.rejucare_orizontul_ex"))
    add_instrument_args(p)
    i18n.add_lang_arg(p, prompt=True)
    return p


def validate_inputs(args: argparse.Namespace) -> None:
    """Intrările greșite, cu mesaje clare (``validation``): niveluri long, capital > 0, fracții în interval.

    Raises:
        ValueError: toate problemele găsite, într-un singur mesaj.
    """
    bad = problems(
        check_levels(getattr(args, "entry", None), getattr(args, "target", None), getattr(args, "stop", None)),
        check_capital(getattr(args, "capital", None)),
        check_fraction(getattr(args, "risk", None), _t("analyze.validate_inputs.risk_fractia_din")),
        check_fraction(getattr(args, "allocation_pct", None), _t("analyze.validate_inputs.allocation_pct_fractia")),
        check_fraction(getattr(args, "max_position", None), _t("analyze.validate_inputs.max_position_plafonul")),
    )
    if getattr(args, "allocation_pct", None) is not None and (getattr(args, "stop", None) is not None
                                                         or getattr(args, "stop_pct", None) is not None):
        bad.append(_t("pipeline.allocation_with_stop"))  # misiunea 36 (E7): ignorat în tăcere până acum
    if getattr(args, "risk", None) == 0:
        bad.append(_t("analyze.validate_inputs.risk_trebuie_sa"))
    try:  # misiunea 29: fracțiile țintei / stopului, înainte de orice descărcare
        relative_levels(1.0, getattr(args, "target_pct", None), getattr(args, "stop_pct", None))
    except ValueError as exc:
        bad.append(str(exc))
    if bad:
        raise ValueError(" ".join(bad))


def resolved_levels(args: argparse.Namespace, last_price: Callable[[], float]) -> TradeLevels:
    """Nivelurile din argumente. Misiunea 29: ``--target-pct`` / ``--stop-pct`` = fracții față de prețul de start
    (``--entry`` sau, fără el, ultima închidere în moneda utilizatorului, ``last_price``), aceeași funcție ca la
    scanare (``pipeline.relative_levels``) — exemplele cu ele nu depind de prețul zilei."""
    target_pct, stop_pct = getattr(args, "target_pct", None), getattr(args, "stop_pct", None)
    if target_pct is None and stop_pct is None:
        return TradeLevels(args.entry, args.target, args.stop)
    base = args.entry if args.entry is not None else last_price()
    rel = relative_levels(base, target_pct, stop_pct)
    return TradeLevels(args.entry, rel.target if target_pct is not None else args.target,
                       rel.stop if stop_pct is not None else args.stop)


def run(args: argparse.Namespace, out=print) -> AnalysisResult:  # type: ignore[no-untyped-def]
    """Construiește configurația din argumente și rulează pipeline-ul.

    Raises:
        ValueError, DataManagerError, RiskEngineError, SimulationError.
    """
    validate_inputs(args)
    # bare pe an: --periods, altfel din simbol (cripto: 365) și, după încărcare, din date (misiunea 15, A13-11)
    ppy = periods_per_year_for(args.symbol, args.interval, args.periods)
    horizons = parse_horizons(args.horizons)
    if args.replay_horizon is not None and args.replay_horizon not in horizons:
        raise ValueError(_t("analyze.run.replay_horizon_nu", replay_horizon=args.replay_horizon,
                            horizons=', '.join(horizons)))
    if args.replay_step < 1:
        raise ValueError(_t("analyze.run.replay_step_trebuie"))
    if getattr(args, "fx_fresh_days", FX_FRESH_DAYS) < 1:  # misiunea 22 (E2): înainte de orice descărcare
        raise ValueError(_t("fx.fresh_days_invalid", value=args.fx_fresh_days))
    sim_cfg, risk_cfg = build_configs(
        periods_per_year=ppy,
        horizons=horizons,
        n_paths=ROUGH_PATHS if getattr(args, "fast", False) else args.paths,
        models=parse_models(args.models),
        calibration_years=args.calibration_years,
        drift_mode=args.drift,
        risk_free_rate=args.rf,
        confidence=args.confidence,
        seed=args.seed,
        levels_mode=args.levels_mode,
        bootstrap_excursion=args.bootstrap_excursion,
    )
    quote_notes, quote_warnings = apply_quotes(args)
    # misiunea 36 (E9, r5): valoarea manuală (--quote-currency, altfel symbols.toml) și moneda sursei; la prima
    # analiză a simbolului, cu un cache expirat (r7) sau cu --refresh, datele se încarcă întâi — aceeași descărcare pe
    # care ar face-o analiza, care le citește apoi din cache (o cerere eșuată nu se repetă în aceeași rulare: M37, E3)
    quote_manual = currency.parse_manual(args.quote_currency) if args.quote_currency else \
        currency.manual_currency(args.symbol)
    manager = build_data_manager(args.cache_dir, args.interval, args.csv_dir)
    if args.refresh:  # revizuirea r7: o re-descărcare cerută care eșuează e o eroare (nu cache-ul vechi în tăcere)
        manager.load(args.symbol, force_refresh=True)
    elif not manager.is_fresh(args.symbol):  # fără cache sau expirat (r7): actualizarea aduce și moneda sursei
        try:  # o eroare de date apare din analiză, ca înainte (după erorile de profil / curs)
            manager.load(args.symbol)
        except DataManagerError:
            pass
    source_cur = manager.cached_currency(args.symbol)
    instrument, notices, cost_sources = instrument_for_args(args, args.symbol, quote_currency=quote_manual,
                                                            source_currency=source_cur)
    if cost_sources is not None and instrument.is_cfd and args.shares_spread_pct is not None:
        cost_sources = apply_spread_inputs(cost_sources, args.shares_spread_pct,  # CFD = acțiune + markup
                                           getattr(args, "shares_spread_origin",
                                                   None) or _t("analyze.run.linia_de_comanda"))
        instrument = cost_sources.config
    if cost_sources is not None and quote_warnings:  # și în raport / prompt, cu celelalte avertismente de cost
        cost_sources = replace(cost_sources, warnings=cost_sources.warnings + tuple(quote_warnings))
    notices = quote_notes + ([] if cost_sources is not None else quote_warnings) + notices
    variant = shares_variant_for_args(args, instrument, cost_sources, quote_currency=quote_manual,
                                      source_currency=source_cur)
    if cost_sources is not None:  # bannerul, primul: profilul și data documentelor, override-urile manuale active
        for line in cost_banner_lines(cost_sources, variant.resolved if variant is not None else None):
            out(line)
        out(_t("analyze.run.provenienta_fiecarui_cos"))
    # misiunea 35 (D1): moneda din rândul brokerului înaintea sufixului (aceeași funcție ca pipeline-ul)
    quote_cur = resolve_currency(args.symbol, cost_sources.row_currency if cost_sources is not None else None,
                                 source_cur, quote_manual).quote
    for note in notices + symbol_notes(args.symbol, instrument, quote_cur):  # o singură dată per rulare
        out(_t("analyze.run.nota", note=note))
    account = cost_sources.account_currency if cost_sources is not None else ACCOUNT_CURRENCY
    fx = fx_for(args.symbol, manager, args.fx_rate, account,  # FxError (ValueError): mesaj clar, fără estimare
                currency=quote_cur)
    sample = demo.is_sample(args.symbol, args.csv_dir)  # misiunea 19: DEMO.DE din samples/ = date de probă

    def last_price() -> float:  # ultima închidere în moneda utilizatorului (aceeași ca în pipeline), din cache
        return float(extract_close(manager.load(args.symbol).frame).iloc[-1]) * instrument.scale

    return run_full_analysis(
        args.symbol,
        manager,
        levels=resolved_levels(args, last_price),
        capital=args.capital,
        risk_fraction=args.risk,
        max_position_fraction=args.max_position,
        lot_size=args.lot_size if args.lot_size is not None else instrument.lot_size,
        instrument=instrument,
        sim_config=sim_cfg,
        risk_config=risk_cfg,
        prompt_config=PromptConfig(focus_horizon=args.focus),
        window_bars=args.window_bars,
        out_dir=args.out_dir,
        notes=args.notes,
        copy_prompt=not args.no_clipboard,
        journal_db=None if args.no_journal else args.journal_db,
        replay=not args.no_replay,
        replay_step=args.replay_step,
        replay_horizon=args.replay_horizon,
        force_refresh=False,  # misiunea 36 (E9): datele au fost încărcate (și re-descărcate cu --refresh) mai sus
        quote_currency=quote_manual,
        sensitivity=not args.no_sensitivity,
        moderate_drift=args.drift_moderate,
        cost_sources=cost_sources,
        shares_variant=variant,
        dividend_yield_pct=args.dividend_yield_pct,
        notional=notional_from_args(args, instrument.effective_leverage),
        allocation=args.allocation_pct,
        levels_grid=args.levels_grid,
        bootstrap_check=not args.no_bootstrap_check,
        grid_stops=tuple(float(x) for x in args.grid_stops.split(",")) if args.grid_stops else None,
        grid_r=tuple(float(x) for x in args.grid_r.split(",")) if args.grid_r else None,
        fx=fx,
        entry_mode=args.entry_mode,
        quote=getattr(args, "quote", None),
        prompt_lang=getattr(args, "prompt_lang", None),
        periods_auto=not args.periods,
        data_note=_t("demo.sample_note") if sample else None,
        data_age=not sample,
        fx_fresh_days=getattr(args, "fx_fresh_days", None),
        display_report=getattr(args, "display_currency", "account") == "instrument",
    )


def shares_variant_for_args(args: argparse.Namespace, instrument: InstrumentConfig,
                            cost_sources: ResolvedInstrument | None, *, quote_currency: str | None = None,
                            source_currency: str | None = None) -> SharesVariant | None:
    """Varianta „acțiuni reale”: automat cu un broker care o suportă, altfel doar cu ``--compare-shares``."""
    if not instrument.is_cfd or getattr(args, "compare_shares", None) is False:
        return None
    broker = None
    if getattr(args, "broker", None):
        broker = load_broker(args.broker, args.brokers_dir or DEFAULT_BROKERS_DIR)
    elif getattr(args, "compare_shares", None) is not True:
        return None
    manual, origin = toml_section_values(args, "shares")
    if args.monthly_turnover is not None:
        manual["monthly_turnover_eur"] = args.monthly_turnover
        origin["monthly_turnover_eur"] = _t("analyze.shares_variant_for.linia_de_comanda")
    return shares_variant(args.symbol, instrument, cost_sources, broker, manual, origin,
                          max_age_days=getattr(args, "broker_max_age_days", None),
                          shares_spread=getattr(args, "shares_spread_pct", None),
                          quote_currency=quote_currency, source_currency=source_currency,  # revizuirea M36 (r7)
                          shares_spread_origin=getattr(args, "shares_spread_origin",
                                                       None) or _t("analyze.shares_variant_for.linia_de_comanda"))


def apply_quotes(args: argparse.Namespace) -> tuple[list[str], list[str]]:
    """``--bid/--ask`` → ``spread_pct`` din cotație (sursa „calculat din bid/ask …”) și ``args.quote`` (intrarea la piață
    pornește de la prețul mediu, vezi ``basis.resolve_start``); ``--shares-bid/--shares-ask`` → spread-ul acțiunii
    reale. Cotația câștigă față de ``--spread-pct`` / ``--shares-spread-pct``. Întoarce ``(note, avertismente)``.

    Raises:
        ValueError: cotație incompletă sau invalidă (ask ≤ bid, valori nepozitive).
    """
    notes: list[str] = []
    warnings: list[str] = []
    quote = make_quote(getattr(args, "bid", None), getattr(args, "ask", None))
    if quote is not None:
        args.spread_pct, warning = spread_from_quote(quote, args.spread_pct, "--spread-pct")
        args.origin_overrides = {**(getattr(args, "origin_overrides", None) or {}),
                                 "spread_pct": quote.origin(_t("analyze.apply_quotes.linia_de_comanda"))}
        notes.append(_t("analyze.apply_quotes.spread_din_cotatie", describe=quote.describe()))
        warnings += [warning] if warning else []
        args.quote = quote
    shares = make_quote(getattr(args, "shares_bid", None), getattr(args, "shares_ask", None),
                        ("--shares-bid", "--shares-ask"))
    if shares is not None:
        args.shares_spread_pct, warning = spread_from_quote(shares, args.shares_spread_pct, "--shares-spread-pct")
        args.shares_spread_origin = shares.origin(_t("analyze.apply_quotes.linia_de_comanda"))
        notes.append(_t("analyze.apply_quotes.spread_actiune_reala", describe=shares.describe()))
        warnings += [warning] if warning else []
    return notes, warnings


def main(argv: Sequence[str] | None = None) -> int:
    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    i18n.init_cli_argv(argv)  # limba textelor (--lang, altfel cea aleasă la prima pornire), înainte de argparse
    args = build_parser().parse_args(join_dash_values(argv))  # „--horizons -1m” → mesaj clar (A13-26)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    if not args.verbose:  # ca scan.py: „HTTP Error 404 … Quote not found” (dividende cerute și cu --csv-dir) e zgomot
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    setup_file_log()
    linked = symbol_links.typed_alias_of(args.symbol)  # misiunea 30 (I13): DE40 → ^GDAXI, aceleași costuri DE40
    if linked is not None:
        print(_t("symbols.typed_alias", typed=args.symbol.strip().upper(), broker=linked.broker.upper(),
                 yahoo=linked.yahoo))
        args.symbol = linked.yahoo
    if (shadow := symbol_links.shadowed_note(args.symbol)) is not None:  # misiunea 31: numele e la Yahoo o acțiune, marfa = futures
        print(shadow)
    register_symbols([args.symbol])  # jurnalul programului nu păstrează simbolul (sanitize)
    with broker.terms_context(args.broker, args.brokers_dir):  # etichetele brokerului (misiunea 8.1)
        return _run_and_print(args)


def _run_and_print(args: argparse.Namespace) -> int:
    """Analiza și rezumatul din consolă (în contextul etichetelor brokerului, ca raportul și promptul)."""
    try:
        result = run(args)
    except (ValueError, DataManagerError, RiskEngineError, SimulationError) as exc:
        log_error_to_file("analyze", f"{type(exc).__name__}: {exc}")  # pe ecran o singură dată (A13-47)
        print(_t("analyze.main.eroare", exc=exc), file=sys.stderr)
        return 1
    sim = result.simulation
    for line in result.alerts.lines():  # o singură dată, ordonate după gravitate (și cele ale simulării)
        print(_t("analyze.main.atentie", line=line))
    archive_note = run_archive.over_limit_message() if result.archive is not None else None
    if archive_note:  # misiunea 17 (A13-49): arhiva rulărilor peste limită — doar mesajul, nimic nu se șterge singur
        print(_t("analyze.main.nota_arhiva", note=archive_note))
    print(_t("analyze.main.pret_modele", symbol=result.symbol, as_of=sim.as_of, spot=sim.spot,
             models=', '.join(sim.models)))
    source = next((h for h in result.header if h.label == _t("run_header.label.price_source")), None)
    if source is not None:  # misiunea 40 (E4, F8): de unde vin prețurile, și în consolă
        print(_t("analyze.main.price_source", text=source.value))
    for line in vol_sensitivity_lines(result.vol_sensitivity):
        print(line)
    if result.sizing:
        print(_t("analyze.main.pozitie_risc", quantity_text=result.sizing.quantity_text,
                 risk_amount=result.sizing.risk_amount))
    ex = result.execution
    if ex is not None:
        focus = args.focus if args.focus in sim.horizon_labels else sim.horizon_labels[-1]
        ev_eur, ev_r = ex.median_over_models(focus, "ev_eur"), ex.median_over_models(focus, "ev_r")
        line = (_t("analyze.main.costuri_break_even", label=ex.instrument.label, p1=ex.break_even_pct * 100,
                   focus=focus, ev_eur=ev_eur) + (f" ({num(ev_r, '+.2f')} R)" if ev_r is not None else "")
                + _t("analyze.main.mediana_modelelor"))
        # misiunea 14 (A13-02): aceeași frază ca raportul — pragul la orizont (P&L-ul mediu simulat, cu swap) și
        # P(țintă înainte de stop) din ieșirile simulate, nu pragul static la ieșirea exactă la niveluri
        exp = expectancy(sim, ex)
        h_ev = exp.get(focus) if exp is not None else None
        if exp is not None and exp.threshold is not None and h_ev is not None:  # A13-27: și expirările, orizontul
            print(horizon_threshold_sentence(exp.threshold, h_ev, exp.n_paths))
        print(line)
        if ex.instrument.is_cfd:  # misiunea 37 (E5): regulile de marjă ale brokerului, nu costuri
            margin = _t("analyze.main.margin_rules", p1=ex.median_over_models(focus, 'prob_closeout') * 100)
            if ex.plan.margin_warning_level is not None:
                margin += _t("analyze.main.p_avertizare_de", p1=ex.plan.margin_warning_level * 100,
                             p2=ex.median_over_models(focus, 'prob_margin_warning') * 100)
            print(margin)
        if ex.instrument.is_cfd and (move := ex.cost_move(focus)) is not None:  # misiunea 12.3
            print(_t("analyze.main.cost_move", focus=focus, pct=pct(move, 2)))
        for extra in spread_floor_lines(result.spread_floor_check):
            print(_t("analyze.main.spread_la_minimul", extra=extra))
        # misiunea 14 (A13-17): toate rândurile, ca raportul (la CFD rezultatele concrete la țintă / la stop)
        for i, extra in enumerate(fx_sensitivity_lines(fx_sensitivity(ex, focus, result.fx))):
            print(_t("analyze.main.risc_valutar_sensibilita", extra=extra) if i == 0 else f"  {extra}")
    if result.shares_comparison is not None:
        for extra in shares_lines(result.shares_comparison)[:3]:
            print(_t("analyze.main.cfd_vs_actiuni", extra=extra))
    if result.breakeven is not None:
        for line in breakeven_lines(result.breakeven, args.focus):
            print(_t("analyze.main.deriva_de_echilibru", line=line))
    if result.sensitivity is not None:
        for line in sensitivity_lines(result.sensitivity, args.focus, closeout_at(
                result.sensitivity, result.execution, result.simulation, args.focus)):
            print(_t("analyze.main.sensibilitate_la_deriva", line=line))
    rp = result.replay
    if rp is not None and rp.ok and rp.full is not None and rp.setup is not None:
        f = rp.full
        line = (_t("analyze.main.rejucare_istorica_intrar", horizon_label=rp.setup.horizon_label,
                   p1=mode_label(rp.levels_mode).split(' (')[0], n=f.n, n_independent=f.n_independent,
                   p2=f.p_target * 100, p3=f.p_stop * 100, p4=f.p_expired * 100))
        print(line)
        if result.replay_comparison is not None:
            print(f"  {result.replay_comparison.sentence}")
        for line in recent_lines(rp)[:1]:
            print(_t("analyze.main.intrari_recente_fara", line=line))
    elif rp is not None:
        print(_t("analyze.main.rejucare_istorica", message=rp.message))
    print(_t("analyze.main.tinta_stopul", levels_mode=mode_label(sim.config.levels_mode)))
    for line in (mode_lines(mode_rows(sim, result.execution, result.execution_close), args.focus, sim)[:2]
                 + replay_mode_lines(replay_pair(result.replay, result.replay_alt))[:1]
                 + closeout_lines_for(result.execution, result.execution_close, result.replay, result.replay_alt,
                                      args.focus, sim)[:2]):
        print(f"  {line}")
    print(_t("analyze.main.raport", resolve=result.html_path.resolve()))
    if result.journal_warning:
        print(_t("analyze.main.avertisment", journal_warning=result.journal_warning))
    elif not args.no_journal:
        print(_t("analyze.main.jurnal_salvat_in", resolve=Path(args.journal_db).resolve()))
    pr = result.prompt_result
    if pr is None or pr.skipped:  # misiunea 39 (E2): și QUANT_RISK_CLIPBOARD=off
        print(_t("analyze.main.prompt_salvat_in", resolve=result.prompt_path.resolve()))
    elif pr.copied:
        print(_t("analyze.main.prompt_copiat_in"))
    else:
        print(_t("analyze.main.clipboard_indisponibil_p", resolve=result.prompt_path.resolve()))
    shown = result.html_path
    if getattr(args, "display_currency", "account") == "instrument":  # misiunea 27: raportul în moneda instrumentului
        choice = result.display
        if result.display_html_path is not None:
            shown = result.display_html_path
            print(_t("analyze.main.display_report", path=shown.resolve(), code=choice.display.code))
        else:
            print(_t("analyze.main.display_report_none", reason=display_reason(choice)))
    if args.open:
        webbrowser.open(shown.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
