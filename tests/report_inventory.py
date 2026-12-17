"""Inventarul unui raport HTML (misiunile 26–27): secțiunile ``<h2>`` și graficele încorporate, pe modul de afișare.

Folosit de testele comutatorului „Simplu / Detaliat” (aplicația) și ale graficului din „Simplu” (raportul)."""

from __future__ import annotations

from html.parser import HTMLParser


class Inventory(HTMLParser):
    """Secțiunile (``<h2>``) și graficele (imaginile încorporate) unui raport, cu cele din blocurile „detail-only”
    (ascunse când raportul e pe „Simplu”) și din „simple-only” (graficul din „Simplu”, ascuns în „Detaliat”,
    misiunea 27). Conținutul ``<script>`` / ``<style>`` nu se parsează (HTMLParser)."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.divs: list[bool] = []  # pentru fiecare <div> deschis: e un bloc „detail-only”?
        self.figures: list[bool] = []  # pentru fiecare <figure> deschis: e „simple-only”?
        self.simple_charts = 0
        self.sections: list[str] = []
        self.hidden_sections: list[str] = []
        self.charts = 0
        self.hidden_charts = 0
        self._title: list[str] | None = None
        self.feed(page)
        self.close()
        assert not self.divs, "blocuri <div> neînchise"

    def _hidden(self) -> bool:
        return any(self.divs)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "div":
            self.divs.append("detail-only" in (a.get("class") or "").split())
        elif tag == "figure":
            self.figures.append("simple-only" in (a.get("class") or "").split())
        elif tag == "img" and (a.get("src") or "").startswith("data:image"):
            self.charts += 1
            self.hidden_charts += self._hidden()
            self.simple_charts += any(self.figures)
        elif tag == "h2":
            self._title = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self.divs:
            self.divs.pop()
        elif tag == "figure" and self.figures:
            self.figures.pop()
        elif tag == "h2" and self._title is not None:
            title = " ".join("".join(self._title).split())
            self.sections.append(title)
            if self._hidden():
                self.hidden_sections.append(title)
            self._title = None

    def handle_data(self, data: str) -> None:
        if self._title is not None:
            self._title.append(data)

    def visible(self, view: str) -> tuple[list[str], int]:
        """Secțiunile și numărul de grafice vizibile la deschidere în modul dat."""
        if view == "detailed":
            return list(self.sections), self.charts - self.simple_charts
        return [s for s in self.sections if s not in self.hidden_sections], self.charts - self.hidden_charts
