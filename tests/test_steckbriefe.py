"""Ordner-Steckbriefe (hf/V0.6-IDEEN.txt Abschnitt 7, P1) — BeeNara liest, was schon im Ordner liegt.

* Je Dokument merkt sich das Gedächtnis die ersten Stichwörter seines Textes (``HiveMind.stichworte``).
* Je Ordner werden daraus die häufigsten — nur aus belastbaren Einträgen, erst ab
  ``STECKBRIEF_MINDEST`` Dokumenten, nur Wörter aus genug seiner Dokumente, und nur solche, die nicht
  genauso in einem anderen Ordner stehen.
* BeeNara bekommt sie als ``descriptions`` („ordner — steckbrief“), Ordner ohne Steckbrief wie bisher.
"""

from __future__ import annotations

from test_beenara_sortieren import CATS, RECHNUNG, FakeBee, _ctx, _datei

from pollysort import entscheidung
from pollysort.entscheidung import STECKBRIEF_MINDEST, Schnappschuss, Vorab, steckbriefe
from pollysort.hive_mind.memory import BESTAETIGT, SICHER, UNSICHER, HiveMind
from pollysort.llm.client import OfflineClient
from pollysort.models import BeeAnalysis, Status
from pollysort.pipeline import run_cycle


class LeseBee(FakeBee):
    """Wie FakeBee, merkt sich aber die Steckbriefe, die es zu lesen bekam."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.beschreibungen: list[dict | None] = []

    def decide(self, text, kategorien, *, language="de", **kw):
        self.beschreibungen.append(kw.get("descriptions"))
        return super().decide(text, kategorien, language=language, **kw)


def _dok(kat, worte, herkunft=SICHER):
    return (kat, herkunft, worte)


# --------------------------------------------------------------------------- #
#  Stichwörter und Steckbrief
# --------------------------------------------------------------------------- #
def test_stichworte_sind_die_ersten_langen_woerter():
    assert entscheidung.stichworte("RECHNUNG Nr. 7 der Stadtwerke Musterstadt, Betrag 12 EUR, Rechnung") == [
        "rechnung", "stadtwerke", "musterstadt", "betrag"]
    assert entscheidung.stichworte("") == []


def test_steckbrief_aus_den_haeufigsten_woertern():
    eintraege = [_dok("rechnungen", ["rechnung", "akinara", "telekom"]),
                 _dok("rechnungen", ["rechnung", "akinara", "hetzner"]),
                 _dok("rechnungen", ["invoice", "akinara", "hetzner"])]
    assert steckbriefe(eintraege, ["rechnungen", "steuer"]) == {"rechnungen": "akinara, rechnung, hetzner"}


def test_steckbrief_erst_ab_mindestzahl():
    eintraege = [_dok("rechnungen", ["rechnung", "akinara"])] * (STECKBRIEF_MINDEST - 1)
    assert steckbriefe(eintraege, ["rechnungen"]) == {}


def test_nur_belastbare_dokumente_zaehlen():
    eintraege = [_dok("rechnungen", ["rechnung"], UNSICHER)] * 5
    eintraege += [_dok("rechnungen", ["rechnung"], BESTAETIGT)]
    assert steckbriefe(eintraege, ["rechnungen"]) == {}
    eintraege += [_dok("rechnungen", ["rechnung"], SICHER)] * 2
    assert steckbriefe(eintraege, ["rechnungen"]) == {"rechnungen": "rechnung"}


def test_woerter_aus_nur_einem_dokument_beschreiben_den_ordner_nicht():
    eintraege = [_dok("rechnungen", [w]) for w in ("telekom", "hetzner", "vodafone")]
    assert steckbriefe(eintraege, ["rechnungen"]) == {}


def test_nur_woerter_aus_genug_dokumenten_des_ordners():
    eintraege = [_dok("rechnungen", ["rechnung", "telekom"])] * 2 + [_dok("rechnungen", ["rechnung"])] * 8
    assert steckbriefe(eintraege, ["rechnungen"]) == {"rechnungen": "rechnung"}       # telekom: 2 von 10
    eintraege += [_dok("rechnungen", ["telekom"])] * 2                                  # 4 von 12
    assert steckbriefe(eintraege, ["rechnungen"]) == {"rechnungen": "rechnung, telekom"}


def test_was_auch_anderswo_steht_unterscheidet_nicht():
    eintraege = [_dok("rechnungen", ["akinara", "rechnung"])] * 3
    eintraege += [_dok("versicherungen", ["akinara", "police"])] * 3
    assert steckbriefe(eintraege, ["rechnungen", "versicherungen"]) == {
        "rechnungen": "rechnung", "versicherungen": "police"}
    # auch wenn der andere Ordner gerade nicht zur Wahl steht
    assert steckbriefe(eintraege, ["rechnungen"]) == {"rechnungen": "rechnung"}
    # zu wenig Dokumente dort: kein Vergleich, der Name bleibt
    assert steckbriefe(eintraege[:5], ["rechnungen"]) == {"rechnungen": "akinara, rechnung"}


def test_hoechstens_sechs_woerter_und_ohne_stichworte_zaehlt_nicht():
    worte = ["eins", "zwei", "drei", "vier", "fuenf", "sechs", "sieben"]
    eintraege = [_dok("rechnungen", worte)] * 3 + [_dok("rechnungen", None)] * 10
    assert steckbriefe(eintraege, ["rechnungen"]) == {"rechnungen": "eins, zwei, drei, vier, fuenf, sechs"}


def test_ordnername_wie_in_der_taxonomie():
    eintraege = [_dok("rechnungen", ["rechnung", "akinara"])] * 3
    assert steckbriefe(eintraege, ["Rechnungen"]) == {"Rechnungen": "rechnung, akinara"}


def test_schnappschuss_waechst_mit():
    s = Schnappschuss([(f"r{i}", "rechnungen", [1.0, 0.0], SICHER) for i in range(2)],
                      {"r0": ["rechnung", "akinara"], "r1": ["rechnung", "akinara"]})
    assert s.steckbriefe(CATS) == {}
    s.merken("r2", "rechnungen", [1.0, 0.0], SICHER)
    s.worte_merken("r2", ["rechnung", "akinara"])
    assert s.steckbriefe(CATS) == {"rechnungen": "rechnung, akinara"}


def test_ohne_schnappschuss_keine_steckbriefe():
    assert entscheidung.steckbriefe_aus(object(), CATS) == {}


# --------------------------------------------------------------------------- #
#  BeeNara bekommt sie
# --------------------------------------------------------------------------- #
def test_beenara_liest_die_steckbriefe_der_angebotenen_ordner():
    bee = LeseBee()
    entscheidung.beenara_waehlen(bee, RECHNUNG, CATS, {},
                                 steckbriefe={"rechnungen": "rechnung, akinara", "steuer": "finanzamt"})
    assert bee.beschreibungen == [{"rechnungen": "rechnung, akinara"}]


def test_ohne_steckbriefe_wie_bisher():
    bee = LeseBee()
    entscheidung.beenara_waehlen(bee, RECHNUNG, CATS, {}, steckbriefe={})
    entscheidung.beenara_waehlen(bee, RECHNUNG, CATS, {})
    assert bee.beschreibungen == [None, None]


def test_vorab_cache_behaelt_die_stichworte():
    v = Vorab(BeeAnalysis(title="t", kategorie="rechnungen"), Status.INDEXED, None, None,
              stichworte=["rechnung"])
    assert Vorab.aus_cache(v.als_cache()).stichworte == ["rechnung"]
    alt = {k: w for k, w in v.als_cache().items() if k != "stichworte"}      # Cache von vorher
    assert Vorab.aus_cache(alt).stichworte is None


# --------------------------------------------------------------------------- #
#  Das Gedächtnis hält sie
# --------------------------------------------------------------------------- #
def test_gedaechtnis_merkt_ersetzt_vergisst(tmp_path):
    m = HiveMind(tmp_path)
    m.stichworte_merken("a", ["rechnung", "akinara"])
    m.stichworte_merken("a", ["rechnung", "hetzner"])
    m.stichworte_merken("b", ["müller"])
    assert m.stichworte() == {"a": ["rechnung", "hetzner"], "b": ["müller"]}
    m.remember("a", "rechnungen", [1.0, 0.0], "m")
    m.reset()                                    # Neuaufbau: Vektoren weg, Stichwörter bleiben
    assert set(m.stichworte()) == {"a", "b"}
    m.forget("a")
    assert m.stichworte() == {"b": ["müller"]}
    assert HiveMind(tmp_path).stichworte() == {"b": ["müller"]}


# --------------------------------------------------------------------------- #
#  Im Sortierlauf (Sparmodus)
# --------------------------------------------------------------------------- #
def test_sparmodus_baut_steckbriefe_und_beenara_liest_sie(tmp_path):
    hive = tmp_path / "hive"
    bee = LeseBee()
    ctx = _ctx(hive, OfflineClient(CATS), bee=bee)
    for i in range(STECKBRIEF_MINDEST):
        _datei(hive, f"r{i}.txt", RECHNUNG.format(i=i))
    s = run_cycle(ctx, mode="move")
    assert s.assigned == STECKBRIEF_MINDEST
    assert bee.beschreibungen == [None] * STECKBRIEF_MINDEST    # vorher lag noch nichts im Ordner

    bee2 = LeseBee()                              # neuer Prozess: aus der Datenbank
    ctx2 = _ctx(hive, OfflineClient(CATS), bee=bee2)
    _datei(hive, "neu.txt", RECHNUNG.format(i=99))
    run_cycle(ctx2, mode="move")
    assert bee2.beschreibungen == [{"rechnungen": "rechnung, stadtwerke, musterstadt, betrag, zahlbar"}]
