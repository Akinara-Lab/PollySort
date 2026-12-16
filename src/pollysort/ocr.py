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
import json
import os
import shutil
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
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
#: Ab dieser Zuversicht (RapidOCR-Score, 0–1) zählt eine Zeile zum Text. RapidOCR liefert hier alle
#: Zeilen (``Global.text_score`` 0) — so sieht die Lesegüte auch, was es selbst verworfen hätte; 0,5 ist
#: RapidOCRs eigene Grenze, der Text bleibt also derselbe wie vorher. Gemessen am 2026-12-09: Eine
#: höhere Grenze (0,6–0,8) senkt die Zeichenfehler nicht und ändert nichts an den Entscheidungen von
#: BeeNara und Big, auch nicht auf verschlechterten Fotos.
ZEILE_MIN = 0.5
#: Unterordner von ``.honig``, in dem die Ergebnisse je Dateiinhalt liegen (nur lokal, nie hochgeladen).
CACHE_ORDNER = "ocr"
#: Was ein gespeichertes Ergebnis gültig macht — ändert sich etwas davon, wird neu gelesen.
FASSUNG = {"format": 1, "version": VERSION, "dpi": DPI, "seiten": MAX_SEITEN, "kante": MAX_KANTE}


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
@dataclass(frozen=True)
class Zeile:
    """Ein Textstück, wie RapidOCR es findet — meist eine Zeile, bei Spalten auch ein Zeilenteil."""

    text: str
    #: Seite, 0 = die erste.
    seite: int
    #: ``(x0, y0, x1, y1)`` in Pixeln des gelesenen Seitenbilds, achsenparallel — genau RapidOCRs Werte,
    #: ungerundet: Das Fügen zu Zeilen (:func:`zeilen`) hängt an Gleichständen auf den halben Pixel.
    rahmen: tuple[float, float, float, float]
    #: Schrifthöhe in Pixeln — Mittel der beiden senkrechten Kanten, damit eine schiefe Seite sie nicht
    #: aufbläht (anders als ``y1 - y0``).
    schrift: float
    #: Zuversicht von RapidOCR (0–1).
    konfidenz: float
    #: ``(breite, hoehe)`` der Seite in Pixeln.
    seitengroesse: tuple[int, int]

    @property
    def box(self) -> tuple[float, float, float, float]:
        """Der Rahmen als Anteil an Breite und Höhe der Seite (0–1)."""
        w, h = self.seitengroesse
        x0, y0, x1, y1 = self.rahmen
        return (x0 / w, y0 / h, x1 / w, y1 / h)

    @property
    def hoehe(self) -> float:
        """Die Zeilenhöhe als Anteil an der Seitenhöhe."""
        return self.schrift / self.seitengroesse[1]


@dataclass
class Ergebnis:
    """Was die OCR von einer Datei gelesen hat — mehr als der Text: wo jede Zeile steht, wie groß sie
    ist und wie sicher sie gelesen wurde. Lässt sich als JSON ablegen (:meth:`als_dict`)."""

    #: ``(breite, hoehe)`` in Pixeln je gelesener Seite.
    seiten: list[tuple[int, int]] = field(default_factory=list)
    zeilen: list[Zeile] = field(default_factory=list)

    def gueltige(self) -> list[Zeile]:
        """Die Zeilen, die zum Text zählen (ab :data:`ZEILE_MIN`)."""
        return [z for z in self.zeilen if z.konfidenz >= ZEILE_MIN]

    def text(self) -> str | None:
        """Der Text wie bisher: je Seite :func:`zeilen`, Seiten durch Leerzeilen getrennt; ``None``
        unter drei Zeichen."""
        teile = []
        for i in range(len(self.seiten)):
            auf_seite = [z for z in self.gueltige() if z.seite == i]
            t = zeilen([[(x0, y0), (x1, y0), (x1, y1), (x0, y1)] for x0, y0, x1, y1 in
                        (z.rahmen for z in auf_seite)], [z.text for z in auf_seite])
            if t.strip():
                teile.append(t)
        gelesen = "\n\n".join(teile)
        return gelesen if len(gelesen.strip()) >= 3 else None

    @property
    def guete(self) -> float | None:
        """Lesegüte des Dokuments: die mittlere Zuversicht je Zeichen über ALLE gefundenen Zeilen, auch
        die verworfenen. ``None``: nichts gefunden."""
        n = sum(len(z.text) for z in self.zeilen)
        if not n:
            return None
        return sum(len(z.text) * z.konfidenz for z in self.zeilen) / n

    def als_dict(self) -> dict:
        return {"fassung": FASSUNG, "seiten": [list(s) for s in self.seiten],
                "zeilen": [[z.text, z.seite, list(z.rahmen), z.schrift, z.konfidenz] for z in self.zeilen]}

    @classmethod
    def aus_dict(cls, d: dict) -> Ergebnis:
        seiten = [(int(w), int(h)) for w, h in d["seiten"]]
        return cls(seiten, [Zeile(t, int(s), tuple(float(v) for v in r), float(h), float(k), seiten[int(s)])
                            for t, s, r, h, k in d["zeilen"]])


_ENGINE = None
_SPERRE = threading.Lock()
#: Gelesenes je Dateiinhalt (SHA-256): Vorschau, Anwenden, BeeNara und Nacherfassung lesen dieselbe
#: Datei — die OCR soll sie nur einmal lesen. Dazu liegt jedes Ergebnis im Projekt (:func:`_cache_datei`),
#: damit es auch einen Neustart übersteht.
_ERGEBNISSE: OrderedDict[str, Ergebnis | None] = OrderedDict()
_ERGEBNISSE_MAX = 256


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
        # text_score 0: alle Zeilen zurück, auch die unsicheren — ZEILE_MIN filtert selbst.
        params = {"Global.log_level": "error", "Global.text_score": 0.0, **enums,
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
        _ERGEBNISSE.clear()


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


def _lesen(bild, seite: int = 0) -> list[Zeile]:
    """Eine Seite lesen — die Werte genau so, wie RapidOCR sie liefert: Ein frisch gelesenes Ergebnis
    ist dasselbe, das später aus dem Cache kommt, und gibt denselben Text wie vor dem Ergebnis-Objekt."""
    import numpy as np
    feld = np.asarray(bild)
    res = oeffnen()(feld)
    if res.boxes is None or res.txts is None:
        return []
    groesse = (int(feld.shape[1]), int(feld.shape[0]))
    out = []
    for box, txt, score in zip(res.boxes, res.txts, res.scores):
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = [(float(p[0]), float(p[1])) for p in box]
        schrift = (((dx - ax) ** 2 + (dy - ay) ** 2) ** 0.5 + ((cx - bx) ** 2 + (cy - by) ** 2) ** 0.5) / 2
        out.append(Zeile(str(txt), seite, (min(ax, bx, cx, dx), min(ay, by, cy, dy), max(ax, bx, cx, dx),
                                           max(ay, by, cy, dy)), round(schrift, 2), float(score), groesse))
    return out


def _schluessel(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def _projekt_von(path: Path) -> Path | None:
    """Das Projekt, in dem die Datei liegt (der nächste Ordner darüber mit ``.honig/hive.toml``)."""
    for d in path.resolve().parents:
        if config.is_setup(d):
            return d
    return None


def _cache_datei(path: Path, schluessel: str) -> Path | None:
    """Wo das Ergebnis im Projekt liegt — neben den anderen Speichern in ``.honig``. ``None`` außerhalb
    eines Projekts (dann nur im Speicher)."""
    try:
        projekt = _projekt_von(path)
    except OSError:
        return None
    return config.honig(projekt) / CACHE_ORDNER / f"{schluessel}.json" if projekt else None


def _cache_lesen(datei: Path | None) -> Ergebnis | None:
    if datei is None:
        return None
    try:
        d = json.loads(datei.read_text(encoding="utf-8"))
        return Ergebnis.aus_dict(d) if d.get("fassung") == FASSUNG else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _cache_schreiben(datei: Path | None, ergebnis: Ergebnis) -> None:
    """Atomar ablegen; geht das nicht (schreibgeschützt, voll), bleibt es beim Speicher."""
    if datei is None:
        return
    tmp = datei.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        datei.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(ergebnis.als_dict(), ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        os.replace(tmp, datei)
    except OSError:
        tmp.unlink(missing_ok=True)


def _merken(schluessel: str, ergebnis: Ergebnis | None) -> None:
    with _SPERRE:
        _ERGEBNISSE[schluessel] = ergebnis
        _ERGEBNISSE.move_to_end(schluessel)
        while len(_ERGEBNISSE) > _ERGEBNISSE_MAX:
            _ERGEBNISSE.popitem(last=False)


def lesen(path: Path, mime_type: str | None = None) -> Ergebnis | None:
    """Die ersten :data:`MAX_SEITEN` Seiten per OCR lesen — mit Lage, Höhe und Zuversicht jeder Zeile.
    ``None``, wenn die OCR nicht bereit ist, die Datei kein Bild/PDF ist oder das Lesen scheitert.
    Jede Datei wird nur einmal gelesen: erst der Speicher, dann der Cache im Projekt. Wirft nie: eine
    kaputte Datei darf den Lauf nicht anhalten."""
    path = Path(path)
    if not (ist_bild(path, mime_type) or ist_pdf(path, mime_type)) or not bereit():
        return None
    schluessel = _schluessel(path)
    if schluessel is not None:
        with _SPERRE:
            if schluessel in _ERGEBNISSE:
                _ERGEBNISSE.move_to_end(schluessel)
                return _ERGEBNISSE[schluessel]
        datei = _cache_datei(path, schluessel)
        ergebnis = _cache_lesen(datei)
        if ergebnis is not None:
            _merken(schluessel, ergebnis)
            return ergebnis
    global _FEHLER
    try:
        seiten = _seiten(path, mime_type)
        # Eine Engine für alle Threads (Ultra Swarm): ONNX rechnet ohnehin mit mehreren Kernen.
        with _SPERRE:
            ergebnis = Ergebnis([s.size for s in seiten],
                                [z for i, s in enumerate(seiten) for z in _lesen(s, i)])
    except Exception as exc:
        _FEHLER = f"{path.name}: {beenara._kurz(exc)}"
        ergebnis = None
    if schluessel is not None:
        _merken(schluessel, ergebnis)
        if ergebnis is not None:
            _cache_schreiben(_cache_datei(path, schluessel), ergebnis)
    return ergebnis


def text(path: Path, mime_type: str | None = None) -> str | None:
    """Der per OCR gelesene Text der ersten :data:`MAX_SEITEN` Seiten — ``None``, wenn die OCR nicht
    bereit ist, die Datei kein Bild/PDF ist oder nichts Lesbares darauf steht. Wirft nie."""
    ergebnis = lesen(path, mime_type)
    return ergebnis.text() if ergebnis is not None else None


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
