"""Dreistufige Entscheidung — Gedächtnis → Nummer → Rückfrage (Plan §8.3, gemessen §8.13).

Bis 2026-09-24 schrieb das Modell für **jede** Datei Titel, Zusammenfassung und Stichworte,
bevor die Kategorie feststand — 22 s je Dokument mit dem 9B. Die Kategorie selbst sind davon
eine Handvoll Tokens. Seitdem wird im Ollama-Modus in dieser Reihenfolge entschieden:

A. **Gedächtnis.** Der Dokument-Auszug wird eingebettet (0,03 s GPU, 0,2 s CPU) und mit den
   schon einsortierten Dokumenten verglichen. Ist das ähnlichste bekannte Dokument sehr nah
   *und* klar näher als jede andere Kategorie, entscheidet das Gedächtnis allein — ohne
   KI-Aufruf. Die Schwellen sind gemessen: Fehlt eine Kategorie ganz im Gedächtnis, kam kein
   fremdes Dokument über 0,67 Ähnlichkeit; ab 0,75 entschied das Gedächtnis im fortlaufenden
   Lauf 40 von 54 Dokumenten, keines davon falsch.
B. **Nummer.** Sonst wählt das Sprachmodell die Kategorie mit einem einzigen Token; die
   Konfidenz kommt aus den Logprobs (``OllamaClient.decide``). 9B: 99 % in 0,5 s.
C. **Rückfrage**, wenn das Modell „keine passt" sagt oder unsicher ist — wie bisher über die
   Schwelle des Projekts.

Titel und Zusammenfassung entstehen dabei zunächst heuristisch (:func:`kurz_analyse`); die
KI verfeinert sie danach (:mod:`pollysort.nacherfassung`) — die Datei liegt dann schon im
richtigen Ordner.

Heuristik- und OpenRouter-Modus sind nicht betroffen: Nur ein Client mit Textbasis „auszug"
und einer ``decide``-Methode nimmt diesen Weg (:func:`unterstuetzt`).

**BeeNara** (seit 2026-10-02, :mod:`pollysort.beenara`). Ist das lokale Entscheider-Modell
geladen, wählt es in Stufe B statt des Sprachmodells — im Modus Lokal nach dem Gedächtnis, im
Sparmodus statt der Heuristik. Gemessen auf den 70 Dokumenten der Testprojekte erkennt es
„keiner passt" in 94 % der Fälle, das 9B in 44 %, und rechnet auf der CPU in 0,3 s. Es sortiert
nur, wenn seine konforme Vorhersagemenge genau einen Ordner enthält (kalibriert ≥ 0,97); sonst
Rückfrage mit seinem Favoriten als Vorschlag. Danach rät kein zweites Modell nach: „keiner
passt" wird nie automatisch übergangen — es sei denn, das Projekt hat einen Sammelordner wie
„Sonstiges" (seit 2026-12-03, :data:`SAMMELORDNER`). Eine gelernte Wachstafel-Regel und ein widersprechendes
Gedächtnis haben Vorrang. Außerhalb von 3–9 Ordnern (so trainiert und kalibriert) und ohne
lokalen Text gilt der bisherige Weg; im Modus Cloud entscheidet BeeNara nicht mit.

**BeeNara Big** (seit 2026-10-08, :mod:`pollysort.beenara_big`) nimmt denselben Platz ein, für
3–500 Ordner und nur mit Vorschlägen: Sein Favorit wird immer eine Rückfrage. Welches der beiden
entscheidet, sagt :func:`beenara_modell_fuer` (Einstellung ``beenara_modell``).

**Ordner-Steckbriefe** (seit 2026-12-03, :func:`steckbriefe`): Beide BeeNara lesen zu jedem Ordner,
der schon genug belastbare Dokumente hat, deren häufigste Stichwörter mit — so zählt die
Konvention des Nutzers (liegt die Versicherungsrechnung bei „rechnungen“ oder „versicherungen“?).
Die Stichwörter jeder Datei merkt sich das Gedächtnis beim Einsortieren (``HiveMind.stichworte``).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import NamedTuple

from .hive_mind.memory import BELASTBAR, SICHER
from .models import BeeAnalysis, Status

#: Ähnlichkeit zum nächsten bekannten Dokument, ab der das Gedächtnis allein entscheidet.
AEHNLICH = 0.75
#: So viel näher als die nächstbeste andere Kategorie muss es sein.
ABSTAND = 0.05
#: So viele Dokumente der Kategorie müssen schon im Gedächtnis liegen.
MINDEST = 2

#: BeeNara ist auf 3 bis 9 Ordner trainiert und kalibriert (v0.3: Risiko-Schwelle nur dort).
#: Darüber trug die Shortlist in v0.3 nicht (~53 % auf großen Bäumen) — das wird BeeNara Big;
#: darunter trägt die Kalibrierung nicht — dann der bisherige Weg.
BEENARA_MIN, BEENARA_MAX = 3, 9
#: So viel Text bekommt BeeNara höchstens; es kürzt selbst auf seine ~300 Dokument-Tokens.
BEENARA_ZEICHEN = 3000
#: Anteil des Dokumentendes, wenn gekürzt wird — wie im Training von v0.3 (Anfang 70 %, Ende 30 %).
BEENARA_ENDE = 0.3
#: Wann BeeNara selbst einsortiert. ``risk`` (v0.3): nur wenn die kalibrierte Konfidenz die
#: Risiko-Schwelle der Ordnerzahl erreicht — höchstens 1 % der automatischen Entscheidungen falsch
#: (δ = 0,1). Stufe-0 am 2026-10-08: fehlt der richtige Ordner, 0 statt 4 von 70 falsch
#: einsortiert (``conformal``, wie v0.2), dafür 7–15 Punkte öfter eine Rückfrage. v0.4 am 2026-10-27:
#: 4 von 70 (alle vier Versicherungsscheine → „vertraege“, wenn „versicherung“ fehlt), mit
#: Beschreibungen 0; auf dem v0.4-Benchmark 59 % selbst einsortiert, davon 0,3 % falsch.
BEENARA_REGEL = "risk"
#: BeeNara Big (:mod:`pollysort.beenara_big`) ist auf 3–300 Ordner trainiert, in 5 % der
#: Aufgaben bis 500. Selbst einsortiert wird nur mit Risiko-Schwelle — wo, steht in seiner
#: Kalibrierung (v0.6 bei 3–199 Ordnern, v0.5 bei 3–49, v0.4 bei 3–9); darüber macht es Vorschläge.
BIG_MIN, BIG_MAX = 3, 500
#: Werte der Einstellung ``beenara_modell``: welches Modell sortiert, wenn beide da sind.
MODELLE = ("auto", "klein", "big")
#: Sammelordner (Niks Entscheidung E2 vom 2026-11-30, hf/V0.6-IDEEN.txt Abschnitt 10): Sagt BeeNara
#: „keiner passt" und das Projekt hat genau einen solchen Ordner, kommt das Dokument dorthin —
#: selbst einsortiert nur, wenn p(keiner passt) die Risiko-Schwelle der Ordnerzahl erreicht, sonst
#: als Vorschlag in der Rückfrage. Ohne Sammelordner bleibt „keiner passt" immer eine Rückfrage.
#: „Scans", „Downloads", „Neuer Ordner" zählen bewusst nicht: Das sind Eingangskörbe, keine Ablage.
SAMMELORDNER = frozenset({"sonstiges", "sonstige", "diverses", "diverse", "verschiedenes", "misc",
                          "miscellaneous", "other", "others", "andere", "anderes"})
#: Ordner-Steckbriefe (hf/V0.6-IDEEN.txt Abschnitt 7, P1; Niks „Ja, einbauen“ vom 2026-12-03): BeeNara
#: liest zu jedem Ordner, was schon darin liegt — „rechnungen — rechnung, akinara, …“ — und sieht so die
#: Konvention des Nutzers (Typ ↔ Thema), ohne neu trainiert zu werden. Gemessen auf Niks echten
#: Dokumenten (Prüfstein 2026-12-03, mit diesem Rezept): Big v0.6 mit Steckbrief 17–20 von 35 selbst
#: einsortiert (12 bzw. 6 Ordner), 0 falsch, ohne 0; Big v0.5 bei 6 Ordnern 16 statt 10 selbst
#: einsortiert und 0 statt 6 falsch.
#: Je Dokument zählen die ersten :data:`STECKBRIEF_JE_DOKUMENT` aussagekräftigen Wörter
#: (``heuristics.keywords``: Briefkopf, Empfänger, Art des Schreibens), je Ordner die
#: :data:`STECKBRIEF_WORTE`, die in den meisten seiner Dokumente stehen — nur aus belastbaren Einträgen
#: (bestätigt oder sicher einsortiert), erst ab :data:`STECKBRIEF_MINDEST` Dokumenten, und nur Wörter aus
#: mindestens :data:`STECKBRIEF_ANTEIL` seiner Dokumente (wenigstens zwei): Ein Steckbrief beschreibt den
#: Ordner, nicht ein Dokument. Mit nur 4 Wörtern je Dokument stand jedes Wort in höchstens 3 von 12
#: Rechnungen — der Steckbrief war Zufall und machte Big auf dem Prüfstein schlechter; ab 25 Wörtern sind
#: die vorderen stabil, auch über Scans und Fotos (Texterkennung) hinweg.
#: Ist ein Wort auch in einem ANDEREN Ordner mit genug Dokumenten so häufig (Name und Anschrift des
#: Nutzers stehen in fast allem), unterscheidet es nichts und fällt in beiden heraus.
STECKBRIEF_JE_DOKUMENT = 25
STECKBRIEF_WORTE = 6
STECKBRIEF_MINDEST = 3
STECKBRIEF_ANTEIL = 0.3


def _ordner_kern(name: str) -> str:
    """Der letzte Pfadteil, klein, ohne Nummern und Zeichen davor: ``99_Sonstiges`` → ``sonstiges``."""
    letzter = re.split(r"[\\/]", name.strip().rstrip("\\/"))[-1]
    return re.sub(r"^[\W\d_]+", "", letzter.lower()).strip()


def sammelordner(namen: list[str]) -> str | None:
    """Der Sammelordner unter ``namen`` (:data:`SAMMELORDNER`) — ``None``, wenn es keinen gibt oder
    mehrere (dann ist nicht klar, welcher gemeint ist, und es bleibt bei der Rückfrage)."""
    treffer = [n for n in namen if _ordner_kern(n) in SAMMELORDNER]
    return treffer[0] if len(treffer) == 1 else None


def stichworte(text: str) -> list[str]:
    """Die Stichwörter eines Dokuments für den Steckbrief seines Ordners (:data:`STECKBRIEF_JE_DOKUMENT`)."""
    from .heuristics import keywords
    return keywords(text or "", limit=STECKBRIEF_JE_DOKUMENT)


def steckbriefe(eintraege, namen: list[str]) -> dict[str, str]:
    """``{ordner: "wort, wort, …"}`` für die Ordner aus ``namen``, die einen Steckbrief tragen.

    ``eintraege``: ``(kategorie, herkunft, worte)`` je Dokument im Gedächtnis; ``worte`` darf fehlen
    (älter als die Steckbriefe, kein lokaler Text). Regeln siehe :data:`STECKBRIEF_JE_DOKUMENT`.
    Gleich häufige Wörter in der Reihenfolge, in der sie zuerst auftauchen. Gegen andere Ordner
    abgeglichen wird mit allen Ordnern, die genug Dokumente haben — auch solchen, die gerade nicht
    zur Wahl stehen."""
    zaehler: dict[str, Counter] = {}
    dokumente: Counter = Counter()
    for kat, herkunft, worte in eintraege:
        if herkunft not in BELASTBAR or not worte or not kat:
            continue
        k = kat.strip().lower()
        dokumente[k] += 1
        zaehler.setdefault(k, Counter()).update(list(dict.fromkeys(worte)))   # je Dokument einmal
    # Je Ordner mit genug Dokumenten: die Wörter, die in genug seiner Dokumente stehen.
    typisch = {k: {w: n / dokumente[k] for w, n in zaehler[k].items()
                   if n >= 2 and n / dokumente[k] >= STECKBRIEF_ANTEIL}
               for k in zaehler if dokumente[k] >= STECKBRIEF_MINDEST}
    aus = {}
    for name in namen:
        k = name.strip().lower()
        if k not in typisch:
            continue
        andere = [t for o, t in typisch.items() if o != k]
        worte = [w for w, _n in zaehler[k].most_common()
                 if w in typisch[k] and not any(w in t for t in andere)][:STECKBRIEF_WORTE]
        if worte:
            aus[name] = ", ".join(worte)
    return aus


def steckbriefe_aus(gedaechtnis, kategorien: list[str]) -> dict[str, str]:
    """Die Steckbriefe aus einer Gedächtnis-Kopie (:meth:`Schnappschuss.steckbriefe`), sonst keine."""
    f = getattr(gedaechtnis, "steckbriefe", None)
    return f(ordner_namen(kategorien)) if callable(f) else {}


def risiko_schwelle(bee, n: int) -> float | None:
    """Die Risiko-Schwelle λ des Modells für ``n`` Ordner, aus seiner Kalibrierung (klein: ``risk``,
    Big: ``risiko``) — ``None`` ohne Schwelle für diese Ordnerzahl oder ohne Kalibrierung."""
    cal = getattr(bee, "cal", None)
    if not isinstance(cal, dict):
        return None
    from .beenara_laufzeit import bucket
    tabelle = cal.get("risk") or cal.get("risiko") or {}
    lam = (tabelle.get(bucket(n, cal.get("buckets"))) or {}).get("lambda")
    return float(lam) if lam is not None else None


def beenara_text(text: str, zeichen: int = BEENARA_ZEICHEN) -> str:
    """Anfang und Ende eines langen Dokuments. v0.3 liest das Ende mit — dort stehen Summe,
    Unterschrift und Grußformel; ein reiner Anfangsausschnitt würde es abschneiden."""
    if len(text) <= zeichen:
        return text
    ende = int(zeichen * BEENARA_ENDE)
    return text[:zeichen - ende - 1] + "\n" + text[-ende:]


def beenara_modell_fuer(modus: str, n: int, *, klein_bereit: bool, big_bereit: bool) -> str | None:
    """Welches BeeNara bei ``n`` Ordnern entscheidet: ``klein`` · ``big`` · ``None`` (keins).

    ``auto`` (Standard): das kleine BeeNara für 3–9 Ordner — dort sortiert es selbst; sonst
    Big bis 500 Ordner, das bis 199 Ordner selbst einsortiert und darüber vorschlägt. ``klein``
    und ``big`` erzwingen ein Modell; außerhalb seines Bereichs entscheidet dann der bisherige
    Weg. Ist Big nicht geladen, ist ``auto`` genau das Verhalten vor Big."""
    klein = klein_bereit and BEENARA_MIN <= n <= BEENARA_MAX
    big = big_bereit and BIG_MIN <= n <= BIG_MAX
    if modus == "klein":
        return "klein" if klein else None
    if modus == "big":
        return "big" if big else None
    return "klein" if klein else ("big" if big else None)


@dataclass
class Vorab:
    """Ergebnis der Analyse, bevor gespeichert wird — auch der Inhalt des Vorschau-Caches."""

    analysis: BeeAnalysis
    ext_status: Status
    reason: str | None
    vec: list[float] | None
    #: Fest entschiedene Kategorie (Stufe A/B). ``None`` → der Assigner entscheidet wie bisher.
    kategorie: str | None = None
    confidence: float | None = None
    #: ``gedaechtnis`` · ``nummer`` · ``beenara`` · ``beenara-big`` · ``analyse`` — erscheint in
    #: der Lauf-Zusammenfassung (beide BeeNara als „BeeNara") und steht im Katalog.
    quelle: str = "analyse"
    #: Titel/Zusammenfassung nur heuristisch → zur Nacherfassung vormerken.
    kurz: bool = False
    #: Stichwörter aus dem Dokumenttext für den Steckbrief seines Ordners (:func:`stichworte`);
    #: ``None``: kein lokaler Text gelesen.
    stichworte: list[str] | None = None

    def als_cache(self) -> dict:
        return {"analysis": self.analysis, "ext_status": self.ext_status,
                "reason": self.reason, "vec": self.vec, "kategorie": self.kategorie,
                "confidence": self.confidence, "quelle": self.quelle, "kurz": self.kurz,
                "stichworte": self.stichworte}

    @classmethod
    def aus_cache(cls, c: dict) -> Vorab:
        return cls(c["analysis"], c["ext_status"], c["reason"], c.get("vec"),
                   c.get("kategorie"), c.get("confidence"), c.get("quelle", "analyse"),
                   c.get("kurz", False), c.get("stichworte"))

    def mit_vec(self, vec: list[float] | None) -> Vorab:
        return replace(self, vec=vec)


def unterstuetzt(client) -> bool:
    """Nimmt dieser Client den dreistufigen Weg? (Heute: nur der Ollama-Client.)"""
    return (getattr(client, "memory_basis", None) == "auszug"
            and callable(getattr(client, "decide", None)))


def beenara_weg(client) -> str | None:
    """Wo BeeNara mitentscheidet: ``lokal`` (Ollama, nach dem Gedächtnis) oder ``spar``
    (statt der Heuristik). ``None`` im Modus Cloud — dort schreibt die Cloud-Analyse ohnehin
    Titel und Zusammenfassung, BeeNara würde nichts sparen."""
    if unterstuetzt(client):
        return "lokal"
    from .llm.client import OfflineClient
    return "spar" if isinstance(client, OfflineClient) else None


def beenara_passt(kategorien: list[str], bereich: tuple[int, int] = (BEENARA_MIN, BEENARA_MAX)) -> bool:
    """Liegt die Ordnerzahl im Bereich, auf den das Modell trainiert ist (Standard: BeeNara)?"""
    return bereich[0] <= len(ordner_namen(kategorien)) <= bereich[1]


def ordner_namen(kategorien: list[str]) -> list[str]:
    """Die Kategorien, die als Ordner zur Wahl stehen (ohne ``_unassigned``)."""
    return [c for c in kategorien if c and c.strip().lower() != "_unassigned"]


def gedeckelt(kat: str, conf: float, beste: dict[str, float],
              belastbar: dict[str, float] | None = None) -> float:
    """Sieht das Gedächtnis eine ANDERE Kategorie deutlich näher, ist der Fall mehrdeutig — wie
    im Assigner lieber nachfragen: ``conf`` höchstens ``CONFLICT``.

    Gegenstimme darf jeder Eintrag sein, auch ein unsicherer (``beste``: alle Einträge); stützen
    darf die eigene Kategorie nur ein belastbarer (``belastbar``, ohne Angabe ``beste``)."""
    from .assigner import CONFLICT
    belastbar = beste if belastbar is None else belastbar
    eigene = belastbar.get(kat, 0.0)
    gegen = max((v for k, v in beste.items() if k != kat), default=0.0)
    return min(conf, CONFLICT) if gegen >= AEHNLICH and gegen > eigene else conf


def seitenbild_fuer(bee, f):
    """Das Seitenbild, das BeeNara Big zu dieser Datei sieht — oder ``None``.

    Nur für Scans und Fotos (ihr Text kommt aus der Texterkennung) und nur, wenn das Modell Bilder
    liest (``liest_bilder``: Big auf der Grafikkarte; auf der CPU kostet ein Bild Minuten). Big ist
    mit Seitenbildern trainiert, die Hälfte der Aufgaben mit Bild — Briefkopf, Logo und Layout
    helfen gerade dort, wo die OCR stolpert."""
    if not getattr(bee, "liest_bilder", False):
        return None
    from . import ocr
    try:
        if not ocr.ist_scan(f.path, f.mime_type):
            return None
        return ocr.seitenbild(f.path, f.mime_type)
    except Exception:
        return None


def beenara_waehlen(bee, text: str, kategorien: list[str], beste: dict[str, float], *,
                    sprache: str = "de",
                    belastbar: dict[str, float] | None = None,
                    bild=None, zustimmung: str | None = None,
                    steckbriefe: dict[str, str] | None = None) -> tuple[str, float] | None:
    """Stufe B mit BeeNara: ``(kategorie, konfidenz)`` oder ``None`` (trägt hier nicht).

    * sicher (Regel :data:`BEENARA_REGEL`: Konfidenz über der Risiko-Schwelle) → dieser Ordner
      mit seiner kalibrierten Wahrscheinlichkeit; widerspricht das Gedächtnis deutlich,
      gedeckelt wie im Assigner (:func:`gedeckelt`).
    * „keiner passt" vorn → ``_unassigned`` mit 0 → Rückfrage. Mit Sammelordner
      (:func:`sammelordner`) stattdessen dieser: mit p(keiner passt), wenn das die Risiko-Schwelle
      erreicht (Gedächtnis darf deckeln), sonst als Vorschlag gedeckelt → Rückfrage.
    * unsicher zwischen Ordnern → Favorit als Vorschlag, gedeckelt → Rückfrage — außer der Favorit
      ist ``zustimmung`` (der Ordner, den der bisherige Weg gewählt hat): Dann ``None``, und der
      bisherige Weg entscheidet wie vor BeeNara. So blockiert ein unsicheres BeeNara keine
      Entscheidung, in der es mit dem bisherigen Weg übereinstimmt (Sparmodus, seit 2026-11-30:
      gut benannte Scans wurden sonst zur Rückfrage, die die Dateinamen-Heuristik vorher selbst
      einsortiert hatte). Widerspricht es, oder sagt es „keiner passt“, bleibt es bei der Rückfrage.

    ``beste``/``belastbar``: die Nähe je Kategorie über alle bzw. nur über belastbare Einträge
    (:class:`Naehe`). ``bee.decide`` darf ``None`` liefern (ausgefallen, siehe pipeline); dann
    ``None``. Ordnerbereich und Textlänge bringt das Modell mit (``ordner_bereich``,
    ``text_zeichen`` — BeeNara Big liest 3–500 Ordner und mehr Text); ohne sie gelten die Werte
    von BeeNara. ``bild``: das Seitenbild für Big oder eine Funktion, die es liefert (erst gerufen,
    wenn das Modell hier wirklich rechnet — siehe :func:`seitenbild_fuer`); ``None``: ohne Bild.
    ``steckbriefe``: ``{ordner: steckbrief}`` (:func:`steckbriefe`) — BeeNara liest sie als
    „ordner — steckbrief“; Ordner ohne Steckbrief stehen dort wie bisher nur mit Namen.
    """
    from .assigner import CONFLICT
    from .beenara_laufzeit import NONE

    namen = ordner_namen(kategorien)
    bereich = getattr(bee, "ordner_bereich", (BEENARA_MIN, BEENARA_MAX))
    if not beenara_passt(namen, bereich) or not (text or "").strip():
        return None
    if callable(bild):
        bild = bild()
    extra = {"images": [bild]} if bild is not None else {}
    beschreibungen = {n: steckbriefe[n] for n in namen if steckbriefe and steckbriefe.get(n)}
    if beschreibungen:
        extra["descriptions"] = beschreibungen
    d = bee.decide(beenara_text(text, getattr(bee, "text_zeichen", BEENARA_ZEICHEN)), namen,
                   language=sprache, rule=BEENARA_REGEL, **extra)
    if d is None:
        return None
    if d.category is not None:
        kat = d.category.strip().lower()
        return kat, round(gedeckelt(kat, d.confidence, beste, belastbar), 4)
    favorit = max(d.distribution, key=d.distribution.get)
    p = d.confidence
    if favorit == NONE:
        sammel = sammelordner(namen)
        if sammel is None:
            return "_unassigned", 0.0
        favorit, p = sammel, d.distribution[NONE]
        lam = risiko_schwelle(bee, len(namen))
        if lam is not None and p >= lam:
            kat = favorit.strip().lower()
            return kat, round(gedeckelt(kat, p, beste, belastbar), 4)
    if zustimmung and favorit.strip().lower() == zustimmung.strip().lower():
        return None
    return favorit.strip().lower(), round(min(p, CONFLICT), 4)


# --------------------------------------------------------------------------- #
#  Stufe A — das Gedächtnis
# --------------------------------------------------------------------------- #
class Naehe(NamedTuple):
    """Für jede Kategorie die Ähnlichkeit ihres nächsten Dokuments — zweimal gezählt.

    ``alle`` über jeden Eintrag, auch die unsicheren: So weit reicht eine Gegenstimme.
    ``belastbar`` nur über bestätigte und sichere (:data:`~pollysort.hive_mind.memory.BELASTBAR`):
    Nur sie dürfen eine Kategorie stützen — in Stufe A und in der Konflikt-Deckelung.
    """

    alle: dict[str, float]
    belastbar: dict[str, float]


def _herkunft(eintrag) -> str:
    """Herkunft eines Eintrags ``(bee_id, kategorie, vec[, herkunft])``. Ohne Angabe (Aufrufer
    von vor dem 2026-10-20, Tests) zählt er wie früher jeder Eintrag: als sicher."""
    return eintrag[3] if len(eintrag) > 3 else SICHER


def _sammeln(treffer) -> Naehe:
    """``treffer``: ``(kategorie, herkunft, ähnlichkeit)`` je Eintrag → :class:`Naehe`."""
    alle: dict[str, float] = {}
    belastbar: dict[str, float] = {}
    for kat, herkunft, s in treffer:
        if kat == "_unassigned":
            continue
        if s > alle.get(kat, -1.0):
            alle[kat] = s
        if herkunft in BELASTBAR and s > belastbar.get(kat, -1.0):
            belastbar[kat] = s
    return Naehe(alle, belastbar)


def naehe(vec: list[float], eintraege) -> Naehe:
    """Für jede Kategorie die Ähnlichkeit ihres nächsten Dokuments (ein Durchlauf)."""
    from .hive_mind.memory import _cosine
    return _sammeln((e[1], _herkunft(e), _cosine(vec, e[2])) for e in eintraege)


def beste_je_kategorie(vec: list[float], eintraege) -> dict[str, float]:
    """Wie :func:`naehe`, nur ``alle``."""
    return naehe(vec, eintraege).alle


def _numpy():
    """numpy, falls installiert (kommt mit dem Extra [beenara]) — sonst ``None``."""
    try:
        import numpy
    except ImportError:
        return None
    return numpy


class Schnappschuss:
    """Kopie des Gedächtnisses für einen Sortierlauf.

    SQLite-Verbindungen dürfen nicht zwischen Threads wandern; die parallelen Worker des Ultra
    Swarm lesen deshalb aus dieser Kopie. Im einthreadigen Teil wächst sie mit (``merken``) —
    so muss nicht jede Datei das ganze Gedächtnis neu aus der Datenbank laden (vorher ~50 ms je
    Datei bei 57 Einträgen, wachsend mit dem Archiv).

    Mit numpy rechnet ``naehe`` alle Ähnlichkeiten als eine Matrix-Multiplikation (float32,
    Abweichung zur reinen Python-Rechnung < 1e-6); ohne numpy wie bisher.

    Einträge sind ``(bee_id, kategorie, vec, herkunft)`` wie aus ``HiveMind.eintraege``; ohne
    Herkunft zählen sie als sicher. ``worte``: ``{bee_id: stichwörter}`` (``HiveMind.stichworte``)
    für die Ordner-Steckbriefe (:meth:`steckbriefe`).
    """

    def __init__(self, eintraege, worte: dict[str, list[str]] | None = None):
        self._eintraege = [(e[0], e[1], e[2], _herkunft(e)) for e in eintraege]
        self._worte = dict(worte or {})
        #: Nur belastbare Einträge je Kategorie — das zählt für MINDEST.
        self._anzahl = Counter(kat for _b, kat, _v, h in self._eintraege if h in BELASTBAR)
        # Normierte Vektoren als Matrix mit Reserve-Zeilen (erst bei Bedarf gebaut): Neu
        # Gelerntes wird hineingeschrieben, statt die Matrix je Datei neu aufzubauen.
        self._matrix = None
        self._zeilen = 0

    @staticmethod
    def _normiert(np, vec):
        v = np.asarray(vec, dtype=np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n else v                  # Nullvektor: Ähnlichkeit 0 wie bei _cosine

    def _matrix_bauen(self, np) -> bool:
        if len({len(e[2]) for e in self._eintraege}) != 1:
            return False                          # gemischte Dimensionen: wie bisher rechnen
        dim = len(self._eintraege[0][2])
        m = np.zeros((len(self._eintraege) + 64, dim), dtype=np.float32)
        for i, e in enumerate(self._eintraege):
            m[i] = self._normiert(np, e[2])
        # Erst die Zeilenzahl, dann die Matrix — ein paralleler Leser (Ultra Swarm) sieht
        # entweder keine Matrix (und baut selbst) oder eine vollständige.
        self._zeilen = len(self._eintraege)
        self._matrix = m
        return True

    def naehe(self, vec: list[float]) -> Naehe:
        np = _numpy()
        if np is None or not self._eintraege:
            return naehe(vec, self._eintraege)
        if self._matrix is None and not self._matrix_bauen(np):
            return naehe(vec, self._eintraege)
        q = np.asarray(vec, dtype=np.float32)
        nq = float(np.linalg.norm(q))
        if q.shape[0] != self._matrix.shape[1] or nq == 0:
            return naehe(vec, self._eintraege)
        aehnlich = (self._matrix[:self._zeilen] @ (q / nq)).tolist()
        return _sammeln((e[1], e[3], s) for e, s in zip(self._eintraege, aehnlich))

    def beste_je_kategorie(self, vec: list[float]) -> dict[str, float]:
        """Wie :meth:`naehe`, nur ``alle``."""
        return self.naehe(vec).alle

    def merken(self, bee_id: str, kategorie: str, vec: list[float],
               herkunft: str = SICHER) -> None:
        """Was der Lauf gerade gelernt hat, auch hier nachtragen (wie ``HiveMind.remember``:
        ein Eintrag je Datei, ein zweites Mal ersetzt den ersten). ``herkunft`` ist die, die
        ``remember`` zurückgegeben hat."""
        for i, (bid, kat, _v, h) in enumerate(self._eintraege):
            if bid == bee_id:                     # selten (Wiederholung nach Fehler): neu bauen
                if h in BELASTBAR:
                    self._anzahl[kat] -= 1
                del self._eintraege[i]
                self._matrix = None
                break
        self._eintraege.append((bee_id, kategorie, vec, herkunft))
        if herkunft in BELASTBAR:
            self._anzahl[kategorie] += 1
        m = self._matrix
        if m is None:
            return
        if len(vec) != m.shape[1]:
            self._matrix = None
            return
        np = _numpy()
        if self._zeilen == m.shape[0]:            # Reserve aufgebraucht: verdoppeln
            groesser = np.zeros((2 * m.shape[0], m.shape[1]), dtype=np.float32)
            groesser[:self._zeilen] = m[:self._zeilen]
            self._matrix = m = groesser
        m[self._zeilen] = self._normiert(np, vec)
        self._zeilen += 1

    def count(self, kategorie: str) -> int:
        """Belastbare (bestätigte oder sichere) Einträge der Kategorie — die Zählung für MINDEST."""
        return self._anzahl.get(kategorie, 0)

    def worte_merken(self, bee_id: str, worte: list[str]) -> None:
        """Wie ``HiveMind.stichworte_merken`` — die Stichwörter einer Datei, die der Lauf gerade las."""
        self._worte[bee_id] = list(worte)

    def steckbriefe(self, namen: list[str]) -> dict[str, str]:
        """Die Ordner-Steckbriefe (:func:`steckbriefe`) aus dem, was diese Kopie weiß."""
        return steckbriefe(((kat, h, self._worte.get(bid)) for bid, kat, _v, h in self._eintraege), namen)


def aus_gedaechtnis(beste: dict[str, float], zaehle, kategorien: list[str], *,
                    belastbar: dict[str, float] | None = None) -> tuple[str, float] | None:
    """Stufe A: ``(kategorie, ähnlichkeit)``, wenn das Gedächtnis allein entscheiden darf.

    Entscheiden darf nur eine Kategorie, die ``belastbar`` gestützt ist (bestätigte oder sichere
    Einträge; ohne Angabe ``beste``). Den Abstand misst sie gegen ``beste``: Jede andere
    Kategorie zählt als Gegenstimme, auch eine, die nur unsichere Einträge hat. ``zaehle`` soll
    ebenso nur belastbare Einträge zählen (:meth:`Schnappschuss.count`) — zwei Rückfragen mit
    demselben Vorschlag sind keine zwei Beispiele.
    """
    belastbar = beste if belastbar is None else belastbar
    if not belastbar:
        return None
    erlaubt = {k.strip().lower() for k in kategorien if k}
    kat = max(belastbar, key=belastbar.get)
    s = belastbar[kat]
    fremd = max((v for k, v in beste.items() if k != kat), default=0.0)
    if kat in erlaubt and s >= AEHNLICH and s - fremd >= ABSTAND and zaehle(kat) >= MINDEST:
        return kat, round(s, 4)
    return None


# --------------------------------------------------------------------------- #
#  Kurz-Erfassung (ohne KI)
# --------------------------------------------------------------------------- #
def kurz_analyse(path: Path, text: str, kategorie: str) -> BeeAnalysis:
    """Titel, Zusammenfassung und Stichworte heuristisch — die KI verfeinert sie später."""
    from .heuristics import keywords, kurz_titel
    return BeeAnalysis(
        title=kurz_titel(path.stem, text),
        summary=" ".join(text.split())[:280],
        keywords=keywords(text, limit=5),
        funktion_aufgabe="",
        kategorie=kategorie,
    )


# --------------------------------------------------------------------------- #
#  Der Weg durch A → B → C
# --------------------------------------------------------------------------- #
def analysieren(client, f, *, max_file_mb: int, kategorien: list[str], gedaechtnis,
                memory_ok: bool, beenara=None, sprache: str = "de") -> Vorab | None:
    """Eine Datei dreistufig analysieren.

    ``gedaechtnis`` braucht ``naehe(vec)`` und ``count(kategorie)`` — ein
    :class:`Schnappschuss` mit den Vektoren des aktuellen Modells (``HiveMind.eintraege``).
    ``memory_ok=False`` schaltet Stufe A ganz ab. ``beenara``: das geöffnete Modell, dann
    entscheidet es Stufe B statt des Sprachmodells (wo es trägt); als Quelle steht dann sein
    ``quelle`` (``beenara`` oder ``beenara-big``, siehe ``pipeline._Behutsam``).

    ``None`` heißt: Dieser Weg trägt hier nicht (kein lokaler Text, etwa bei Bildern; zu
    groß) — der Aufrufer analysiert wie bisher vollständig.
    """
    from .extractor import AUSZUG_ZEICHEN, extract, volltext
    from .llm import LLMError, LLMRequestError
    from .llm.client import _apply_wachstafel
    from .wachstafel import parse_rules

    if not unterstuetzt(client) or f.size_bytes > max_file_mb * 1024 * 1024:
        return None
    try:
        voll = volltext(f.path, f.mime_type)
    except Exception:
        voll = None
    text = voll.strip()[:AUSZUG_ZEICHEN] if voll else None
    if not text:
        return None
    worte = stichworte(voll)

    def fehler(exc: Exception) -> Vorab:
        # Wie der Extractor: Netz-/Provider-Fehler bleiben ERROR und werden beim nächsten
        # Lauf automatisch erneut versucht (BUG-5).
        return Vorab(BeeAnalysis(title=f.path.stem, kategorie="_unassigned"), Status.ERROR,
                     f"LLM-Extraktion fehlgeschlagen: {exc}", None)

    try:
        vec = client.embed(text)
    except LLMError as exc:
        return fehler(exc)
    n = gedaechtnis.naehe(vec) if memory_ok else Naehe({}, {})

    # Stufe A — außer, eine gelernte Wachstafel-Regel trifft: Dann soll das Modell sie
    # sehen (sie steht in seinem Prompt), statt dass das Gedächtnis an ihr vorbeientscheidet.
    # Dasselbe gilt für BeeNara: Es kennt die Regeln nicht.
    regeln = parse_rules(getattr(client, "_wachstafel", "") or "")
    if not (regeln and _apply_wachstafel(text.lower(), regeln) is not None):
        treffer = aus_gedaechtnis(n.alle, gedaechtnis.count, kategorien, belastbar=n.belastbar)
        if treffer:
            kat, s = treffer
            return Vorab(kurz_analyse(f.path, text, kat), Status.INDEXED, None, vec,
                         kategorie=kat, confidence=s, quelle="gedaechtnis", kurz=True,
                         stichworte=worte)
        # Stufe B mit BeeNara — wo es nicht trägt (Ordnerzahl), wählt das Sprachmodell.
        wahl = (beenara_waehlen(beenara, voll.strip(), kategorien, n.alle, sprache=sprache,
                                belastbar=n.belastbar, bild=lambda: seitenbild_fuer(beenara, f),
                                steckbriefe=steckbriefe_aus(gedaechtnis, kategorien))
                if beenara is not None else None)
        if wahl is not None:
            kat, conf = wahl
            return Vorab(kurz_analyse(f.path, text, kat), Status.INDEXED, None, vec,
                         kategorie=kat, confidence=conf,
                         quelle=getattr(beenara, "quelle", "beenara"), kurz=True, stichworte=worte)

    # Stufe B — das Sprachmodell
    try:
        wahl = client.decide(text, kategorien)
    except LLMRequestError:
        wahl = None                    # Server kennt den Weg nicht → volle Analyse
    except LLMError as exc:
        return fehler(exc)
    if wahl is None:
        analysis, status, reason = extract(f, client, max_file_mb=max_file_mb)
        return Vorab(analysis, status, reason, vec if status == Status.INDEXED else None,
                     stichworte=worte)

    kat, p = wahl
    # „keine passt" → Stufe C, die Rückfrage. Sonst: Sieht das Gedächtnis eine ANDERE Kategorie
    # deutlich näher, ist der Fall mehrdeutig — wie im Assigner lieber nachfragen.
    conf = 0.0 if kat == "_unassigned" else gedeckelt(kat, p, n.alle, n.belastbar)
    return Vorab(kurz_analyse(f.path, text, kat), Status.INDEXED, None, vec,
                 kategorie=kat, confidence=round(conf, 4), quelle="nummer", kurz=True,
                 stichworte=worte)


# --------------------------------------------------------------------------- #
#  Sparmodus: BeeNara statt der Heuristik
# --------------------------------------------------------------------------- #
def spar_mit_beenara(bee, client, f, vorab: Vorab, *, kategorien: list[str], gedaechtnis,
                     sprache: str = "de") -> Vorab:
    """Im Sparmodus entscheidet BeeNara die Kategorie der heuristischen Analyse neu.

    Titel, Zusammenfassung und Stichworte bleiben die der Heuristik (Sparmodus heißt: keine
    KI-Texte). Unverändert zurück kommt ``vorab``, wenn eine gelernte Wachstafel-Regel trifft
    (sie schlägt hier wie bisher alles), wenn es keinen lokalen Text gibt, wenn BeeNara nicht
    trägt — oder wenn BeeNara unsicher ist, sein Favorit aber der Ordner der Heuristik (Zustimmung,
    siehe :func:`beenara_waehlen`): Dann entscheiden Heuristik und Assigner wie ohne BeeNara. Das
    Gedächtnis darf widersprechen — so wirken Korrekturen des Nutzers weiter.
    """
    from .extractor import gedaechtnis_text, volltext
    from .llm.client import _apply_wachstafel
    from .models import embedding_text_for

    try:
        text = volltext(f.path, f.mime_type)
    except Exception:
        text = None
    if not text:
        return vorab
    vorab = replace(vorab, stichworte=stichworte(text))   # für den Steckbrief, wie auch immer es ausgeht
    regeln = getattr(client, "_rules", None) or []
    # Wie der OfflineClient: Dateiname und Text zusammen gegen die Regeln.
    if regeln and _apply_wachstafel(f"{f.path.stem} {text}".lower(), regeln) is not None:
        return vorab
    vec = client.embed(gedaechtnis_text(client, f.path, embedding_text_for(vorab.analysis)))
    n = gedaechtnis.naehe(vec)
    heuristik = (vorab.analysis.kategorie or "").strip().lower()
    wahl = beenara_waehlen(bee, text.strip(), kategorien, n.alle, sprache=sprache,
                           belastbar=n.belastbar, bild=lambda: seitenbild_fuer(bee, f),
                           zustimmung=heuristik if heuristik not in ("", "_unassigned") else None,
                           steckbriefe=steckbriefe_aus(gedaechtnis, kategorien))
    if wahl is None:
        return vorab
    kat, conf = wahl
    analysis = vorab.analysis.model_copy(
        update={"kategorie": kat, "funktion_aufgabe": "" if kat == "_unassigned" else kat})
    # vec=None: Der Eintragstext enthält die Aufgabe, und die ist jetzt eine andere —
    # ingest bettet ihn deshalb neu ein (offline kostet das nichts).
    return replace(vorab, analysis=analysis, kategorie=kat, confidence=conf,
                   quelle=getattr(bee, "quelle", "beenara"), vec=None)
