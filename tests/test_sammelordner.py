"""Sammelordner (Niks Entscheidung E2, hf/V0.6-IDEEN.txt Abschnitt 10) — „keiner passt" mit „Sonstiges".

* Ohne Sammelordner bleibt „keiner passt" immer eine Rückfrage, wie bisher.
* Mit genau einem Sammelordner kommt das Dokument dorthin: selbst einsortiert nur mit derselben
  Risiko-Schwelle wie jeder andere Ordner, sonst als Vorschlag in der Rückfrage.
* Mehrere Sammelordner, ein widersprechendes Gedächtnis, Eingangskörbe wie „Scans" → wie bisher.
"""

from __future__ import annotations

import pytest
from test_beenara_sortieren import KUCHEN, RECHNUNG, FakeBee, _ctx, _datei, _zeile

from pollysort import entscheidung
from pollysort.assigner import CONFLICT
from pollysort.beenara_laufzeit import NONE, Decision
from pollysort.llm.client import OfflineClient
from pollysort.pipeline import _Behutsam, run_cycle

MIT = ["rechnungen", "spesen", "kontoauszuege", "sonstiges"]


class KeinerBee(FakeBee):
    """Sagt „keiner passt" mit ``p`` vorn; ``lam``: Risiko-Schwelle für 3–9 Ordner (``None``: keine)."""

    def __init__(self, p: float = 0.97, lam: float | None = 0.95, schluessel: str = "risk"):
        super().__init__()
        self.p = p
        self.cal = {schluessel: {"3-9": {"lambda": lam}} if lam is not None else {}}

    def decide(self, text, kategorien, *, language="de", **kw):
        self.calls.append((text, list(kategorien), language))
        rest = (1 - self.p) / len(kategorien)
        dist = {k: rest for k in kategorien} | {NONE: self.p}
        return Decision(None, self.p, True, dist, [NONE])


@pytest.mark.parametrize("namen,erwartet", [
    (["rechnungen", "Sonstiges"], "Sonstiges"),
    (["rechnungen", "99_Sonstiges"], "99_Sonstiges"),
    (["rechnungen", "Privat/Diverses"], "Privat/Diverses"),
    (["rechnungen", "misc"], "misc"),
    (["rechnungen", "scans", "downloads"], None),       # Eingangskörbe, keine Ablage
    (["rechnungen", "sonstiges", "privat/sonstiges"], None),  # zwei: unklar, welcher
    (["rechnungen", "sonstige_vertraege"], None),        # nur ein Wortanfang
])
def test_sammelordner_erkennen(namen, erwartet):
    assert entscheidung.sammelordner(namen) == erwartet


def test_ohne_sammelordner_bleibt_es_bei_der_rueckfrage():
    assert entscheidung.beenara_waehlen(KeinerBee(), KUCHEN, MIT[:3], {}) == ("_unassigned", 0.0)


def test_sicher_keiner_passt_geht_in_den_sammelordner():
    assert entscheidung.beenara_waehlen(KeinerBee(p=0.97), KUCHEN, MIT, {}) == ("sonstiges", 0.97)


def test_big_kalibrierung_heisst_risiko():
    bee = KeinerBee(p=0.97, schluessel="risiko")
    assert entscheidung.risiko_schwelle(bee, 4) == 0.95
    assert entscheidung.beenara_waehlen(bee, KUCHEN, MIT, {}) == ("sonstiges", 0.97)


def test_unter_der_schwelle_wird_sammelordner_vorschlag():
    kat, conf = entscheidung.beenara_waehlen(KeinerBee(p=0.9), KUCHEN, MIT, {})
    assert kat == "sonstiges" and conf == round(min(0.9, CONFLICT), 4)


def test_ohne_schwelle_nur_vorschlag():
    kat, conf = entscheidung.beenara_waehlen(KeinerBee(p=0.99, lam=None), KUCHEN, MIT, {})
    assert kat == "sonstiges" and conf <= CONFLICT


def test_gedaechtnis_bremst_auch_den_sammelordner():
    """Liegt ein sehr ähnliches Dokument schon unter „rechnungen", wird es eine Rückfrage."""
    kat, conf = entscheidung.beenara_waehlen(KeinerBee(p=0.97), KUCHEN, MIT, {"rechnungen": 0.9})
    assert kat == "sonstiges" and conf == CONFLICT


def test_zustimmung_mit_der_heuristik_beim_sammelordner():
    """Unsicher, aber die Heuristik sagt auch „sonstiges" → der bisherige Weg entscheidet."""
    assert entscheidung.beenara_waehlen(KeinerBee(p=0.9), KUCHEN, MIT, {}, zustimmung="sonstiges") is None


def test_ein_ordner_vorn_bleibt_unberuehrt():
    """Die Regel greift nur bei „keiner passt" vorn — eine sichere Wahl bleibt, wie sie ist."""
    assert entscheidung.beenara_waehlen(FakeBee(), RECHNUNG, MIT, {}) == ("rechnungen", 0.99)


def test_behutsam_reicht_die_kalibrierung_durch():
    from pollysort.console import BeeConsole
    bee = KeinerBee(p=0.97)
    assert _Behutsam(bee, BeeConsole(quiet=True)).cal is bee.cal
    assert entscheidung.risiko_schwelle(_Behutsam(bee, BeeConsole(quiet=True)), 4) == 0.95


def test_sparmodus_legt_ab_in_sonstiges(tmp_path):
    hive = tmp_path / "hive"
    ctx = _ctx(hive, OfflineClient(MIT), kats=MIT, bee=KeinerBee(p=0.97))
    _datei(hive, "kuchen.txt", KUCHEN)
    s = run_cycle(ctx, mode="move")
    assert (hive / "Sonstiges" / "kuchen.txt").exists()
    assert s.needs_review == 0 and s.quellen == {"beenara": 1}


def test_sparmodus_unsicher_fragt_mit_vorschlag_sonstiges(tmp_path):
    hive = tmp_path / "hive"
    ctx = _ctx(hive, OfflineClient(MIT), kats=MIT, bee=KeinerBee(p=0.8))
    _datei(hive, "kuchen.txt", KUCHEN)
    s = run_cycle(ctx, mode="move")
    assert s.needs_review == 1 and (hive / "kuchen.txt").exists()
    assert _zeile(ctx, "kuchen.txt")["kategorie"] == "sonstiges"
