"""Die Werkstatt steht sofort und lädt ihre Karten nach.

Gemessen am 2026-12-09 in einem Test-Flugbrett: Die Seite wartete auf eine gemeinsame Ansicht, beim
ersten Öffnen 1,7–1,9 s (davon 0,9–1,5 s ``nvidia-smi`` für die Big-Karte, 0,3 s der erste Blick in
den Tresor), bei jedem weiteren 0,13–0,18 s, weil dieselben Modellordner 32-mal gelesen wurden.
Jetzt zeichnet die Seite aus ``zustand`` und holt BeeNara, Big, Texterkennung und Zugänge einzeln
nach; kein Blick wartet auf ``nvidia-smi``, und jede Anfrage liest jeden Stand nur einmal.
"""

from __future__ import annotations

import http.client
import json
import re
import shutil
import threading
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path

import pytest

from pollysort import beenara, beenara_big, config, i18n, ocr
from pollysort.beenara import Quelle
from pollysort.web.dienst import Dienst
from pollysort.web.server import Flugbrett

STATIC = Path(__file__).resolve().parents[1] / "src" / "pollysort" / "web" / "static"
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
KARTEN = {"bn": "werkstatt_beenara", "bb": "werkstatt_big", "ocr": "werkstatt_ocr",
          "zg": "werkstatt_zugaenge"}


@pytest.fixture(autouse=True)
def _eigenes_zuhause(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(config, "POLLYSORT_HOME", home)
    monkeypatch.setattr(config, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config, "CREDENTIALS_PATH", home / "credentials")
    monkeypatch.setattr(config, "PROJECTS_PATH", home / "projects.txt")
    monkeypatch.setattr(beenara_big, "_GPU_FADEN", None)
    yield
    i18n.set_language("de")


def _buero(tmp_path: Path) -> Dienst:
    buero = tmp_path / "buero"
    buero.mkdir()
    (buero / "rechnung.txt").write_text("RECHNUNG Nr. 4711\nBetrag 119,00 EUR", encoding="utf-8")
    d = Dienst()
    d.einrichten(pfad=str(buero), name="Büro", modus="offline",
                 kategorien=["rechnungen", "spesen", "kontoauszuege"], wache="off")
    return d


def _hinlegen(d: Path, q: Quelle) -> None:
    """Ein vollständiger Download, wie ihn :func:`beenara.stand_in` sieht: Pflichtdateien mit den
    Größen aus ``herkunft.json``, auf dem Commit, den die Laufzeit erwartet."""
    for name in q.pflicht:
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(b"x")
    (d / beenara.HERKUNFT).write_text(json.dumps(
        {"revision": q.revision, "dateien": {name: {"size": 1} for name in q.pflicht}}), encoding="utf-8")


def _alle_hinlegen() -> None:
    _hinlegen(beenara.ordner(), beenara.quelle())
    _hinlegen(beenara_big.ordner(), beenara_big.quelle_big())
    _hinlegen(ocr.ordner(), ocr.quelle())


def _funktion(kopf: str) -> str:
    """Der Rumpf einer Funktion aus app.js (bis zur schließenden Klammer auf Einrückungsebene 2)."""
    rest = APP_JS[APP_JS.index(kopf):]
    return rest[:rest.index("\n  }\n")]


def _langsame_gpu(monkeypatch, frei: threading.Event, gefragt: list) -> None:
    """``nvidia-smi``, das erst antwortet, wenn ``frei`` gesetzt ist — wie das echte einmal je Prozess."""
    @lru_cache(maxsize=1)
    def gpus():
        gefragt.append(threading.current_thread().name)
        frei.wait(30)               # länger als jede Grenze unten: wer wartet, fällt auf
        return ({"name": "RTX Test", "mb": 16_000, "treiber": "591.44"},)
    monkeypatch.setattr(beenara_big, "gpus", gpus)


# --------------------------------------------------------------------------- #
#  Die Seite: sofort zeichnen, dann nachladen
# --------------------------------------------------------------------------- #
def test_seite_zeichnet_ohne_auf_den_server_zu_warten(tmp_path):
    seite = _funktion("async function seiteWerkstatt(")
    assert "await" not in seite, "die Werkstatt wartet auf nichts — sie zeichnet aus S.z und S.ws"
    assert "lesen(" not in seite
    assert "werkstattNachladen()" in seite and "ollamaNachladen" in seite
    # Was die Seite aus S.z nimmt, liefert 'zustand' — auch ohne Modelle, ohne Grafikkarte.
    z = _buero(tmp_path).zustand()
    assert set(re.findall(r"S\.z\.([a-z_]+)", seite)) <= set(z)
    assert z["modell"] == config.load_config().llm_model
    assert z["sorten"] and all(set(s) == {"kurz", "id"} for s in z["sorten"])
    assert {"modus", "wache", "nacherfassung"} <= set(z["projekt"])


def test_jede_karte_wird_nachgeladen_und_hat_bis_dahin_einen_platzhalter():
    lesen = dict(re.findall(r"(\w+): \(\) => lesen\('(\w+)'\)", _funktion("const WS_LESEN = {")))
    assert lesen == KARTEN
    ansichten = {n for n in dir(Dienst) if getattr(getattr(Dienst, n), "ansicht", None)}
    assert set(KARTEN.values()) <= ansichten and "werkstatt" not in ansichten
    # Ohne Stand (S.ws leer) zeichnet jede Karte „wird geprüft" statt zu warten.
    for kopf, leer in (("function bnTeil(", "if (!bn)"), ("function bbTeil(", "if (!bb)"),
                       ("function ocrKarte(", "if (!oc)"), ("function zugaengeKarte(", "!zg ?")):
        rumpf = _funktion(kopf)
        assert leer in rumpf, kopf
        assert "PRUEFT" in rumpf or "web.om.chip.checking" in rumpf, kopf
    nachladen = _funktion("function werkstattNachladen(")
    assert "gpu_geprueft" in nachladen and "setTimeout" in nachladen, "Big fragt nach, bis die GPU da ist"
    assert "nr !== wsFrage[k]" in nachladen, "eine ältere Antwort überschreibt nie eine jüngere"
    setzen = _funktion("function wsSetzen(")
    assert "aria-busy" in setzen and "#lauf" in setzen, "eine gesperrte Karte und der Fortschritt bleiben"
    assert "S.lauf" not in setzen, "während eines Sortierlaufs füllen sich die Karten trotzdem"
    assert "setAttribute('aria-busy', 'true')" in _funktion("function karteSperren(")


def test_die_karten_antworten_einzeln_ueber_http(tmp_path):
    d = _buero(tmp_path)
    httpd = Flugbrett(("127.0.0.1", 0), d, "tok")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def lesen(name):
        con = http.client.HTTPConnection("127.0.0.1", httpd.port, timeout=10)
        con.request("GET", f"/api/{name}", headers={"Host": f"127.0.0.1:{httpd.port}",
                                                     "X-Flugbrett-Token": "tok"})
        r = con.getresponse()
        daten = json.loads(r.read() or b"{}")
        con.close()
        return r.status, daten
    try:
        antworten = {k: lesen(name) for k, name in KARTEN.items()}
        assert {k: status for k, (status, _) in antworten.items()} == dict.fromkeys(KARTEN, 200)
        assert antworten["bn"][1]["grund"] == "modell" and antworten["bn"][1]["zeilen"]
        assert antworten["bb"][1]["gpu_geprueft"] is True and antworten["bb"][1]["gpu_grund"] == "keine"
        assert antworten["ocr"][1]["vorhanden"] is False
        assert set(antworten["zg"][1]) == {"schluessel", "flugrouten", "flugrouten_hinweis"}
        assert lesen("werkstatt")[0] == 404, "die eine langsame Ansicht gibt es nicht mehr"
    finally:
        httpd.shutdown()
        httpd.server_close()


# --------------------------------------------------------------------------- #
#  nvidia-smi: nie im Weg
# --------------------------------------------------------------------------- #
def test_kein_blick_wartet_auf_nvidia_smi(tmp_path, monkeypatch):
    frei, gefragt = threading.Event(), []
    _langsame_gpu(monkeypatch, frei, gefragt)
    d = _buero(tmp_path)
    try:
        t = time.perf_counter()
        bb = d.werkstatt_big()
        z = d.zustand()
        bn = d.werkstatt_beenara()
        assert time.perf_counter() - t < 10, "nvidia-smi hängt noch — niemand wartet darauf"
        assert bb["gpu_geprueft"] is False and bb["zeilen"] == [] and bb["modus"] == "auto"
        assert bb["vorhanden"] is False and z["beenara"]["grund"] == "modell" and bn["zeilen"]
        assert d.werkstatt_big()["gpu_geprueft"] is False
        assert gefragt == ["gpu-pruefen"], "eine Frage im Hintergrund, nicht eine je Blick"
    finally:
        frei.set()
    beenara_big._GPU_FADEN.join(5)
    bb = d.werkstatt_big()
    assert bb["gpu_geprueft"] is True and bb["gpu_grund"] is None
    assert any("RTX Test" in z["text"] for z in bb["zeilen"])
    assert gefragt == ["gpu-pruefen"]


def test_vorwaermen_fragt_die_grafikkarte_im_hintergrund(monkeypatch):
    frei, gefragt = threading.Event(), []
    _langsame_gpu(monkeypatch, frei, gefragt)
    t = time.perf_counter()
    Dienst().vorwaermen()
    assert time.perf_counter() - t < 10, "der Start wartet nicht"
    frei.set()
    beenara_big._GPU_FADEN.join(5)
    assert gefragt == ["gpu-pruefen"] and beenara_big.gpus_bekannt()
    Dienst().vorwaermen()
    assert gefragt == ["gpu-pruefen"], "einmal je Prozess"


# --------------------------------------------------------------------------- #
#  Jeder Stand einmal je Anfrage — und danach wieder frisch
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("big", ["gemergt", "bis_v06"])
def test_jede_anfrage_liest_jeden_ordner_nur_einmal(tmp_path, monkeypatch, big):
    """Gemessen vorher: 32 Stände und 14 Versionsabfragen je Öffnen. Big bis v0.6 (Adapter + basis/)
    prüft denselben Ordner gegen zwei Quellen — gezählt wird trotzdem nur einmal."""
    _hinlegen(beenara.ordner(), beenara.quelle())
    _hinlegen(ocr.ordner(), ocr.quelle())
    if big == "gemergt":
        _hinlegen(beenara_big.ordner(), beenara_big.quelle_big())
    else:
        _hinlegen(beenara_big.ordner(), Quelle(beenara_big.REPO, "alt", beenara_big.PFLICHT))
        _hinlegen(beenara_big.basis_ordner(), beenara_big.quelle_basis())
    gezaehlt, staende, geprueft, module = Counter(), Counter(), Counter(), Counter()
    echt_rglob, echt_stand = Path.rglob, beenara._stand_lesen
    echt_alt, echt_spec = beenara._zu_alt, beenara.importlib.util.find_spec
    monkeypatch.setattr(Path, "rglob", lambda p, *a, **k: gezaehlt.update([p.name]) or echt_rglob(p, *a, **k))
    monkeypatch.setattr(beenara, "_stand_lesen",
                        lambda d, q: staende.update([(d.name, q)]) or echt_stand(d, q))
    monkeypatch.setattr(beenara, "_zu_alt", lambda p: geprueft.update([p]) or echt_alt(p))
    monkeypatch.setattr(beenara.importlib.util, "find_spec",
                        lambda name, *a: module.update([name]) or echt_spec(name, *a))
    d = _buero(tmp_path)
    for ansicht in (d.werkstatt_beenara, d.werkstatt_big, d.werkstatt_ocr, d.zustand):
        for c in (gezaehlt, staende, geprueft, module):
            c.clear()
        ansicht()
        assert gezaehlt and max(gezaehlt.values()) == 1, (ansicht.__name__, gezaehlt)
        assert max(staende.values()) == 1, (ansicht.__name__, staende)
        assert max(geprueft.values(), default=1) == 1, (ansicht.__name__, geprueft)
        assert max(module.values(), default=1) == 1, (ansicht.__name__, module)
    for c in (gezaehlt, staende):
        c.clear()
    bb = d.werkstatt_big()
    quellen = [q for name, q in staende if name == "BeeNara-Big"]
    assert len(quellen) == (2 if big == "bis_v06" else 1) and gezaehlt["BeeNara-Big"] == 1
    assert bb["vorhanden"] and bb["passend"] is (big == "gemergt")
    gezaehlt.clear()
    d.werkstatt_beenara()
    d.werkstatt_beenara()
    assert set(gezaehlt.values()) == {2}, "der nächste Blick liest neu, nichts bleibt über die Anfrage"


def test_nach_entfernen_ist_der_naechste_blick_frisch(tmp_path):
    _alle_hinlegen()
    d = _buero(tmp_path)
    assert (d.werkstatt_beenara()["vorhanden"] and d.werkstatt_big()["vorhanden"]
            and d.werkstatt_ocr()["vorhanden"])
    assert d.beenara_entfernen()["ergebnis"]["vorhanden"] is False
    assert d.beenara_big_entfernen()["ergebnis"]["vorhanden"] is False
    assert d.ocr_entfernen()["ergebnis"]["vorhanden"] is False
    assert not (d.werkstatt_beenara()["vorhanden"] or d.werkstatt_big()["vorhanden"]
                or d.werkstatt_ocr()["vorhanden"])


def test_momentaufnahme_gilt_nur_im_block_und_im_eigenen_faden():
    _hinlegen(beenara.ordner(), beenara.quelle())
    with beenara.momentaufnahme():
        assert beenara.stand().vollstaendig
        shutil.rmtree(beenara.ordner())
        assert beenara.stand().vollstaendig, "im selben Blick: derselbe Stand"
        with beenara.momentaufnahme():
            assert beenara.stand().vollstaendig, "verschachtelt gilt der äußere Block"
        anderer: list[bool] = []
        faden = threading.Thread(target=lambda: anderer.append(beenara.stand().vollstaendig))
        faden.start()
        faden.join()
        assert anderer == [False], "ein anderer Faden (etwa ein Download) liest selbst"
    assert beenara.stand().vollstaendig is False
