"""Texterkennung (OCR) — macht Scans und Fotos lesbar, lokal auf der CPU.

Ohne OCR hatten gescannte PDFs und Fotos keinen lokalen Text. Im Modus Lokal wurde ein Scan zur
Rückfrage („Analyse abgelehnt“), ein Foto ging als Bild an das Sprachmodell (eine volle Analyse),
und Gedächtnis, BeeNara und BeeNara Big sahen beide nie. Jetzt liefert :func:`text` den Text der
ersten Seiten; :mod:`pollysort.extractor` nimmt ihn überall, wo eine Datei keinen eigenen Text hat.
Für BeeNara Big gibt es dazu :func:`seitenbild` — Big ist mit Seitenbildern trainiert.

**Engine:** RapidOCR (PaddleOCR-Modelle als ONNX, Apache-2.0). Die drei Modelle — Textzeilen finden,
Ausrichtung prüfen, Zeilen lesen — lädt PollySort selbst nach ``~/.pollysort/modelle/OCR/``: fest auf
das Tag :data:`VERSION` von RapidAI/RapidOCR auf ModelScope und mit den SHA-256-Prüfsummen, die
rapidocr 3.10.0 mitbringt (``rapidocr/default_models.yaml``). RapidOCR bekommt feste Pfade und lädt
nie selbst etwas nach. Die Laufzeit ist das Extra ``pollysort[ocr]``.

**Modellwahl (gemessen am 2026-11-30):** die 70 Testprojekt-Dokumente als Scan (Bild-PDF, schief,
verrauscht) und als Handyfoto (verzogen, Schatten) — siehe ``tools/testprojekte.py --scans``. Zeichen-
fehler Scan/Foto, Wörter mit Umlaut richtig, Sekunden je Seite (Core Ultra 7 255H):

* PP-OCRv6 small (gewählt): 7,6 % / 5,6 % · 98 % / 100 % · 2,5–2,8 s
* PP-OCRv6 medium: 7,3 % / 6,5 % · 95 % / 98 % · ~9 s
* PP-OCRv5 latin: 6,1 % / 6,7 % · 99 % / 98 % · ~4 s

Die Zeichenfehler stecken fast ganz in Trennlinien und Spaltenabständen, nicht in den Wörtern.
"""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import threading
from collections import OrderedDict
from pathlib import Path

from . import beenara, config, i18n
from .beenara import Quelle, Stand, stand_in

#: Tag von RapidAI/RapidOCR auf ModelScope, aus dem die Modelle kommen (= rapidocr 3.10.0).
VERSION = "v3.10.0"
REPO = "RapidAI/RapidOCR"
_BASIS = f"https://www.modelscope.cn/models/{REPO}/resolve/{VERSION}/onnx/"
#: Datei im Ordner → (Pfad unter :data:`_BASIS`, SHA-256, Bytes).
MODELLE: dict[str, tuple[str, str, int]] = {
    "det.onnx": ("PP-OCRv6/det/PP-OCRv6_det_small.onnx",
                 "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f", 9_929_594),
    "cls.onnx": ("PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
                 "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c", 585_532),
    "rec.onnx": ("PP-OCRv6/rec/PP-OCRv6_rec_small.onnx",
                 "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884", 21_234_383),
}
#: So stellt sich RapidOCR auf genau diese Dateien ein (Modellfamilie und Größe; RapidOCR will dafür
#: seine Enums, siehe :func:`oeffnen`).
_EINSTELLUNGEN = {"Det.ocr_version": "PP-OCRv6", "Det.model_type": "small",
                  "Cls.ocr_version": "PP-OCRv4", "Cls.model_type": "mobile",
                  "Rec.ocr_version": "PP-OCRv6", "Rec.model_type": "small"}
UNGEFAEHR_MB = 32

#: Die Laufzeit — genau das Extra ``[ocr]`` aus pyproject.toml.
PAKETE = ("rapidocr>=3.10", "onnxruntime>=1.30", "pypdfium2>=4.30", "pillow>=10")
_MODULE = ("rapidocr", "onnxruntime", "pypdfium2", "PIL")

#: Dateien, die als Bild gelesen werden (TIFF: Scanner, oft mehrseitig).
BILD_SUFFIXE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
#: So viele Seiten liest die OCR höchstens — der Dokumenttyp steht vorn, Big liest ohnehin nur
#: Anfang und Ende. Eine Seite kostet auf der CPU 1–3 s.
MAX_SEITEN = 3
#: Auflösung, mit der PDF-Seiten gerendert werden (Scans liegen meist mit 200–300 dpi vor).
DPI = 200
#: Fotos werden vor der OCR auf diese längste Kante verkleinert (Handyfotos haben 4000 px und mehr).
MAX_KANTE = 2500
#: Unter so vielen Zeichen Textebene gilt ein PDF als Scan.
TEXTEBENE_MIN = 20
#: Höchstens so viele Pixel hat ein Seitenbild für BeeNara Big (wie ``bild_max_pixel`` im Training).
BILD_MAX_PIXEL = 1_482_752


def quelle() -> Quelle:
    return Quelle(REPO, VERSION, tuple(MODELLE), texte="ocr")


def ordner() -> Path:
    """Wo die Modelle liegen. Zur Aufrufzeit berechnet, damit ``POLLYSORT_HOME`` greift."""
    return config.POLLYSORT_HOME / "modelle" / "OCR"


def stand() -> Stand:
    return stand_in(ordner(), quelle())


def laufzeit_fehlt() -> list[str]:
    """Welche Pakete fehlen oder sind zu alt? Leer = die OCR kann rechnen."""
    return [m for m in _MODULE if importlib.util.find_spec(m) is None] + beenara.zu_alt(PAKETE)


def warum_nicht(cfg=None) -> str | None:
    """Warum die OCR gerade nicht liest — ``None`` heißt: bereit.
    ``aus`` · ``modell`` · ``version`` · ``laufzeit`` wie bei :func:`pollysort.beenara.warum_nicht`."""
    cfg = cfg if cfg is not None else config.load_config()
    if not getattr(cfg, "ocr", True):
        return "aus"
    s = stand()
    if not s.vollstaendig:
        return "modell"
    if not s.passend:
        return "version"
    if laufzeit_fehlt():
        return "laufzeit"
    return None


def bereit() -> bool:
    try:
        return warum_nicht() is None
    except Exception:
        return False


def entfernen() -> None:
    """Den OCR-Ordner löschen — nur die eigenen Downloads."""
    schliessen()
    d = ordner()
    if d.exists():
        shutil.rmtree(d)


# --------------------------------------------------------------------------- #
#  Laden
# --------------------------------------------------------------------------- #
def laden(con, *, client=None) -> bool:
    """Die drei Modelle herunterladen (~32 MB), prüfen, ablegen — Fehler werden gemeldet."""
    dateien = {name: {"size": groesse, "sha256": sha} for name, (_p, sha, groesse) in MODELLE.items()}
    ok = beenara.laden_fest(con, quelle(), ordner(), dateien, lambda name: _BASIS + MODELLE[name][0],
                            client=client)
    if ok:
        schliessen()
    return ok


def laufzeit_installieren(con) -> bool:
    """Fehlende Pakete installieren. ``True`` = danach alles da."""
    import subprocess
    fehlt = laufzeit_fehlt()
    if not fehlt:
        return True
    befehl = beenara._installationsbefehl(PAKETE)
    if befehl is None:
        con.error(i18n.t("bn.rt.manual", pakete=" ".join(PAKETE)))
        return False
    con.bloom(i18n.t("ocr.rt.installing", pakete=", ".join(fehlt)), "📦")
    try:
        r = subprocess.run(befehl, capture_output=True, text=True, timeout=1800)
    except KeyboardInterrupt:
        con.raw("")
        con.info(i18n.t("ocr.interrupted"), "⏸️")
        return False
    except (OSError, subprocess.TimeoutExpired) as exc:
        con.error(i18n.t("bn.rt.failed", err=beenara._kurz(exc), cmd=" ".join(befehl)))
        return False
    importlib.invalidate_caches()
    if r.returncode != 0:
        letzte = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()
        con.error(i18n.t("bn.rt.failed", err=letzte[-1] if letzte else f"Code {r.returncode}",
                         cmd=" ".join(befehl)))
        return False
    if laufzeit_fehlt():
        con.info(i18n.t("bn.rt.restart"), "🔁")
        return False
    con.honey(i18n.t("ocr.rt.done"), "✅")
    return True


def einrichten(con, *, client=None) -> bool:
    """Modelle und Laufzeit — das ist ``ocr laden`` und der Knopf in der Werkstatt."""
    return laden(con, client=client) and laufzeit_installieren(con)


def bericht(cfg) -> list[tuple[str, str, str]]:
    """Der Stand als Zeilen ``(art, emoji, text)`` — wie :func:`pollysort.beenara.bericht`."""
    s = stand()
    zeilen: list[tuple[str, str, str]] = []
    if s.vollstaendig:
        zeilen.append(("honey", "✅", i18n.t("ocr.status.ok", version=s.version, mb=s.mb, path=s.pfad)))
    elif s.angefangen:
        zeilen.append(("ask", "❓", i18n.t("ocr.status.partial")))
    else:
        zeilen.append(("info", "⬇️", i18n.t("ocr.status.none", mb=UNGEFAEHR_MB)))
    grund = warum_nicht(cfg)
    if grund is None:
        zeilen.append(("honey", "⚡", i18n.t("ocr.active.ja")))
    elif grund == "laufzeit":
        zeilen.append(("ask", "❓", i18n.t("ocr.active.laufzeit", pakete=", ".join(laufzeit_fehlt()))))
    elif grund == "version":
        zeilen.append(("ask", "❓", i18n.t("ocr.active.version", have=s.version, need=VERSION)))
    elif grund == "aus":
        zeilen.append(("info", "💤", i18n.t("ocr.active.aus")))
    if _FEHLER:
        zeilen.append(("ask", "❓", i18n.t("ocr.err.read", err=_FEHLER)))
    return zeilen


# --------------------------------------------------------------------------- #
#  Lesen
# --------------------------------------------------------------------------- #
_ENGINE = None
_SPERRE = threading.Lock()
#: Gelesene Texte je Dateiinhalt (SHA-256): Vorschau, Anwenden, BeeNara und Nacherfassung lesen
#: dieselbe Datei — die OCR soll sie nur einmal lesen.
_TEXTE: OrderedDict[str, str | None] = OrderedDict()
_TEXTE_MAX = 256


#: Der letzte Fehler beim Lesen — :func:`text` wirft nie, der Stand (:func:`bericht`) zeigt ihn.
_FEHLER: str | None = None


def oeffnen():
    """Die Engine öffnen — einmal je Prozess (beim ersten Mal mit dem Import von RapidOCR und OpenCV
    einige Sekunden)."""
    global _ENGINE
    if _ENGINE is None:
        from rapidocr import RapidOCR
        from rapidocr.utils.typings import ModelType, OCRVersion
        d = ordner()
        enums = {k: (OCRVersion(v) if k.endswith("ocr_version") else ModelType(v))
                 for k, v in _EINSTELLUNGEN.items()}
        params = {"Global.log_level": "error", **enums,
                  "Det.model_path": str(d / "det.onnx"), "Cls.model_path": str(d / "cls.onnx"),
                  "Rec.model_path": str(d / "rec.onnx"),
                  "EngineConfig.onnxruntime.intra_op_num_threads": beenara.threads()}
        _ENGINE = RapidOCR(params=params)
    return _ENGINE


def schliessen() -> None:
    global _ENGINE, _FEHLER
    with _SPERRE:
        _ENGINE = None
        _FEHLER = None
        _TEXTE.clear()


def ist_bild(path: Path, mime_type: str | None = None) -> bool:
    return path.suffix.lower() in BILD_SUFFIXE or (mime_type or "").startswith("image/")


def ist_pdf(path: Path, mime_type: str | None = None) -> bool:
    return path.suffix.lower() == ".pdf" or mime_type == "application/pdf"


def hat_textebene(path: Path) -> bool:
    """Hat das PDF auf den ersten Seiten eigenen Text? (Sonst ist es ein Scan.)"""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(path))
    try:
        n = 0
        for i in range(min(len(pdf), MAX_SEITEN)):
            seite = pdf[i]
            tp = seite.get_textpage()
            n += len("".join(tp.get_text_range().split()))
            tp.close()
            seite.close()
            if n >= TEXTEBENE_MIN:
                return True
        return False
    finally:
        pdf.close()


def ist_scan(path: Path, mime_type: str | None = None) -> bool:
    """Kommt der Text dieser Datei aus der OCR? Bilder immer, PDFs ohne Textebene."""
    if ist_bild(path, mime_type):
        return True
    if ist_pdf(path, mime_type):
        try:
            return not hat_textebene(path)
        except Exception:
            return False
    return False


def _seiten(path: Path, mime_type: str | None, n: int = MAX_SEITEN):
    """Die ersten ``n`` Seiten als RGB-Bilder (PIL)."""
    from PIL import Image, ImageOps
    if ist_pdf(path, mime_type):
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(path))
        try:
            out = []
            for i in range(min(len(pdf), n)):
                seite = pdf[i]
                out.append(seite.render(scale=DPI / 72).to_pil().convert("RGB"))
                seite.close()
            return out
        finally:
            pdf.close()
    out = []
    with Image.open(path) as im:
        for i in range(min(getattr(im, "n_frames", 1), n)):     # mehrseitige TIFFs
            im.seek(i)
            bild = ImageOps.exif_transpose(im).convert("RGB")    # Handyfotos liegen oft quer
            if max(bild.size) > MAX_KANTE:
                bild.thumbnail((MAX_KANTE, MAX_KANTE))
            out.append(bild)
    return out


def zeilen(boxen, texte) -> str:
    """Erkannte Textstücke zu Zeilen fügen: oben nach unten, in der Zeile links nach rechts.
    ``boxen``: je Stück vier Eckpunkte ``(x, y)``."""
    teile = []
    for box, txt in zip(boxen, texte):
        ys = [float(p[1]) for p in box]
        teile.append(((min(ys) + max(ys)) / 2, max(ys) - min(ys), min(float(p[0]) for p in box), txt))
    teile.sort(key=lambda t: (t[0], t[2]))
    out: list[str] = []
    akt: list[tuple[float, str]] = []
    y0 = h0 = 0.0
    for y, h, x, txt in teile:
        if akt and abs(y - y0) > 0.5 * max(h, h0):
            out.append(" ".join(t for _x, t in sorted(akt)))
            akt = []
        if not akt:
            y0, h0 = y, h
        akt.append((x, txt))
    if akt:
        out.append(" ".join(t for _x, t in sorted(akt)))
    return "\n".join(out)


def _lesen(bild) -> str:
    import numpy as np
    res = oeffnen()(np.asarray(bild))
    if res.boxes is None or res.txts is None:
        return ""
    return zeilen(res.boxes, res.txts)


def _schluessel(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def text(path: Path, mime_type: str | None = None) -> str | None:
    """Der per OCR gelesene Text der ersten :data:`MAX_SEITEN` Seiten — ``None``, wenn die OCR nicht
    bereit ist, die Datei kein Bild/PDF ist oder nichts Lesbares darauf steht. Wirft nie: eine
    kaputte Datei darf den Lauf nicht anhalten."""
    path = Path(path)
    if not (ist_bild(path, mime_type) or ist_pdf(path, mime_type)) or not bereit():
        return None
    schluessel = _schluessel(path)
    with _SPERRE:
        if schluessel is not None and schluessel in _TEXTE:
            _TEXTE.move_to_end(schluessel)
            return _TEXTE[schluessel]
    global _FEHLER
    try:
        seiten = _seiten(path, mime_type)
        # Eine Engine für alle Threads (Ultra Swarm): ONNX rechnet ohnehin mit mehreren Kernen.
        with _SPERRE:
            gelesen = "\n\n".join(t for t in (_lesen(s) for s in seiten) if t.strip())
    except Exception as exc:
        _FEHLER = f"{path.name}: {beenara._kurz(exc)}"
        gelesen = ""
    ergebnis = gelesen if len(gelesen.strip()) >= 3 else None
    if schluessel is not None:
        with _SPERRE:
            _TEXTE[schluessel] = ergebnis
            while len(_TEXTE) > _TEXTE_MAX:
                _TEXTE.popitem(last=False)
    return ergebnis


def seitenbild(path: Path, mime_type: str | None = None):
    """Die erste Seite als RGB-Bild für BeeNara Big (höchstens :data:`BILD_MAX_PIXEL` Pixel) —
    ``None``, wenn das nicht geht."""
    try:
        seiten = _seiten(Path(path), mime_type, n=1)
    except Exception:
        return None
    if not seiten:
        return None
    bild = seiten[0]
    w, h = bild.size
    if w * h > BILD_MAX_PIXEL:
        f = (BILD_MAX_PIXEL / (w * h)) ** 0.5
        bild = bild.resize((max(1, int(w * f)), max(1, int(h * f))))
    return bild
