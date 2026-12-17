"""Misiunea 30 (B3): fiecare avertisment are o gravitate decisă explicit.

Registrul (``alerts.build_alerts``) clasifică un text după regulile din ``alerts.RULES``; un text pe care nicio regulă
nu-l recunoaște devine „informativ” (misiunea 29, I6). Ca un avertisment nou să nu ajungă „informativ” din neatenție,
testul caută în codul produsului fiecare cheie de catalog pusă într-o listă de avertismente (``warnings.append(t(…))``,
``notices += [_t(…)]`` …) sau întoarsă de o funcție ``…_notice`` / ``…_warning``, refă textul ei (parametrii daţi
la apel ca ``t("alerts.match.…")`` înlocuiți cu acel text, ceilalți cu un semn neutru) și cere: o regulă din
``alerts.RULES`` îl recunoaște SAU cheia e în ``alerts.INTENTIONAL_INFO`` (informativ intenționat, cu motivul).
"""

from __future__ import annotations

import ast
import string
from pathlib import Path

import alerts
import i18n
from test_i18n import product_sources

ROOT = Path(__file__).resolve().parents[1]
#: Numele listelor de avertismente din cod (orice text pus în ele ajunge în registru sau în coloana „Note”).
WARNING_LISTS = ("warnings", "notices", "warns", "lev_warnings", "quote_warnings", "notes_instr", "data_notes")
TEXT_FUNCS = ("t", "_t", "surface_text", "hint")
PLACEHOLDER = "◊"


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        f = node.func
        if isinstance(f, ast.Name):
            return f.id
        if isinstance(f, ast.Attribute):
            return f.attr
    return None


def _key_of(arg: ast.AST, consts: dict[str, str]) -> str | None:
    """Cheia de catalog: ``"a.b"`` sau ``K + "c"`` cu ``K = "a.b."`` în aceeași funcție."""
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add) and isinstance(arg.left, ast.Name) \
            and isinstance(arg.right, ast.Constant) and arg.left.id in consts:
        return consts[arg.left.id] + str(arg.right.value)
    return None


def _text_calls(node: ast.AST, consts: dict[str, str]) -> list[tuple[str, dict[str, str]]]:
    """Apelurile de text din ``node`` cele mai din afară (un text dat ca parametru altui text e o parte a lui, nu un
    avertisment separat): ``(cheie, {parametru: cheia textului dat ca parametru})``."""
    out: list[tuple[str, dict[str, str]]] = []

    def visit(sub: ast.AST) -> None:
        if isinstance(sub, ast.Call) and _call_name(sub) in TEXT_FUNCS and sub.args:
            key = _key_of(sub.args[0], consts)
            if key is not None and i18n.has(key):
                params = {}
                for kw in sub.keywords:
                    if kw.arg and isinstance(kw.value, ast.Call) and _call_name(kw.value) in TEXT_FUNCS                             and kw.value.args:
                        inner = _key_of(kw.value.args[0], consts)
                        if inner and i18n.has(inner):
                            params[kw.arg] = inner
                out.append((key, params))
                return  # părțile lui nu sunt avertismente separate
        for child in ast.iter_child_nodes(sub):
            visit(child)

    visit(node)
    return out


def warning_keys() -> dict[str, tuple[str, dict[str, str]]]:
    """Cheia → (locul, parametrii-text) pentru fiecare text pus într-o listă de avertismente."""
    found: dict[str, tuple[str, dict[str, str]]] = {}
    for path in product_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            consts = {t.id: n.value.value for n in ast.walk(fn) if isinstance(n, ast.Assign)
                      for t in n.targets if isinstance(t, ast.Name) and isinstance(n.value, ast.Constant)
                      and isinstance(n.value.value, str)}
            nodes: list[ast.AST] = []
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("append",
                                                                                                    "insert") \
                        and isinstance(n.func.value, ast.Name) and n.func.value.id in WARNING_LISTS:
                    nodes += n.args
                elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) \
                        and n.target.id in WARNING_LISTS:
                    nodes.append(n.value)
            if fn.name.endswith(("_notice", "_warning")):
                nodes += [n.value for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value is not None]
            for node in nodes:
                for key, params in _text_calls(node, consts):
                    found.setdefault(key, (f"{path.relative_to(ROOT)}:{fn.name}", params))
    return found


def rendered(key: str, params: dict[str, str]) -> str:
    """Șablonul cheii, cu parametrii-text înlocuiți de textul lor și ceilalți de un semn neutru."""
    out = []
    for literal, field, _spec, _conv in string.Formatter().parse(str(i18n.template(key))):
        out.append(literal)
        if field is not None:
            out.append(str(i18n.template(params[field])) if field in params else PLACEHOLDER)
    return "".join(out)


def test_every_warning_has_a_rule_or_is_informative_on_purpose() -> None:
    keys = warning_keys()
    assert len(keys) > 40  # căutarea găsește avertismentele (altfel testul n-ar verifica nimic)
    missing = []
    with i18n.using("ro"):
        for key, (where, params) in sorted(keys.items()):
            rule, _ = alerts.classify(rendered(key, params))
            if rule == "altele" and key not in alerts.INTENTIONAL_INFO:
                missing.append(f"{key} ({where})")
    assert not missing, ("avertismente fără regulă în alerts.RULES și fără loc în alerts.INTENTIONAL_INFO:\n"
                         + "\n".join(missing))


def test_the_intentional_list_has_only_real_unruled_warnings() -> None:
    keys = warning_keys()
    with i18n.using("ro"):
        for key, reason in alerts.INTENTIONAL_INFO.items():
            assert i18n.has(key), key
            assert reason.strip(), key
            where, params = keys.get(key, ("", {}))
            assert alerts.classify(rendered(key, params))[0] == "altele", f"{key} are deja o regulă"


def test_a_new_warning_without_a_rule_makes_the_check_fail(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Martorul: un avertisment fictiv, fără regulă, e găsit de verificare."""
    with i18n.using("ro"):
        assert alerts.classify(rendered("broker.resolve_instrument.basis", {}))[0] == "basis"
        monkeypatch.setattr(alerts, "RULES", tuple(r for r in alerts.RULES if r[0] != "basis"))
        assert alerts.classify(rendered("broker.resolve_instrument.basis", {}))[0] == "altele"
