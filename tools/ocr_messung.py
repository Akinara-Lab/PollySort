#!/usr/bin/env python3
"""Messung: Wie sortiert BeeNara Big Scans und Fotos — mit Texterkennung, mit und ohne Seitenbild?

    python tools/testprojekte.py --scans <scans>
    python tools/ocr_messung.py <scans> [--ausgabe messung.jsonl] [--nur-zusammenfassung]

Die 70 Testprojekt-Dokumente gehen in drei Fassungen an Big: der Originaltext (Referenz), das
Scan-PDF und das Handyfoto — beide über die Texterkennung gelesen (:mod:`pollysort.ocr`), einmal ohne
und einmal mit Seitenbild, wie es PollySort bei Scans und Fotos jetzt tut. Jede Fassung in drei
Ordnerbäumen: das eigene Projekt (3–6 Ordner), 12 Ordner und 30 Ordner (je ein Risiko-Bucket von Big).

Gezählt wird wie im Sortierlauf (``entscheidung.beenara_waehlen``): Treffer des Favoriten, selbst
einsortiert (Risiko-Schwelle erreicht) und davon falsch. Ohne Texterkennung hatten Scans und Fotos
keinen lokalen Text — Big wurde für sie nie gefragt (0 % selbst einsortiert).

Braucht die Laufzeit von Big (torch, GPU empfohlen) und von [ocr], dazu geladene Modelle beider.
Jede Antwort landet sofort in der Ausgabe; ein zweiter Aufruf setzt dort fort (der Laptop-Bluescreen
unter GPU-Last soll keine Messung kosten).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from testprojekte import dokumente  # noqa: E402

#: Dokumenttyp → Ordner (klein geschrieben wie die Kategorien eines Projekts).
ORDNER = {"rechnung": "rechnungen", "spesenabrechnung": "reisekosten", "kontoauszug": "kontoauszüge",
          "arbeitsvertrag": "arbeitsverträge", "mietvertrag": "mietverträge", "protokoll": "protokolle",
          "schriftverkehr": "schriftverkehr", "versicherung": "versicherungen",
          "steuerbescheid": "steuerbescheide"}
#: Ordner, in die kein Testdokument gehört — bewusst ohne Überschneidung mit den neun Typen.
FREMD = ["angebote", "lieferscheine", "bewerbungen", "marketing", "fuhrpark", "it-lizenzen",
         "schulungen", "datenschutz", "reklamationen", "inventarlisten", "präsentationen",
         "newsletter", "urlaubsanträge", "speisepläne", "prospekte", "zeugnisse", "handbücher",
         "pressemitteilungen", "visitenkarten", "wartungsberichte", "baupläne"]


def baeume() -> dict[str, dict[str, list[str]]]:
    """Je Baum und Projekt die Ordnerliste (alphabetisch, wie ein Projekt sie zeigt)."""
    typen: dict[str, set[str]] = defaultdict(set)
    for projekt, _stem, typ, _text in dokumente():
        typen[projekt].add(ORDNER[typ])
    alle = sorted(ORDNER.values())
    out: dict[str, dict[str, list[str]]] = {"projekt": {}, "12": {}, "30": {}}
    for projekt, eigene in typen.items():
        eigen = sorted(eigene)
        out["projekt"][projekt] = sorted(eigen + FREMD[:max(0, 3 - len(eigen))])
        out["12"][projekt] = sorted(alle + FREMD[:3])
        out["30"][projekt] = sorted(alle + FREMD[:21])
    return out


def zusammenfassen(zeilen: list[dict]) -> str:
    gruppen: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for z in zeilen:
        gruppen[(z["fassung"], z["baum"])].append(z)
    kopf = (f"{'Fassung':<18}{'Baum':>8}{'n':>5}{'Favorit richtig':>17}{'selbst einsortiert':>20}"
            f"{'davon falsch':>14}{'s/Dok.':>8}")
    out = [kopf, "-" * len(kopf)]
    reihenfolge = ["text", "scan", "scan+bild", "foto", "foto+bild"]
    for fassung in reihenfolge:
        for baum in ("projekt", "12", "30"):
            g = gruppen.get((fassung, baum))
            if not g:
                continue
            n = len(g)
            richtig = sum(z["favorit"] == z["soll"] for z in g)
            auto = [z for z in g if z["auto"]]
            falsch = sum(z["auto"] != z["soll"] for z in auto)
            sek = sum(z["sekunden"] for z in g) / n
            out.append(f"{fassung:<18}{baum:>8}{n:>5}{richtig / n:>16.1%} {len(auto) / n:>19.1%}"
                       f"{falsch:>14}{sek:>8.2f}")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scans", help="Ordner aus 'testprojekte.py --scans'")
    ap.add_argument("--ausgabe", default="ocr_messung.jsonl", help="Ergebnisse je Antwort (JSONL)")
    ap.add_argument("--nur-zusammenfassung", action="store_true", help="nichts rechnen, nur auswerten")
    args = ap.parse_args()
    scans, ausgabe = Path(args.scans), Path(args.ausgabe)

    fertig: list[dict] = []
    if ausgabe.exists():
        fertig = [json.loads(z) for z in ausgabe.read_text(encoding="utf-8").splitlines() if z.strip()]
    if args.nur_zusammenfassung:
        print(zusammenfassen(fertig))
        return 0
    erledigt = {(z["datei"], z["fassung"], z["baum"]) for z in fertig}

    from pollysort import beenara_big, ocr
    from pollysort.entscheidung import beenara_text
    if ocr.warum_nicht() is not None:
        print(f"Texterkennung nicht bereit ({ocr.warum_nicht()}) — erst 'ocr laden'.")
        return 1
    print("BeeNara Big laden …", flush=True)
    big = beenara_big.oeffnen()
    print(f"  auf {big.device}", flush=True)

    texte_cache = ausgabe.with_suffix(".ocr.json")
    texte: dict[str, str | None] = (json.loads(texte_cache.read_text(encoding="utf-8"))
                                    if texte_cache.exists() else {})
    b = baeume()
    with ausgabe.open("a", encoding="utf-8") as out:
        for projekt, stem, typ, original in dokumente():
            soll = ORDNER[typ]
            quellen = {"text": (original, None)}
            for art, endung in (("scan", "scan.pdf"), ("foto", "foto.jpg")):
                pfad = scans / projekt / f"{stem}.{endung}"
                rel = f"{projekt}/{stem}.{endung}"
                if rel not in texte:
                    texte[rel] = ocr.text(pfad)
                    texte_cache.write_text(json.dumps(texte, ensure_ascii=False), encoding="utf-8")
                quellen[art] = (texte[rel], None)
                quellen[f"{art}+bild"] = (texte[rel], pfad)
            for fassung, (text, bildpfad) in quellen.items():
                for baum, je_projekt in b.items():
                    datei = f"{projekt}/{stem}"
                    if (datei, fassung, baum) in erledigt:
                        continue
                    ordner = je_projekt[projekt]
                    t0 = time.perf_counter()
                    if not (text or "").strip():
                        d = None
                    else:
                        bilder = [ocr.seitenbild(bildpfad)] if bildpfad else None
                        d = big.decide(beenara_text(text, big.text_zeichen), ordner, language="de",
                                       images=bilder)
                    favorit = max(d.distribution, key=d.distribution.get) if d else None
                    zeile = {"datei": datei, "typ": typ, "fassung": fassung, "baum": baum, "soll": soll,
                             "ordner": len(ordner), "favorit": favorit, "auto": d.category if d else None,
                             "konfidenz": round(d.confidence, 4) if d else None,
                             "sekunden": round(time.perf_counter() - t0, 3)}
                    out.write(json.dumps(zeile, ensure_ascii=False) + "\n")
                    out.flush()
                    fertig.append(zeile)
            print(f"  {projekt}/{stem} fertig", flush=True)
    print()
    print(zusammenfassen(fertig))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
