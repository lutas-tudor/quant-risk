"""tools/make_icon.py — sigla quant_risk: geometria într-un singur loc → SVG (sursa), ICO și PNG (Pillow).

Sigla: densitatea unei distribuții Student-t cu 3 grade de libertate (cozi groase, ca randamentele zilnice) ca un
deal alb pe un pătrat albastru cu colțuri rotunjite; coada stângă (pierderile rare și mari, ce măsoară programul) e
portocalie. Fără litere și fără simbolurile obișnuite ale brokerilor și platformelor de tranzacționare (lumânări,
grafice de preț, tauri / urși, săgeți, monede). Culorile sunt cele ale aplicației (albastrul temei, portocaliul
modelului bootstrap din rapoarte).

Unealtă de dezvoltare (nu pleacă în pachet): rezultatul e versionat în ``assets/``; aplicația folosește doar PNG-ul,
scurtătura doar ICO-ul.

Utilizare::

    python tools/make_icon.py                 # rescrie assets/quant_risk.svg, .ico, .png
    python tools/make_icon.py --check         # cod 1 dacă fișierele versionate diferă de ce s-ar genera
    python tools/make_icon.py --preview F.png # foaia de previzualizare (toate dimensiunile, fundal deschis / închis)
"""

from __future__ import annotations

import argparse
import io
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
SVG_FILE = ASSETS / "quant_risk.svg"
ICO_FILE = ASSETS / "quant_risk.ico"
PNG_FILE = ASSETS / "quant_risk.png"
#: Dimensiunile din .ico (Windows alege singur: 16 în bara de titlu, 32 / 48 pe Desktop, 256 la „pictograme mari”).
ICO_SIZES = (16, 32, 48, 64, 128, 256)
#: PNG-ul paginii aplicației (``page_icon``, favicon).
PNG_SIZE = 256
#: Desenul se face la o dimensiune de atâtea ori mai mare, apoi se micșorează (margini netede).
SUPERSAMPLE = 8

#: Spațiul de desen (ca în ``viewBox``): 256 × 256.
VIEW = 256.0
BACKGROUND = "#1f5fae"  # albastrul linkurilor din tema aplicației (.streamlit/config.toml), contrast bun cu albul
BODY = "#ffffff"
TAIL = "#f0913a"  # portocaliul rapoartelor (#d9822b), puțin mai deschis: se vede pe albastru și la 16 px


@dataclass(frozen=True)
class Geometry:
    """Forma siglei, în coordonatele :data:`VIEW` (y crește în jos, ca în SVG)."""

    inset: float = 8.0       # marginea pătratului față de marginea imaginii
    radius: float = 52.0     # raza colțurilor
    left: float = 28.0       # capetele curbei (simetrice față de vârf: ambele ajung pe linia de bază)
    right: float = 228.0
    base: float = 196.0      # linia de bază a curbei
    peak: float = 126.0      # înălțimea vârfului (deasupra liniei de bază)
    scale: float = 34.0      # „σ” în pixeli de desen: un deal lat, nu un vârf ascuțit (nu seamănă cu o literă)
    nu: float = 3.0          # gradele de libertate (cozi groase)
    cut_z: float = -1.2      # unde începe coada (în unități de scale)
    step: float = 2.0        # pasul punctelor pe curbă

    @property
    def center(self) -> float:
        return (self.left + self.right) / 2.0


#: Forma SVG-ului și a dimensiunilor mari.
GEOMETRY = Geometry()
#: Forma dimensiunilor mici (16 și 32 px): fără margine, dealul și coada mai mari, ca să se vadă câțiva pixeli de
#: portocaliu (la 16 px, desenul mare ar da 1–2 pixeli amestecați).
SMALL = Geometry(inset=0.0, radius=44.0, left=8.0, right=248.0, base=212.0, peak=158.0, scale=42.0, cut_z=-0.95)
SMALL_MAX = 32


def geometry_for(size: int) -> Geometry:
    return SMALL if size <= SMALL_MAX else GEOMETRY


def _density(z: float, nu: float) -> float:
    """Forma densității Student-t (fără constanta de normalizare): 1 în vârf."""
    return (1.0 + z * z / nu) ** (-(nu + 1.0) / 2.0)


def _edge(g: Geometry) -> float:
    """Densitatea la capătul mai înalt: scăzută peste tot, ca ambele capete să ajungă pe linia de bază."""
    return max(_density((g.left - g.center) / g.scale, g.nu), _density((g.right - g.center) / g.scale, g.nu))


def _y(x: float, g: Geometry) -> float:
    edge = _edge(g)
    f = (_density((x - g.center) / g.scale, g.nu) - edge) / (1.0 - edge)
    return round(g.base - g.peak * max(f, 0.0), 2)


def curve_points(g: Geometry = GEOMETRY) -> list[tuple[float, float]]:
    """Punctele curbei de la ``left`` la ``right`` (pas ``step``)."""
    n = int(round((g.right - g.left) / g.step))
    xs = [round(g.left + i * (g.right - g.left) / n, 2) for i in range(n + 1)]
    return [(x, _y(x, g)) for x in xs]


def cut_x(g: Geometry = GEOMETRY) -> float:
    """Unde începe coada (în coordonatele desenului)."""
    return round(g.center + g.cut_z * g.scale, 2)


def shapes(g: Geometry = GEOMETRY) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """(coada, corpul) ca poligoane închise pe linia de bază; se ating exact la :func:`cut_x`."""
    pts = curve_points(g)
    cx = cut_x(g)
    top = (cx, _y(cx, g))
    tail = [(g.left, g.base), *[p for p in pts if p[0] < cx], top, (cx, g.base)]
    body = [(cx, g.base), top, *[p for p in pts if p[0] > cx], (g.right, g.base)]
    return tail, body


def _fmt(v: float) -> str:
    text = f"{v:.2f}".rstrip("0").rstrip(".")
    return text if text != "-0" else "0"


def _points(poly: list[tuple[float, float]]) -> str:
    return " ".join(f"{_fmt(x)},{_fmt(y)}" for x, y in poly)


def svg_text(g: Geometry = GEOMETRY) -> str:
    """SVG-ul siglei (sursa versionată); aceleași forme ca imaginile desenate cu Pillow."""
    tail, body = shapes(g)
    side = VIEW - 2 * g.inset
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">\n'
        "  <title>quant_risk</title>\n"
        "  <!-- generated by tools/make_icon.py: Student-t density (3 degrees of freedom), left tail = risk -->\n"
        f'  <rect x="{_fmt(g.inset)}" y="{_fmt(g.inset)}" width="{_fmt(side)}" height="{_fmt(side)}" '
        f'rx="{_fmt(g.radius)}" fill="{BACKGROUND}"/>\n'
        f'  <polygon fill="{BODY}" points="{_points(body)}"/>\n'
        f'  <polygon fill="{TAIL}" points="{_points(tail)}"/>\n'
        "</svg>\n"
    )


def render(size: int, g: Geometry | None = None):  # type: ignore[no-untyped-def]
    """Imaginea RGBA ``size`` × ``size``: desenată la :data:`SUPERSAMPLE` × și micșorată (LANCZOS); forma implicită
    după dimensiune (:func:`geometry_for`)."""
    from PIL import Image, ImageDraw

    g = geometry_for(size) if g is None else g

    big = size * SUPERSAMPLE
    k = big / VIEW
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    lo, hi = g.inset * k, (VIEW - g.inset) * k
    draw.rounded_rectangle((lo, lo, hi - 1, hi - 1), radius=g.radius * k, fill=BACKGROUND)
    tail, body = shapes(g)
    draw.polygon([(x * k, y * k) for x, y in body], fill=BODY)
    draw.polygon([(x * k, y * k) for x, y in tail], fill=TAIL)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def ico_bytes() -> bytes:
    """Fișierul .ico cu toate :data:`ICO_SIZES`, fiecare desenat la dimensiunea lui (nu micșorat din 256)."""
    frames = [render(s) for s in ICO_SIZES]
    buf = io.BytesIO()
    frames[-1].save(buf, format="ICO", sizes=[(s, s) for s in ICO_SIZES], append_images=frames[:-1])
    return buf.getvalue()


def png_bytes() -> bytes:
    buf = io.BytesIO()
    render(PNG_SIZE).save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def ico_frames(data: bytes) -> dict[int, bytes]:
    """Pixelii RGBA ai fiecărei dimensiuni dintr-un .ico (pentru comparații independente de compresie)."""
    from PIL import Image

    im = Image.open(io.BytesIO(data))
    out = {}
    for w, h in sorted(im.info.get("sizes", set())):
        im.size = (w, h)  # IcoImagePlugin: alegerea dimensiunii
        out[w] = im.convert("RGBA").tobytes()
    return out


def png_pixels(data: bytes) -> tuple[tuple[int, int], bytes]:
    from PIL import Image

    im = Image.open(io.BytesIO(data)).convert("RGBA")
    return im.size, im.tobytes()


def check() -> list[str]:
    """Diferențele dintre fișierele versionate și ce s-ar genera acum (gol = la zi)."""
    problems = []
    if not SVG_FILE.is_file() or SVG_FILE.read_text(encoding="utf-8").replace("\r\n", "\n") != svg_text():
        problems.append(f"{SVG_FILE.name}: differs from the geometry")
    if not ICO_FILE.is_file() or ico_frames(ICO_FILE.read_bytes()) != ico_frames(ico_bytes()):
        problems.append(f"{ICO_FILE.name}: pixels differ (or sizes are missing)")
    if not PNG_FILE.is_file() or png_pixels(PNG_FILE.read_bytes()) != png_pixels(png_bytes()):
        problems.append(f"{PNG_FILE.name}: pixels differ")
    return problems


def write() -> None:
    ASSETS.mkdir(exist_ok=True)
    SVG_FILE.write_text(svg_text(), encoding="utf-8", newline="\n")
    ICO_FILE.write_bytes(ico_bytes())
    PNG_FILE.write_bytes(png_bytes())


def preview(path: Path) -> None:
    """Foaia de previzualizare: fiecare dimensiune la mărimea ei (jos) și mărită la 128 px fără netezire (sus, ca
    să se vadă pixelii), pe fundal deschis și pe fundal închis."""
    from PIL import Image

    pad, cell = 16, 128
    width = pad + len(ICO_SIZES) * (max(cell, max(ICO_SIZES)) + pad)
    band = pad + cell + pad + max(ICO_SIZES) + pad
    sheet = Image.new("RGBA", (width, 2 * band), (255, 255, 255, 255))
    sheet.paste((32, 34, 38, 255), (0, band, width, 2 * band))
    for top in (0, band):
        x = pad
        for s in ICO_SIZES:
            img = render(s)
            sheet.alpha_composite(img.resize((cell, cell), Image.Resampling.NEAREST), (x, top + pad))
            sheet.alpha_composite(img, (x, top + pad + cell + pad))
            x += max(cell, max(ICO_SIZES)) + pad
    sheet.save(path)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--check", action="store_true")
    p.add_argument("--preview", type=Path)
    a = p.parse_args(argv)
    if a.preview:
        preview(a.preview)
        return 0
    if a.check:
        problems = check()
        for line in problems:
            print(line)
        return 1 if problems else 0
    write()
    print(f"written: {SVG_FILE.name}, {ICO_FILE.name} ({', '.join(map(str, ICO_SIZES))} px), {PNG_FILE.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
