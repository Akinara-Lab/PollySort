"""Texterkennung (ocr.py) — laden, lesen, einbinden. Nie ins Netz, ohne RapidOCR in der CI.

Abgesichert ist: Die Modelle kommen nur mit passender Prüfsumme an ihren Platz; Bilder und PDFs ohne
Textebene bekommen ihren Text aus der OCR, alles andere nicht; eine Datei wird nur einmal gelesen;
BeeNara Big sieht das Seitenbild nur bei Scans und Fotos und nur, wenn es Bilder liest.
"""

from __future__ import annotations

import hashlib
import json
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


class Seite(SimpleNamespace):
    """Ein Seitenbild im Kleinen: nur ``size`` wie bei PIL."""


def zeile(text, y=0.1, konfidenz=0.99, seite=0, x=0.1):
    """Eine Zeile auf einer Seite von 1000 × 1400 px; ``x``/``y`` als Anteil, 28 px hoch."""
    return ocr.Zeile(text, seite, (1000 * x, 1400 * y, 1000 * x + 300, 1400 * y + 28), 28.0, konfidenz,
                     (1000, 1400))


def test_text_liest_jede_datei_nur_einmal(home, monkeypatch, tmp_path):
    bild = tmp_path / "foto.jpg"
    bild.write_bytes(b"jpeg")
    gelesen = []
    monkeypatch.setattr(ocr, "bereit", lambda: True)
    monkeypatch.setattr(ocr, "_seiten", lambda p, m, n=3: [Seite(size=(1000, 1400))])
    monkeypatch.setattr(ocr, "_lesen", lambda s, i=0: gelesen.append(s) or [zeile("RECHNUNG Nr. 7")])
    assert ocr.text(bild) == "RECHNUNG Nr. 7"
    assert ocr.text(bild) == "RECHNUNG Nr. 7"
    assert len(gelesen) == 1


def test_lesen_bezieht_boxen_auf_die_seite(monkeypatch):
    np = pytest.importorskip("numpy")
    # Eine schiefe Zeile: links 100 px hoch, rechts auch — aber um 60 px versetzt.
    schief = [(100, 200), (900, 260), (900, 360), (100, 300)]
    gerade = [(100, 500), (500, 500), (500, 540), (100, 540)]
    res = SimpleNamespace(boxes=np.array([schief, gerade], dtype=np.float32), txts=("Kopf", "Fuß"),
                          scores=(0.87654, 0.3))
    monkeypatch.setattr(ocr, "oeffnen", lambda: lambda feld: res)
    z = ocr._lesen(np.zeros((1000, 1000, 3), dtype=np.uint8), seite=2)
    assert z[0] == ocr.Zeile("Kopf", 2, (100, 200, 900, 360), 100.0, 0.87654, (1000, 1000))  # nicht 160 px
    assert z[0].box == (0.1, 0.2, 0.9, 0.36) and z[0].hoehe == 0.1
    assert z[1].hoehe == 0.04 and z[1].konfidenz == 0.3
    # Die unsichere Zeile bleibt im Ergebnis (für die Lesegüte), zählt aber nicht zum Text.
    e = ocr.Ergebnis([(1000, 1000)] * 3, z)
    assert [x.text for x in e.gueltige()] == ["Kopf"]


@pytest.fixture
def projekt(home, monkeypatch, tmp_path):
    """Ein eingerichtetes Projekt; die OCR „liest“ jede Seite als zwei Zeilen und zählt mit."""
    hive = tmp_path / "stock"
    config.honig(hive).mkdir(parents=True)
    (config.honig(hive) / "hive.toml").write_text("", encoding="utf-8")
    gelesen: list[int] = []
    monkeypatch.setattr(ocr, "bereit", lambda: True)
    monkeypatch.setattr(ocr, "_seiten", lambda p, m, n=3: [Seite(size=(1000, 1400))] * 2)

    def lesen(_s, i=0):
        gelesen.append(i)
        return [zeile(f"Seite {i + 1}", 0.1, 0.98, i), zeile("Betrag 12,00 EUR", 0.2, 0.91, i)]
    monkeypatch.setattr(ocr, "_lesen", lesen)
    return SimpleNamespace(hive=hive, gelesen=gelesen)


def test_ergebnis_mit_lage_und_zuversicht(projekt):
    datei = projekt.hive / "scan.jpg"
    datei.write_bytes(b"jpeg")
    e = ocr.lesen(datei)
    assert e.seiten == [(1000, 1400), (1000, 1400)]
    assert [(z.text, z.seite, z.konfidenz) for z in e.zeilen] == [
        ("Seite 1", 0, 0.98), ("Betrag 12,00 EUR", 0, 0.91),
        ("Seite 2", 1, 0.98), ("Betrag 12,00 EUR", 1, 0.91)]
    assert e.zeilen[0].box == pytest.approx((0.1, 0.1, 0.4, 0.12)) and e.zeilen[0].hoehe == 0.02
    assert e.zeilen[0].rahmen == pytest.approx((100, 140, 400, 168))
    assert ocr.text(datei) == "Seite 1\nBetrag 12,00 EUR\n\nSeite 2\nBetrag 12,00 EUR"
    # Lesegüte: Zuversicht je Zeichen gemittelt.
    assert e.guete == pytest.approx((2 * 7 * 0.98 + 2 * 16 * 0.91) / (2 * 23))


def test_ergebnis_als_json_und_zurueck(projekt):
    datei = projekt.hive / "scan.jpg"
    datei.write_bytes(b"jpeg")
    e = ocr.lesen(datei)
    zurueck = ocr.Ergebnis.aus_dict(json.loads(json.dumps(e.als_dict())))
    assert zurueck == e and zurueck.text() == e.text()


def test_cache_im_projekt_ueberlebt_den_neustart(projekt):
    datei = projekt.hive / "eingang" / "scan.pdf"
    datei.parent.mkdir()
    datei.write_bytes(b"%PDF scan")
    text = ocr.text(datei)
    assert projekt.gelesen == [0, 1]
    sha = hashlib.sha256(b"%PDF scan").hexdigest()
    abgelegt = config.honig(projekt.hive) / "ocr" / f"{sha}.json"
    assert abgelegt.exists()
    assert not list(abgelegt.parent.glob("*.tmp"))
    ocr.schliessen()                          # wie ein Neustart: der Speicher ist leer
    assert ocr.text(datei) == text
    assert projekt.gelesen == [0, 1]          # nicht noch einmal gelesen
    # Dieselben Bytes unter anderem Namen: derselbe Eintrag.
    kopie = projekt.hive / "kopie.pdf"
    kopie.write_bytes(b"%PDF scan")
    assert ocr.text(kopie) == text and projekt.gelesen == [0, 1]


def test_cache_einer_anderen_fassung_gilt_nicht(projekt, monkeypatch):
    datei = projekt.hive / "scan.jpg"
    datei.write_bytes(b"jpeg")
    ocr.text(datei)
    ocr.schliessen()
    monkeypatch.setattr(ocr, "FASSUNG", {**ocr.FASSUNG, "dpi": 300})
    ocr.text(datei)
    assert projekt.gelesen == [0, 1, 0, 1]


def test_ausserhalb_eines_projekts_nur_im_speicher(projekt, tmp_path):
    draussen = tmp_path / "draussen"
    draussen.mkdir()
    datei = draussen / "scan.jpg"
    datei.write_bytes(b"jpeg")
    assert ocr.text(datei)
    assert not list(tmp_path.rglob(f"{ocr.CACHE_ORDNER}/*.json"))


def test_fehler_landen_nicht_im_cache(projekt, monkeypatch):
    datei = projekt.hive / "kaputt.jpg"
    datei.write_bytes(b"kein jpeg")

    def kaputt(*_a, **_k):
        raise OSError("cannot identify image file")
    monkeypatch.setattr(ocr, "_seiten", kaputt)
    assert ocr.text(datei) is None
    assert not (config.honig(projekt.hive) / "ocr").exists()


def test_kaputter_cache_wird_neu_gelesen(projekt):
    datei = projekt.hive / "scan.jpg"
    datei.write_bytes(b"jpeg")
    sha = hashlib.sha256(b"jpeg").hexdigest()
    abgelegt = config.honig(projekt.hive) / "ocr" / f"{sha}.json"
    abgelegt.parent.mkdir(parents=True)
    abgelegt.write_text("{kaputt", encoding="utf-8")
    assert ocr.text(datei) == "Seite 1\nBetrag 12,00 EUR\n\nSeite 2\nBetrag 12,00 EUR"
    assert projekt.gelesen == [0, 1]
    assert ocr.Ergebnis.aus_dict(json.loads(abgelegt.read_text(encoding="utf-8"))).zeilen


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
