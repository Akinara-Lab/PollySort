"""PollySort — interaktive Bienenstock-Konsole (REPL).

Der eigentliche Konsolen-Code. Nach der Installation startet ihn der Befehl ``pollysort``;
aus dem Repo heraus ``python polly.py``. Beide Wege rufen ``main()`` auf.

Ein Projekt ist ein Ordner, dessen lose Dateien der Posteingang sind — 'sortiere' (oder 's')
räumt sie in Kategorie-Ordner ein. Alles Generierte liegt versteckt in EINEM Ordner '.honig'.
Drei Modi: Sparmodus (reine Heuristik, jeder Rechner), Lokal (KI über Ollama) und Cloud
(KI über OpenRouter) — umschalten mit 'modus spar | lokal | cloud'.
"""

from __future__ import annotations

import cmd
import shlex
import sys
from pathlib import Path

from pollysort import __version__, config, i18n
from pollysort.config import DEFAULT_CATEGORIES, HiveSeed
from pollysort.console import BeeConsole, resolve_theme
from pollysort.guards import IgnoreMatcher
from pollysort.journal import Journal
from pollysort.llm import build_client
from pollysort.lock import QueenLock, QueenLockError
from pollysort.pipeline import Context, run_cycle
from pollysort.scout import walk

# Pfeiltasten-Historie & Zeilenbearbeitung. Unter Windows via pyreadline3, sonst GNU readline.
try:
    import readline  # noqa: F401
except Exception:
    readline = None  # type: ignore[assignment]

BANNER = r"""
 ___     _ _      ___          _
| _ \___| | |_  _/ __| ___ _ _| |_        🐝  PollySort
|  _/ _ \ | | || \__ \/ _ \ '_|  _|          Your learning document archivist
|_| \___/_|_|\_, |___/\___/_|  \__|          Developed by Akinara
             |__/
"""


# Wörter, mit denen der Nutzer eine laufende interaktive Aktion (Setup, Rückfrage …) verlässt,
# OHNE sie auszuführen. Zusätzlich brechen Strg-C und Strg-D/Z jede Abfrage ab.
ABORT_WORDS = {"abbruch", "abbrechen", "abbrich", "bye", "tschuess", "tschüss",
               "cancel", "abort", "esc", "escape", "exit", "quit", "zurück", "zurueck"}


class AbortAction(Exception):
    """Der Nutzer hat eine laufende interaktive Aktion abgebrochen — nichts ausführen."""


class _AiProbe:
    """Zählende Analyse-Funktion für den Waben-Vorschlag (BUG-6).

    Scheitert die KI-Analyse einer Datei (Provider down, kaputtes JSON …), wird das
    GEZÄHLT und als Fehler weitergereicht, damit ``propose_structure`` heuristisch
    weitermacht — statt „_unassigned" als vermeintliches KI-Ergebnis zu übernehmen
    und dem Nutzer eine „Sonstiges"-Taxonomie als KI-Analyse zu verkaufen.
    """

    def __init__(self, client):
        self._client = client
        self.ok = 0
        self.errors = 0
        self.last_reason: str | None = None
        #: (Finding, Analyse) je erfolgreich untersuchtem Dokument. Diese Analysen waren
        #: bisher nach dem Zählen weg — dabei sind sie genau das Wissen, mit dem sich das
        #: Gedächtnis vorwärmen lässt (siehe `_gedaechtnis_vorwaermen`).
        self.proben: list = []

    def __call__(self, finding) -> tuple[str, list[str]]:
        from pollysort.extractor import extract
        from pollysort.models import Status
        a, status, reason = extract(finding, self._client, max_file_mb=100)
        if status != Status.INDEXED:
            self.errors += 1
            self.last_reason = str(reason or "Analyse fehlgeschlagen")
            raise RuntimeError(self.last_reason)
        self.ok += 1
        self.proben.append((finding, a))
        return a.kategorie, list(a.keywords)


class BeehiveShell(cmd.Cmd):
    """Die interaktive Konsole. Verwaltet mehrere Projekte (jedes ein eigener Ordner)."""

    def __init__(self, hive: Path | None):
        super().__init__()
        _cfg = config.load_config()
        self._theme_pref = _cfg.theme                 # dark | light | auto (Nutzer-Voreinstellung)
        self.con = BeeConsole(theme=resolve_theme(_cfg.theme))
        self._static_view = _cfg.static_view          # statische Ansicht (kein Log-Scrolling)
        from pollysort import i18n
        i18n.set_language(getattr(_cfg, "language", "de"))   # UI-Sprache (de|en)
        self.hive: Path | None = hive
        self.offline = True
        self._ollama: bool | None = None      # lazy - siehe _ollama_ready()
        self._proben: list = []               # Analysen des letzten Struktur-Vorschlags
        self._sync_prompt()

    def _maybe_auto_theme(self) -> None:
        """Im Automatik-Modus das Thema anhand der Tageszeit umschalten (tags dunkel, abends hell)."""
        if self._theme_pref != "auto":
            return
        eff = resolve_theme("auto")
        if eff != self.con.theme_name:
            self.con.set_theme(eff)                   # emittiert die Farb-OSC (nur im Terminal)

    def _use_static_view(self) -> bool:
        """Statische Ansicht nur im echten Terminal (nicht bei Pipe/CI/quiet)."""
        return (self._static_view and not self.con.quiet
                and sys.stdout.isatty() and sys.stdin.isatty())

    def _render_frame(self) -> None:
        """Bildschirm leeren und die persistente Kopfzeile neu zeichnen (statische Ansicht)."""
        if not self._use_static_view():
            return
        self.con.clear()
        self.con.header(self._header_status())

    def _header_status(self) -> str:
        label = self.hive.name if self.hive else i18n.t("header.noproject")
        parts = [label]
        if self.hive:
            try:
                seed = config.load_seed(self.hive)
                parts.append(i18n.t("header.mode", provider=i18n.modus_name(seed.provider)))
                n = self._inbox_count()
                parts.append(i18n.t("header.loose", n=n) if n else i18n.t("header.tidy"))
            except Exception:
                pass
        theme = f"auto·{self.con.theme_name}" if self._theme_pref == "auto" else self.con.theme_name
        parts.append(i18n.t("header.theme", theme=theme))
        return "  ·  ".join(parts)

    def _sync_prompt(self) -> None:
        label = self.hive.name if self.hive else i18n.t("header.noproject")
        self.prompt = f"🐝 {label} ▸ "

    # ------------------------------------------------------------------ #
    #  REPL-Schleife (Pfeiltasten-Historie, Strg-C bricht nur die Zeile ab)
    # ------------------------------------------------------------------ #
    def cmdloop(self, intro=None) -> None:  # type: ignore[override]
        self.preloop()
        hist = self._load_history()
        stop = False
        while not stop:
            try:
                line = input(self.prompt)
            except EOFError:                 # Strg-D / Strg-Z → sauber beenden
                self.con.raw("")
                line = "exit"
            except KeyboardInterrupt:        # Strg-C → nur die Zeile verwerfen, weiterlaufen
                self.con.raw("^C")
                continue
            # UTF-8-BOM tolerieren (erste Zeile aus Pipes/Skripten, z. B. PowerShell).
            # Je nach stdin-Encoding kommt er als U+FEFF ODER als die rohen Bytes
            # "\xef\xbb\xbf" (dekodiert zu 'ï»¿') an — beide Formen abstreifen.
            for _bom in ("﻿", "ï»¿"):
                if line.startswith(_bom):
                    line = line[len(_bom):]
            line = self.precmd(line)
            self._maybe_auto_theme()      # Automatik: Thema ggf. an die Tageszeit anpassen
            # Statische Ansicht: vor der Ausgabe Bildschirm leeren + Kopfzeile neu zeichnen,
            # damit sich die Konsole selbst aktualisiert statt endlos nach oben zu scrollen.
            if line.strip():
                self._render_frame()
            try:
                stop = self.onecmd(line)
                stop = self.postcmd(stop, line)
            except AbortAction:
                # Nutzer hat die Aktion (z. B. Setup) abgebrochen — sauber verlassen.
                self.con.info(i18n.t("r.aborted"), "🐝")
                stop = False
            except Exception as exc:
                # Ein fehlerhafter Befehl darf nie die ganze Konsole beenden (§16) —
                # melden und weitermachen. (Strg-C ist BaseException und bleibt außen.)
                self.con.error(i18n.t("r.failed", err=exc))
                stop = False
        self.postloop()
        self._save_history(hist)

    def _load_history(self) -> Path | None:
        if readline is None:
            return None
        path = config.POLLYSORT_HOME / "history"
        try:
            config.POLLYSORT_HOME.mkdir(parents=True, exist_ok=True)
            if path.exists():
                readline.read_history_file(str(path))
            readline.set_history_length(500)
        except Exception:
            return None
        return path

    def _save_history(self, path: Path | None) -> None:
        if readline is not None and path is not None:
            try:
                readline.write_history_file(str(path))
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    #  Start & Hilfe
    # ------------------------------------------------------------------ #
    def preloop(self) -> None:
        self.con.raw(BANNER, style="honey")
        try:
            self._global_onboarding()          # einmalig: Sprache → Darstellung → KI
            # Erst NACH der Sprachwahl — sonst stünde die erste Zeile in einer Sprache,
            # die der Nutzer soeben abgewählt hat.
            self.con.info(i18n.t("start.hint", version=__version__), "🐝")
            if self.hive is None:
                self._first_run()
            else:
                self._open_project(self.hive, greet=True)
        except AbortAction:
            # Nutzer hat die Ersteinrichtung abgebrochen — Konsole trotzdem starten.
            self.con.info(i18n.t("setup.aborted"), "🐝")

    def _global_onboarding(self) -> None:
        """Einmalige Grundeinrichtung VOR den Projekten: Sprache → Darstellung → KI.

        Der Ablauf selbst liegt in :mod:`pollysort.firstrun` (dort ohne Terminal testbar);
        hier wird nur verdrahtet und das Ergebnis persistiert. Die Flugrouten-Frage ist
        bewusst NICHT mehr Teil des Erststarts: ohne Projekt gibt es noch keine Deadlines,
        über die jemand benachrichtigt werden könnte — der Hinweis steht jetzt im Überblick.
        """
        from pollysort import beenara, firstrun
        cfg = config.load_config()
        if cfg.onboarded:
            # Bestandsnutzer: Einrichtung steht schon — nur die ersten Handgriffe nachreichen.
            if not getattr(cfg, "tutorial_seen", False):
                firstrun.show_next_steps(self.con)
                cfg.tutorial_seen = True
                config.save_config(cfg)
            return
        res = firstrun.run(
            self.con, self._ask,
            ollama_probe=self._ollama_ready,
            has_key=lambda: config.load_credentials() is not None,
            save_key=self._save_key,
            beenara_present=lambda: beenara.stand().passend and not beenara.laufzeit_fehlt(),
            beenara_pull=self._beenara_laden,
            apply_theme=self._apply_theme,
        )
        # Erst nach dem vollständigen Durchlauf schreiben — ein Abbruch hinterlässt nichts.
        cfg = config.load_config()
        cfg.language = res.language
        cfg.theme = res.theme
        cfg.llm_provider = res.provider
        cfg.onboarded = True
        cfg.tutorial_seen = True
        config.save_config(cfg)
        self.offline = res.provider == "offline"

    def _first_run(self) -> None:
        """Kein Projekt hinterlegt → Erst-Einrichtung, beginnend mit dem Pfad."""
        self.con.info(i18n.t("firstrun.welcome"), "🐝")
        self.con.raw("   " + i18n.t("firstrun.what"))
        self._new_project()

    # Befehle, die auch OHNE aktives Projekt erlaubt sind.
    _NO_PROJECT_OK = {"neu", "wechsel", "ordner", "projekte", "setup",
                      "home", "start", "zuhause", "doctor", "beenara", "ollama", "ocr",
                      "modell", "modellwechsel", "flugrouten", "api",
                      "schluessel", "key", "apikey",
                      "thema", "theme", "farbe", "ansicht", "view",
                      "sprache", "language", "lang",
                      "oberflaeche", "web",           # der Assistent im Browser braucht kein Projekt
                      "anwendung", "app",
                      # englische Aliase
                      "new", "switch", "projects", "mode", "model", "routes",
                      "hilfe", "help", "exit", "quit", "eof", ""}

    def precmd(self, line: str) -> str:
        """Ohne aktives Projekt nur Projekt-Befehle zulassen (statt eines Fehlers)."""
        name = line.strip().split(" ", 1)[0].lower() if line.strip() else ""
        if self.hive is None and name not in self._NO_PROJECT_OK:
            self.con.ask(i18n.t("noproject.hint"))
            return ""
        return line

    def _open_project(self, hive: Path, *, greet: bool = False) -> None:
        """Ein Projekt öffnen: bekanntes laden, neues per Assistent einrichten."""
        self.hive = hive
        self._sync_prompt()
        if config.is_setup(hive):
            seed = config.load_seed(hive)
            self.offline = seed.provider == "offline"
            config.register_project(hive)
            config.remember_last_hive(hive)
            self.con.info(i18n.t("open.project", name=seed.name or hive.name, path=hive), "📂")
            self.con.info(i18n.t("open.mode", provider=i18n.modus_name(seed.provider),
                                 cats=", ".join(seed.categories)), "🧠")
            self._show_inbox()
            # Eingangs-Verhalten beim Öffnen anwenden (§ Überwachung).
            if seed.watch == "move" and self._inbox_count():
                self.con.info(i18n.t("open.sorting_new"), "⚡")
                self._cycle(mode="move", nacherfassen=False)
            elif seed.watch != "off" and self._inbox_count():
                self.con.info(i18n.t("open.watch_active", watch=seed.watch), "👀")
        else:
            self.con.info(i18n.t("open.folder", path=hive), "📂")
            self.con.ask(i18n.t("open.not_setup"))
            if self._ja_default(i18n.t("open.setup_now")):
                self._run_setup(hive)
            else:
                self.offline = True
                self.con.info(i18n.t("open.setup_later"), "🐝")
                if greet:
                    self._show_inbox()

    def _show_inbox(self) -> None:
        from pollysort import i18n
        n = self._inbox_count()
        if n:
            self.con.honey(i18n.t("inbox.some", n=n), "📥")
        else:
            self.con.info(i18n.t("inbox.empty"), "📭")

    def _inbox_paths(self) -> list[Path]:
        if not self.hive:
            return []
        try:
            return walk([self.hive], IgnoreMatcher(self.hive), recursive=False)
        except Exception:
            return []

    def _inbox_count(self) -> int:
        return len(self._inbox_paths())

    def emptyline(self) -> bool:
        return False

    def default(self, line: str) -> None:
        """Unbekannter Befehl — mit Vorschlag, wenn ein bekannter Name nah dran liegt
        („sortire" → „sortiere"). Deutsche wie englische Namen zählen."""
        import difflib
        word = line.strip().split(" ", 1)[0].lower()
        names = sorted({n[3:] for n in self.get_names()
                        if n.startswith("do_") and n != "do_EOF" and len(n) > 4})
        near = difflib.get_close_matches(word, names, n=3, cutoff=0.6)
        if near:
            options = " / ".join(f"'{n}'" for n in near)
            self.con.error(i18n.t("unknown.suggest", line=repr(line), options=options))
        else:
            self.con.error(i18n.t("unknown.cmd", line=repr(line)))

    # Hilfe-Tabelle: (deutscher Name, englischer Name, Schlüssel der Beschreibung). Die
    # UI-Sprache entscheidet, welcher Name gezeigt wird — funktionieren tun immer beide.
    # Ein Test prüft, dass jeder genannte Name auch wirklich ein Befehl ist.
    _HELP: dict[str, list[tuple[str, str, str]]] = {
        "help.group.daily": [
            ("home  (start)", "home  (start)", "help.d.home"),
            ("sortiere  (s)", "sort  (s)", "help.d.sort"),
            ("vorschau  (v)", "preview  (v)", "help.d.preview"),
            ("rueckfragen  (r)", "review  (r)", "help.d.review"),
            ("status", "status", "help.d.status"),
            ("liste [kategorie]", "list [category]", "help.d.list"),
            ("suche <wort>", "search <word>", "help.d.search"),
            ("anwendung  (app)", "app", "help.d.app"),
            ("oberflaeche  (web)", "web", "help.d.web"),
        ],
        "help.group.situational": [
            ("wache", "watch", "help.d.watch"),
            ("sortiere turbo [N]", "sort turbo [N]", "help.d.turbo"),
            ("scan  (sweep)", "scan  (sweep)", "help.d.scan"),
            ("importiere <ordner>", "import <folder>", "help.d.import"),
            ("zuordnen <id> <kat>", "assign <id> <cat>", "help.d.assign"),
            ("analysiere <id>", "reanalyze <id>", "help.d.reanalyze"),
            ("unterordner <kat> <muster>", "subfolder <cat> <pattern>", "help.d.subfolder"),
            ("dubletten [aufraeumen]", "duplicates [cleanup]", "help.d.duplicates"),
            ("papierkorb <id> · leeren", "trash <id> · empty", "help.d.trash"),
            ("zurueckholen <id> · rueckflug", "restore <id> · undo", "help.d.restore"),
            ("fortschritt", "progress", "help.d.progress"),
            ("wabenbau [kategorie]", "charter [category]", "help.d.charter"),
            ("kalender [melden] · schwarm", "calendar [notify] · swarm", "help.d.calendar"),
            ("empfehlung [para|..]", "recommend [para|..]", "help.d.recommend"),
        ],
        "help.group.pro": [
            ("neu [pfad] · wechsel [nr]", "new [path] · switch [n]", "help.d.new"),
            ("projekte · setup", "projects · setup", "help.d.projects"),
            ("modus <spar|lokal|cloud>", "mode <low|local|cloud>", "help.d.mode"),
            ("modell [name|liste]", "model [name|list]", "help.d.model"),
            ("schluessel [test|setzen|entfernen]", "key [test|set|remove]", "help.d.key"),
            ("flugrouten [setup|test|microsoft]", "routes [setup|test|microsoft]", "help.d.routes"),
            ("postfach [abholen|liste|ordner <name>]", "mailbox [fetch|list|folder <name>]",
             "help.d.mailbox"),
            ("discord [abholen|liste|kanal <id>]", "discord [fetch|list|channel <id>]",
             "help.d.discord"),
            ("reflektiere · wachstafel [leeren]", "reflect · rules [clear]", "help.d.reflect"),
            ("gedaechtnis [approve|neu]", "memory [approve|rebuild]", "help.d.memory"),
            ("nacherfassen [an|aus|jetzt]", "enrich [on|off|now]", "help.d.enrich"),
            ("person <name> <kat,..>", "person <name> <cat,..>", "help.d.person"),
            ("doctor", "doctor", "help.d.doctor"),
            ("beenara [laden|big|modell]", "beenara [pull|big|model]", "help.d.beenara"),
            ("ollama [laden [sprache|gedaechtnis]]", "ollama [pull [language|memory]]", "help.d.ollama"),
            ("ocr [laden|an|aus|entfernen]", "ocr [pull|on|off|remove]", "help.d.ocr"),
            ("sprache <de|en>", "language <de|en>", "help.d.language"),
            ("thema [dunkel|hell|auto]", "theme [dark|light|auto]", "help.d.theme"),
            ("ansicht [statisch|log]", "view [static|log]", "help.d.view"),
            ("hilfe · exit", "help · exit", "help.d.help"),
        ],
    }

    def do_hilfe(self, _arg: str) -> None:
        """Alle Befehle mit Kurzbeschreibung anzeigen — in der aktiven Sprache."""
        from rich.table import Table
        from rich.text import Text

        from pollysort.heuristics import datums_muster
        english = i18n.get_language() == "en"
        # Die wichtigsten Kürzel gleich oben — der Rest ist gruppiert darunter.
        self.con.info(i18n.t("help.shortcuts"), "⌨️")
        for group_key, rows in self._HELP.items():
            self.con.rule(i18n.t(group_key))
            table = Table(show_header=False, box=None, padding=(0, 3, 0, 0))
            table.add_column(no_wrap=True)
            table.add_column(overflow="fold")
            for de_name, en_name, desc_key in rows:
                desc = i18n.t(desc_key, pattern=datums_muster())
                table.add_row(Text(en_name if english else de_name, style="honey"), Text(desc))
            self.con.raw(table)
        self.con.info(i18n.t("help.tip"), "🐝")
        self.con.info(i18n.t("help.names"), "🌐")

    do_help = do_hilfe

    def do_exit(self, _arg: str) -> bool:
        """Konsole verlassen."""
        self.con.info(i18n.t("bye"), "🐝")
        return True

    do_quit = do_exit

    def do_EOF(self, _arg: str) -> bool:
        self.con.raw("")
        return self.do_exit(_arg)

    # ------------------------------------------------------------------ #
    #  Kern-Aktionen
    # ------------------------------------------------------------------ #
    def do_sortiere(self, arg: str) -> None:
        """sortiere [turbo [N]] — lose Dateien in Kategorie-Ordner einräumen.

        'sortiere turbo' aktiviert den Ultra Swarm: die KI-Analysen laufen parallel
        (Standard 10 Bienen, 'turbo N' setzt die Anzahl) — für viele Dateien deutlich
        schneller, gleiches Ergebnis.
        """
        workers = 1
        parts = arg.split()
        if parts and parts[0].lower() in ("turbo", "swarm", "ultra"):
            workers = 10
            if len(parts) > 1 and parts[1].isdigit():
                workers = max(2, int(parts[1]))
        self._cycle(mode="move", workers=workers)

    do_s = do_sortiere

    def do_vorschau(self, _arg: str) -> None:
        """vorschau — zeigen, wohin sortiert würde, und direkt anwenden können.

        Die Analyse wird zwischengespeichert: Wer nach der Vorschau „Anwenden" wählt,
        zahlt KEINE zweiten KI-Anfragen — es wird nur noch verschoben & gespeichert.
        """
        cache: dict = {}
        summary = self._cycle(mode="move", dry_run=True, cache=cache)
        if not summary or not getattr(summary, "stored", 0):
            return          # nichts würde einsortiert → nichts anzuwenden
        if self._ja(i18n.t("r.preview.apply")):
            self._cycle(mode="move", dry_run=False, cache=cache, announce=False)
        else:
            self.con.info(i18n.t("r.preview.none"), "🧪")

    do_v = do_vorschau

    def do_erfasse(self, _arg: str) -> None:
        """erfasse — nur katalogisieren (Kategorie-Vorschlag), nichts verschieben."""
        self._cycle(mode="index")

    def do_importiere(self, arg: str) -> None:
        """importiere <ordner> — Dateien aus einem anderen Ordner hierher sortieren."""
        folder = arg.strip().strip('"')
        if not folder:
            self.con.ask(i18n.t("r.import.usage"))
            return
        src = Path(folder).expanduser().resolve()
        if not src.is_dir():
            self.con.error(i18n.t("r.import.nofolder", path=src))
            return
        self._cycle(mode="move", roots=[src], recursive=True)

    def do_scan(self, _arg: str) -> None:
        """scan — den ganzen Ordner auf manuelle Änderungen prüfen (verschoben/geändert/neu)
        und aus manuellen Verschiebungen ZWISCHEN Waben lernen (Selbstlern-Schleife)."""
        ctx = self._ctx()
        from pollysort.sweeper import sweep
        try:
            with QueenLock(ctx.hive):
                report = sweep(ctx, mode="index")
        except QueenLockError as exc:
            self.con.error(str(exc))
            return
        # Hast du Dateien von Hand umsortiert, leitet die Königin daraus Regeln ab.
        if report.learned:
            self.con.honey(i18n.t("r.scan.learned", n=report.learned), "🧠")
            self._reflektieren(ctx, laut=False)

    do_sweep = do_scan

    def do_unterordner(self, arg: str) -> None:
        """unterordner [<kategorie> <muster|aus>] — dynamische Unterordner je Kategorie.

        Platzhalter: {jahr}/{monat}/{tag}. Beispiel: 'unterordner rechnung {jahr}/{monat}'
        legt Rechnungen künftig nach Jahr/Monat ab. Ohne Argumente: aktuelle Regeln zeigen.
        """
        from pollysort.heuristics import datums_muster
        seed = config.load_seed(self.hive)
        parts = arg.split()
        if not parts:
            if not seed.subrouting:
                self.con.info(i18n.t("r.sub.none", pattern=datums_muster()), "🗂️")
                return
            self.con.rule(i18n.t("r.sub.title"))
            for k, v in seed.subrouting.items():
                self.con.raw(f"    {k:<22} → {v}")
            return
        if len(parts) < 2:
            self.con.ask(i18n.t("r.sub.usage", pattern=datums_muster()))
            return
        kat = parts[0].strip().lower()
        muster = " ".join(parts[1:]).strip()
        if muster.lower() in ("aus", "off", "-"):
            seed.subrouting.pop(kat, None)
            self.con.honey(i18n.t("r.sub.removed", cat=kat), "🗂️")
        else:
            seed.subrouting[kat] = muster
            self.con.honey(i18n.t("r.sub.set", cat=kat, pattern=muster), "🗂️")
        config.write_seed(self.hive, seed)

    def _cycle(self, *, mode: str, roots=None, recursive=None, dry_run: bool = False,
               cache: dict | None = None, announce: bool = True, workers: int = 1,
               nacherfassen: bool = True):
        """Einen Sortier-Lauf ausführen und die Summary zurückgeben (oder None bei Lock-Fehler).

        ``nacherfassen``: danach Titel/Zusammenfassungen per KI verfeinern (Plan §8.3). Aus
        beim automatischen Sortieren (Projekt öffnen, ``wache``) — dort soll nichts blockieren.
        """
        ctx = self._ctx()
        from pollysort.wachstafel import Wachstafel
        if announce and Wachstafel(self.hive).exists():
            self.con.bloom(i18n.t("r.cycle.rules"), "🐝")
        try:
            with QueenLock(ctx.hive):
                summary = run_cycle(ctx, mode=mode, roots=roots, recursive=recursive,
                                    dry_run=dry_run, cache=cache, workers=workers)
                if nacherfassen and not dry_run:
                    self._nacherfassen(ctx)
        except QueenLockError as exc:
            self.con.error(str(exc))
            return None
        # Häufen sich Fehler im OpenRouter-Modus, ist meist der Schlüssel abgelaufen —
        # klaren Weg zum Erneuern zeigen, statt es als „nicht erreichbar" stehen zu lassen.
        if getattr(summary, "errors", 0) and ctx.cfg.llm_provider == "openrouter":
            self.con.ask(i18n.t("r.cycle.keyhint"))
        if not dry_run:
            # Eine Vorschau ist nebenwirkungsfrei — sie zählt bewusst NICHT auf den
            # Fortschritt ein. Gezählt wird nur, was wirklich einsortiert wurde.
            self._fortschritt_buchen(summary)
        return summary

    def _nacherfassen(self, ctx, *, explizit: bool = False) -> None:
        """Vorgemerkte Einträge per KI verfeinern — die Dateien liegen da schon richtig.

        Strg-C beendet nur diese Runde; was fertig ist, ist gesichert, der Rest bleibt
        vorgemerkt. Läuft innerhalb des Locks des Aufrufers.
        """
        from pollysort import entscheidung, nacherfassung
        if not entscheidung.unterstuetzt(ctx.client):
            if explizit:
                self.con.info(i18n.t("nx.nollm"), "✍️")
            return
        if not explizit and not getattr(ctx.seed, "nacherfassung", True):
            return
        vorher = len(nacherfassung.offen(ctx.hive))
        if not vorher:
            if explizit:
                self.con.info(i18n.t("nx.none"), "✍️")
            return
        self.con.info(i18n.t("nx.start", n=vorher), "✍️")
        grund = None
        try:
            fertig, grund = nacherfassung.nacherfassen(ctx)
        except KeyboardInterrupt:
            self.con.raw("^C")
            fertig = vorher - len(nacherfassung.offen(ctx.hive))
        if fertig:
            self.con.honey(i18n.t("nx.done", n=fertig), "✍️")
        if grund:
            self.con.error(i18n.t("nx.stopped", reason=grund))
        rest = len(nacherfassung.offen(ctx.hive))
        if rest:
            self.con.info(i18n.t("nx.left", n=rest), "✍️")

    def do_nacherfassen(self, arg: str) -> None:
        """nacherfassen [an|aus|jetzt] — Titel/Zusammenfassung nach dem Sortieren per KI
        verfeinern (auch: enrich [on|off|now])."""
        from pollysort import nacherfassung
        key = arg.strip().lower()
        if key in ("an", "ein", "on"):
            self._update_seed(nacherfassung=True)
            self.con.honey(i18n.t("nx.set_on"), "✍️")
            return
        if key in ("aus", "off"):
            self._update_seed(nacherfassung=False)
            self.con.honey(i18n.t("nx.set_off"), "✍️")
            return
        if key in ("jetzt", "now", "los"):
            ctx = self._ctx()
            try:
                with QueenLock(ctx.hive):
                    self._nacherfassen(ctx, explizit=True)
            except QueenLockError as exc:
                self.con.error(str(exc))
            return
        seed = config.load_seed(self.hive)
        state = i18n.t("nx.on" if seed.nacherfassung else "nx.off")
        self.con.info(i18n.t("nx.status", state=state, n=len(nacherfassung.offen(self.hive))), "✍️")

    do_enrich = do_nacherfassen

    def _fortschritt_buchen(self, summary, *, korrekturen: int = 0) -> None:
        """Den Bienenstock wachsen lassen und neue Abzeichen feiern.

        Läuft strikt nebenwirkungsarm: Wenn hier etwas schiefgeht, darf das den
        Sortierlauf nicht nachträglich beschädigen — der ist längst fertig.
        """
        from pollysort import spiel
        try:
            stand, neue, aufgestiegen = spiel.buchen(
                self.hive, summary, korrekturen=korrekturen,
                eingang_leer=self._inbox_count() == 0)
            for schluessel in neue:
                self.con.honey(i18n.t("spiel.neu",
                                      name=i18n.t(f"spiel.abzeichen.{schluessel}"),
                                      grund=i18n.t(f"spiel.grund.{schluessel}")), "🏅")
            if aufgestiegen:
                self.con.celebrate(i18n.t("spiel.aufgestiegen",
                                          stufe=i18n.t(f"spiel.stufe.{stand.stufe}")))
        except Exception:
            pass

    def _start_inbox_observer(self, wake):
        """watchdog-Observer auf dem Eingangsordner (nur Root). None, wenn nicht verfügbar."""
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except Exception:
            return None
        try:
            handler = FileSystemEventHandler()
            handler.on_any_event = lambda _e: wake.set()   # jede Änderung weckt die Wache
            obs = Observer()
            obs.schedule(handler, str(self.hive), recursive=False)   # nur der Eingang
            obs.start()
            return obs
        except Exception:
            return None

    def do_wache(self, arg: str) -> None:
        """wache [notify|move] — Eingang in Echtzeit überwachen (watchdog, Poll-Fallback).

        Neue Dateien im Eingang werden sofort erkannt (watchdog) und gemeldet bzw. sortiert.
        Ist watchdog nicht verfügbar, greift ein Poll-Rhythmus. Strg-C beendet.
        """
        import threading
        import time
        seed = config.load_seed(self.hive)
        action = arg.strip().lower() or (seed.watch if seed.watch != "off" else "notify")
        if action not in ("notify", "move"):
            action = "notify"
        poll = max(3, seed.watch_seconds)
        verb = i18n.t("r.watch.move" if action == "move" else "r.watch.notify")

        wake = threading.Event()
        observer = self._start_inbox_observer(wake)
        modus = (i18n.t("r.watch.realtime") if observer is not None
                 else i18n.t("r.watch.poll", s=poll))
        self.con.honey(i18n.t("r.watch.on", mode=modus, action=verb), "🟢")
        self._deadlines_wachen()          # beim Start einmal die Deadlines prüfen
        self._postfach_wachen()           # … und im Postfach nachsehen (falls eingestellt)
        self._discord_wachen()            # … und im Discord-Kanal des Projekts
        seen = {str(p) for p in self._inbox_paths()}
        try:
            while True:
                # Sofort bei FS-Event weiter; sonst spätestens nach 'poll' (Fallback + Deadlines).
                fired = wake.wait(timeout=poll)
                wake.clear()
                if fired:
                    time.sleep(1.5)        # Debounce: halbfertige Downloads/Kopien ausreifen
                    wake.clear()
                new = [p for p in self._inbox_paths() if str(p) not in seen]
                if new:
                    ts = time.strftime("%H:%M:%S")
                    if action == "move":
                        self.con.honey(i18n.t("r.watch.sorting", ts=ts, n=len(new)), "📥")
                        self._cycle(mode="move", nacherfassen=False)
                    else:
                        self.con.ask(i18n.t("r.watch.new", ts=ts, n=len(new)))
                seen = {str(p) for p in self._inbox_paths()}
                self._deadlines_wachen()   # Wächterbienen behalten auch Deadlines im Blick
                self._postfach_wachen()    # neue Anhänge fallen beim nächsten Takt als „neu" auf
                self._discord_wachen()
        except KeyboardInterrupt:
            self.con.raw("")
            self.con.info(i18n.t("r.watch.stop"), "🐝")
        finally:
            if observer is not None:
                try:
                    observer.stop()
                    observer.join(timeout=2)
                except Exception:
                    pass

    def _deadlines_wachen(self) -> None:
        """Fällige Deadlines prüfen; bei aktiven Flugrouten echt versenden (Anti-Spam via Flag)."""
        try:
            from pollysort.swarm import Waechterbiene
            Waechterbiene(self._ctx()).deadlines_pruefen(innerhalb_tage=7)
        except Exception:
            pass          # der Terminwächter darf die Eingangs-Wache nie stören

    def _postfach_wachen(self) -> None:
        """Alle paar Minuten Anhänge aus dem Postfach-Ordner des Projekts holen (falls eingestellt)."""
        try:
            from pollysort import postfach
            seed = config.load_seed(self.hive)
            ergebnis, fehler = postfach.automatisch(
                self.hive, ordner=seed.postfach_ordner, max_mb=seed.max_file_mb,
                journal=self._ctx().journal if seed.postfach_ordner else None)
            if fehler:
                self.con.error(fehler)
            elif ergebnis is not None and (ergebnis.geholt or ergebnis.zu_gross):
                postfach.melden(self.con, ergebnis, max_mb=seed.max_file_mb)
        except Exception:
            pass          # das Postfach darf die Eingangs-Wache nie stören

    # ------------------------------------------------------------------ #
    #  Postfach — Anhänge aus einem E-Mail-Ordner in den Eingang holen
    # ------------------------------------------------------------------ #
    def do_postfach(self, arg: str) -> None:
        """postfach [abholen|liste|ordner <name>|aus] — Anhänge aus einem E-Mail-Ordner holen.

        Im Postfach wird nichts verändert: nur lesen, nichts löschen, nichts als gelesen markieren.
        """
        teile = arg.strip().split(" ", 1)
        sub = teile[0].lower()
        rest = teile[1].strip().strip('"') if len(teile) > 1 else ""
        if sub in ("abholen", "holen", "fetch"):
            self._postfach_abholen()
        elif sub in ("liste", "list", "folders"):
            self._postfach_liste()
        elif sub in ("ordner", "folder") and rest:
            self._update_seed(postfach_ordner=rest)
            self.con.honey(i18n.t("pf.set", folder=rest), "📧")
        elif sub in ("ordner", "folder"):
            self._postfach_liste()
        elif sub in ("aus", "off"):
            self._update_seed(postfach_ordner="")
            self.con.info(i18n.t("pf.off"), "📧")
        else:
            self._postfach_status()

    do_mailbox = do_postfach

    def _postfach_zugang(self):
        """Der Zugang zum Postfach — oder ``None`` mit einem Hinweis, was fehlt."""
        from pollysort import postfach
        from pollysort.flugrouten import load_flugrouten
        z = postfach.zugang(load_flugrouten())
        if z is None:
            self.con.ask(i18n.t("pf.nozugang"))
        return z

    def _postfach_status(self) -> None:
        from pollysort import postfach
        from pollysort.flugrouten import load_flugrouten
        seed = config.load_seed(self.hive)
        self.con.rule(i18n.t("pf.title"))
        z = postfach.zugang(load_flugrouten())
        if z is None:
            self.con.ask(i18n.t("pf.nozugang"))
        else:
            self.con.info(i18n.t("pf.account", addr=z.adresse, host=z.host), "📧")
        if not seed.postfach_ordner:
            self.con.info(i18n.t("pf.none"), "🐝")
            return
        st = postfach.stand(self.hive)
        self.con.info(i18n.t("pf.folder", folder=seed.postfach_ordner,
                             min=postfach.PAUSE // 60), "📧")
        if st["letzter_abruf"] and st["ordner"] == seed.postfach_ordner:
            self.con.info(i18n.t("pf.last", when=st["letzter_abruf"][:16].replace("T", " "),
                                 n=st["geholt"]), "🐝")
        else:
            self.con.info(i18n.t("pf.never"), "🐝")
        self.con.info(i18n.t("pf.usage"), "🐝")

    def _postfach_liste(self) -> None:
        from pollysort import postfach
        z = self._postfach_zugang()
        if z is None:
            return
        try:
            ordner = postfach.ordner_liste(z)
        except postfach.PostfachFehler as exc:
            self.con.error(str(exc))
            return
        self.con.rule(i18n.t("pf.folders"))
        for name in ordner:
            self.con.raw(f"   {name}")
        self.con.info(i18n.t("pf.pick"), "🐝")

    def _postfach_abholen(self) -> None:
        from pollysort import postfach
        seed = config.load_seed(self.hive)
        if not seed.postfach_ordner:
            self.con.info(i18n.t("pf.none"), "🐝")
            return
        z = self._postfach_zugang()
        if z is None:
            return
        self.con.bloom(i18n.t("pf.fetching", folder=seed.postfach_ordner), "🐝")
        try:
            ergebnis = postfach.abholen(self.hive, z, seed.postfach_ordner, max_mb=seed.max_file_mb)
        except postfach.PostfachFehler as exc:
            self.con.error(str(exc))
            return
        postfach.protokollieren(self._ctx().journal, ergebnis)
        postfach.melden(self.con, ergebnis, max_mb=seed.max_file_mb)

    # ------------------------------------------------------------------ #
    #  Discord — Anhänge aus dem Kanal des Projekts in den Eingang holen
    # ------------------------------------------------------------------ #
    def _discord_wachen(self) -> None:
        """Alle paar Minuten Anhänge aus dem Discord-Kanal des Projekts holen (falls eingestellt)."""
        try:
            from pollysort import discord_anhaenge
            seed = config.load_seed(self.hive)
            ergebnis, fehler = discord_anhaenge.automatisch(
                self.hive, kanal=seed.discord_kanal, max_mb=seed.max_file_mb,
                journal=self._ctx().journal if seed.discord_kanal else None)
            if fehler:
                self.con.error(fehler)
            elif ergebnis is not None and (ergebnis.geholt or ergebnis.zu_gross
                                           or ergebnis.verloren):
                discord_anhaenge.melden(self.con, ergebnis, max_mb=seed.max_file_mb)
        except Exception:
            pass          # Discord darf die Eingangs-Wache nie stören

    def do_discord(self, arg: str) -> None:
        """discord [abholen|liste|kanal <id>|aus] — Anhänge aus dem Discord-Kanal des Projekts holen.

        Im Kanal wird nichts verändert: nur lesen, nichts löschen, nichts schreiben.
        """
        from pollysort import discord_anhaenge
        teile = arg.strip().split(" ", 1)
        sub = teile[0].lower()
        rest = teile[1].strip().strip('"') if len(teile) > 1 else ""
        if sub in ("abholen", "holen", "fetch"):
            self._discord_abholen()
        elif sub in ("liste", "list", "channels", "kanaele", "kanäle"):
            self._discord_liste()
        elif sub in ("kanal", "channel") and rest:
            try:
                kanal = discord_anhaenge.kanal_pruefen(rest)
            except discord_anhaenge.DiscordFehler as exc:
                self.con.error(str(exc))
                return
            self._update_seed(discord_kanal=kanal)
            self.con.honey(i18n.t("dc.set", id=kanal), "🎮")
        elif sub in ("kanal", "channel"):
            self._discord_liste()
        elif sub in ("aus", "off"):
            self._update_seed(discord_kanal="")
            self.con.info(i18n.t("dc.off"), "🎮")
        else:
            self._discord_status()

    def _discord_bot(self) -> str:
        """Das Bot-Token zum Lesen — oder ``""`` mit einem Hinweis, was fehlt."""
        from pollysort import discord_anhaenge
        from pollysort.flugrouten import load_flugrouten
        bot_token = discord_anhaenge.token(load_flugrouten())
        if not bot_token:
            self.con.ask(i18n.t("dc.nobot"))
        return bot_token

    def _discord_status(self) -> None:
        from pollysort import discord_anhaenge
        from pollysort.flugrouten import load_flugrouten
        seed = config.load_seed(self.hive)
        self.con.rule(i18n.t("dc.title"))
        if discord_anhaenge.token(load_flugrouten()):
            self.con.info(i18n.t("dc.bot"), "🎮")
        else:
            self.con.ask(i18n.t("dc.nobot"))
        if not seed.discord_kanal:
            self.con.info(i18n.t("dc.none"), "🐝")
            return
        st = discord_anhaenge.stand(self.hive)
        self.con.info(i18n.t("dc.channel", id=seed.discord_kanal,
                             min=discord_anhaenge.PAUSE // 60), "🎮")
        if st["letzter_abruf"] and st["kanal"] == seed.discord_kanal:
            self.con.info(i18n.t("dc.last", when=st["letzter_abruf"][:16].replace("T", " "),
                                 n=st["geholt"]), "🐝")
        else:
            self.con.info(i18n.t("dc.never"), "🐝")
        self.con.info(i18n.t("dc.usage"), "🐝")

    def _discord_liste(self) -> None:
        from pollysort import discord_anhaenge
        bot_token = self._discord_bot()
        if not bot_token:
            return
        try:
            kanaele = discord_anhaenge.kanal_liste(bot_token)
        except discord_anhaenge.DiscordFehler as exc:
            self.con.error(str(exc))
            return
        if not kanaele:
            self.con.ask(i18n.t("dc.nochannels"))
            return
        self.con.rule(i18n.t("dc.channels"))
        for k in kanaele:
            self.con.raw(f"   {k['server']} · #{k['name']}   {k['id']}")
        self.con.info(i18n.t("dc.pick"), "🐝")

    def _discord_abholen(self) -> None:
        from pollysort import discord_anhaenge
        seed = config.load_seed(self.hive)
        if not seed.discord_kanal:
            self.con.info(i18n.t("dc.none"), "🐝")
            return
        bot_token = self._discord_bot()
        if not bot_token:
            return
        self.con.bloom(i18n.t("dc.fetching"), "🐝")
        try:
            ergebnis = discord_anhaenge.abholen(self.hive, bot_token, seed.discord_kanal,
                                                max_mb=seed.max_file_mb)
        except discord_anhaenge.DiscordFehler as exc:
            self.con.error(str(exc))
            return
        discord_anhaenge.protokollieren(self._ctx().journal, ergebnis)
        discord_anhaenge.melden(self.con, ergebnis, max_mb=seed.max_file_mb)

    # ------------------------------------------------------------------ #
    #  Anzeigen
    # ------------------------------------------------------------------ #
    def do_home(self, _arg: str) -> None:
        """home — zurück zum Start-/Zuhause-Bildschirm: Banner (Name) + aktuelles Projekt
        auf einen Blick + alle Projekte. Wie direkt nach dem Öffnen des Tools.

        Funktioniert aus jeder Ebene und bricht keinen Teil ab, wenn einer scheitert.
        """
        from pollysort import i18n
        # Wie am Anfang: Banner (Name) zeigen, damit 'home' sich wie der Startbildschirm anfühlt.
        self.con.raw(BANNER, style="honey")
        self.con.info(i18n.t("home.version", version=__version__), "🐝")
        self.con.rule(i18n.t("home.title"))
        if self.hive is None:
            self.con.info(i18n.t("home.noproject"), "🐝")
        else:
            seed = config.load_seed(self.hive)
            self.con.info(i18n.t("open.project", name=seed.name or self.hive.name,
                                 path=self.hive), "📂")
            self.con.info(i18n.t("home.mode", provider=i18n.modus_name(seed.provider),
                                 watch=seed.watch), "🧠")
            try:
                from pollysort.store import Store
                counts = Store(self.hive).status_counts()
            except Exception:
                counts = {}
            inbox = self._inbox_count()
            if inbox:
                self.con.honey(i18n.t("home.inbox", n=inbox), "📥")
            sorted_n = counts.get("assigned", 0) + counts.get("indexed", 0)
            if sorted_n:
                self.con.honey(i18n.t("home.sorted", n=sorted_n), "🍯")
            if counts.get("needs_review"):
                self.con.ask(i18n.t("home.review", n=counts["needs_review"]))
            if counts.get("error"):
                self.con.error(i18n.t("home.error", n=counts["error"]))
            # Anstehende Deadlines des Schwarms (nie den Home-Überblick abbrechen lassen).
            try:
                from pollysort.swarm import Koenigin
                faellig = Koenigin(self._ctx()).schwarm_status().get("deadlines_faellig", 0)
                if faellig:
                    self.con.ask(i18n.t("home.deadlines", n=faellig))
            except Exception:
                pass
        # Projektliste (nummeriert, aktives markiert) — der Sprungbrett-Teil.
        try:
            projects = config.list_projects()
            if projects:
                self._print_projects(projects)          # zieht die 'Projekte'-Überschrift selbst
                self.con.info(i18n.t("home.nav"), "🐝")
        except Exception:
            pass

    do_start = do_home
    do_zuhause = do_home

    def do_oberflaeche(self, arg: str) -> None:
        """oberflaeche — das Flugbrett öffnen: PollySort im Browser (auch: web).

        Startet den lokalen Server (nur 127.0.0.1) und öffnet den Browser. Wie 'wache' läuft
        er im Vordergrund — Strg-C schließt ihn und bringt dich zurück in die Konsole.
        'oberflaeche ohne-browser' druckt nur die Adresse.
        """
        from pollysort.web.server import starten
        browser = arg.strip().lower() not in ("ohne-browser", "no-browser", "--kein-browser")
        try:
            httpd, url, dienst = starten(self.hive, browser=browser)
        except OSError as exc:
            self.con.error(i18n.t("web.cli.failed", err=exc))
            return
        self.con.honey(i18n.t("web.cli.open", url=url), "🐝")
        self.con.info(i18n.t("web.cli.stop"), "🐝")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            self.con.raw("")
        finally:
            dienst.wache.stoppen()
            httpd.server_close()
            self.con.info(i18n.t("web.cli.closed"), "🐝")

    do_web = do_oberflaeche

    def do_anwendung(self, arg: str) -> None:
        """anwendung — PollySort im eigenen Programmfenster öffnen (auch: app).

        Dasselbe Flugbrett wie 'oberflaeche', aber in einem eigenen Fenster statt im Browser.
        Die Konsole wartet, bis du das Fenster schließt.
        """
        from pollysort.web.app import FENSTER, oeffnen
        art = arg.strip().lower() or "auto"
        if art not in FENSTER:
            art = "auto"
        self.con.honey(i18n.t("web.app.open"), "🐝")
        try:
            gezeigt = oeffnen(self.hive, fenster=art)
        except Exception as exc:
            self.con.error(i18n.t("web.app.failed", err=exc))
            return
        if gezeigt == "keins":
            self.con.error(i18n.t("web.app.nowindow"))
        else:
            self.con.info(i18n.t("web.app.closed"), "🐝")

    do_app = do_anwendung

    def do_status(self, _arg: str) -> None:
        """status — Überblick: lose Dateien, sortierte Einträge, offene Fälle."""
        from pollysort.store import Store
        counts = Store(self.hive).status_counts()
        seed = config.load_seed(self.hive)
        self.con.info(i18n.t("open.folder", path=self.hive), "📂")
        self.con.info(i18n.t("home.mode", provider=i18n.modus_name(seed.provider), watch=seed.watch), "🧠")
        inbox = self._inbox_count()
        if inbox:
            self.con.honey(i18n.t("home.inbox", n=inbox), "📥")
        sorted_n = counts.get("assigned", 0) + counts.get("indexed", 0)
        if sorted_n:
            self.con.honey(i18n.t("home.sorted", n=sorted_n), "🍯")
        if counts.get("needs_review"):
            self.con.ask(i18n.t("home.review", n=counts["needs_review"]))
        if counts.get("error"):
            self.con.error(i18n.t("home.error", n=counts["error"]))
        if not (inbox or sorted_n or counts):
            self.con.info(i18n.t("status.nothing"), "🐝")

    def do_liste(self, arg: str) -> None:
        """liste [kategorie|status] — sortierte Einträge auflisten."""
        from pollysort.models import Status
        from pollysort.store import Store
        arg = arg.strip().lower()
        store = Store(self.hive)
        if arg in {s.value for s in Status}:
            self._table(store.query(status=arg))
        else:
            self._table(store.query(kategorie=arg or None))

    do_l = do_liste

    def do_suche(self, arg: str) -> None:
        """suche <wort> — in Titel/Keywords/Zusammenfassung suchen."""
        if not arg.strip():
            self.con.ask(i18n.t("r.search.usage"))
            return
        from pollysort.store import Store
        self._table(Store(self.hive).query(keyword=arg.strip()))

    # ------------------------------------------------------------------ #
    #  Rückfragen & Korrektur
    # ------------------------------------------------------------------ #
    def do_rueckfragen(self, _arg: str) -> None:
        """rueckfragen — unsichere Dateien gebündelt & interaktiv zuordnen."""
        ctx = self._ctx()
        from pollysort.review import review
        try:
            with QueenLock(ctx.hive):
                beantwortet = review(ctx, mode="move")
        except QueenLockError as exc:
            self.con.error(str(exc))
            return
        # Jede Antwort hat dem Gedächtnis etwas beigebracht — das zählt wie 'zuordnen'.
        if beantwortet:
            self._fortschritt_buchen(None, korrekturen=beantwortet)

    do_r = do_rueckfragen

    def do_zuordnen(self, arg: str) -> None:
        """zuordnen <id> <kategorie> — Zuordnung korrigieren (trainiert das Gedächtnis)."""
        parts = shlex.split(arg)
        if len(parts) != 2:
            self.con.ask(i18n.t("r.assign.usage"))
            return
        ctx = self._ctx()
        from pollysort.review import apply_correction
        old = apply_correction(ctx, parts[0], parts[1], mode="move", source="assign")
        if old is None:
            self.con.error(i18n.t("r.noentry", id=parts[0]))
        else:
            self.con.honey(i18n.t("r.assign.ok", id=parts[0], old=old, new=parts[1].lower()))
            self._reflektieren(ctx, laut=False)   # Wachstafel gleich mit-aktualisieren
            # Dem Werkzeug etwas beizubringen ist echte Arbeit und zählt entsprechend.
            self._fortschritt_buchen(None, korrekturen=1)

    def _reflektieren(self, ctx, *, laut: bool = True) -> list:
        """Königin liest die Korrekturen und ritzt Regeln in die Wachstafel (RISE + ACE)."""
        from pollysort.swarm import Koenigin
        if laut:
            self.con.bloom(i18n.t("r.reflect.working"), "🐝")
        regeln = Koenigin(ctx).reflektieren()
        if regeln:
            self.con.honey(i18n.t("r.reflect.saved_n", n=len(regeln)), "📜")
        elif laut:
            self.con.info(i18n.t("r.reflect.few"), "🐝")
        return regeln

    def do_analysiere(self, arg: str) -> None:
        """analysiere <id> — einen Eintrag neu analysieren (auch: reanalyze).

        Für Altfälle, die falsch eingeordnet wurden: Die KI (im Sparmodus die Heuristik) liest
        die Datei noch einmal. Titel und Zusammenfassung werden aktualisiert. Schlägt die neue
        Analyse eine andere Kategorie vor, fragt PollySort, bevor es umsortiert — und lernt
        dann daraus wie bei 'zuordnen'.
        """
        from pollysort import nacherfassung
        from pollysort.config import pretty_category
        from pollysort.extractor import extract
        from pollysort.heuristics import snap_category
        from pollysort.models import Content, Status
        from pollysort.review import apply_correction
        from pollysort.scout import scout
        from pollysort.store import row_to_entry

        bee = arg.strip()
        if not bee:
            self.con.ask(i18n.t("r.reana.usage"))
            return
        ctx = self._ctx()
        row = ctx.store.by_id(bee)
        if not row:
            self.con.error(i18n.t("r.noentry", id=bee))
            return
        path = Path(row["path"])
        funde = scout([path]) if path.exists() else []
        if not funde:
            self.con.error(i18n.t("r.reana.missing", name=path.name))
            return
        self.con.bloom(i18n.t("r.reana.working", name=path.name), "🔎")
        try:
            with QueenLock(ctx.hive):
                analyse, status, grund = extract(funde[0], ctx.client,
                                                 max_file_mb=ctx.seed.max_file_mb)
                if status != Status.INDEXED:
                    self.con.error(i18n.t("r.reana.failed", reason=grund or "?"))
                    return
                entry = row_to_entry(row)
                entry.content = Content(title=analyse.title, summary=analyse.summary,
                                        keywords=list(analyse.keywords))
                entry.funktion.aufgabe = analyse.funktion_aufgabe
                entry.zustaendigkeit = ctx.taxonomy.persons_for(entry.kategorie)
                ctx.store.save(entry)                  # Kategorie & Ort bleiben vorerst
                nacherfassung.austragen(ctx.hive, entry.id)
        except QueenLockError as exc:
            self.con.error(str(exc))
            return
        self.con.honey(i18n.t("r.reana.done", title=analyse.title), "🔎")
        alt = row.get("kategorie") or "_unassigned"
        neu = snap_category(analyse.kategorie, ctx.taxonomy.categories) or "_unassigned"
        if neu == alt or neu == "_unassigned":
            self.con.info(i18n.t("r.reana.same", cat=pretty_category(alt)), "🔎")
            return
        if not self._ja_default(i18n.t("r.reana.move", old=pretty_category(alt),
                                       new=pretty_category(neu))):
            return
        try:
            with QueenLock(ctx.hive):
                apply_correction(ctx, entry.id, neu, source="analysiere")
        except QueenLockError as exc:
            self.con.error(str(exc))
            return
        self.con.honey(i18n.t("r.assign.ok", id=entry.id, old=alt, new=neu))

    do_reanalyze = do_analysiere

    def do_reflektiere(self, _arg: str) -> None:
        """reflektiere — Regeln aus deinen Korrekturen zeigen und nach Rückfrage ritzen."""
        ctx = self._ctx()
        from pollysort.feedback import Feedback
        from pollysort.wachstafel import Wachstafel
        wt = Wachstafel(ctx.hive)
        rules, n = wt.vorschau(Feedback(ctx.hive), categories=ctx.taxonomy.categories)
        if not rules:
            self.con.info(i18n.t("r.reflect.few"), "🐝")
            return
        self.con.rule(i18n.t("r.reflect.title"))
        for kw, kat, cnt, alt in rules:
            alt_hint = i18n.t("r.reflect.instead", alt=alt) if alt else ""
            self.con.raw(i18n.t("r.reflect.rule", kw=kw, kat=kat, cnt=cnt, alt=alt_hint))
        if self._ja(i18n.t("r.reflect.confirm")):
            wt.schreiben(rules, n_corrections=n)
            self.con.honey(i18n.t("r.reflect.saved", n=len(rules)), "📜")
        else:
            self.con.info(i18n.t("r.reflect.discarded"), "🐝")

    do_reflektieren = do_reflektiere

    def do_wachstafel(self, arg: str) -> None:
        """wachstafel [leeren] — gelernte Projekt-Regeln zeigen (oder verwerfen)."""
        from pollysort.wachstafel import Wachstafel
        wt = Wachstafel(self.hive)
        if arg.strip().lower() in ("leeren", "loeschen", "löschen", "clear"):
            if not wt.exists():
                self.con.info(i18n.t("r.rules.nothing"), "🐝")
                return
            if not self._ja(i18n.t("r.rules.confirm")):
                self.con.info(i18n.t("r.rules.kept"), "🐝")
                return
            wt.leeren()
            self.con.info(i18n.t("r.rules.cleared"), "🧽")
            return
        if not wt.exists():
            self.con.info(i18n.t("r.rules.none"), "📜")
            return
        self.con.rule(i18n.t("r.rules.title"))
        for line in wt.text().splitlines():
            self.con.raw(line)

    do_regeln = do_wachstafel

    def do_doctor(self, _arg: str) -> None:
        """doctor — Health-Check: Interpreter, KI-Provider, Datenbank, Extras, Gedächtnis."""
        from pollysort.doctor import run_checks
        icon = {"ok": "✅", "warn": "⚠️", "fail": "❌"}
        self.con.rule("🩺 Doctor")
        for label, status, detail in run_checks(self.hive):
            self.con.raw(f"  {icon.get(status, '•')}  {label:<12} {detail}")

    # ------------------------------------------------------------------ #
    #  BeeNara — lokales Entscheider-Modell von Hugging Face
    # ------------------------------------------------------------------ #
    _LADEN = ("laden", "ziehen", "holen", "herunterladen", "aktualisieren",
              "pull", "download", "install", "update")
    _ENTFERNEN = ("entfernen", "loeschen", "löschen", "remove", "delete", "uninstall")

    def do_ollama(self, arg: str) -> None:
        """ollama [laden [wunsch]] — Stand der Ollama-Modelle (Sprachmodell, Gedächtnis), oder laden (Modus
        Lokal). Ohne Namen lädt es, was fehlt; ``sprache``/``gedaechtnis`` das eine Modell; mit
        Modellnamen dieses — so klappt auch der Rat von 'doctor' („ollama pull qwen3.5:9b")."""
        from pollysort import ollama_laden
        sub, _, wunsch = arg.strip().partition(" ")
        sub = sub.lower()
        if sub in self._LADEN:
            try:
                ollama_laden.nach_wunsch(self.con, wunsch)
            except Exception as exc:
                self.con.error(i18n.t("om.err.pull", err=exc))
        elif sub in ("", "status", "info") and not wunsch:
            self.con.rule(i18n.t("om.title"))
            self.con.info(i18n.t("om.what"), "🦙")
            for art, emoji, text in ollama_laden.bericht_alle(ollama_laden.staende()):
                getattr(self.con, art)(text, emoji)
        else:
            self.con.ask(i18n.t("om.usage"))

    def do_beenara(self, arg: str) -> None:
        """beenara [laden|an|aus|entfernen] · beenara big [laden|entfernen] · beenara modell
        [auto|klein|big] · beenara autoupdate [an|aus] — BeeNara und BeeNara Big, die lokalen
        Entscheider-Modelle."""
        sub, _, rest = arg.strip().lower().partition(" ")
        if sub == "big":
            self._big(rest.strip())
            return
        if sub in ("modell", "model"):
            self._beenara_modell(rest.strip())
            return
        if sub in ("autoupdate", "auto-update"):
            self._beenara_auto_update(rest.strip())
            return
        sub = arg.strip().lower()
        if sub in self._LADEN:
            self._beenara_laden()
        elif sub in ("an", "ein", "on", "enable"):
            self._beenara_schalten(True)
        elif sub in ("aus", "off", "disable"):
            self._beenara_schalten(False)
        elif sub in self._ENTFERNEN:
            self._beenara_entfernen()
        elif sub in ("", "status", "info"):
            self._beenara_status()
        else:
            self.con.ask(i18n.t("bn.usage"))

    def do_ocr(self, arg: str) -> None:
        """ocr [laden|an|aus|entfernen] — die Texterkennung für Scans und Fotos."""
        from pollysort import ocr
        sub = arg.strip().lower()
        if sub in self._LADEN:
            try:
                ocr.einrichten(self.con)
            except Exception as exc:
                self.con.error(i18n.t("ocr.err.download", err=exc))
        elif sub in ("an", "ein", "on", "enable", "aus", "off", "disable"):
            cfg = config.load_config()
            cfg.ocr = sub in ("an", "ein", "on", "enable")
            config.save_config(cfg)
            self.con.honey(i18n.t("ocr.set.on" if cfg.ocr else "ocr.set.off"), "🔍")
        elif sub in self._ENTFERNEN:
            s = ocr.stand()
            if not s.vollstaendig and not s.angefangen:
                self.con.info(i18n.t("ocr.remove.none"), "🔍")
                return
            if not self._ja(i18n.t("ocr.remove.confirm", mb=s.mb)):
                self.con.info(i18n.t("r.cancelled"), "🔍")
                return
            try:
                ocr.entfernen()
            except OSError as exc:
                self.con.error(i18n.t("bn.remove.failed", err=exc))
                return
            self.con.honey(i18n.t("ocr.remove.done"), "🗑️")
        elif sub in ("", "status", "info"):
            self.con.rule(i18n.t("ocr.title"))
            self.con.info(i18n.t("ocr.what"), "🔍")
            for art, emoji, text in ocr.bericht(config.load_config()):
                getattr(self.con, art)(text, emoji)
            self.con.info(i18n.t("ocr.usage"), "🔍")
        else:
            self.con.ask(i18n.t("ocr.usage"))

    def _beenara_laden(self) -> bool:
        """Modell und Laufzeit holen (auch aus dem Erststart). Ein unerwarteter Fehler darf
        den Erststart nicht abreißen — er wird gemeldet, die Einrichtung läuft weiter."""
        from pollysort import beenara
        try:
            return beenara.einrichten(self.con)
        except Exception as exc:
            self.con.error(i18n.t("bn.err.download", err=exc))
            return False

    def _beenara_schalten(self, an: bool) -> None:
        cfg = config.load_config()
        cfg.beenara = an
        config.save_config(cfg)
        self.con.honey(i18n.t("bn.set.on" if an else "bn.set.off"), "🐝")

    def _beenara_status(self) -> None:
        from pollysort import beenara
        self.con.rule(i18n.t("bn.title"))
        self.con.info(i18n.t("bn.what"), "🐝")
        # Dieselben Zeilen wie im Flugbrett und in der Skript-CLI (beenara.bericht).
        for art, emoji, text in beenara.bericht(config.load_config(), self.hive):
            getattr(self.con, art)(text, emoji)
        self.con.info(i18n.t("bn.usage"), "🐝")

    def _beenara_entfernen(self) -> None:
        from pollysort import beenara
        s = beenara.stand()
        if not s.vollstaendig and not s.angefangen:
            self.con.info(i18n.t("bn.remove.none"), "🐝")
            return
        if not self._ja(i18n.t("bn.remove.confirm", mb=s.mb)):
            self.con.info(i18n.t("r.cancelled"), "🐝")
            return
        try:
            beenara.entfernen()
        except OSError as exc:
            self.con.error(i18n.t("bn.remove.failed", err=exc))
            return
        self.con.honey(i18n.t("bn.remove.done"), "🗑️")

    def _big(self, sub: str) -> None:
        from pollysort import beenara_big
        if sub in self._LADEN:
            try:
                beenara_big.einrichten(self.con)
            except Exception as exc:
                self.con.error(i18n.t("bb.err.download", err=exc))
        elif sub in self._ENTFERNEN:
            s = beenara_big.stand()
            if not s.vollstaendig and not s.angefangen:
                self.con.info(i18n.t("bb.remove.none"), "🐝")
                return
            if not self._ja(i18n.t("bb.remove.confirm", mb=s.mb)):
                self.con.info(i18n.t("r.cancelled"), "🐝")
                return
            try:
                beenara_big.entfernen()
            except OSError as exc:
                self.con.error(i18n.t("bn.remove.failed", err=exc))
                return
            self.con.honey(i18n.t("bb.remove.done"), "🗑️")
        elif sub in ("", "status", "info"):
            self.con.rule(i18n.t("bb.title"))
            self.con.info(i18n.t("bb.what"), "🐝")
            for art, emoji, text in beenara_big.bericht(config.load_config()):
                getattr(self.con, art)(text, emoji)
            self.con.info(i18n.t("bb.usage"), "🐝")
        else:
            self.con.ask(i18n.t("bb.usage"))

    def _beenara_auto_update(self, wahl: str) -> None:
        """Ob die App veraltete Modelle beim Start selbst nachlädt (Einstellung ``beenara_auto_update``).
        In der Konsole lädt ``beenara laden`` eine neue Version — hier wird nur umgeschaltet."""
        cfg = config.load_config()
        if wahl == "":
            self.con.info(i18n.t("bn.auto.on" if cfg.beenara_auto_update else "bn.auto.off"), "🔄")
            return
        if wahl in ("an", "ein", "on", "enable"):
            cfg.beenara_auto_update = True
        elif wahl in ("aus", "off", "disable"):
            cfg.beenara_auto_update = False
        else:
            self.con.ask(i18n.t("bn.usage"))
            return
        config.save_config(cfg)
        self.con.honey(i18n.t("bn.auto.on" if cfg.beenara_auto_update else "bn.auto.off"), "🔄")

    def _beenara_modell(self, wahl: str) -> None:
        """Welches BeeNara sortiert, wenn beide da sind (Einstellung ``beenara_modell``)."""
        wahl = {"automatisch": "auto", "small": "klein", "gross": "big", "groß": "big"}.get(wahl, wahl)
        cfg = config.load_config()
        if wahl == "":
            self.con.info(i18n.t(f"bb.modus.{cfg.beenara_modell}"), "🔀")
            return
        from pollysort.entscheidung import MODELLE
        if wahl not in MODELLE:
            self.con.ask(i18n.t("bb.usage"))
            return
        cfg.beenara_modell = wahl
        config.save_config(cfg)
        self.con.honey(i18n.t(f"bb.modus.{wahl}"), "🔀")

    def do_sprache(self, arg: str) -> None:
        """sprache <de|en> — UI-Sprache umschalten (auch: language, lang)."""
        from pollysort import i18n
        choice = arg.strip().lower()
        if choice not in ("de", "en", "deutsch", "english", "englisch"):
            self.con.ask(i18n.t("lang.usage"))
            return
        lang = "en" if choice.startswith("en") else "de"
        i18n.set_language(lang)
        cfg = config.load_config()
        cfg.language = lang
        config.save_config(cfg)
        self.con.honey(i18n.t("lang.set"), "🌍")

    do_language = do_sprache
    do_lang = do_sprache

    def do_person(self, arg: str) -> None:
        """person <name> <kat,kat> — Zuständigkeit im Hintergrund setzen."""
        parts = shlex.split(arg)
        if len(parts) < 2:
            self.con.ask(i18n.t("r.person.usage"))
            return
        ctx = self._ctx()
        cats = [c.strip().lower() for c in parts[1].split(",") if c.strip()]
        for cat in cats:
            persons = set(ctx.taxonomy.persons_for(cat)) | {parts[0]}
            ctx.taxonomy.set_persons(cat, sorted(persons))
        self.con.honey(f"{parts[0]} → {', '.join(cats)}")

    # ------------------------------------------------------------------ #
    #  Gedächtnis / Empfehlungen
    # ------------------------------------------------------------------ #
    def do_gedaechtnis(self, arg: str) -> None:
        """gedaechtnis [approve <slug> | neu] — Kategorien/Vorschläge zeigen; 'neu' baut das
        Gedächtnis mit dem aktuellen Embedding-Modell neu auf (nach einem Modellwechsel)."""
        ctx = self._ctx()
        from pollysort.hive_mind.reflection import Reflection
        refl = Reflection(ctx.hive)
        parts = shlex.split(arg)
        if len(parts) == 2 and parts[0] == "approve":
            from pollysort.migrate import approve
            p = refl.get(parts[1])
            if not p:
                self.con.error(i18n.t("r.mem.noprop", slug=parts[1]))
                return
            with QueenLock(ctx.hive):
                msg = approve(ctx, p)
                refl.resolve(parts[1])
            self.con.honey(msg)
            return
        if parts and parts[0] in ("neu", "rebuild", "reindex"):
            self._reindex_gedaechtnis(ctx)
            return
        self.con.info(i18n.t("r.mem.cats", cats=', '.join(ctx.taxonomy.categories)), "🧠")
        drift = ctx.mind.mismatch(getattr(ctx.client, "embed_model", None))
        if drift:
            self.con.info(i18n.t("r.mem.drift", drift=drift), "⚠️")
        for p in (refl.reflect(ctx.store, ctx.mind) or refl.pending()):
            self.con.raw(f"    🐣 [{p.slug}] {p.describe()}")
            self.con.info(i18n.t("r.mem.approve"), "🐣")

    def _reindex_gedaechtnis(self, ctx) -> None:
        """'gedaechtnis neu' — alle einsortierten Einträge mit dem aktuellen Embedding-Modell
        neu einbetten (F1-Remedy). Fragt vorher nach; online kostet es je Eintrag einen Call."""
        from pollysort.models import Status
        from pollysort.pipeline import reindex_memory
        total = len(ctx.store.query(status=Status.ASSIGNED.value))
        if total == 0:
            self.con.info(i18n.t("r.mem.empty"), "🧠")
            return
        model = getattr(ctx.client, "embed_model", None)
        self.con.info(i18n.t("r.mem.rebuild", n=total, model=model), "🧠")
        if ctx.cfg.llm_provider == "openrouter":
            self.con.info(i18n.t("r.mem.cost"), "💸")
        if not self._ja(i18n.t("r.mem.confirm")):
            return
        with QueenLock(ctx.hive):
            ok, fail = reindex_memory(ctx)
        msg = i18n.t("r.mem.rebuilt", ok=ok)
        if fail:
            msg += i18n.t("r.mem.skipped", n=fail)
        self.con.honey(msg + ".", "🧠")

    def do_empfehlung(self, arg: str) -> None:
        """empfehlung [para|johnny|dewey] — Ablage-Strategie + dynamische Hinweise."""
        ctx = self._ctx()
        from pollysort.recommender import suggest
        suggest(ctx, arg.strip() or "para")

    # ------------------------------------------------------------------ #
    #  Schwarm & Projekte (Stufe 2 / Wabenbau) — §v0.3
    # ------------------------------------------------------------------ #
    def do_modell(self, arg: str) -> None:
        """modell [name|id|liste] — OpenRouter-Modell (Nektar-Sorte) im Betrieb wechseln."""
        from pollysort.config import NEKTAR_SORTEN
        cfg = config.load_config()
        arg = arg.strip()
        if arg.lower() in ("liste", "list", "ls"):
            self.con.rule(i18n.t("r.model.title"))
            for kurz, mid in NEKTAR_SORTEN.items():
                aktiv = i18n.t("r.model.active") if mid == cfg.llm_model else ""
                self.con.raw(f"   🍯 {kurz:12} {mid}{aktiv}")
            self.con.info(i18n.t("r.model.any"), "🐝")
            return
        if not arg:
            self.con.honey(i18n.t("r.model.current", model=cfg.llm_model), "🍯")
            self.con.info(i18n.t("r.model.usage"), "🐝")
            return
        model = NEKTAR_SORTEN.get(arg.lower(), arg)
        cfg.llm_model = model
        config.save_config(cfg)
        self.con.honey(i18n.t("r.model.set", model=model), "🍯")
        if self.hive and config.load_seed(self.hive).provider != "openrouter":
            prov = config.load_seed(self.hive).provider
            self.con.ask(i18n.t("mode.model_hint", name=i18n.modus_name(prov)))

    do_modellwechsel = do_modell

    # ------------------------------------------------------------------ #
    #  OpenRouter-Schlüssel (Nektar-Quelle) — prüfen / erneuern / entfernen
    # ------------------------------------------------------------------ #
    def do_schluessel(self, arg: str) -> None:
        """schluessel [test|setzen|entfernen] — OpenRouter-Zugang (Nektar-Quelle) verwalten."""
        sub = arg.strip().lower()
        if sub in ("setzen", "neu", "erneuern", "aendern", "ändern", "set"):
            self._schluessel_setzen()
        elif sub in ("test", "pruefen", "prüfen", "check"):
            self._schluessel_test()
        elif sub in ("entfernen", "raus", "loeschen", "löschen", "remove"):
            self._schluessel_entfernen()
        else:
            self._schluessel_status()

    do_key = do_schluessel
    do_apikey = do_schluessel

    def _schluessel_status(self) -> None:
        import os

        from pollysort.flugrouten import mask
        self.con.rule(i18n.t("r.key.title"))
        env = os.environ.get("OPENROUTER_API_KEY")
        stored = config.load_credentials()
        if env:
            self.con.info(i18n.t("r.key.env", masked=mask(env)), "🔑")
        elif stored:
            self.con.info(i18n.t("r.key.stored", masked=mask(stored)), "🔑")
        else:
            self.con.info(i18n.t("r.key.none_status"), "🔑")
        if not env:
            self._lage_zeigen([config.credentials_ort()], config.CREDENTIALS_PATH)
        self.con.info(i18n.t("r.key.usage"), "🐝")

    def _lage_zeigen(self, lagen, datei) -> None:
        """Sagen, wo Zugangsdaten liegen: im Tresor, im Klartext (mit Grund) oder unauffindbar."""
        from pollysort import tresor
        for lage in tresor.LAGEN:
            if lage in lagen:
                zeigen = self.con.info if lage == "tresor" else self.con.ask
                zeigen(tresor.lage_text(lage, datei), "🔑" if lage == "tresor" else "⚠️")

    def _schluessel_test(self) -> None:
        from pollysort.llm.client import verify_openrouter_key
        key = config.load_credentials()
        if not key:
            self.con.info(i18n.t("r.key.none_test"), "🔑")
            return
        self.con.bloom(i18n.t("r.key.testing"), "🐝")
        ok, grund = verify_openrouter_key(key)
        if ok:
            self.con.honey(i18n.t("r.key.valid"), "✅")
        else:
            self.con.error(i18n.t("r.key.invalid", reason=grund))

    def _schluessel_setzen(self) -> None:
        import os

        from pollysort.llm.client import verify_openrouter_key
        if os.environ.get("OPENROUTER_API_KEY"):
            self.con.ask(i18n.t("r.key.env_note"))
        self.con.info(i18n.t("r.key.new"), "🔑")
        key = self._ask(i18n.t("r.key.prompt_new")).strip()
        if not key:
            self.con.info(i18n.t("r.key.unchanged"), "🐝")
            return
        self.con.bloom(i18n.t("r.key.testing_new"), "🐝")
        ok, grund = verify_openrouter_key(key)
        if ok:
            config.save_credentials(key)
            self.con.honey(i18n.t("r.key.saved"), "✅")
        else:
            self.con.error(i18n.t("r.key.new_invalid", reason=grund))
            if not self._ja(i18n.t("r.key.save_anyway")):
                self.con.info(i18n.t("r.key.not_saved"), "🐝")
                return
            config.save_credentials(key)
            self.con.info(i18n.t("r.key.saved_unchecked"), "🔑")
        self._lage_zeigen([config.credentials_ort()], config.CREDENTIALS_PATH)

    def _schluessel_entfernen(self) -> None:
        import os
        if not config.load_credentials():
            self.con.info(i18n.t("r.key.none"), "🔑")
            return
        if not self._ja(i18n.t("r.key.remove_confirm")):
            self.con.info(i18n.t("r.cancelled"), "🐝")
            return
        config.delete_credentials()
        if os.environ.get("OPENROUTER_API_KEY"):
            self.con.ask(i18n.t("r.key.env_still"))
        else:
            self.con.info(i18n.t("r.key.removed"), "🔑")

    # ------------------------------------------------------------------ #
    #  Ansicht & Thema (Dark/Light, statische Ansicht ohne Scrolling)
    # ------------------------------------------------------------------ #
    def do_thema(self, arg: str) -> None:
        """thema [dunkel|hell|auto] — Dark/Light umschalten; 'auto' = tags dunkel, abends hell."""
        mapping = {"dunkel": "dark", "dark": "dark", "hell": "light", "light": "light",
                   "auto": "auto", "automatisch": "auto", "automatik": "auto"}
        key = arg.strip().lower()
        if key not in mapping:
            if self._theme_pref == "auto":
                aktiv = i18n.t("theme.dark" if self.con.theme_name == "dark" else "theme.light")
                self.con.info(i18n.t("r.theme.auto_now", name=aktiv), "🎨")
            else:
                akt = i18n.t("theme.dark" if self._theme_pref == "dark" else "theme.light")
                self.con.info(i18n.t("r.theme.now", name=akt), "🎨")
            return
        cfg = config.load_config()
        cfg.theme = mapping[key]
        config.save_config(cfg)
        eff = self._apply_theme(mapping[key])
        self._render_frame()
        name = i18n.t("theme.dark" if eff == "dark" else "theme.light")
        if self._theme_pref == "auto":
            self.con.honey(i18n.t("r.theme.auto_set", name=name), "🎨")
        else:
            self.con.honey(i18n.t("r.theme.set", name=name), "🎨")

    do_theme = do_thema
    do_farbe = do_thema

    def do_ansicht(self, arg: str) -> None:
        """ansicht [statisch|log] — statische Ansicht (kein Scrolling) oder klassisches Log."""
        key = arg.strip().lower()
        if key in ("statisch", "static", "an", "on"):
            self._static_view = True
        elif key in ("log", "scroll", "aus", "off"):
            self._static_view = False
        else:
            akt = i18n.t("r.view.static" if self._static_view else "r.view.log")
            self.con.info(i18n.t("r.view.now", name=akt), "🖥️")
            return
        cfg = config.load_config()
        cfg.static_view = self._static_view
        config.save_config(cfg)
        if self._static_view and not (sys.stdout.isatty() and sys.stdin.isatty()):
            self.con.ask(i18n.t("r.view.tty"))
        self._render_frame()
        self.con.honey(i18n.t("r.view.set_static" if self._static_view else "r.view.set_log"),
                       "🖥️")

    do_view = do_ansicht

    def do_wabenbau(self, arg: str) -> None:
        """wabenbau [kategorie] — Stufe 2: aus einer Wabe ein Projekt bauen (Bienenstock.md)."""
        from pollysort.config import pretty_category
        from pollysort.swarm import Baubiene
        ctx = self._ctx()
        cats = ctx.taxonomy.categories
        kat = arg.strip().lower()
        if not kat:
            if not cats:
                self.con.info(i18n.t("r.charter.none"), "🐝")
                return
            self.con.info(i18n.t("r.charter.which"), "🛠️")
            for i, c in enumerate(cats, 1):
                self.con.raw(f"       [{i}] {pretty_category(c)}")
            choice = self._ask(i18n.t("r.number_or_name")).strip()
            kat = cats[int(choice) - 1] if choice.isdigit() and 1 <= int(choice) <= len(cats) \
                else choice.lower()
        if not kat:
            self.con.info(i18n.t("r.charter.cancel"), "🐝")
            return
        if kat not in cats:
            self.con.ask(i18n.t("r.charter.unknown", cat=pretty_category(kat)))
        bau = Baubiene(ctx)
        self.con.bloom(i18n.t("r.charter.building", cat=pretty_category(kat)), "🛠️")
        ch = bau.wabenbau(kat, ask=self._ask)
        wabe = self.hive / pretty_category(kat)
        self.con.honey(i18n.t("r.charter.built", path=wabe / 'Bienenstock.md'), "🍯")
        tasks = bau.offene_aufgaben(kat, ch)
        if tasks:
            self.con.ask(i18n.t("r.charter.tasks", n=len(tasks)))
            for t in tasks:
                self.con.raw(f"       ☐ {t}")
        else:
            self.con.celebrate(i18n.t("r.charter.done"))
        if ch.deadline:
            self.con.info(i18n.t("r.charter.deadline", date=ch.deadline), "📅")

    def do_kalender(self, arg: str) -> None:
        """kalender [melden] — Deadlines zeigen; 'kalender melden' schickt fällige Erinnerungen."""
        from pollysort.swarm import Baubiene, Waechterbiene
        ctx = self._ctx()
        w = Waechterbiene(ctx)
        # Die abonnierbare .honig/kalender.ics bei jedem Blick aktualisieren — auch wenn alles
        # erledigt ist, sonst zeigte ein abonnierter Kalender weiter alte Termine.
        Baubiene(ctx).pollen_sync()
        offen = w.kalender.offen()
        if not offen:
            self.con.info(i18n.t("r.cal.empty"), "📅")
            return
        self.con.rule(i18n.t("r.cal.title"))
        for t in offen:
            tage = t.tage_bis()
            wann = i18n.t("r.cal.in", n=tage) if tage >= 0 else i18n.t("r.cal.overdue", n=-tage)
            mark = "🔴" if tage < 0 else ("🟠" if tage <= 7 else "🟢")
            self.con.raw(f"   {mark} {t.faellig}  {t.titel}  ({wann})")
        # Ansicht sendet NICHT; nur die Wächterbienen 'summen' (Konsole). Echt-Versand:
        # 'kalender melden' oder automatisch beim 'wache'-Dienst.
        senden = arg.strip().lower() in ("melden", "send", "notify", "ausfliegen")
        due = w.deadlines_pruefen(innerhalb_tage=7, senden=senden)
        if not due:
            self.con.info(i18n.t("r.cal.nothing"), "🐝")
        elif senden and not w.kanaele:
            self.con.info(i18n.t("r.cal.noroutes"), "🧭")

    def do_fortschritt(self, _arg: str) -> None:
        """fortschritt — wie weit ist dein Bienenstock? (auch: progress, stufe)"""
        from pollysort import spiel
        stand = spiel.laden(self.hive)
        self.con.rule("🍯 " + i18n.t("spiel.titel"))
        if stand.dokumente == 0 and not stand.abzeichen:
            self.con.info(i18n.t("spiel.leer"), "🐝")
            return
        for zeile in spiel.uebersicht(stand):
            self.con.raw("  " + zeile)

    do_progress = do_fortschritt
    do_stufe = do_fortschritt
    do_level = do_fortschritt

    def do_schwarm(self, _arg: str) -> None:
        """schwarm — Überblick über Königin & Bienen (Waben, offene Fälle, Projekte, Deadlines)."""
        from pollysort.swarm import Koenigin
        st = Koenigin(self._ctx()).schwarm_status()
        self.con.rule(i18n.t("r.swarm.title"))
        self.con.info(i18n.t("r.swarm.queen", waben=st['waben'], docs=st['dokumente']), "🐝")
        self.con.raw(i18n.t("r.swarm.scouts",
                            assigned=st['assigned'], review=st['needs_review'], errors=st['error']))
        self.con.raw(i18n.t("r.swarm.builders", n=st['projekte']))
        self.con.raw(i18n.t("r.swarm.guards", n=st['deadlines_faellig']))
        if st["gewohnheiten"]:
            self.con.raw(i18n.t("r.swarm.foragers"))
            for kat, ort in st["gewohnheiten"].items():
                self.con.raw(f"        {kat} → {ort}")

    # ------------------------------------------------------------------ #
    #  Flugrouten — Kommunikationskanäle der Wächterbienen (opt-in) §v0.3
    # ------------------------------------------------------------------ #
    def do_flugrouten(self, arg: str) -> None:
        """flugrouten [setup|test|microsoft|aus] — Discord/E-Mail-Benachrichtigungen der Wächterbienen.

        'flugrouten microsoft' meldet ein Outlook- oder Microsoft-365-Konto (neu) auf der
        Microsoft-Seite an.
        """
        sub = arg.strip().lower()
        if sub in ("setup", "config", "einrichten"):
            self._flugrouten_setup()
        elif sub in ("test", "testflug"):
            self._flugrouten_test()
        elif sub in ("microsoft", "anmelden", "login"):
            self._flugrouten_microsoft()
        elif sub in ("aus", "off", "deaktivieren", "stopp"):
            from pollysort.flugrouten import Flugrouten, save_flugrouten
            save_flugrouten(Flugrouten())
            self.con.info(i18n.t("r.routes.off"), "🧭")
        else:
            self._flugrouten_status()

    do_api = do_flugrouten

    def _flugrouten_status(self) -> None:
        from pollysort.flugrouten import (
            ablage,
            default_path,
            discord_art,
            discord_token,
            discord_webhook,
            email_password,
            load_flugrouten,
            mask,
        )
        fr = load_flugrouten()
        self.con.rule(i18n.t("r.routes.title"))
        if not fr.any_enabled():
            self.con.info(i18n.t("r.routes.none"), "🧭")
            return
        # Maskiert wird der Wert, der wirklich benutzt würde (Umgebungsvariable vor Gespeichertem).
        if fr.discord.enabled:
            art, nutzer = discord_art(fr), ", ".join(fr.discord.user_ids)
            if art == "webhook":
                self.con.raw(i18n.t("r.routes.discord_webhook", webhook=mask(discord_webhook(fr))))
            elif art == "kanal":
                self.con.raw(i18n.t("r.routes.discord",
                                    channel=fr.discord.channel_id, token=mask(discord_token(fr))))
            elif art == "direkt":
                self.con.raw(i18n.t("r.routes.discord_direkt", users=nutzer,
                                    token=mask(discord_token(fr))))
            else:
                self.con.raw(i18n.t("r.routes.discord_leer"))
            if nutzer and art in ("webhook", "kanal"):
                self.con.raw(i18n.t("r.routes.mentions", users=nutzer))
        if fr.email.enabled and fr.email.auth == "microsoft":
            from pollysort import microsoft
            self.con.raw(i18n.t("r.routes.email_ms" if microsoft.bereit(fr)
                                else "r.routes.email_ms_fehlt",
                                addr=fr.email.address, provider=fr.email.provider,
                                host=fr.email.smtp_host, port=fr.email.smtp_port))
        elif fr.email.enabled:
            self.con.raw(i18n.t("r.routes.email",
                                addr=fr.email.address, provider=fr.email.provider, host=fr.email.smtp_host,
                                port=fr.email.smtp_port, pw=mask(email_password(fr))))
        self.con.info(i18n.t("r.routes.local"), "🐝")
        self._lage_zeigen(ablage().values(), default_path())

    def _flugrouten_test(self) -> None:
        from pollysort.flugrouten import load_flugrouten
        from pollysort.swarm.kanaele import build_kanaele
        kanaele = build_kanaele(load_flugrouten())
        if not kanaele:
            self.con.info(i18n.t("r.routes.none_active"), "🧭")
            return
        self.con.bloom(i18n.t("r.routes.testing"), "🐝")
        for k in kanaele:
            try:
                k.senden(i18n.t("wb.test_title"), i18n.t("wb.test_text"))
                # Bei Direktnachrichten steht der Nutzer dabei — sonst liest man dreimal dasselbe.
                stock = k.name if hasattr(k, "user_id") else getattr(k, "STOCK", f"{k.name}-Wabe")
                self.con.honey(i18n.t("r.routes.test_ok", target=stock), "🐝")
            except Exception as exc:
                self.con.error(i18n.t("r.routes.blocked", name=k.name, err=exc))

    def _flugrouten_setup(self) -> None:
        """Assistent: neue Flugrouten für die Wächterbienen ausweisen (Discord/E-Mail)."""
        from pollysort.flugrouten import (
            EMAIL_ANBIETER,
            FlugroutenFehler,
            ablage,
            default_path,
            discord_setzen,
            email_microsoft_setzen,
            email_setzen,
            load_flugrouten,
            save_flugrouten,
        )
        fr = load_flugrouten()
        self.con.rule(i18n.t("r.routes.setup_title"))
        self.con.info(i18n.t("r.routes.where"), "🧭")
        self.con.info(i18n.t("r.routes.local2"), "🐝")

        # -- Discord: Webhook, Bot im Kanal oder Direktnachrichten ------------
        if self._ja(i18n.t("r.routes.ask_discord")):
            self.con.raw(i18n.t("r.routes.discord_arten"))
            wahl = self._ask(i18n.t("r.routes.choice")).strip() or "1"
            art = {"2": "kanal", "3": "direkt"}.get(wahl, "webhook")
            angaben = {}
            if art == "webhook":
                angaben["webhook"] = self._ask(i18n.t("r.routes.webhook")).strip()
            else:
                angaben["token"] = self._ask(i18n.t("r.routes.token")).strip()
            if art == "kanal":
                angaben["kanal"] = self._ask(i18n.t("r.routes.channel")).strip()
            if art == "direkt":
                self.con.info(i18n.t("r.routes.dm_hint"), "⚠️")
            frage = "r.routes.users_dm" if art == "direkt" else "r.routes.users_mention"
            angaben["nutzer"] = self._ask(i18n.t(frage)).strip()
            try:
                discord_setzen(fr, art, **angaben)
                self.con.honey(i18n.t("r.routes.discord_ok"), "🐝")
            except FlugroutenFehler as exc:
                self.con.error(str(exc))
                self.con.info(i18n.t("r.routes.discord_skip"), "🧭")

        # -- E-Mail: Anbieter aus der Liste oder eigener Server ---------------
        if self._ja(i18n.t("r.routes.ask_email")):
            kuerzel = list(EMAIL_ANBIETER)
            for nr, kurz in enumerate(kuerzel, 1):
                self.con.raw(f"      [{nr}] {EMAIL_ANBIETER[kurz].name}")
            self.con.raw(f"      [{len(kuerzel) + 1}] {i18n.t('r.routes.custom')}")
            wahl = self._ask(i18n.t("r.routes.choice")).strip() or "1"
            nr = int(wahl) if wahl.isdigit() else 1
            host, port, imap = "", "", ""
            if 1 <= nr <= len(kuerzel):
                provider = kuerzel[nr - 1]
                if EMAIL_ANBIETER[provider].hinweis:
                    self.con.info(i18n.t(EMAIL_ANBIETER[provider].hinweis), "⚠️")
            else:
                provider = "custom"
                host = self._ask(i18n.t("r.routes.smtp")).strip()
                port = self._ask("      Port [587]: ").strip() or "587"   # 465 = sofort verschlüsselt
                imap = self._ask(i18n.t("r.routes.imap")).strip()
            # Outlook/Hotmail geht nur über die Microsoft-Seite, Microsoft 365 am besten auch.
            ueber_microsoft = provider == "outlook" or (
                provider == "microsoft365" and self._ja_default(i18n.t("r.routes.ms_ask")))
            address = self._ask(i18n.t("r.routes.address")).strip()
            password = "" if ueber_microsoft else self._ask(i18n.t("r.routes.password")).strip()
            recipient = self._ask(i18n.t("r.routes.recipient")).strip()
            try:
                if ueber_microsoft:
                    anmeldung = self._microsoft_anmelden(fr) if address else None
                    if anmeldung is None:
                        raise FlugroutenFehler(i18n.t("r.ms.cancel"))
                    email_microsoft_setzen(fr, provider, adresse=address, erneuerung=anmeldung[0],
                                           kennung=anmeldung[1], empfaenger=recipient)
                else:
                    email_setzen(fr, provider, adresse=address, passwort=password, host=host,
                                 port=port, empfaenger=recipient, imap_host=imap)
                self.con.honey(i18n.t("r.routes.email_ok", provider=provider,
                                      host=fr.email.smtp_host, port=fr.email.smtp_port), "🐝")
            except FlugroutenFehler as exc:
                self.con.error(str(exc))
                self.con.info(i18n.t("r.routes.email_skip"), "🧭")

        # Eine „Kalender-Flugroute" gab es hier nur als Frage ohne Wirkung — die abonnierbare
        # .honig/kalender.ics schreibt der Wabenbau ohnehin immer.
        save_flugrouten(fr)
        self.con.honey(i18n.t("r.routes.saved"), "🍯")
        self._lage_zeigen(ablage().values(), default_path())

    def _microsoft_anmelden(self, fr) -> tuple[str, str] | None:
        """Auf der Microsoft-Seite anmelden lassen (Gerätecode). Gibt ``(Erneuerungstoken,
        neu eingetragene Kennung der Anwendung)`` zurück — oder ``None`` bei Abbruch/Fehler.

        🔒 Angezeigt werden nur die Adresse und der kurze Code, den der Mensch selbst eintippt.
        """
        from pollysort import microsoft
        vorhanden = microsoft.client_id(fr.email.oauth_client_id)
        kennung = vorhanden
        if not kennung:
            self.con.info(i18n.t("r.ms.need_id"), "⚠️")
            kennung = self._ask(i18n.t("r.ms.id_prompt")).strip()
            if not kennung:
                return None
        try:
            code = microsoft.geraetecode_holen(kennung, fr.email.oauth_tenant)
            self.con.honey(i18n.t("r.ms.open", url=code.verification_uri, code=code.user_code), "🔑")
            self.con.info(i18n.t("r.ms.waiting", min=max(1, code.expires_in // 60)), "🐝")
            token = microsoft.warten(kennung, code, fr.email.oauth_tenant)
        except microsoft.AnmeldeFehler as exc:
            self.con.error(str(exc))
            return None
        except KeyboardInterrupt:
            self.con.raw("")
            return None
        microsoft.vergessen(fr.email.address)
        self.con.honey(i18n.t("r.ms.done"), "✅")
        return token.erneuerung, ("" if vorhanden else kennung)

    def _flugrouten_microsoft(self) -> None:
        """Ein schon eingerichtetes Outlook-/Microsoft-365-Konto (neu) bei Microsoft anmelden."""
        from pollysort import microsoft
        from pollysort.flugrouten import (
            FlugroutenFehler,
            ablage,
            default_path,
            email_microsoft_setzen,
            load_flugrouten,
            save_flugrouten,
        )
        fr = load_flugrouten()
        if fr.email.provider not in microsoft.ANBIETER or not fr.email.address:
            self.con.info(i18n.t("r.ms.nosetup"), "🧭")
            return
        anmeldung = self._microsoft_anmelden(fr)
        if anmeldung is None:
            self.con.info(i18n.t("r.ms.cancel"), "🧭")
            return
        try:
            email_microsoft_setzen(fr, fr.email.provider, adresse=fr.email.address,
                                   erneuerung=anmeldung[0], kennung=anmeldung[1],
                                   empfaenger=fr.email.recipient)
        except FlugroutenFehler as exc:
            self.con.error(str(exc))
            return
        save_flugrouten(fr)
        self._lage_zeigen(ablage().values(), default_path())

    #: Zustimmung in beiden Sprachen — sonst versteht der EN-Modus sein eigenes "yes" nicht.
    _YES = ("j", "ja", "y", "yes")

    def _ja(self, prompt: str) -> bool:
        """Ja/Nein-Frage mit Default **nein**."""
        return self._ask(prompt).strip().lower() in self._YES

    def _ja_default(self, prompt: str) -> bool:
        """Ja/Nein-Frage mit Default **ja** (leere Eingabe = ja)."""
        return self._ask(prompt).strip().lower() in ("", *self._YES)

    # ------------------------------------------------------------------ #
    #  Löschung (separat, nie automatisch)
    # ------------------------------------------------------------------ #
    def do_papierkorb(self, arg: str) -> None:
        """papierkorb <id> — Eintrag in die Quarantäne verschieben (löscht nichts)."""
        ctx = self._ctx()
        from pollysort.undertaker import undertake
        dest = undertake(ctx.hive, ctx.store, arg.strip())
        if dest:
            ctx.mind.forget(arg.strip())
            self.con.info(i18n.t("r.trash.moved", name=dest.name), "⚰️")
        else:
            self.con.error(i18n.t("r.noentry", id=arg.strip()))

    def do_zurueckholen(self, arg: str) -> None:
        """zurueckholen <id> — Datei aus der Quarantäne zurückholen."""
        ctx = self._ctx()
        from pollysort.undertaker import resurrect
        dest = resurrect(ctx.hive, ctx.store, arg.strip())
        if dest:
            self.con.honey(i18n.t("r.restore.ok", name=dest.name))
        else:
            self.con.error(i18n.t("r.restore.none"))

    def do_dubletten(self, arg: str) -> None:
        """dubletten [aufraeumen] — erkannte Dubletten zeigen; 'aufraeumen' legt sie in die
        Quarantäne (löscht nichts). So wird der Posteingang endlich sauber (BUG-9)."""
        import shutil

        from pollysort.mover import collision_safe_name
        ctx = self._ctx()
        rows = [r for r in ctx.store.duplicate_rows() if Path(r["path"]).exists()]
        if not rows:
            self.con.info(i18n.t("r.dup.none"), "🛡️")
            return
        self.con.rule(i18n.t("r.dup.title", n=len(rows)))
        for r in rows:
            self.con.raw(i18n.t("r.dup.row",
                                name=Path(r['path']).name, orig=r['filename'],
                                cat=r['kategorie'] or i18n.t("r.unsorted")))
        if arg.strip().lower() not in ("aufraeumen", "aufräumen", "cleanup", "clean", "tidy"):
            self.con.ask(i18n.t("r.dup.hint"))
            return
        if not self._ja(i18n.t("r.dup.confirm", n=len(rows))):
            self.con.info(i18n.t("r.cancelled"), "🐝")
            return
        from pollysort.config import honig
        friedhof = honig(ctx.hive) / "papierkorb"
        friedhof.mkdir(parents=True, exist_ok=True)
        moved = 0
        for r in rows:
            src = Path(r["path"])
            try:
                dest = collision_safe_name(friedhof, src.name, r["bee_id"])
                shutil.move(str(src), str(dest))
                ctx.store.remove_duplicate_path(r["path"])
                ctx.movelog.record(bee_id=r["bee_id"], src=str(src), dst=str(dest),
                                   action="dublette")
                moved += 1
            except OSError as exc:
                self.con.error(f"{src.name}: {exc}")
        self.con.honey(i18n.t("r.dup.moved", n=moved), "⚰️")

    def do_leeren(self, _arg: str) -> None:
        """leeren — Quarantäne endgültig löschen (mit Rückbestätigung)."""
        from pollysort.store import Store
        from pollysort.undertaker import buried_candidates, bury
        candidates = buried_candidates(self.hive)
        if not candidates:
            self.con.info(i18n.t("r.trash.empty"), "🐝")
            return
        for p in candidates:
            self.con.raw(f"    🗑️ {p.name}")
        answer = input(i18n.t("r.trash.confirm", n=len(candidates))).strip()
        if answer != str(len(candidates)):
            self.con.info(i18n.t("r.cancelled"), "🐝")
            return
        # Store übergeben → verwaiste Katalog-Einträge werden mit entfernt (kein Waisen-Rest).
        removed = bury(self.hive, Store(self.hive))
        self.con.honey(i18n.t("r.trash.deleted", n=len(removed)), "⚰️")

    def do_rueckflug(self, _arg: str) -> None:
        """rueckflug — die letzte automatische Verschiebung rückgängig machen (undo)."""
        import shutil

        from pollysort.movelog import MoveLog
        ctx = self._ctx()
        last = MoveLog(ctx.hive).pop_last()
        if not last:
            self.con.info(i18n.t("r.undo.none"), "🐝")
            return
        src, dst = Path(last["dst"]), Path(last["src"])
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            ctx.store.update_path(last["bee_id"], str(dst))
            # Zurückgeholte Datei ist wieder eine offene Frage: als needs_review markieren,
            # damit sie in 'status'/'rueckfragen' auftaucht und nicht still im Root verharrt.
            from pollysort.models import Status
            ctx.store.set_status(last["bee_id"], Status.NEEDS_REVIEW)
        self.con.honey(i18n.t("r.undo.ok", name=src.name, folder=dst.parent.name), "↩️")

    # ------------------------------------------------------------------ #
    #  Projekte anlegen / wechseln / anzeigen
    # ------------------------------------------------------------------ #
    def do_neu(self, arg: str) -> None:
        """neu [pfad] — ein neues Projekt anlegen (fragt nach dem Ordner-Pfad)."""
        self._new_project(arg)

    def do_wechsel(self, arg: str) -> None:
        """wechsel [nr|name|pfad] — zu einem anderen Projekt wechseln."""
        projects = config.list_projects()
        arg = arg.strip().strip('"')
        if not arg:
            if not projects:
                self.con.info(i18n.t("r.projects.none"), "🐝")
                return
            self._print_projects(projects)
            arg = self._ask(i18n.t("r.projects.pick")).strip().strip('"')
        target = self._resolve_project(arg, projects)
        if target is None:
            self.con.error(i18n.t("r.projects.notfound", name=arg))
            return
        self._open_project(target)

    do_ordner = do_wechsel   # Alias

    def do_projekte(self, _arg: str) -> None:
        """projekte — alle Projekte anzeigen (Wechsel mit 'wechsel <nr>')."""
        projects = config.list_projects()
        if not projects:
            self.con.info(i18n.t("r.projects.none"), "🐝")
            return
        self._print_projects(projects)
        self.con.info(i18n.t("r.projects.nav"), "🐝")

    def do_setup(self, _arg: str) -> None:
        """setup — das AKTUELLE Projekt neu einrichten (Name, Kategorien, Modus …)."""
        if self.hive is None:
            self._new_project()
        else:
            self._run_setup(self.hive)

    # -- Helfer für Projekte -----------------------------------------------
    def _new_project(self, path_arg: str = "") -> None:
        path = self._acquire_path(path_arg)
        if path is None:
            self.con.info(i18n.t("su.cancelled"), "🐝")
            return
        if config.is_setup(path):
            # Ordner hat schon eine Konfiguration (z. B. eine KOPIE eines Projekts). Den
            # Setup-Assistenten NICHT still überspringen — sonst landen neue Dateien in der
            # alten, evtl. unpassenden Taxonomie. Stattdessen die Wahl lassen.
            self.con.ask(i18n.t("su.exists", name=path.name))
            if self._ja(i18n.t("su.exists.redo")):
                if self._ja(i18n.t("su.exists.reset")):
                    self._reset_honig(path)
                self._run_setup(path)
            else:
                self.con.info(i18n.t("su.exists.open"), "🐝")
                self._open_project(path)
            return
        self._run_setup(path)

    def _reset_honig(self, path: Path) -> None:
        """Das bestehende `.honig` sichern (umbenennen), damit ein Setup frisch startet.

        Es wird NICHTS gelöscht: der alte Stand landet in `.honig.bak-<zeit>` daneben.
        """
        import time
        honig = config.honig(path)
        if honig.exists():
            backup = honig.with_name(f".honig.bak-{time.strftime('%Y%m%d-%H%M%S')}")
            try:
                honig.rename(backup)
                self.con.info(i18n.t("su.backup.ok", name=backup.name), "🗄️")
            except OSError as exc:
                self.con.error(i18n.t("su.backup.fail", name=honig.name, err=exc))

    def _acquire_path(self, path_arg: str = "") -> Path | None:
        """Nach dem Projekt-Pfad fragen (erste Setup-Frage); legt den Ordner bei Bedarf an."""
        raw = path_arg.strip().strip('"')
        while True:
            if not raw:
                raw = self._ask("  📂 " + i18n.t("su.path.ask")).strip().strip('"')
            if not raw:
                return None
            p = Path(raw).expanduser().resolve()
            if p.is_dir():
                return p
            if not p.exists():
                if self._ja_default("     " + i18n.t("su.path.create", path=p)):
                    try:
                        p.mkdir(parents=True, exist_ok=True)
                        return p
                    except OSError as exc:
                        self.con.error("     " + i18n.t("su.path.mkfail", err=exc))
            else:
                self.con.error("     " + i18n.t("su.path.notdir", path=p))
            raw = ""

    def _resolve_project(self, arg: str, projects: list[Path]) -> Path | None:
        if arg.isdigit():
            i = int(arg) - 1
            return projects[i] if 0 <= i < len(projects) else None
        p = Path(arg).expanduser()
        if p.is_dir():
            return p.resolve()
        for cand in projects:                       # nach Projektname suchen
            try:
                if config.load_seed(cand).name.lower() == arg.lower():
                    return cand
            except Exception:
                continue
        return None

    def _print_projects(self, projects: list[Path]) -> None:
        self.con.rule(i18n.t("projects.title"))
        for i, p in enumerate(projects, 1):
            try:
                name = config.load_seed(p).name or p.name
            except Exception:
                name = p.name
            mark = "◉" if self.hive and p == self.hive else " "
            self.con.raw(f"  {mark} [{i}] {name:<18} {p}")

    def do_modus(self, arg: str) -> None:
        """modus <spar|lokal|cloud> — den Modus für DIESES Projekt umstellen.

        Sparmodus = reine Heuristik (jeder Rechner) · Lokal = KI über Ollama · Cloud = KI über
        OpenRouter. Die alten Namen (offline, ollama, online) gelten weiter.
        """
        provider = config.provider_aus_wort(arg)
        if provider is None:
            aktuell = i18n.modus_name(config.load_seed(self.hive).provider)
            self.con.info(i18n.t("mode.current", name=aktuell), "🐝")
            return
        if provider == "openrouter" and not self._ensure_key():
            self.con.info(i18n.t("mode.nokey"), "🐝")
            return
        if provider == "ollama" and not self._ollama_ready(refresh=True):
            self.con.ask(i18n.t("mode.noollama"))
            return
        self.offline = provider == "offline"
        self._update_seed(provider=provider)
        self.con.honey(i18n.t("mode.set", name=i18n.modus_name(provider)), "🧠")

    # ------------------------------------------------------------------ #
    #  Einrichtungs-Assistent
    # ------------------------------------------------------------------ #
    def _run_setup(self, hive: Path) -> None:
        """Assistent — Reihenfolge: Name → KI-Modus → Kategorien (KI-Vorschlag) → Überwachung."""
        self.hive = hive
        # Proben eines frueheren Setups verwerfen: Sonst wuerde beim zweiten Projekt das
        # Gedaechtnis mit den Dokumenten des ERSTEN vorgewaermt, sobald hier nicht der
        # Vorschlags-Modus gewaehlt wird.
        self._proben = []
        self.con.rule(i18n.t("su.title"))
        self.con.info(i18n.t("su.folder", path=hive), "📂")

        name = self._ask("  1) " + i18n.t("su.name", default=hive.name)).strip() or hive.name
        provider = self._choose_mode()                       # 2) KI-Modus zuerst
        self.offline = provider == "offline"
        categories = self._choose_categories(hive, provider)  # 3) Kategorien (KI-Vorschlag)
        subrouting = self._choose_subrouting(categories, provider)  # 3b) Unterordner-Vorschlag
        watch = self._choose_watch()                          # 4) Überwachung

        seed = HiveSeed(categories=categories,
                        responsibility={c: [] for c in categories},
                        subrouting=subrouting,
                        name=name, provider=provider, watch=watch)
        config.write_seed(hive, seed)
        config.register_project(hive)
        config.remember_last_hive(hive)
        made = self._scaffold_categories(hive, categories)   # Kategorie-Ordner anlegen
        self._sync_prompt()

        self.con.rule(i18n.t("su.done.title"))
        watch_txt = {"off": "", "notify": " · " + i18n.t("su.done.notify"),
                     "move": " · " + i18n.t("su.done.move")}
        made_txt = f" ({i18n.t('su.done.made', n=made)})" if made else ""
        self.con.honey(i18n.t("su.done", name=name, n=len(categories), made=made_txt,
                              provider=i18n.modus_name(provider),
                              watch=watch_txt.get(watch, "")), "✅")
        self._vorwaermen(hive, categories, provider)
        # Die schon vorhandenen losen Dateien direkt in die Waben einlagern.
        if self._inbox_count():
            self.con.info(i18n.t("su.filing"), "🐝")
            self._cycle(mode="move")
        else:
            self._show_inbox()

    def _vorwaermen(self, hive: Path, categories: list[str], provider: str) -> None:
        """Das Gedächtnis mit den Analysen des Struktur-Vorschlags vorwärmen.

        Ohne das startet der erste Sortierlauf mit leerem Gedächtnis — und sobald die
        ersten Dokumente einer Sorte drin sind, widerspricht der kNN dem Label jeder
        NEUEN Sorte. Die Datei landet dann in der Rückfrage, obwohl ihre Kategorie
        stimmt und der Nutzer sie eben selbst bestätigt hat. Details: `vorwaermen.py`.

        Läuft nur, wenn der Vorschlag tatsächlich mit KI lief (offline gibt es keine
        vergleichbaren Analysen). Ein Fehler hier darf die Einrichtung nie abbrechen.
        """
        if not self._proben:
            return
        from pollysort import vorwaermen as vw
        from pollysort.hive_mind import HiveMind
        from pollysort.llm.client import embed_model_for
        try:
            cfg = config.load_config()
            cfg.llm_provider = provider
            api_key = config.load_credentials() if provider == "openrouter" else None
            from pollysort.extractor import gedaechtnis_text
            from pollysort.models import embedding_text_for
            client = build_client(cfg, api_key, categories, [])
            gesaet = vw.vorwaermen(
                self._proben, categories, mind=HiveMind(hive), embed=client.embed,
                embed_model=embed_model_for(cfg, api_key),
                text_fuer=lambda f, a: gedaechtnis_text(client, f.path, embedding_text_for(a)))
        except Exception:
            return
        if gesaet:
            self.con.info(i18n.t("vw.done", n=sum(gesaet.values()), k=len(gesaet)), "🧠")

    def _scaffold_categories(self, hive: Path, categories: list[str]) -> int:
        """Die gewählten/vorgeschlagenen Kategorie-Ordner sichtbar im Projekt anlegen."""
        from pollysort.config import pretty_category
        made = 0
        for cat in categories:
            folder = hive / pretty_category(cat)
            if not folder.exists():
                folder.mkdir(parents=True, exist_ok=True)
                made += 1
        return made

    def _choose_mode(self) -> str:
        """Schritt 2: Modus wählen (Sparmodus / Lokal über Ollama / Cloud über OpenRouter)."""
        ollama = self._ollama_ready(refresh=True)   # nur ERREICHBARES Ollama anbieten
        has_key = config.load_credentials() is not None
        opts: list[tuple[str, str]] = [("offline", i18n.t("fr.ai.offline"))]
        if ollama:
            opts.append(("ollama", i18n.t("fr.ai.ollama")))
        if has_key:
            opts.append(("openrouter", i18n.t("su.mode.or_key")))
        elif not ollama:
            opts.append(("openrouter", i18n.t("su.mode.or_nokey")))

        self.con.raw("  2) " + i18n.t("su.mode.q"))
        for i, (_, desc) in enumerate(opts, 1):
            self.con.raw(f"       [{i}] {desc}")
        default = str(len(opts))          # bevorzugt die beste verfügbare KI
        choice = self._ask("     " + i18n.t("su.choice", default=default)).strip() or default
        idx = int(choice) - 1 if choice.isdigit() and 0 < int(choice) <= len(opts) else len(opts) - 1
        provider = opts[idx][0]
        if provider == "openrouter" and not has_key and not self._ensure_key():
            self.con.info(i18n.t("su.mode.nokey"), "🐝")
            return "offline"
        return provider

    def _choose_categories(self, hive: Path, provider: str) -> list[str]:
        """Schritt 3: Vorschlag (KI, wenn online) / Standard / Eigene."""
        n = self._inbox_count()
        ki = provider != "offline"
        how = i18n.t("su.cat.byai") if ki else i18n.t("su.cat.byheur")
        self.con.raw("  3) " + i18n.t("su.cat.q"))
        self.con.raw("       [1] " + i18n.t("su.cat.propose", n=n, how=how)
                     + (f"  {i18n.t('su.cat.recommended')}" if n else ""))
        self.con.raw("       [2] " + i18n.t("su.cat.standard", cats=", ".join(DEFAULT_CATEGORIES)))
        self.con.raw("       [3] " + i18n.t("su.cat.own"))
        default = "1" if n else "2"
        choice = self._ask("     " + i18n.t("su.choice", default=default)).strip() or default
        if choice == "1":
            return self._propose_categories(hive, provider)
        if choice == "3":
            return self._parse_cats(self._ask("     " + i18n.t("su.cat.enter"))) \
                or list(DEFAULT_CATEGORIES)
        return list(DEFAULT_CATEGORIES)

    def _propose_categories(self, hive: Path, provider: str) -> list[str]:
        """Vorschlags-Modus: Dokumente scannen (KI wenn online) und Struktur vorschlagen."""
        from pollysort.config import pretty_category
        from pollysort.onboarding import propose_structure

        ai_analyze = self._ai_analyzer(provider)
        self._proben = []
        # Offline laeuft zwar derselbe Client-Pfad, aber eben keine KI.
        self.con.bloom(i18n.t("su.scout.ai") if provider != "offline"
                       else i18n.t("su.scout.offline"), "🐝")
        proposals, total, used_ai, existing, protokoll = propose_structure(
            hive, ai_analyze=ai_analyze)
        # Ehrlich bleiben (BUG-6): Wenn die KI (teilweise) ausgefallen ist, das laut sagen,
        # statt einen Heuristik-Notvorschlag als „KI-Analyse" zu verkaufen.
        if ai_analyze is not None and ai_analyze.errors and provider != "offline":
            if not ai_analyze.ok:
                self.con.error(i18n.t(
                    "su.scout.failed", n=ai_analyze.errors,
                    reason=ai_analyze.last_reason or i18n.t("su.scout.unreachable")))
                self.con.ask(i18n.t("su.scout.failed_hint"))
            else:
                self.con.info(i18n.t("su.scout.partial", bad=ai_analyze.errors,
                                     total=ai_analyze.errors + ai_analyze.ok), "⚠️")
        if not proposals:
            self.con.info(i18n.t("su.scout.nothing"), "🐝")
            return list(DEFAULT_CATEGORIES)
        # Der Weg ist derselbe, die Sache nicht: Offline rechnet keine KI.
        ki_genutzt = used_ai and provider != "offline"
        tag = i18n.t("su.scout.tag_ai") if ki_genutzt else i18n.t("su.scout.tag_heur")
        note = i18n.t("su.scout.note", n=len(existing)) if existing else ""
        self.con.honey(i18n.t("su.scout.header", total=total, tag=tag, note=note), "🍯")
        maxn = max(n for _, n in proposals) or 1
        for label, n in proposals:
            bar = "█" * max(1, round(10 * n / maxn))
            mark = " · " + i18n.t("su.scout.exists") if label in existing else ""
            self.con.raw(f"       {pretty_category(label):<18} [honey]{bar}[/honey] {n}{mark}")
        # Die Analysen aufheben: Sie sind das Wissen, mit dem sich gleich das
        # Gedächtnis vorwärmen lässt (siehe `_vorwaermen`).
        self._proben = list(getattr(ai_analyze, "proben", []) or [])
        ans = self._ask("     " + i18n.t("su.scout.apply")).strip()
        chosen = [label for label, _ in proposals]
        if ans.lower() in ("", *self._YES):
            return chosen
        if ans.lower() in ("n", "nein", "no"):
            return self._parse_cats(self._ask("     " + i18n.t("su.cat.enter"))) or chosen
        return self._parse_cats(ans) or chosen

    def _ai_analyzer(self, provider: str) -> _AiProbe:
        """Analyse-Funktion (Datei → (kategorie, keywords)) für den Struktur-Vorschlag.

        Läuft für **jeden** Provider, auch offline: Nur so entstehen vollwertige Analysen
        (Titel, Aufgabe, Summary, Keywords), aus denen sich anschließend das Gedächtnis
        vorwärmen lässt. Der frühere Sonderweg über die reine Heuristik lieferte nur
        Label und Stichworte — daraus gebaute Vektoren lägen in einem anderen Textraum
        als die späteren echten Einträge und wären als Nachbarn wertlos.

        ``categories=None`` heißt „alle Regeln erlaubt" — beim Vorschlag gibt es die
        Projekt-Kategorien ja noch nicht. Fehlgeschlagene Analysen werden gezählt statt
        verschluckt (BUG-6); ``propose_structure`` weicht dann auf die Heuristik aus.
        """
        cfg = config.load_config()
        cfg.llm_provider = provider
        api_key = config.load_credentials() if provider == "openrouter" else None
        client = build_client(cfg, api_key, None, [])
        return _AiProbe(client)

    def _choose_subrouting(self, categories: list[str], provider: str) -> dict[str, str]:
        """Schritt 3b: dynamische Unterordner (Jahr/Monat) — KI/Heuristik schlägt vor.

        Fragt das Backend (online: LLM, offline: Heuristik), welche Kategorien von einer
        Datums-Gliederung profitieren, zeigt den Vorschlag und lässt ihn übernehmen.
        """
        try:
            cfg = config.load_config()
            cfg.llm_provider = provider
            api_key = config.load_credentials() if provider == "openrouter" else None
            client = build_client(cfg, api_key, categories, [])
            suggestions = client.suggest_subrouting(categories)
        except Exception:
            from pollysort.heuristics import suggest_subrouting
            suggestions = suggest_subrouting(categories)
        if not suggestions:
            return {}
        from pollysort.config import pretty_category
        self.con.raw("  ↳ " + i18n.t("su.sub.q"))
        for cat, pattern in suggestions.items():
            self.con.raw(f"       {pretty_category(cat)} → {pattern}")
        return suggestions if self._ja_default("     " + i18n.t("su.sub.apply")) else {}

    def _choose_watch(self) -> str:
        """Schritt 4: Verhalten bei neuen Dateien im Eingang (alle ~10 s)."""
        self.con.raw("  4) " + i18n.t("su.watch.q"))
        self.con.raw("       [1] " + i18n.t("su.watch.off"))
        self.con.raw("       [2] " + i18n.t("su.watch.notify"))
        self.con.raw("       [3] " + i18n.t("su.watch.move"))
        choice = self._ask("     " + i18n.t("su.choice", default="1")).strip() or "1"
        return {"1": "off", "2": "notify", "3": "move"}.get(choice, "off")

    @staticmethod
    def _parse_cats(raw: str) -> list[str]:
        return [c.strip().lower() for c in raw.split(",") if c.strip()]

    def _ollama_ready(self, *, refresh: bool = False) -> bool:
        """Antwortet ein lokaler Ollama-Server? Das Ergebnis wird für die Sitzung gemerkt.

        Früher lief diese Prüfung bei **jedem** Start — ohne laufenden Ollama kostete das
        jedes Mal den vollen Verbindungs-Timeout, bevor überhaupt das Banner erschien.
        Jetzt wird nur dort geprüft, wo die Antwort gebraucht wird; ``refresh=True``
        erzwingt eine frische Prüfung (wenn der Nutzer den Modus bewusst umstellt).
        """
        if refresh or self._ollama is None:
            from pollysort.llm.client import ollama_available
            self._ollama = ollama_available()
        return bool(self._ollama)

    def _apply_theme(self, pref: str) -> str:
        """Themen-Voreinstellung setzen und sofort aufs Terminal anwenden.

        Gibt das effektive Thema zurück (``auto`` löst sich nach Tageszeit auf).
        """
        self._theme_pref = pref
        return self.con.set_theme(resolve_theme(pref))

    def _save_key(self, key: str) -> bool:
        """Den OpenRouter-Key lokal ablegen. Gibt zurück, ob es geklappt hat.

        🔒 Wachssiegel: Der Key wird nur an ``config.save_credentials`` weitergereicht
        (Tresor des Betriebssystems, sonst Datei mit chmod 600) — er wird nie ausgegeben,
        geloggt oder in einen Prompt geschrieben.
        """
        try:
            config.save_credentials(key.strip())
        except OSError as exc:
            self.con.error(i18n.t("r.key.save_failed", err=exc))
            return False
        return True

    def _ensure_key(self) -> bool:
        """Sicherstellen, dass ein OpenRouter-Key da ist (fragt bei Bedarf). True = vorhanden."""
        if config.load_credentials():
            return True
        key = self._ask(i18n.t("r.key.prompt")).strip()
        if not key or not self._save_key(key):
            return False
        self.con.honey(i18n.t("r.key.saved_short"), "✅")
        return True

    def _update_seed(self, **changes) -> None:
        """Ein paar Felder der Projekt-Config ändern und speichern."""
        seed = config.load_seed(self.hive)
        for k, v in changes.items():
            setattr(seed, k, v)
        config.write_seed(self.hive, seed)

    def _ask(self, prompt: str, *, abortable: bool = True) -> str:
        """Eine Frage stellen. Tippt der Nutzer ein Abbruch-Wort (oder Strg-C/Strg-D),
        wird die ganze Aktion sauber abgebrochen (``AbortAction``) — nichts wird ausgeführt.
        """
        try:
            raw = input(prompt)
        except EOFError:
            raise AbortAction from None
        except KeyboardInterrupt:
            self.con.raw("^C")
            raise AbortAction from None
        if abortable and raw.strip().lower() in ABORT_WORDS:
            raise AbortAction
        return raw

    # ------------------------------------------------------------------ #
    #  Interne Helfer
    # ------------------------------------------------------------------ #
    def _ctx(self) -> Context:
        seed = config.load_seed(self.hive)
        cfg = config.load_config()
        cfg.llm_provider = seed.provider            # KI-Backend pro Projekt
        api_key = config.load_credentials() if seed.provider == "openrouter" else None
        from pollysort.feedback import Feedback
        from pollysort.wachstafel import Wachstafel
        few = Feedback(self.hive).few_shots()
        # Gelernte Projekt-Regeln (ACE) beim Sortieren beachten — strikt projektgebunden.
        wachstafel = Wachstafel(self.hive).text()
        client = build_client(cfg, api_key, seed.categories, few, wachstafel=wachstafel)
        return Context.build(hive=self.hive, cfg=cfg, seed=seed, client=client,
                             console=self.con, journal=Journal(self.hive))

    def _table(self, rows: list[dict]) -> None:
        if not rows:
            self.con.info(i18n.t("r.nohits"), "🕸️")
            return
        from rich.table import Table
        from rich.text import Text
        table = Table(show_header=True, header_style="bold gold1", box=None)
        for col in ("id", i18n.t("r.col.cat"), "status", i18n.t("r.col.title"),
                    i18n.t("r.col.file")):
            table.add_column(col)
        for r in rows[:60]:
            table.add_row(Text(r["id"]), Text(r.get("kategorie") or ""),
                          Text(r.get("status") or ""), Text((r.get("title") or "")[:34]),
                          Text((r.get("filename") or "")[:30]))
        self.con.raw(table)

    # ------------------------------------------------------------------ #
    #  Englische Befehls-Aliase (ENG Mode) — dieselben Handler, engl. Namen.
    #  So können englischsprachige Nutzer das Tool in ihrer Sprache bedienen.
    # ------------------------------------------------------------------ #
    do_sort = do_sortiere
    do_preview = do_vorschau
    do_capture = do_erfasse
    do_import = do_importiere
    do_watch = do_wache
    do_review = do_rueckfragen
    do_assign = do_zuordnen
    do_list = do_liste
    do_search = do_suche
    do_new = do_neu
    do_switch = do_wechsel
    do_projects = do_projekte
    do_mode = do_modus
    do_model = do_modell
    do_trash = do_papierkorb
    do_restore = do_zurueckholen
    do_duplicates = do_dubletten
    do_empty = do_leeren
    do_undo = do_rueckflug
    do_subfolder = do_unterordner
    do_memory = do_gedaechtnis
    do_recommend = do_empfehlung
    do_swarm_status = do_schwarm
    do_calendar = do_kalender
    do_routes = do_flugrouten
    do_reflect = do_reflektiere
    do_rules = do_wachstafel
    do_swarm = do_schwarm
    do_charter = do_wabenbau
    do_find = do_suche


def _startup_target() -> Path | None:
    """Welches Projekt beim Start? Argument > zuletzt genutztes > erstes bekanntes > keins.

    Es gibt KEIN stilles Default-Verzeichnis mehr: ist nichts hinterlegt, wird ``None``
    zurückgegeben → die Konsole startet die Erst-Einrichtung (fragt nach dem Pfad).
    """
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return Path(a).expanduser().resolve()
    cfg = config.load_config()
    if cfg.hive:
        p = Path(cfg.hive)
        if p.exists() and config.is_setup(p):
            return p.resolve()
    for p in config.list_projects():
        if config.is_setup(p):
            return p.resolve()
    return None


def _configure_console() -> None:
    """Windows-Konsolen laufen oft mit cp1252 → Emojis würden crashen. UTF-8 erzwingen."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass


def main() -> int:
    """Einstiegspunkt der Konsole — vom Befehl ``pollysort`` und von ``polly.py`` gerufen."""
    _configure_console()
    shell = BeehiveShell(_startup_target())
    try:
        shell.cmdloop()
    except KeyboardInterrupt:
        shell.con.raw("")
        shell.con.info(i18n.t("main.aborted"), "🐝")
    finally:
        shell.con.reset_terminal_colors()   # Terminal-Standardfarben wiederherstellen
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
