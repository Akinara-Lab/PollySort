"""BeeNara Big ab v0.6.1 — EIN gemergtes Modell statt Adapter + Basismodell: Download ohne Qwen-Repo,
Update einer bestehenden Adapter-Installation, Aufräumen der alten Basis. Ohne torch und ohne Netz
(der Hub ist nachgebaut wie in test_beenara_big)."""

from __future__ import annotations

import pytest
from test_beenara import Con
from test_beenara_big import ADAPTER_REVISION, ZweiHubs

from pollysort import beenara_big, i18n, modell_update

NEU = "f" * 40


@pytest.fixture
def gpu(monkeypatch):
    karte = {"name": "RTX A6000", "mb": 49140, "treiber": "591.44"}
    monkeypatch.setattr(beenara_big, "gpus", lambda: (karte,))


def _adapter(monkeypatch) -> ZweiHubs:
    """Vorher: ein PollySort bis v0.6 (Adapter + basis/) und der Hub dazu."""
    monkeypatch.setattr(beenara_big, "GEMERGT", False)
    monkeypatch.setattr(beenara_big, "REVISION", ADAPTER_REVISION)
    return ZweiHubs()


def _gemergt(monkeypatch, hub: ZweiHubs) -> None:
    """Dieses PollySort ist auf ein gemergtes Big (neuer Commit) abgestimmt — und der Hub hat es."""
    monkeypatch.setattr(beenara_big, "GEMERGT", True)
    monkeypatch.setattr(beenara_big, "REVISION", NEU)
    hub.repos[(beenara_big.REPO, NEU)] = (*beenara_big.PFLICHT_GEMERGT, *beenara_big.BEILAGEN, "README.md",
                                          "beenara_big.py")


def test_gemergt_laedt_ohne_basismodell(gpu, monkeypatch):
    hub = ZweiHubs()
    _gemergt(monkeypatch, hub)
    with hub.client() as client:
        assert beenara_big.laden(Con(), client=client)
    s = beenara_big.stand()
    assert s.vollstaendig and s.passend and s.basis is None
    d = beenara_big.ordner()
    assert (d / "model.safetensors").is_file() and (d / "config.json").is_file()
    assert not (d / "basis").exists() and not (d / "lora.safetensors").exists()
    assert not any(beenara_big.BASIS_REPO in r.url.path for r in hub.requests), "Qwen-Repo nicht gefragt"
    assert not any(p.endswith(("README.md", "beenara_big.py")) for p in hub.geladen()), "kein Hub-Code"


def test_update_vom_adapter_holt_das_neue_und_raeumt_die_alte_basis_weg(gpu, monkeypatch):
    hub = _adapter(monkeypatch)
    with hub.client() as client:                           # ein Big bis v0.6: Adapter + basis/
        assert beenara_big.laden(Con(), client=client)
    d = beenara_big.ordner()
    assert (d / "lora.safetensors").is_file() and (d / "basis" / "config.json").is_file()

    _gemergt(monkeypatch, hub)                             # dann das PollySort-Update auf v0.6.1
    s = beenara_big.stand()
    assert s.vollstaendig and not s.passend, "geladen, aber veraltet — sonst käme das Update nie"
    assert modell_update.veraltet() == ["big"]
    vorher = len(hub.geladen())
    con = Con()
    with hub.client() as client:
        assert modell_update.aktualisieren(con, client=client) == {"big": True}
    s = beenara_big.stand()
    assert s.passend and s.basis is None
    assert (d / "model.safetensors").is_file()
    assert not (d / "basis").exists() and not (d / "lora.safetensors").exists()
    neu = [p.rsplit("/", 1)[-1] for p in hub.geladen()[vorher:]]
    assert "model.safetensors" in neu and "kopf.safetensors" not in neu, "Unverändertes nicht noch einmal"
    assert i18n.t("bb.alt.weg", mb=0).split("(")[0].strip() in con.text


def test_aufraeumen_nur_wenn_das_neue_passt(gpu, monkeypatch):
    hub = _adapter(monkeypatch)
    with hub.client() as client:
        assert beenara_big.laden(Con(), client=client)
    assert beenara_big.altes_weg() == 0, "ohne gemergtes Big wird nichts angefasst"
    _gemergt(monkeypatch, hub)
    assert beenara_big.altes_weg() == 0, "das neue ist noch nicht da"
    assert (beenara_big.ordner() / "basis").is_dir() and (beenara_big.ordner() / "lora.safetensors").is_file()


@pytest.mark.parametrize("tag,version,neuer", [("v0.6.1", "v0.6", True), ("v0.7", "v0.6.1", True),
                                               ("v0.6", "v0.6.1", False), ("v0.6.1", "v0.6.1", False),
                                               ("v0.6.10", "v0.6.9", True), ("v0.6.1.2", "v0.6", False)])
def test_versionen_mit_drittem_teil(tag, version, neuer):
    assert modell_update._ist_neuer(tag, version) is neuer
