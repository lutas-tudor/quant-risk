"""Misiunea 42: ajutorul testelor AppTest pentru câmpurile numerice, care sunt acum ``st.text_input`` (nu
``st.number_input``). Valoarea se scrie în formatul limbii câmpului (ținută de ``app.num_input`` în cheia-umbră
``<cheie>__lang``) și se citește prin același nucleu ca aplicația (``services.read_number``)."""

from __future__ import annotations

from typing import Any

import i18n
import services

LANG_SUFFIX = "__lang"


def _lang(at: Any, key: str) -> str:
    try:
        return str(at.session_state[key + LANG_SUFFIX])
    except (KeyError, AttributeError):
        return i18n.current()


def set_num(at: Any, key: str, value: float | int | str | None) -> Any:
    """Scrie în câmpul ``key`` valoarea (un număr, în formatul limbii câmpului; un text, ca atare; ``None`` = gol)."""
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        text = services.format_number(value, lang=_lang(at, key), integer=isinstance(value, int) and not isinstance(value, bool))
    return at.text_input(key=key).set_value(text)


def num_value(at: Any, key: str) -> float | None:
    """Valoarea citită din câmpul ``key`` (``None`` dacă e gol sau nu se citește)."""
    r = services.read_number(at.text_input(key=key).value, lang=_lang(at, key))
    return None if r.value is None else float(r.value)
