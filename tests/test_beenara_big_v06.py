"""BeeNara Big ab v0.6 — gekappte Schichten und die Reichweite aus der Kalibrierung, ohne torch."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from pollysort import beenara_big, i18n
from pollysort.beenara_big_laufzeit import _cut_layers

TYPEN = (["linear_attention"] * 3 + ["full_attention"]) * 6          # Qwen3.5-2B: 24 Schichten


def _basis(n: int = 24):
    tc = SimpleNamespace(num_hidden_layers=n, layer_types=list(TYPEN[:n]))
    return SimpleNamespace(language_model=SimpleNamespace(layers=list(range(n))),
                           config=SimpleNamespace(text_config=tc))


def test_kappen_behaelt_die_ersten_schichten():
    b = _basis()
    assert _cut_layers(b, 16) == 16
    assert b.language_model.layers == list(range(16))
    assert b.config.text_config.num_hidden_layers == 16
    assert b.config.text_config.layer_types == TYPEN[:16]
    assert b.config.text_config.layer_types[-1] == "full_attention"


@pytest.mark.parametrize("n", [None, 0, 24, 30])
def test_ohne_oder_zu_grosses_kappen_bleibt_alles(n):
    b = _basis()
    assert _cut_layers(b, n) == 0
    assert len(b.language_model.layers) == 24 and b.config.text_config.num_hidden_layers == 24


def test_kappen_nur_nach_full_attention():
    with pytest.raises(ValueError, match="full attention"):
        _cut_layers(_basis(), 14)


def test_hub_lader_kappt_genauso():
    """Der Hub-Lader (hf/BeeNara/hub/beenara_big.py) ist das Original — gleicher Code, Zeile für Zeile."""
    import inspect
    from pathlib import Path
    hub = Path(__file__).resolve().parents[1] / "hf" / "BeeNara" / "hub" / "beenara_big.py"
    if not hub.exists():
        pytest.skip("hf/ liegt nicht im Repo (gitignored)")
    assert inspect.getsource(_cut_layers) in hub.read_text(encoding="utf-8")


def _kalibrierung(risiko: dict, buckets=None) -> None:
    d = beenara_big.ordner()
    d.mkdir(parents=True, exist_ok=True)
    cal = {"risiko": risiko}
    if buckets is not None:
        cal["buckets"] = buckets
    (d / "kalibrierung.json").write_text(json.dumps(cal), encoding="utf-8")


BUCKETS_V05 = [[3, 9], [10, 24], [25, 49], [50, 99], [100, 199], [200, None]]


# POLLYSORT_HOME ist je Test ein eigener Ordner (conftest) — das echte Modell bleibt unberührt.
@pytest.mark.parametrize("risiko,bis", [
    ({"3-9": {"lambda": 0.86}, "10-24": {"lambda": 0.96}, "25-49": {"lambda": 0.97}}, 49),       # v0.5
    ({b: {"lambda": 0.97} for b in ("3-9", "10-24", "25-49", "50-99", "100-199")}, 199),       # v0.6 Big-24
    ({"3-9": {"lambda": 0.9}, "10-24": {"lambda": None}, "25-49": {"lambda": 0.97}}, 9),        # Lücke
    ({"3-9": {"lambda": None}}, None),
    ({}, None),
])
def test_automatisch_bis(risiko, bis):
    _kalibrierung(risiko, BUCKETS_V05)
    assert beenara_big.automatisch_bis() == bis


def test_automatisch_bis_ohne_modell():
    assert beenara_big.automatisch_bis() is None


def test_texte_mit_reichweite():
    assert "3 bis 199" in i18n.t("bb.active.ja", bis=199)
    assert "49" not in i18n.t("bb.what")
