"""BeeNara in einem eigenen Prozess — damit das Öffnen den Rest von PollySort nicht anhält.

Gemessen am 2026-12-09 (Core Ultra 7 255H, onnxruntime 1.30, tokenizers 0.23): ``Tokenizer.from_file``
und ``onnxruntime.InferenceSession`` halten den GIL beim Öffnen zusammen 3,2–3,6 s fest, der
Tokenizer allein 1,5–1,9 s am Stück. Solange steht jeder andere Python-Faden — im Flugbrett
antwortete der Server in der Zeit bis zu 2 s nicht. Kürzer laden geht nicht: Optimierungsstufe,
zwischengespeichertes optimiertes Modell, ORT-Format und Prepacking aus sparten im Wechsel gemessen
höchstens 0,2 s. Ein eigener Prozess hat seinen eigenen GIL: Im Hauptprozess blieb die längste
Pause beim Laden 0,03 s, eine Entscheidung kostet 1–7 ms mehr (bei ~400 ms), die Antworten sind
bitgleich.

Der Diener (:func:`main`) lädt :class:`~pollysort.beenara_laufzeit.BeeNara` und beantwortet
Aufträge über stdin/stdout, eine JSON-Zeile je Nachricht:

* Diener → Haupt, einmal: ``{"bereit": {"text_zeichen": …, "cal": …}}`` oder ``{"fehler": "…"}``
* Haupt → Diener: ``{"nr": 7, "text": "…", "categories": […], "kw": {…}}``
* Diener → Haupt: ``{"nr": 7, "decision": {…}}`` oder ``{"nr": 7, "fehler": "…"}``

Endet stdin (PollySort beendet oder abgestürzt), endet auch der Diener. Ein Netzwerk-Port wird
nicht gebraucht. :class:`FernesBeeNara` ist die Seite im Hauptprozess und sieht für den Sortierlauf
aus wie BeeNara selbst (``decide``, ``text_zeichen``, ``cal``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

#: So lange darf das Laden dauern (gemessen 4–5 s; langsame Platten, Virenscanner beim ersten Mal).
FRIST_LADEN = 300.0
#: So lange darf eine Entscheidung dauern, Warten in der Schlange eingeschlossen (gemessen ~0,4 s).
FRIST_ENTSCHEIDUNG = 120.0
#: So viele Entscheidungen rechnet der Diener gleichzeitig (Ultra Swarm); weitere warten.
GLEICHZEITIG = 4

# Startet den Diener mit genau dem Paket, das der Hauptprozess geladen hat — auch aus dem Quellbaum
# (``python polly.py``), wo ``pollysort`` nicht installiert ist. Steht der Ordner schon in
# ``sys.path`` (installiert: site-packages), bleibt die Reihenfolge unangetastet. ``-P`` hält das
# aktuelle Verzeichnis aus ``sys.path``.
_START = ("import os, sys; p = sys.argv[1]; n = lambda x: os.path.normcase(os.path.abspath(x)); "
          "any(n(x) == n(p) for x in sys.path if x) or sys.path.insert(0, p); "
          "from pollysort.beenara_dienst import main; raise SystemExit(main(sys.argv[2:]))")
#: Unter Windows ohne Konsolenfenster (die App läuft als pythonw) und ohne Strg-C der Konsole.
_OHNE_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def befehl(pfad: str | Path, threads: int) -> list[str]:
    """Die Befehlszeile für den Diener."""
    if not sys.executable:
        raise OSError("sys.executable fehlt")
    paket = str(Path(__file__).resolve().parent.parent)
    return [sys.executable, "-P", "-c", _START, paket, str(pfad), str(int(threads))]


def _zeile(obj) -> bytes:
    # ensure_ascii: auch einzelne Surrogate (kaputt dekodierte Dateinamen im Text) kommen heil an.
    return (json.dumps(obj) + "\n").encode("ascii")


class FernesBeeNara:
    """Der Stellvertreter im Hauptprozess: startet den Diener sofort und kehrt zurück; erst
    :meth:`warten` (oder die erste Entscheidung) wartet, bis das Modell geladen ist.

    Fehler kommen als ``RuntimeError`` — der Sortierlauf meldet sie einmal und macht ohne BeeNara
    weiter (``pipeline._Behutsam``), wie bei einem Fehler im selben Prozess.
    """

    def __init__(self, pfad: str | Path, *, threads: int, befehl_: list[str] | None = None):
        self._p = subprocess.Popen(befehl_ or befehl(pfad, threads), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=_OHNE_FENSTER)
        self._schreiben_sperre = threading.Lock()
        self._sperre = threading.Lock()
        self._offen: dict[int, tuple[threading.Event, list]] = {}
        self._nr = 0
        self._bereit = threading.Event()
        self._fehler: str | None = None
        threading.Thread(target=self._lesen, name="beenara-diener-lesen", daemon=True).start()

    # -- Zustand ------------------------------------------------------------------
    @property
    def bereit(self) -> bool:
        """Geladen und am Leben."""
        return self._bereit.is_set() and self._fehler is None

    @property
    def lebt(self) -> bool:
        """Lädt noch oder ist bereit — kein Fehler, kein Ende."""
        return self._fehler is None

    def warten(self, frist: float = FRIST_LADEN) -> FernesBeeNara:
        """Warten, bis das Modell geladen ist. Wirft, wenn das Laden scheitert oder zu lange dauert."""
        if not self._bereit.wait(frist):
            self.beenden()
            raise RuntimeError(f"BeeNara lädt nach {frist:.0f} s noch immer")
        if self._fehler is not None:
            raise RuntimeError(self._fehler)
        return self

    # -- Rechnen ------------------------------------------------------------------
    def decide(self, text: str, categories: list[str], **kw):
        """Wie :meth:`pollysort.beenara_laufzeit.BeeNara.decide`."""
        from .beenara_laufzeit import Decision

        self.warten()
        auftrag = {"text": text, "categories": list(categories), "kw": kw}
        ev, fach = threading.Event(), []
        with self._sperre:
            if self._fehler is not None:
                raise RuntimeError(self._fehler)
            self._nr += 1
            nr = self._nr
            self._offen[nr] = (ev, fach)
        auftrag["nr"] = nr
        try:
            daten = _zeile(auftrag)            # wirft TypeError bei Unserialisierbarem, wie decide
            with self._schreiben_sperre:
                self._p.stdin.write(daten)     # type: ignore[union-attr]
                self._p.stdin.flush()          # type: ignore[union-attr]
        except BaseException as exc:
            with self._sperre:
                self._offen.pop(nr, None)
            if isinstance(exc, OSError):
                self._tot(f"BeeNara-Prozess nicht erreichbar: {exc}")
                raise RuntimeError(self._fehler) from exc
            raise
        if not ev.wait(FRIST_ENTSCHEIDUNG):
            with self._sperre:
                self._offen.pop(nr, None)
            raise RuntimeError(f"BeeNara hat nach {FRIST_ENTSCHEIDUNG:.0f} s nicht geantwortet")
        art, wert = fach
        if art == "fehler":
            raise RuntimeError(wert)
        return Decision(**wert)

    # -- Ende ---------------------------------------------------------------------
    def beenden(self, frist: float = 5.0) -> None:
        """Den Diener beenden und warten, bis er weg ist (unter Windows hält er sonst die Dateien)."""
        self._tot("BeeNara wurde geschlossen")
        try:
            self._p.stdin.close()              # type: ignore[union-attr]
        except OSError:
            pass
        try:
            self._p.wait(frist)
        except subprocess.TimeoutExpired:      # lädt noch oder hängt: nicht auf ihn warten
            self._p.kill()
            self._p.wait(frist)

    def _tot(self, grund: str) -> None:
        """Ab jetzt beantwortet der Diener nichts mehr: alle Wartenden wecken."""
        with self._sperre:
            if self._fehler is None:
                self._fehler = grund
            offen, self._offen = self._offen, {}
        for ev, fach in offen.values():
            fach.extend(("fehler", self._fehler))
            ev.set()
        self._bereit.set()

    def _lesen(self) -> None:
        aus = self._p.stdout
        try:
            for zeile in aus:                  # type: ignore[union-attr]
                try:
                    n = json.loads(zeile)
                except ValueError:
                    continue
                if "bereit" in n:
                    for name, wert in n["bereit"].items():
                        if wert is not None:
                            setattr(self, name, wert)
                    self._bereit.set()
                elif "nr" in n:
                    with self._sperre:
                        ev_fach = self._offen.pop(n["nr"], None)
                    if ev_fach is not None:
                        ev, fach = ev_fach
                        fach.extend(("ok", n["decision"]) if "decision" in n else ("fehler", n["fehler"]))
                        ev.set()
                elif "fehler" in n:            # Laden schlug fehl
                    self._tot(n["fehler"])
        except (OSError, ValueError):
            pass
        code = self._p.poll()
        self._tot("BeeNara-Prozess beendet" + (f" (Code {code})" if code not in (None, 0) else ""))


# --------------------------------------------------------------------------- #
#  Die Seite des Dieners
# --------------------------------------------------------------------------- #
def dienen(bee, ein, aus) -> None:
    """Melden, dass ``bee`` bereit ist, und Aufträge aus ``ein`` beantworten, bis ``ein`` endet."""
    sperre = threading.Lock()

    def senden(obj) -> None:
        daten = _zeile(obj)
        with sperre:
            aus.write(daten)
            aus.flush()

    def eins(auftrag: dict) -> None:
        nr = auftrag.get("nr")
        try:
            d = bee.decide(auftrag["text"], auftrag["categories"], **auftrag.get("kw", {}))
            senden({"nr": nr, "decision": asdict(d)})
        except Exception as exc:
            senden({"nr": nr, "fehler": f"{type(exc).__name__}: {exc}"})

    senden({"bereit": {"text_zeichen": getattr(bee, "text_zeichen", None),
                       "cal": getattr(bee, "cal", None)}})
    with ThreadPoolExecutor(max_workers=GLEICHZEITIG, thread_name_prefix="beenara") as pool:
        for zeile in ein:
            try:
                auftrag = json.loads(zeile)
            except ValueError:
                continue
            pool.submit(eins, auftrag)


def main(argv: list[str]) -> int:
    """Einstieg des Dieners: ``<modellordner> <threads>``."""
    # Das Protokoll bekommt eine eigene Kopie von stdout; was Bibliotheken drucken, geht nach stderr.
    aus = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    ein = os.fdopen(os.dup(0), "rb")
    try:
        from .beenara_laufzeit import BeeNara

        bee = BeeNara(argv[0], threads=int(argv[1]))
    except BaseException as exc:            # auch fehlende Laufzeit (ImportError) melden
        aus.write(_zeile({"fehler": f"{type(exc).__name__}: {exc}"}))
        aus.flush()
        return 1
    dienen(bee, ein, aus)
    return 0
