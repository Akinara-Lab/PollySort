"""BeeNara im eigenen Prozess (beenara_dienst.py) — mit einem Ersatz-Diener, ohne ONNX.

Der Ersatz-Diener ist ein echter zweiter Python-Prozess mit demselben Protokoll; nur das Modell ist
ein Doppelgänger. So prüfen die Tests Start, Warten, parallele Aufträge, Fehler, Absturz und Ende
genau so, wie sie in der App laufen.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from pollysort import beenara, beenara_dienst, pipeline
from pollysort.beenara_dienst import FernesBeeNara

PAKET = str(Path(beenara_dienst.__file__).resolve().parent.parent)

# Der Doppelgänger: wählt den ersten Ordner, auf Englisch den letzten; „fehler" wirft, „absturz"
# beendet den Prozess hart, „langsam" braucht 0,3 s. Vor dem Bereit-Melden wartet er LADEN s.
ERSATZ = r'''
import os, sys, time
sys.path.insert(0, sys.argv[1])
from pollysort.beenara_dienst import dienen
from pollysort.beenara_laufzeit import Decision

class Bee:
    text_zeichen = 4321
    cal = {"conformal": {"qhat": 0.25}, "risk": {"3-9": {"lambda": 0.9}}}

    def decide(self, text, categories, *, language="de", descriptions=None, rule="conformal"):
        if text == "fehler":
            raise ValueError("kaputt")
        if text == "absturz":
            os._exit(3)
        if text == "langsam":
            time.sleep(0.3)
        wahl = categories[-1] if language == "en" else categories[0]
        return Decision(category=wahl, confidence=0.9, ask=False,
                        distribution={c: 1 / len(categories) for c in categories},
                        prediction_set=[wahl, text[:20], rule, str(sorted(descriptions or {}))])

time.sleep(float(sys.argv[2]))
dienen(Bee(), os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb"))
'''


def _ersatz(laden: float = 0.0) -> list[str]:
    return [sys.executable, "-c", ERSATZ, PAKET, str(laden)]


@pytest.fixture
def fern():
    offen: list[FernesBeeNara] = []

    def bauen(laden: float = 0.0) -> FernesBeeNara:
        f = FernesBeeNara("egal", threads=1, befehl_=_ersatz(laden))
        offen.append(f)
        return f

    yield bauen
    for f in offen:
        f.beenden()


def test_entscheidet_wie_beenara_und_reicht_alles_durch(fern):
    bee = fern().warten(30)
    d = bee.decide("Rechnung Nr. 4 — Größe ü\udcff", ["rechnungen", "vertraege", "sonstiges"],
                   language="de", descriptions={"rechnungen": "Belege"}, rule="risk")
    assert d.category == "rechnungen" and d.confidence == 0.9 and not d.ask
    assert d.distribution == {"rechnungen": 1 / 3, "vertraege": 1 / 3, "sonstiges": 1 / 3}
    assert d.prediction_set == ["rechnungen", "Rechnung Nr. 4 — Grö", "risk", "['rechnungen']"]
    assert bee.decide("x", ["a", "b", "c"], language="en").category == "c"
    # Was _Behutsam vom Modell übernimmt, kommt mit dem Bereit-Melden.
    assert bee.text_zeichen == 4321 and bee.cal["risk"]["3-9"]["lambda"] == 0.9
    assert bee.bereit and bee.lebt


def test_start_kehrt_sofort_zurueck_und_warten_wartet(fern):
    a = time.perf_counter()
    bee = fern(laden=1.0)
    assert time.perf_counter() - a < 0.5, "das Laden darf den Aufrufer nicht aufhalten"
    assert not bee.bereit and bee.lebt
    bee.warten(30)
    assert bee.bereit and time.perf_counter() - a >= 1.0


def test_hauptprozess_laeuft_weiter_waehrend_der_diener_laedt(fern):
    """Darum geht es: Während der Diener lädt, kommen andere Fäden hier ungehindert dran."""
    bee = fern(laden=1.0)
    luecken, ende = [], time.perf_counter() + 0.9

    def ticker():
        vorher = time.perf_counter()
        while time.perf_counter() < ende:
            time.sleep(0.005)
            jetzt = time.perf_counter()
            luecken.append(jetzt - vorher)
            vorher = jetzt

    t = threading.Thread(target=ticker)
    t.start()
    bee.warten(30)
    t.join()
    assert max(luecken) < 0.5          # im selben Prozess standen hier 1,5–3 s still


def test_parallele_auftraege_bekommen_ihre_eigene_antwort(fern):
    bee = fern().warten(30)
    ergebnisse: dict[int, str] = {}

    def frage(i: int) -> None:
        ordner = [f"o{i}", "x", "y"]
        ergebnisse[i] = bee.decide("langsam" if i % 3 == 0 else f"text {i}", ordner).category

    faeden = [threading.Thread(target=frage, args=(i,)) for i in range(12)]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join()
    assert ergebnisse == {i: f"o{i}" for i in range(12)}


def test_fehler_im_modell_kommt_an_und_der_diener_lebt_weiter(fern):
    bee = fern().warten(30)
    with pytest.raises(RuntimeError, match="ValueError: kaputt"):
        bee.decide("fehler", ["a", "b", "c"])
    assert bee.decide("gut", ["a", "b", "c"]).category == "a"


def test_absturz_weckt_alle_und_jede_weitere_frage_scheitert_sofort(fern):
    bee = fern().warten(30)
    with pytest.raises(RuntimeError, match="beendet"):
        bee.decide("absturz", ["a", "b", "c"])
    assert not bee.lebt
    a = time.perf_counter()
    with pytest.raises(RuntimeError):
        bee.decide("gut", ["a", "b", "c"])
    assert time.perf_counter() - a < 1


def test_unserialisierbares_wirft_wie_decide_und_bricht_nichts(fern):
    bee = fern().warten(30)
    with pytest.raises(TypeError):
        bee.decide("bild", ["a", "b", "c"], images=[object()])
    assert bee.decide("gut", ["a", "b", "c"]).category == "a"


def test_laden_scheitert_mit_grund():
    """Der echte Diener: Fehlt die Laufzeit (CI) oder das Modell, kommt der Grund beim Warten an."""
    bee = FernesBeeNara(Path("gibt") / "es" / "nicht", threads=1)
    try:
        with pytest.raises(RuntimeError) as fehler:
            bee.warten(60)
        assert ": " in str(fehler.value), "Art und Grund, z. B. ModuleNotFoundError: … onnxruntime"
        assert not bee.lebt
    finally:
        bee.beenden()
    assert bee._p.poll() is not None


def test_beenden_beendet_den_prozess(fern):
    bee = fern().warten(30)
    bee.beenden()
    assert bee._p.poll() is not None and not bee.lebt
    with pytest.raises(RuntimeError, match="geschlossen"):
        bee.decide("gut", ["a", "b", "c"])


def test_beenden_waehrend_des_ladens(fern):
    bee = fern(laden=30)
    a = time.perf_counter()
    bee.beenden(frist=0.5)
    assert bee._p.poll() is not None and time.perf_counter() - a < 5
    with pytest.raises(RuntimeError):
        bee.warten(1)


# --------------------------------------------------------------------------- #
#  beenara.oeffnen / vorstarten / schliessen
# --------------------------------------------------------------------------- #
@pytest.fixture
def ersatz_diener(monkeypatch):
    """``beenara.oeffnen`` startet den Ersatz-Diener statt des echten."""
    gestartet: list[FernesBeeNara] = []
    echt = FernesBeeNara.__init__

    def init(self, pfad, *, threads, befehl_=None):
        echt(self, pfad, threads=threads, befehl_=befehl_ or _ersatz(0.2))
        gestartet.append(self)

    monkeypatch.setattr(FernesBeeNara, "__init__", init)
    monkeypatch.delenv(beenara.EIGENER_PROZESS, raising=False)
    yield gestartet
    beenara.schliessen()


def test_oeffnen_startet_einen_diener_und_merkt_ihn_sich(ersatz_diener):
    assert not beenara.ist_offen()
    bee = beenara.oeffnen()
    assert isinstance(bee, FernesBeeNara) and bee.bereit and beenara.ist_offen()
    assert beenara.oeffnen() is bee and len(ersatz_diener) == 1
    beenara.schliessen()
    assert bee._p.poll() is not None and not beenara.ist_offen()


def test_vorstarten_wartet_nicht_und_oeffnen_nimmt_denselben(ersatz_diener):
    assert beenara.vorstarten()
    assert not beenara.ist_offen(), "lädt noch"
    assert beenara.vorstarten() and len(ersatz_diener) == 1
    bee = beenara.oeffnen()
    assert bee is ersatz_diener[0] and beenara.ist_offen()


def test_abgestuerzter_diener_wird_beim_naechsten_oeffnen_ersetzt(ersatz_diener):
    bee = beenara.oeffnen()
    with pytest.raises(RuntimeError):
        bee.decide("absturz", ["a", "b", "c"])
    neu = beenara.oeffnen()
    assert neu is not bee and neu.decide("gut", ["a", "b", "c"]).category == "a"


def test_scheitert_das_laden_wirft_oeffnen_und_vergisst_ihn(monkeypatch):
    monkeypatch.delenv(beenara.EIGENER_PROZESS, raising=False)
    with pytest.raises(RuntimeError):
        beenara.oeffnen()                       # kein Modell im Test-Home
    assert not beenara.ist_offen()


class _HierBee:
    def __init__(self, pfad, *, threads):
        self.pfad = pfad


def test_abgeschaltet_laedt_wie_frueher_im_selben_prozess(monkeypatch):
    from pollysort import beenara_laufzeit
    monkeypatch.setenv(beenara.EIGENER_PROZESS, "aus")
    monkeypatch.setattr(beenara_laufzeit, "BeeNara", _HierBee)
    assert isinstance(beenara.oeffnen(), _HierBee)
    assert not beenara.vorstarten()


def test_ohne_startbaren_interpreter_im_selben_prozess(monkeypatch):
    from pollysort import beenara_laufzeit
    monkeypatch.delenv(beenara.EIGENER_PROZESS, raising=False)
    monkeypatch.setattr(beenara_laufzeit, "BeeNara", _HierBee)
    monkeypatch.setattr(beenara_dienst.sys, "executable", "")
    assert isinstance(beenara.oeffnen(), _HierBee)


# --------------------------------------------------------------------------- #
#  Vorstart: nur, wenn der Lauf das kleine BeeNara nähme
# --------------------------------------------------------------------------- #
class _Ctx:
    def __init__(self, client, n: int, modus: str = "auto"):
        from types import SimpleNamespace
        self.client = client
        self.cfg = SimpleNamespace(beenara_modell=modus, beenara=True)
        self.taxonomy = SimpleNamespace(categories=[f"o{i}" for i in range(n)] + ["_unassigned"])


@pytest.mark.parametrize("client_art, n, modus, erwartet", [
    ("offline", 5, "auto", True),       # Sparmodus, 3–9 Ordner → klein
    ("offline", 30, "auto", False),     # Big-Bereich
    ("offline", 5, "big", False),       # Big erzwungen
    ("cloud", 5, "auto", False),        # Modus Cloud: BeeNara entscheidet nicht mit
])
def test_vorstart_nur_fuer_das_kleine_beenara(monkeypatch, client_art, n, modus, erwartet):
    from pollysort import beenara_big
    from pollysort.llm.client import OfflineClient
    gestartet = []
    monkeypatch.setattr(beenara, "warum_nicht", lambda cfg: None)
    monkeypatch.setattr(beenara_big, "warum_nicht", lambda cfg: None)
    monkeypatch.setattr(beenara, "vorstarten", lambda: gestartet.append(1) or True)
    client = OfflineClient([]) if client_art == "offline" else object()
    assert pipeline.beenara_vorstarten(_Ctx(client, n, modus)) is erwartet
    assert gestartet == ([1] if erwartet else [])


def test_vorstart_ohne_bereites_modell_startet_nichts(monkeypatch):
    from pollysort.llm.client import OfflineClient
    monkeypatch.setattr(beenara, "vorstarten", lambda: pytest.fail("darf nicht starten"))
    assert not pipeline.beenara_vorstarten(_Ctx(OfflineClient([]), 5))   # kein Modell im Test-Home


def test_dienst_ohne_projekt_startet_keinen_faden():
    from pollysort.web.dienst import Dienst
    assert Dienst(None).beenara_vorstarten() is None


def test_dienst_fragt_mit_dem_kontext_des_projekts(tmp_path, monkeypatch):
    from pollysort import config
    from pollysort.config import HiveSeed
    from pollysort.web import dienst as dienst_modul
    hive = tmp_path / "buero"
    hive.mkdir()
    config.write_seed(hive, HiveSeed(name="Büro"))
    gefragt = []
    monkeypatch.setattr(dienst_modul, "beenara_vorstarten", lambda ctx: gefragt.append(ctx.hive))
    faden = dienst_modul.Dienst(hive).beenara_vorstarten()
    faden.join(30)
    assert gefragt == [hive.resolve()]


def test_fehler_beim_vorstart_stoert_den_start_nicht(tmp_path, monkeypatch):
    from pollysort import config
    from pollysort.config import HiveSeed
    from pollysort.web import dienst as dienst_modul
    hive = tmp_path / "buero"
    hive.mkdir()
    config.write_seed(hive, HiveSeed(name="Büro"))

    def boom(ctx):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(dienst_modul, "beenara_vorstarten", boom)
    faden = dienst_modul.Dienst(hive).beenara_vorstarten()
    faden.join(30)
    assert not faden.is_alive()
