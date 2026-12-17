"""jobs.py — o analiză lungă într-un fir de fundal ținut în sesiunea aplicației (misiunea 15, constatarea A13-07).

Înainte analiza rula în firul scriptului Streamlit: orice clic (alt buton, alt câmp) repornea scriptul și oprea
calculul fără niciun mesaj — minute de calcul „precis” pierdute. Acum calculul rulează într-un ``threading.Thread``,
cu contextul firului care l-a pornit copiat (``contextvars``: limba, suprafața „app”, etichetele brokerului — altfel
textele ar ieși în limba implicită); ``app.py`` citește progresul periodic (``st.fragment(run_every=…)``) și preia
rezultatul când firul s-a terminat. Fără Streamlit aici: testabil direct.

Anularea e cooperativă: :meth:`Job.cancel` cere oprirea, iar următorul apel de progres (după fiecare bloc de
traiectorii al fiecărui model, la calibrare și înaintea raportului) ridică :class:`Cancelled`. ``Cancelled`` derivă din
``BaseException`` ca să treacă prin ``except Exception`` din pipeline (secțiunile opționale care transformă o eroare
în avertisment) și din ``services.analyze_many`` (un element eșuat nu oprește lotul) — altfel anularea ar deveni „un
element eșuat”, iar lotul ar continua. O anulare cerută după ultimul punct de progres lasă analiza să se termine;
rezultatul ei nu se mai afișează. Cifrele sunt aceleași ca în firul scriptului (aceeași sămânță; test).
"""

from __future__ import annotations

import contextvars
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable


class Cancelled(BaseException):
    """Oprirea cerută de utilizator („Anulează”), ridicată la următorul punct de progres."""


@dataclass
class Job:
    """O lucrare în fundal: progresul (fracție 0…1, text), rezultatul sau eroarea, anularea.

    Attributes:
        kind: ``"analysis"`` (un element) sau ``"batch"`` (toate elementele „acum”).
        label: Ce rulează (simbolul sau numărul elementelor), pentru panou.
        item_ids: Elementele listei analizate.
        meta: Date pentru interfață (ex. pagina care a pornit analiza, traiectoriile pentru durata estimată).
    """

    kind: str
    label: str
    item_ids: tuple[int, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)
    fraction: float = 0.0
    text: str = ""
    result: Any = None
    error: BaseException | None = None
    cancelled: bool = False
    started_at: float | None = None
    finished_at: float | None = None
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _done: threading.Event = field(default_factory=threading.Event, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)

    def start(self, work: Callable[[Job], Any]) -> Job:
        """Pornește ``work(job)`` într-un fir separat, în contextul (limba etc.) firului care apelează."""
        ctx = contextvars.copy_context()
        # misiunea 41 (revizuirea E2): aplicația ține limba într-o variabilă a procesului (``i18n.set_language``), pe
        # care o schimbare de limbă în timpul analizei (sau altă sesiune) o mută; în fir, limba de la clic e fixată
        import i18n

        lang = i18n.current()

        def run() -> Any:
            with i18n.using(lang):
                return work(self)

        def target() -> None:
            try:
                self.result = ctx.run(run)
            except Cancelled:
                self.cancelled = True
            except BaseException as exc:  # noqa: BLE001 - eroarea se arată în interfață, nu omoară serverul
                self.error = exc
            finally:
                self.finished_at = time.monotonic()
                self._done.set()

        self.started_at = time.monotonic()
        self._thread = threading.Thread(target=target, name=f"qr-job-{self.kind}", daemon=True)
        self._thread.start()
        return self

    def progress(self, fraction: float, text: str = "") -> None:
        """Punctul de progres (apelat din firul lucrării); ridică :class:`Cancelled` dacă s-a cerut oprirea."""
        if self._cancel.is_set():
            raise Cancelled()
        self.fraction = min(max(float(fraction), 0.0), 1.0)
        if text:
            self.text = text

    def cancel(self) -> None:
        """Cere oprirea (efectivă la următorul punct de progres)."""
        self._cancel.set()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    @property
    def done(self) -> bool:
        return self._done.is_set()

    @property
    def running(self) -> bool:
        return self.started_at is not None and not self.done

    def wait(self, timeout: float | None = None) -> bool:
        """Așteaptă sfârșitul (``True`` dacă s-a terminat în ``timeout``)."""
        return self._done.wait(timeout)

    @property
    def elapsed(self) -> float:
        if self.started_at is None:
            return 0.0
        return (self.finished_at or time.monotonic()) - self.started_at


__all__ = ["Cancelled", "Job"]
