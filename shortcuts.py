"""shortcuts.py — scurtăturile quant_risk pe Desktop și în meniul Start (Windows), doar la cererea utilizatorului.

Scurtătura „quant_risk” pornește ``tools/launcher.py`` cu ``pythonw.exe`` din mediul programului (``.venv``): fără
fereastra neagră de consolă, cu sigla programului (``assets/quant_risk.ico``). Lansatorul deschide aplicația într-o
fereastră proprie (Edge / Chrome cu ``--app``) și oprește serverul când fereastra se închide.

Fără drepturi de administrator: folderele sunt ale utilizatorului (Desktop-ul și „Programs” din meniul Start, citite
din API-ul Windows — deci și un Desktop mutat în OneDrive), iar fișierul ``.lnk`` îl scrie obiectul Windows
„ShellLink” prin interfața lui Unicode (IShellLinkW + IPersistFile, apelate prin ctypes): spațiile și diacriticele
din căi rămân intacte. WScript.Shell (calea obișnuită din PowerShell / VBScript) NU se folosește: convertește căile
în pagina de cod ANSI și refuză „ș / ț / ă” (verificat 15.11.2026: „Value does not fall within the expected range”
la țintă, „Unable to save shortcut” la numele fișierului) — ar eșua și Desktop-ul unui utilizator cu „ș” în nume.

„Elimină” șterge doar scurtăturile ACESTEI instalări (citite înapoi: ținta e ``pythonw.exe`` al ei și argumentul e
lansatorul ei sau, la cea veche din misiunea 7.4, ``START_AICI.bat`` din folderul ei — misiunea 29, I9: înainte orice
scurtătură quant_risk); „Creează” nu redirecționează scurtătura altei instalări (o versiune nouă dezarhivată lângă cea
veche): aceasta primește „quant_risk (2)”, afară de confirmarea explicită. Un fișier cu același nume care duce
altundeva rămâne și e raportat.

Doar biblioteca standard. Testele dau folderele prin :data:`DESKTOP_ENV` / :data:`START_ENV` (``conftest.py`` le
pune în folderul temporar al testului): Desktop-ul real nu e atins niciodată din teste.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import envplace
from i18n import t

logger = logging.getLogger(__name__)

APP = Path(__file__).resolve().parent
#: Numele scurtăturii (numele afișat al programului).
SHORTCUT_NAME = "quant_risk"
#: Scurtătura veche (misiunea 7.4): doar pe Desktop, spre ``START_AICI.bat`` (cu fereastra de consolă).
LEGACY_NAME = "Quant Risk"
#: Folderele scurtăturilor în locul celor ale utilizatorului (teste, verificări).
DESKTOP_ENV = "QUANT_RISK_DESKTOP_DIR"
START_ENV = "QUANT_RISK_START_MENU_DIR"
#: Identificatorii Windows ai folderelor (KNOWNFOLDERID): Desktop și „Programs” din meniul Start al utilizatorului.
FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"
FOLDERID_PROGRAMS = "{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}"
LAUNCHER_SCRIPT = ("tools", "launcher.py")
ICON_FILE = ("assets", "quant_risk.ico")
#: Numele alternative (misiunea 29, I9): când „quant_risk.lnk” duce la altă instalare, aceasta primește „quant_risk (2)”.
ALT_NAME_RE = re.compile(re.escape(SHORTCUT_NAME) + r" \((\d+)\)\.lnk", re.I)

#: Obiectul ShellLink și interfețele lui Unicode.
CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
IID_ISHELL_LINK_W = "{000214F9-0000-0000-C000-000000000046}"
IID_IPERSIST_FILE = "{0000010B-0000-0000-C000-000000000046}"
#: Pozițiile metodelor în tabelele virtuale (ordinea din ShObjIdl_core.h / ObjIdl.h).
_QUERY_INTERFACE, _RELEASE = 0, 2
_GET_PATH, _SET_DESCRIPTION, _GET_WORKDIR, _SET_WORKDIR = 3, 7, 8, 9
_GET_ARGUMENTS, _SET_ARGUMENTS, _SET_SHOW_CMD, _GET_ICON, _SET_ICON, _SET_PATH = 10, 11, 15, 16, 17, 20
_PF_LOAD, _PF_SAVE = 5, 6
SW_SHOWNORMAL = 1
SLGP_RAWPATH = 0x4
#: Lungimea zonelor de text la citire (căile lungi Windows au cel mult 32 767 de caractere).
_BUF = 32768


class ShortcutError(OSError):
    """Scurtătura nu s-a putut crea / citi / șterge (mesajul spune ce faci în loc)."""


@dataclass(frozen=True)
class Target:
    """Ce pornește scurtătura: ``pythonw.exe`` (fără consolă) cu lansatorul, în folderul programului."""

    pythonw: Path
    script: Path
    workdir: Path
    icon: Path

    @property
    def arguments(self) -> str:
        return f'"{self.script}"'

    @property
    def icon_location(self) -> str:
        return f"{self.icon},0"


@dataclass(frozen=True)
class Folders:
    desktop: Path
    start_menu: Path

    def links(self) -> dict[str, Path]:
        """Scurtăturile programului, după loc (``desktop`` / ``start``)."""
        return {"desktop": self.desktop / f"{SHORTCUT_NAME}.lnk", "start": self.start_menu / f"{SHORTCUT_NAME}.lnk"}

    def legacy(self) -> Path:
        return self.desktop / f"{LEGACY_NAME}.lnk"

    def alternates(self, place: str) -> list[Path]:
        """Misiunea 29 (I9): scurtăturile cu nume alternativ (``quant_risk (2).lnk`` …) din locul dat, existente."""
        folder = self.links()[place].parent
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.glob(f"{SHORTCUT_NAME} (*).lnk") if ALT_NAME_RE.fullmatch(p.name))


@dataclass(frozen=True)
class LinkInfo:
    """Un ``.lnk`` citit înapoi (câmpurile goale = lipsește sau nu se poate citi)."""

    path: Path
    exists: bool
    target: str = ""
    arguments: str = ""
    workdir: str = ""
    icon: str = ""


@dataclass
class Result:
    created: list[Path] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    #: Fișiere cu numele scurtăturii care NU duc la quant_risk: lăsate neatinse.
    foreign: list[Path] = field(default_factory=list)
    #: Misiunea 29 (I9): scurtături quant_risk ale ALTEI instalări (alt folder): lăsate neatinse.
    other: list[Path] = field(default_factory=list)


@dataclass(frozen=True)
class LinkState:
    """Starea scurtăturii dintr-un loc: ``this`` (duce la această instalare, oricare dintre nume), ``other`` (numele
    „quant_risk” duce la altă instalare — ``folder`` = numele folderului ei), ``foreign`` (alt program) sau ``none``."""

    state: str
    folder: str = ""


def supported() -> bool:
    return os.name == "nt"


def launch_target(app: Path = APP) -> Target | None:
    """Ținta scurtăturii pentru programul din ``app``; ``None`` = lipsește ceva (mediul ``.venv`` neinstalat,
    lansatorul sau sigla): scurtătura n-ar porni, deci nu se oferă."""
    # misiunea 30 (B5): mediul poate sta în %LOCALAPPDATA%\qr (căile lungi), aceeași regulă ca START_AICI.bat
    target = Target(envplace.venv_dir(app) / "Scripts" / "pythonw.exe", app.joinpath(*LAUNCHER_SCRIPT), app,
                    app.joinpath(*ICON_FILE))
    if all(p.is_file() for p in (target.pythonw, target.script, target.icon)):
        return target
    return None


def known_folder(folder_id: str) -> Path:
    """Calea unui folder Windows (``SHGetKnownFolderPath``): cea reală, inclusiv mutată în OneDrive."""
    import ctypes

    guid = (ctypes.c_ubyte * 16)()
    ctypes.windll.ole32.CLSIDFromString.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    if ctypes.windll.ole32.CLSIDFromString(folder_id, guid) != 0:
        raise ShortcutError(t("shortcuts.error.folder"))
    out = ctypes.c_wchar_p()
    get = ctypes.windll.shell32.SHGetKnownFolderPath
    get.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
    get.restype = ctypes.c_long
    hr = get(guid, 0, None, ctypes.byref(out))
    try:
        if hr != 0 or not out.value:
            raise ShortcutError(t("shortcuts.error.folder"))
        return Path(out.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def folders(env: Mapping[str, str] | None = None) -> Folders:
    """Desktop-ul și meniul Start ale utilizatorului (sau cele din :data:`DESKTOP_ENV` / :data:`START_ENV`)."""
    e = os.environ if env is None else env
    desktop = Path(e[DESKTOP_ENV]) if e.get(DESKTOP_ENV) else None
    start = Path(e[START_ENV]) if e.get(START_ENV) else None
    if desktop is None or start is None:
        if not supported():
            raise ShortcutError(t("shortcuts.error.windows_only"))
        desktop = desktop or known_folder(FOLDERID_DESKTOP)
        start = start or known_folder(FOLDERID_PROGRAMS)
    return Folders(desktop, start)


class _ShellLink:
    """Un obiect ShellLink (COM, în procesul curent) pentru scris / citit ``.lnk`` cu căi Unicode."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.c = ctypes
        ole32 = ctypes.windll.ole32
        self.ole32 = ole32
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_void_p)]
        ole32.CoCreateInstance.restype = ctypes.c_long
        ole32.CLSIDFromString.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        ole32.CLSIDFromString.restype = ctypes.c_long
        # S_OK / S_FALSE: COM inițializat aici → eliberat la final; RPC_E_CHANGED_MODE: firul are deja COM (MTA),
        # iar obiectul ShellLink merge în ambele moduri
        self.owns_com = ole32.CoInitializeEx(None, 0x2) >= 0  # COINIT_APARTMENTTHREADED
        self.link = ctypes.c_void_p()
        self.file = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(self._guid(CLSID_SHELL_LINK), None, 1,  # CLSCTX_INPROC_SERVER
                                        self._guid(IID_ISHELL_LINK_W), ctypes.byref(self.link))
            if hr < 0 or not self.link:
                raise OSError(f"CoCreateInstance 0x{hr & 0xFFFFFFFF:08X}")
            self._call(self.link, _QUERY_INTERFACE, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                       self._guid(IID_IPERSIST_FILE), ctypes.byref(self.file))
        except Exception:
            self.close()
            raise

    def _guid(self, text: str) -> Any:
        buf = (self.c.c_ubyte * 16)()
        if self.ole32.CLSIDFromString(text, buf) != 0:
            raise OSError(f"GUID {text}")
        return buf

    def _call(self, obj: Any, index: int, argtypes: list[Any], *args: Any) -> None:
        """Metoda ``index`` din tabela virtuală a lui ``obj``; un HRESULT de eroare → ``OSError``."""
        c = self.c
        vtable = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
        hr = c.WINFUNCTYPE(c.c_long, c.c_void_p, *argtypes)(vtable[index])(obj, *args)
        if hr < 0:
            raise OSError(f"COM {index}: 0x{hr & 0xFFFFFFFF:08X}")

    def _text(self, index: int, more_types: list[Any] | None = None, *more: Any) -> str:
        c = self.c
        buf = c.create_unicode_buffer(_BUF)
        self._call(self.link, index, [c.c_wchar_p, c.c_int, *(more_types or [])], buf, _BUF, *more)
        return buf.value

    def write(self, path: Path, target: Target) -> None:
        c = self.c
        text = [c.c_wchar_p]
        self._call(self.link, _SET_PATH, text, str(target.pythonw))
        self._call(self.link, _SET_ARGUMENTS, text, target.arguments)
        self._call(self.link, _SET_WORKDIR, text, str(target.workdir))
        self._call(self.link, _SET_DESCRIPTION, text, SHORTCUT_NAME)
        self._call(self.link, _SET_ICON, [c.c_wchar_p, c.c_int], str(target.icon), 0)
        self._call(self.link, _SET_SHOW_CMD, [c.c_int], SW_SHOWNORMAL)
        self._call(self.file, _PF_SAVE, [c.c_wchar_p, c.c_int], str(path), 1)

    def read(self, path: Path) -> LinkInfo:
        c = self.c
        self._call(self.file, _PF_LOAD, [c.c_wchar_p, c.c_ulong], str(path), 0)  # STGM_READ
        target = self._text(_GET_PATH, [c.c_void_p, c.c_ulong], None, SLGP_RAWPATH)
        index = c.c_int(0)
        icon = self._text(_GET_ICON, [c.POINTER(c.c_int)], c.byref(index))
        return LinkInfo(path, True, target, self._text(_GET_ARGUMENTS), self._text(_GET_WORKDIR),
                        f"{icon},{index.value}" if icon else "")

    def close(self) -> None:
        for obj in (self.file, self.link):
            if obj:
                try:
                    self._call(obj, _RELEASE, [])
                except OSError:
                    pass
        self.file = self.link = self.c.c_void_p()
        if self.owns_com:
            self.ole32.CoUninitialize()
            self.owns_com = False


def _shell_link() -> _ShellLink:
    if not supported():
        raise ShortcutError(t("shortcuts.error.windows_only"))
    try:
        return _ShellLink()
    except OSError as exc:
        logger.warning("ShellLink: %s", exc)
        raise ShortcutError(t("shortcuts.error.com")) from exc


def _write(items: list[tuple[Path, Target]]) -> None:
    link = _shell_link()
    try:
        for path, target in items:
            try:
                link.write(path, target)
            except OSError as exc:
                logger.warning("ShellLink %s: %s", path.name, exc)
                raise ShortcutError(t("shortcuts.error.not_created")) from exc
    finally:
        link.close()


def read(paths: list[Path]) -> list[LinkInfo]:
    """Fiecare ``.lnk`` citit înapoi (``exists=False`` pentru cele care lipsesc)."""
    out = [LinkInfo(p, False) for p in paths]
    present = [i for i, p in enumerate(paths) if p.is_file()]
    if not present:
        return out
    link = _shell_link()
    try:
        for i in present:
            try:
                out[i] = link.read(paths[i])
            except OSError as exc:  # un fișier stricat sau care nu e scurtătură: nu e al programului
                logger.warning("ShellLink %s: %s", paths[i].name, exc)
                out[i] = LinkInfo(paths[i], True)
    finally:
        link.close()
    return out


def is_ours(info: LinkInfo) -> bool:
    """Scurtătură quant_risk: lansatorul (``pythonw.exe`` + ``tools\\launcher.py``) sau cea veche spre
    ``START_AICI.bat``."""
    if not info.exists:
        return False
    target = Path(info.target.replace("\\", "/")).name.lower()
    args = info.arguments.strip().strip('"').replace("/", "\\").lower()
    if target == "pythonw.exe" and args.endswith("\\tools\\launcher.py"):
        return True
    return target == "start_aici.bat"


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path).strip().strip('"')))


def belongs_to(info: LinkInfo, target: Target) -> bool:
    """Misiunea 29 (I9): scurtătura quant_risk a ACESTEI instalări — ținta e ``pythonw.exe`` al ei, argumentul e
    lansatorul ei și folderul de lucru (când e scris) e al ei; cea veche: ``START_AICI.bat`` din folderul ei. Înainte
    orice scurtătură quant_risk era „a noastră”, deci două instalări își ștergeau / redirecționau scurtăturile."""
    if not is_ours(info):
        return False
    if Path(info.target.replace("\\", "/")).name.lower() == "start_aici.bat":
        return _norm(Path(info.target).parent) in (_norm(target.workdir), _norm(target.workdir.parent))
    if _norm(info.target) != _norm(target.pythonw) or _norm(info.arguments) != _norm(target.script):
        return False
    return not info.workdir or _norm(info.workdir) == _norm(target.workdir)


def install_folder(info: LinkInfo) -> str:
    """Folderul instalării la care duce o scurtătură quant_risk — ultimele două nume (``…\\<părinte>\\<instalare>
    \\program\\tools\\launcher.py`` → ``<părinte>\\<instalare>``): toate pachetele au același folder de sus
    („quant_risk_0.9.5”), deci doar el n-ar deosebi două instalări; restul căii nu se arată."""
    if Path(info.target.replace("\\", "/")).name.lower() == "start_aici.bat":
        root = Path(info.target.replace("\\", "/")).parent
    else:
        script = Path(info.arguments.strip().strip('"').replace("\\", "/"))
        root = script.parents[2] if len(script.parents) > 2 else script.parent
    return "\\".join(root.parts[-2:])


def _alternate_path(folder: Path, taken: set[str]) -> Path:
    n = 2
    while (path := folder / f"{SHORTCUT_NAME} ({n}).lnk").name.lower() in taken:
        n += 1
    return path


def status(where: Folders, target: Target) -> dict[str, LinkState]:
    """Scurtăturile quant_risk din fiecare loc (``desktop`` / ``start``), față de instalarea ``target``."""
    out: dict[str, LinkState] = {}
    for place, main in where.links().items():
        infos = read([main, *where.alternates(place)])
        if any(belongs_to(i, target) for i in infos):
            out[place] = LinkState("this")
        elif is_ours(infos[0]):
            out[place] = LinkState("other", install_folder(infos[0]))
        else:
            out[place] = LinkState("foreign" if infos[0].exists else "none")
    return out


def create(target: Target, where: Folders, replace_other: bool = False) -> Result:
    """Scurtătura pe Desktop și în meniul Start pentru instalarea ``target``. Un fișier străin cu același nume rămâne
    neatins. Misiunea 29 (I9): dacă „quant_risk” duce la ALTĂ instalare, nu e redirecționată — instalarea aceasta
    primește „quant_risk (2)” (sau numele ei alternativ deja existent), afară de ``replace_other=True`` (confirmarea
    explicită a utilizatorului). Scoate scurtătura veche „Quant Risk” spre ``START_AICI.bat`` doar dacă e a acestei
    instalări.

    Raises:
        ShortcutError: nu s-a putut crea (mesajul spune ce faci în loc).
    """
    result = Result()
    todo = []
    for place, main in where.links().items():
        alternates = where.alternates(place)
        infos = read([main, *alternates])
        mine = [i.path for i in infos[1:] if belongs_to(i, target)]
        first = infos[0]
        if first.exists and not is_ours(first):
            result.foreign.append(first.path)
        elif is_ours(first) and not belongs_to(first, target) and not replace_other:
            result.other.append(first.path)
            todo.append(mine[0] if mine else _alternate_path(main.parent, {p.name.lower() for p in alternates}))
        else:
            todo.append(main)
    if todo:
        for folder in {p.parent for p in todo}:
            folder.mkdir(parents=True, exist_ok=True)
        _write([(p, target) for p in todo])
        if any(not belongs_to(i, target) for i in read(todo)):
            raise ShortcutError(t("shortcuts.error.not_created"))
        result.created = todo
    legacy = read([where.legacy()])[0]
    if belongs_to(legacy, target):
        _unlink(legacy.path)
        result.removed.append(legacy.path)
    elif is_ours(legacy):
        result.other.append(legacy.path)
    return result


def remove(where: Folders, target: Target) -> Result:
    """Șterge DOAR scurtăturile acestei instalări (numele principal, cele alternative și cea veche); ale altei
    instalări rămân (``Result.other``, misiunea 29), la fel fișierele străine (``Result.foreign``)."""
    result = Result()
    paths = [*where.links().values(), where.alternates("desktop"), where.alternates("start"), where.legacy()]
    flat = [p for x in paths for p in (x if isinstance(x, list) else [x])]
    for info in read(flat):
        if not info.exists:
            continue
        if belongs_to(info, target):
            _unlink(info.path)
            result.removed.append(info.path)
        elif is_ours(info):
            result.other.append(info.path)
        else:
            result.foreign.append(info.path)
    return result


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ShortcutError(t("shortcuts.error.remove", name=path.name)) from exc


__all__ = ["DESKTOP_ENV", "Folders", "LEGACY_NAME", "LinkInfo", "LinkState", "Result", "SHORTCUT_NAME", "START_ENV",
           "ShortcutError", "Target", "belongs_to", "create", "folders", "install_folder", "is_ours", "known_folder",
           "launch_target", "read", "remove", "status", "supported"]
