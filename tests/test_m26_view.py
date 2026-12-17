"""Misiunea 26: comutatoarele „Simplu / Detaliat” legate (cauza în out/regresie_grafice.md).

Înainte, raportul pus în pagina „Analiză” se deschidea pe modul de la generare („Simplu” la primele 3 analize), iar
comutatorul aplicației nu-l comanda: sub „Detaliat” toate graficele erau ascunse. Acum modul aplicației e singura
sursă: raportul din pagină se deschide pe el, comutatorul raportului e ascuns în pagină (un clic din cadru nu ajunge
înapoi la aplicație), alegerea rămâne pentru restul sesiunii, iar regula primelor analize e doar valoarea implicită.
Fișierul HTML de pe disc și promptul rămân neschimbate.

Fără browser și fără ferestre: AppTest și HTML-ul pus efectiv în cadru (``st.iframe`` → ``srcdoc``).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("streamlit")

import report_builder  # noqa: E402
from report_inventory import Inventory  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
import test_streamlit_app  # noqa: E402
from test_streamlit_app import FAST, click, run_app, settle  # noqa: E402

env = test_streamlit_app.env  # fixtura (directoarele aplicației în tmp_path, date sintetice)

#: Graficele raportului în „Detaliat” (out/regresie_grafice.md, la toate versiunile comparate): 7 cu țintă și stop,
#: 5 fără (fără niveluri lipsesc rejucarea istorică și al doilea grafic al sensibilității la derivă).
CHARTS = {True: 7, False: 5}
#: Graficele din „Simplu”: 0 la misiunea 26; din misiunea 27 unul singur, distribuția la orizontul principal (cu
#: intrarea, stopul și ținta), vizibil doar în „Simplu” (``simple-only``), deci „Detaliat” rămâne la 7 / 5.
SIMPLE_CHARTS = 1
#: Secțiunile (``<h2>``) raportului din aplicație pentru CFD-ul de test (măsurate la misiunea 26; în linia de comandă
#: 22 / 16, aici în plus „CFD sau acțiuni reale?” și, cu niveluri, „Bootstrap”).
SECTIONS = {True: 23, False: 17}


def simple_sections() -> list[str]:
    """Ce rămâne vizibil în „Simplu”: „Pe scurt” și avertismentele (titlurile din catalog)."""
    import re

    alerts = re.search(r"<h2>(.*?)</h2>", str(t("report_builder.alerts_block.h2_avertismente_h2"))).group(1)
    return [str(t("plain.title")), alerts]


def frames(at: Any) -> list[str]:
    """HTML-ul rapoartelor puse în pagină (cadrele cu comutatorul ``qrView``)."""
    found: list[str] = []

    def walk(node: Any) -> None:
        proto = getattr(node, "proto", None)
        if proto is not None and getattr(proto, "srcdoc", ""):
            found.append(proto.srcdoc)
        for child in getattr(node, "children", {}).values():
            walk(child)

    walk(at._tree)
    return [f for f in found if "qrView(" in f]


def toggle(at: Any, item_id: int) -> Any:
    found = [w for w in at.button_group if str(w.key or "").startswith(f"view_mode_{item_id}_")]
    assert len(found) == 1, [w.key for w in at.button_group]
    return found[0]


def new_user(env: dict[str, Path], view: str = "") -> Store:
    """Folderul de date nou al fixturii, cu Afișarea dată (``""`` = automat: nicio alegere)."""
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, view=view))
    return store


def add_sap(store: Store, env: dict[str, Path], levels: bool) -> Any:
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    return services.add_item(store, "SAP.DE", "cfd", None, price * 1.13 if levels else None,
                             price * 0.94 if levels else None, "", "now")


def analyze(at: Any, speed: str | None) -> Any:
    """„Analizează elementul ales” cu precizia dată (``None`` = cea din Setări, 300 de traiectorii în teste)."""
    at.radio(key="an_speed").set_value(speed).run()
    at.button(key="analysis_run").click().run()
    assert not at.exception, [e.value for e in at.exception]
    settle(at)
    assert not at.exception, [e.value for e in at.exception]
    return at


LEVELS = pytest.mark.parametrize("levels", [True, False], ids=["cu_niveluri", "fara_niveluri"])


@LEVELS
def test_new_user_detailed_app_opens_the_detailed_report_with_every_chart(env: dict[str, Path], levels: bool) -> None:
    check_new_user_views(env, levels, "rapid")


@pytest.mark.slow
@LEVELS
def test_the_same_with_the_precise_speed(env: dict[str, Path], levels: bool) -> None:
    check_new_user_views(env, levels, "precis")  # 20 000 de traiectorii: aceleași secțiuni și grafice


def check_new_user_views(env: dict[str, Path], levels: bool, speed: str) -> None:
    """Utilizator nou: „Simplu” implicit; „Detaliat” ⇒ raportul din pagină pe „Detaliat”, cu toate graficele;
    „Simplu” ⇒ „Simplu”; fișierul de pe disc și promptul neschimbate; numărul de secțiuni și grafice pe mod."""
    store = new_user(env)
    item = add_sap(store, env, levels)
    # misiunea 43 (E4): memoria liberă fixată — „precis” (20.000 de traiectorii) trece prin garda de memorie, iar sub
    # încărcarea suitei complete analiza era refuzată (KeyError „analyses”); testul verifică afișarea, nu garda
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(simulation, "available_memory_mb", lambda: 8000.0)
        at = analyze(run_app(), speed)
    a = at.session_state["analyses"][item.id]
    assert a.result.simulation.config.n_paths == services.SPEED_PATHS[speed]
    on_disk, prompt = a.html_path.read_bytes(), a.prompt_path.read_bytes()

    # utilizator nou, fără alegere: „Simplu” (regula primelor analize), fără raport în pagină, cu un singur grafic
    # (misiunea 27): același PNG ca în raport, cu eticheta lui
    assert toggle(at, item.id).value == "simple"
    assert frames(at) == []
    check_simple_chart(at, a)

    # aplicația pe „Detaliat” ⇒ raportul din pagină pe „Detaliat”, cu toate graficele vizibile
    toggle(at, item.id).set_value("detailed").run()
    assert not at.exception, [e.value for e in at.exception]
    assert toggle(at, item.id).value == "detailed"
    [page] = frames(at)
    assert at.get("image") == []  # în „Detaliat” graficul din „Simplu” nu apare separat (e ascuns și în cadru)
    assert report_builder.initial_view(page) == "detailed"
    assert report_builder.EMBED_CSS in page  # comutatorul din interiorul cadrului e ascuns: unul singur pe ecran
    inv = Inventory(page)
    assert inv.visible("detailed") == (inv.sections, CHARTS[levels])  # la deschidere: tot
    assert len(inv.sections) == SECTIONS[levels]

    # regresie pe fiecare mod: „Simplu” = doar „Pe scurt” și avertismentele, cu un singur grafic (misiunea 27; era 0
    # la misiunea 26); graficele din „Detaliat” sunt toate în blocurile ascunse în „Simplu”
    assert inv.visible("simple") == (simple_sections(), SIMPLE_CHARTS)
    assert inv.hidden_charts == CHARTS[levels] and inv.simple_charts == SIMPLE_CHARTS

    # fișierul de pe disc și promptul: neschimbate (fișierul păstrează modul de la generare)
    assert a.html_path.read_bytes() == on_disk and a.prompt_path.read_bytes() == prompt
    text = a.html_path.read_text(encoding="utf-8")  # ca aplicația (fișierul are CRLF pe Windows)
    assert report_builder.initial_view(text) == "simple"
    assert report_builder.EMBED_CSS not in text
    assert Inventory(text).sections == inv.sections  # aceleași secțiuni: doar modul la deschidere diferă
    assert page == report_builder.embedded(text, "detailed")  # cadrul = fișierul + cele două schimbări documentate

    # aplicația pe „Simplu” ⇒ „Simplu”: rezumatul, fără raportul din pagină
    toggle(at, item.id).set_value("simple").run()
    assert not at.exception, [e.value for e in at.exception]
    assert toggle(at, item.id).value == "simple"
    assert frames(at) == []
    check_simple_chart(at, a)


def check_simple_chart(at: Any, a: Any) -> None:
    """Misiunea 27: în „Simplu” aplicația arată un singur grafic, același PNG ca graficul „simple-only” din raport,
    cu aceeași etichetă („reper fără avantaj, nu o prognoză” la deriva zero)."""
    [image] = at.get("image")
    assert [img.caption for img in image.proto.imgs] == [str(report_builder.simple_chart_caption("zero"))]
    assert a.result.simple_chart and f"base64,{a.result.simple_chart}" in a.html_path.read_text(encoding="utf-8")


def test_the_choice_stays_for_the_session_the_next_report_and_another_item(env: dict[str, Path]) -> None:
    store = new_user(env)
    item = add_sap(store, env, levels=True)
    price = env["prices"]["ASML.AS"]  # type: ignore[index]
    other = services.add_item(store, "ASML.AS", "cfd", None, price * 1.13, price * 0.94, "", "now")
    at = run_app()
    at.selectbox(key="analysis_item").set_value(item.id).run()
    analyze(at, None)
    assert toggle(at, item.id).value == "simple"
    toggle(at, item.id).set_value("detailed").run()

    # un clic pe opțiunea deja aleasă nu o deselectează (înainte: înapoi pe valoarea implicită, „Simplu”)
    toggle(at, item.id).set_value(None).run()
    assert not at.exception, [e.value for e in at.exception]
    assert toggle(at, item.id).value == "detailed"
    assert len(frames(at)) == 1

    # raportul următor al aceluiași element: tot „Detaliat”, deschis pe „Detaliat”
    analyze(at, None)
    assert toggle(at, item.id).value == "detailed"
    [page] = frames(at)
    assert report_builder.initial_view(page) == "detailed"

    # alt element, în aceeași sesiune: același mod
    at.selectbox(key="analysis_item").set_value(other.id).run()
    analyze(at, None)
    assert toggle(at, other.id).value == "detailed"
    [page] = frames(at)
    assert report_builder.initial_view(page) == "detailed" and Inventory(page).visible("detailed")[1] == CHARTS[True]

    # „Simplu” ales acum rămâne la fel de bine: înapoi la primul element
    toggle(at, other.id).set_value("simple").run()
    at.selectbox(key="analysis_item").set_value(item.id).run()
    assert toggle(at, item.id).value == "simple" and frames(at) == []


@pytest.mark.parametrize(("saved", "runs", "expected"), [("", 0, "simple"), ("", 3, "detailed"),
                                                         ("detailed", 0, "detailed"), ("simple", 5, "simple")])
def test_the_first_runs_rule_is_only_the_default(env: dict[str, Path], saved: str, runs: int, expected: str) -> None:
    store = new_user(env, view=saved)
    item = add_sap(store, env, levels=True)
    for _ in range(runs):  # analize anterioare (numărate în baza listei)
        store.record_run(item.id, None, None, {}, {})
    at = analyze(run_app(), None)
    assert toggle(at, item.id).value == expected
    pages = frames(at)
    if expected == "simple":
        assert pages == []
    else:
        [page] = pages
        assert report_builder.initial_view(page) == "detailed" and Inventory(page).visible("detailed")[1] == CHARTS[True]
    # o alegere explicită în comutator suprascrie oricare dintre ele
    flipped = "simple" if expected == "detailed" else "detailed"
    toggle(at, item.id).set_value(flipped).run()
    assert toggle(at, item.id).value == flipped and bool(frames(at)) == (flipped == "detailed")


def test_settings_display_replaces_the_session_choice(env: dict[str, Path]) -> None:
    store = new_user(env)
    item = add_sap(store, env, levels=True)
    at = analyze(run_app(), None)
    toggle(at, item.id).set_value("detailed").run()
    save = str(t("app.page_settings.salveaza_parametrii"))

    # Setări → Afișare = „Simplu”: alegerea permanentă înlocuiește pe cea din sesiune
    at.selectbox(key="p_view").set_value("simple")
    click(at, save)
    assert services.load_params(store)[0].view == "simple"
    assert toggle(at, item.id).value == "simple" and frames(at) == []

    # comutatorul, după aceea, câștigă din nou; salvarea altor câmpuri din Setări nu-l atinge
    toggle(at, item.id).set_value("detailed").run()
    # misiunea 35 (A1): un câmp care NU schimbă cifrele (jurnalul); capitalul ar ascunde acum analiza veche (banner)
    at.toggle(key="p_journal").set_value(False)
    click(at, save)
    assert services.load_params(store)[0].journal is False
    assert toggle(at, item.id).value == "detailed" and len(frames(at)) == 1

    # „automat” readuce regula primelor analize (o singură analiză până acum: „Simplu”)
    at.selectbox(key="p_view").set_value("")
    click(at, save)
    assert services.load_params(store)[0].view == ""
    assert toggle(at, item.id).value == "simple" and frames(at) == []


def test_embedded_changes_only_the_initial_view_and_hides_the_inner_switch() -> None:
    page = ('<!doctype html><html><head><style>.a{}</style></head><body><div class="viewbar">'
            '<button data-view="simple" onclick="qrView(\'simple\')">S</button>'
            '<button data-view="detailed" onclick="qrView(\'detailed\')">D</button></div>'
            "<script>function qrView(v){}qrView('simple');</script></body></html>")
    assert report_builder.initial_view(page) == "simple"
    out = report_builder.embedded(page, "detailed")
    assert report_builder.initial_view(out) == "detailed"
    assert out.index(report_builder.EMBED_CSS) < out.index("</head>")
    assert "onclick=\"qrView('simple')\"" in out and "onclick=\"qrView('detailed')\"" in out  # butoanele neatinse
    restored = out.replace(report_builder.EMBED_CSS, "", 1).replace("qrView('detailed');", "qrView('simple');")
    assert restored == page
    assert report_builder.initial_view(report_builder.embedded(page, "simple")) == "simple"
    plain = "<html><head></head><body><p>fără comutator</p></body></html>"  # rulări fără „Pe scurt”: neschimbat
    assert report_builder.embedded(plain, "detailed") == plain and report_builder.initial_view(plain) is None
    with pytest.raises(ValueError):
        report_builder.embedded(page, "full")
