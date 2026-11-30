"""Texterkennung (ocr.py) — laden, lesen, einbinden. Nie ins Netz, ohne RapidOCR in der CI.

Abgesichert ist: Die Modelle kommen nur mit passender Prüfsumme an ihren Platz; Bilder und PDFs ohne
Textebene bekommen ihren Text aus der OCR, alles andere nicht; eine Datei wird nur einmal gelesen;
BeeNara Big sieht das Seitenbild nur bei Scans und Fotos und nur, wenn es Bilder liest.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_beenara import Con

from pollysort import config, entscheidung, extractor, ocr
from pollysort.beenara_laufzeit import NONE, Decision
from pollysort.pipeline import _Behutsam

INHALT = {"det.onnx": b"det" * 100, "cls.onnx": b"cls" * 10, "rec.onnx": b"rec" * 200}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "POLLYSORT_HOME", tmp_path)
    monkeypatch.setattr(config, "load_config", lambda: config.AppConfig())
    monkeypatch.setattr(ocr, "MODELLE", {n: (f"x/{n}", hashlib.sha256(d).hexdigest(), len(d))
                                        for n, d in INHALT.items()})
    ocr.schliessen()
    yield tmp_path
    ocr.schliessen()


class Quelle:
    """ModelScope im Kleinen: liefert die Modelle unter ``…/resolve/<tag>/onnx/x/<name>``."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.kaputt: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        name = request.url.path.rsplit("/", 1)[-1]
        assert f"/resolve/{ocr.VERSION}/onnx/x/" in request.url.path
        data = INHALT[name]
        return httpx.Response(200, content=b"!" + data[1:] if name in self.kaputt else data)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


# --------------------------------------------------------------------------- #
#  Laden
# --------------------------------------------------------------------------- #
def test_ohne_modelle_liest_nichts(home):
    assert ocr.warum_nicht(config.AppConfig()) == "modell"
    assert ocr.text(home / "scan.png") is None


def test_ausgeschaltet(home):
    assert ocr.warum_nicht(config.AppConfig(ocr=False)) == "aus"


def test_laden_prueft_und_legt_ab(home):
    q = Quelle()
    con = Con()
    assert ocr.laden(con, client=q.client())
    d = home / "modelle" / "OCR"
    assert {p.name for p in d.iterdir()} == {*INHALT, "herkunft.json"}
    assert ocr.stand().passend
    assert len(q.requests) == 3
    # Ein zweites Mal geht nicht mehr ins Netz.
    assert ocr.laden(Con(), client=q.client())
    assert len(q.requests) == 3


def test_kaputte_datei_bekommt_nie_ihren_namen(home):
    q = Quelle()
    q.kaputt.add("rec.onnx")
    con = Con()
    assert not ocr.laden(con, client=q.client())
    d = home / "modelle" / "OCR"
    assert not (d / "rec.onnx").exists()
    assert not (d / "herkunft.json").exists()
    assert not ocr.stand().vollstaendig


# --------------------------------------------------------------------------- #
#  Lesen
# --------------------------------------------------------------------------- #
def test_zeilen_oben_nach_unten_links_nach_rechts():
    def box(x, y, w=50, h=20):
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    boxen = [box(300, 102), box(10, 100), box(10, 160), box(120, 98)]
    texte = ["EUR", "Rechnung", "Danke", "Nr. 4"]
    assert ocr.zeilen(boxen, texte) == "Rechnung Nr. 4 EUR\nDanke"


def test_text_liest_jede_datei_nur_einmal(home, monkeypatch, tmp_path):
    bild = tmp_path / "foto.jpg"
    bild.write_bytes(b"jpeg")
    gelesen = []
    monkeypatch.setattr(ocr, "bereit", lambda: True)
    monkeypatch.setattr(ocr, "_seiten", lambda p, m, n=3: ["seite1"])
    monkeypatch.setattr(ocr, "_lesen", lambda s: gelesen.append(s) or "RECHNUNG Nr. 7")
    assert ocr.text(bild) == "RECHNUNG Nr. 7"
    assert ocr.text(bild) == "RECHNUNG Nr. 7"
    assert gelesen == ["seite1"]


def test_text_wirft_nie(home, monkeypatch, tmp_path):
    bild = tmp_path / "kaputt.png"
    bild.write_bytes(b"kein png")
    monkeypatch.setattr(ocr, "bereit", lambda: True)

    def kaputt(*_a, **_k):
        raise OSError("cannot identify image file")
    monkeypatch.setattr(ocr, "_seiten", kaputt)
    assert ocr.text(bild) is None


def test_text_nur_fuer_bilder_und_pdfs(home, monkeypatch, tmp_path):
    monkeypatch.setattr(ocr, "bereit", lambda: True)
    monkeypatch.setattr(ocr, "_seiten", lambda *a, **k: pytest.fail("nicht lesen"))
    (tmp_path / "a.docx").write_bytes(b"x")
    assert ocr.text(tmp_path / "a.docx") is None


@pytest.fixture
def ocr_stub(monkeypatch):
    """Die OCR „liest“ jede Datei als festen Text und zählt mit."""
    aufrufe: list[str] = []

    def lesen(path, mime_type=None):
        aufrufe.append(Path(path).name)
        return "RECHNUNG Nr. R-4711\nRechnungsbetrag 106,98 EUR"
    monkeypatch.setattr(ocr, "text", lesen)
    return aufrufe


def test_volltext_liest_bilder_per_ocr(tmp_path, ocr_stub):
    bild = tmp_path / "beleg.jpg"
    bild.write_bytes(b"jpeg")
    assert "R-4711" in extractor.volltext(bild, "image/jpeg")
    assert ocr_stub == ["beleg.jpg"]


def test_volltext_liest_scan_pdfs_per_ocr(tmp_path, ocr_stub):
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=595, height=842)
    pdf = tmp_path / "scan.pdf"
    with pdf.open("wb") as fh:
        w.write(fh)
    assert "R-4711" in extractor.volltext(pdf, "application/pdf")
    assert ocr_stub == ["scan.pdf"]


def test_pdf_mit_textebene_braucht_keine_ocr(tmp_path, ocr_stub, monkeypatch):
    import pypdf

    class Leser:
        def __init__(self, _p):
            self.pages = [SimpleNamespace(extract_text=lambda: "KONTOAUSZUG Nr. 3 vom 01.11.2026")]
    monkeypatch.setattr(pypdf, "PdfReader", Leser)
    monkeypatch.setitem(__import__("sys").modules, "markitdown", None)   # wie in der CI: nicht da
    pdf = tmp_path / "text.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert extractor.volltext(pdf, "application/pdf").startswith("KONTOAUSZUG")
    assert ocr_stub == []


def test_textdateien_unberuehrt(tmp_path, ocr_stub):
    t = tmp_path / "brief.txt"
    t.write_text("Sehr geehrte Damen und Herren", encoding="utf-8")
    assert extractor.volltext(t, "text/plain").startswith("Sehr geehrte")
    assert ocr_stub == []


# --------------------------------------------------------------------------- #
#  BeeNara Big sieht das Seitenbild
# --------------------------------------------------------------------------- #
class Big:
    ordner_bereich = (3, 500)
    text_zeichen = 12_000

    def __init__(self, liest_bilder=True):
        self.liest_bilder = liest_bilder
        self.aufrufe: list[dict] = []

    def decide(self, text, kategorien, **kw):
        self.aufrufe.append(kw)
        return Decision(category=kategorien[0], confidence=0.99, ask=False,
                        distribution={**dict.fromkeys(kategorien, 0.0), kategorien[0]: 0.99, NONE: 0.01},
                        prediction_set=[kategorien[0]])


KATS = ["rechnungen", "vertraege", "steuer", "_unassigned"]


def test_seitenbild_nur_fuer_scans(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr, "seitenbild", lambda p, m=None: "BILD")
    foto = SimpleNamespace(path=tmp_path / "a.jpg", mime_type="image/jpeg")
    brief = SimpleNamespace(path=tmp_path / "a.txt", mime_type="text/plain")
    assert entscheidung.seitenbild_fuer(Big(), foto) == "BILD"
    assert entscheidung.seitenbild_fuer(Big(), brief) is None
    assert entscheidung.seitenbild_fuer(Big(liest_bilder=False), foto) is None
    assert entscheidung.seitenbild_fuer(SimpleNamespace(), foto) is None     # kleines BeeNara


def test_big_bekommt_das_bild(monkeypatch):
    big = Big()
    wahl = entscheidung.beenara_waehlen(big, "RECHNUNG", KATS, {}, bild=lambda: "BILD")
    assert wahl == ("rechnungen", 0.99)
    assert big.aufrufe == [{"language": "de", "rule": "risk", "images": ["BILD"]}]


def test_ohne_bild_wie_bisher():
    big = Big()
    entscheidung.beenara_waehlen(big, "RECHNUNG", KATS, {})
    assert "images" not in big.aufrufe[0]


def test_bild_erst_wenn_das_modell_rechnet():
    """Zu wenige Ordner: Big rechnet nicht — dann wird auch kein Seitenbild gerendert."""
    big = Big()
    big.ordner_bereich = (5, 500)
    wahl = entscheidung.beenara_waehlen(big, "RECHNUNG", KATS, {},
                                        bild=lambda: pytest.fail("nicht rendern"))
    assert wahl is None and big.aufrufe == []


@pytest.mark.parametrize(("bee", "erwartet"), [
    (SimpleNamespace(image_processor=object(), device="cuda"), True),
    (SimpleNamespace(image_processor=object(), device="cuda:0"), True),
    (SimpleNamespace(image_processor=object(), device="cpu"), False),     # Minuten je Bild
    (SimpleNamespace(image_processor=None, device="cuda"), False),
    (SimpleNamespace(), False),                                           # kleines BeeNara
])
def test_bilder_nur_auf_der_grafikkarte(bee, erwartet):
    assert _Behutsam(bee, Con()).liest_bilder is erwartet
