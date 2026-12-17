"""report_markdown.py — raportul unei analize ca Markdown, pentru descărcare (misiunea 7, 1.5).

Același conținut ca promptul (antetul, faptele, avertismentele, cifrele, metodologia, disclaimerul), fără secțiunea
„## SARCINĂ” (instrucțiunile pentru asistentul AI), cu titlul, versiunea, disclaimerul și cifrele-cheie la început.
Promptul poate fi în altă limbă decât interfața: titlurile se recunosc în ambele limbi.
"""

from __future__ import annotations

from typing import Sequence

import disclaimer
from i18n import all_templates, t
from version import VERSION_TEXT


def strip_task(prompt: str) -> str:
    """Promptul fără secțiunea ``## SARCINĂ`` (până la următorul titlu ``## `` sau nota finală)."""
    headings = all_templates("prompt.task_heading")
    notes = all_templates("prompt.final_note_prefix")
    out, skipping = [], False
    for line in prompt.splitlines():
        if line.startswith(headings):
            skipping = True
            continue
        if skipping and (line.startswith("## ") or line.startswith(notes)):
            skipping = False
        if not skipping:
            out.append(line)
    return "\n".join(out).strip() + "\n"


def report_markdown(prompt: str, symbol: str, key_figures: Sequence[Sequence[str]] = (),
                    generated: str | None = None, plain: Sequence[str] = (), note: Sequence[str] = ()) -> str:
    """Raportul Markdown: titlu, versiune, disclaimer, „Pe scurt” (``plain``), cifrele-cheie
    (``[etichetă, valoare, notă]``), nota despre probabilitățile mici (``note``, ca în raport), apoi promptul fără
    instrucțiunile pentru AI."""
    version = VERSION_TEXT + (t("report_markdown.generated", when=generated) if generated else "")
    lines = [t("report_markdown.title", symbol=symbol), "", f"*{version}*", "", f"> {disclaimer.NOT_ADVICE}", ""]
    if plain:
        lines += [f"## {t('plain.title')}", "", *[f"- {s}" for s in plain], ""]
    if key_figures:
        lines += [t("report_markdown.key_figures"), "", t("report_markdown.table_head"), "|---|---|---|"]
        lines += [f"| {k} | {v} | {n} |" for k, v, n in key_figures] + [""]
    if note:
        lines += [f"**{t('tail_note.title')}.** " + " ".join(note), ""]
    return "\n".join(lines) + strip_task(prompt)


__all__ = ["report_markdown", "strip_task"]
