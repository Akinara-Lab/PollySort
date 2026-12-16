# Changelog

Alle nennenswerten Änderungen an **PollySort** (Developed by Akinara).
Das Format orientiert sich an [Keep a Changelog](https://keepachangelog.com/de/1.1.0/),
die Versionierung folgt [Semantic Versioning](https://semver.org/lang/de/).

Interne Metaphern (Bienen/Waben/Honig) und der Paketname `pollysort` bleiben bewusst bestehen —
sichtbar ist der Produktname PollySort.

## [Unveröffentlicht]

### Schneller und flüssiger
- **BeeNara lädt in einem eigenen Prozess.** Beim ersten Sortierlauf nach dem Start hielt das Öffnen
  des Modells (Tokenizer und ONNX Runtime) PollySort 3–4 s lang fest — so lange antwortete das
  Flugbrett nicht, ein Klick in die Werkstatt dauerte 3 s statt 0,16 s. Jetzt lädt ein zweiter
  Prozess das Modell und entscheidet dort; die längste Antwort des Flugbretts beim Laden sank von
  1,4 s auf 0,03 s, die Entscheidungen sind bitgleich, eine Entscheidung kostet wenige Millisekunden
  mehr. Die App startet das Laden gleich nach dem Öffnen, wenn das Projekt BeeNara nimmt; der erste
  Sortierlauf wartet dann nicht. Stürzt der Prozess ab, macht der Lauf ohne BeeNara weiter und der
  nächste startet ihn neu. `POLLYSORT_BEENARA_PROZESS=aus` lädt wie bisher im selben Prozess.
  BeeNara Big und die Texterkennung laden weiter im selben Prozess.

### Werkstatt öffnet sofort
- **Die Werkstatt steht sofort nach dem Klick**, auch beim ersten Öffnen: Sie zeichnet mit dem, was
  die Seite schon weiß, und die Karten BeeNara, BeeNara Big, Texterkennung und Zugänge laden ihren
  Stand danach selbst nach (wie schon die Ollama-Karte). Bis dahin zeigen sie „wird geprüft“ oder den
  zuletzt bekannten Stand. Gemessen im Test-Flugbrett: Das erste Öffnen dauerte 1,7–1,9 s, jedes
  weitere 0,13–0,18 s. Jetzt steht die Seite nach 11–14 ms, und die Karten sind nach ~0,12 s gefüllt.
- **Kein Blick wartet mehr auf `nvidia-smi`** (0,9–1,5 s): Die App fragt die Grafikkarte beim Start
  im Hintergrund. Ist die Antwort noch nicht da, zeigt die Big-Karte „Grafikkarte wird geprüft …“ und
  zeichnet sich neu, sobald sie da ist.
- **Jeder Modellstand wird je Anfrage nur einmal gelesen.** Vorher las ein Öffnen dieselben
  Modellordner 32-mal (rund 1.300 Dateizugriffe) und fragte 14-mal Paketversionen ab. Nach Laden,
  Entfernen, Installieren und Update ist der nächste Blick frisch. Die Ansicht `werkstatt` ist durch
  `werkstatt_beenara`, `werkstatt_big`, `werkstatt_ocr` und `werkstatt_zugaenge` ersetzt. Das
  Cloud-Sprachmodell und seine Auswahl kommen mit `zustand`.

### Texterkennung: mehr als nur Text
- **Was die OCR liest, bleibt erhalten.** `ocr.lesen()` liefert jetzt ein Ergebnis mit jeder gefundenen
  Zeile: ihre Lage auf der Seite (als Anteil an Breite und Höhe), ihre Schrifthöhe und wie sicher
  RapidOCR sie gelesen hat — dazu die **Lesegüte** des ganzen Dokuments (mittlere Zuversicht je
  Zeichen). `ocr.text()` gibt denselben Text wie bisher, Zeichen für Zeichen (geprüft auf allen Scans
  und Fotos der Testprojekte und auf echten Dokumenten).
- **Jede Datei wird nur einmal gelesen — auch über einen Neustart.** Das Ergebnis liegt im Projekt unter
  `.honig/ocr/<SHA-256>.json`, neben den anderen Speichern; nur lokal, nie hochgeladen. Vorschau,
  Anwenden, BeeNara und Nacherfassung lesen danach aus dem Cache. Dateien außerhalb eines Projekts
  bleiben wie bisher nur im Speicher.
- **Gemessen und bewusst nicht eingebaut:** eine strengere Grenze für unsichere Zeilen und eine
  Rückfrage bei schlechter Lesegüte. Auf 140 verschlechterten Fotos (unscharf, klein, dunkel, stark
  komprimiert) hat weder BeeNara Big v0.6.1 noch klein v0.4 ein einziges Dokument falsch einsortiert —
  bei schlecht gelesenem Text werden beide von selbst unsicher. Die Rückfrage-Regel hätte keinen Fehler
  verhindert, nur 5 (Big) bzw. 8 (klein) richtige Einsortierungen zu Rückfragen gemacht.

### CI: hängende macOS-Jobs starten selbst neu
- **Neuer Workflow `.github/workflows/ci-neustart.yml`.** macOS-Jobs der CI bekommen oft keinen
  Runner; GitHub bricht sie nach ~15 min ab. Weil alle sechs Jobs Pflicht sind, blieb der Pull
  Request dann rot, bis jemand `gh run rerun --failed` aufrief. Jetzt startet der Workflow solche
  Jobs selbst neu: nur wenn jeder nicht erfolgreiche Job abgebrochen ist, keinen einzigen Schritt
  hat und GitHubs Hinweis „not acquired by Runner“ trägt, und höchstens dreimal je Lauf. Echte
  Test- oder Lint-Fehler startet er nie neu. Er greift erst, wenn er auf `main` liegt.

## [0.5.0b1] — 2026-12-04 — Postfach & Discord, Texterkennung, BeeNara v0.6

### Sammelordner und BeeNara v0.6
- **BeeNara Big v0.6** (Hugging Face, Tag `v0.6`, Commit `76328b5`): rechnet mit 16 statt 24
  Schichten — etwa 20 % schneller auf der Grafikkarte, 30 % auf der CPU, weniger Grafikspeicher —
  und sortiert bei 3 bis 199 Ordnern selbst ein (bisher 3–49). Auf echten, schon abgelegten
  Dokumenten deutlich besser als v0.5 (31 statt 24 von 35 mit dem richtigen Ordner vorn, keins statt
  6 falsch einsortiert); auf den synthetischen Testaufgaben etwas dahinter: bei 3–9 Ordnern sortiert
  es 54 % statt 72 % selbst ein und erkennt „keiner passt“ in 80 % statt 86 % der Fälle.
- **BeeNara Big v0.6.1** (Hugging Face, Tag `v0.6.1`, Commit `2ae3f7c`): dasselbe Modell wie v0.6 als
  EINE Datei — der Adapter in die Gewichte eingerechnet, nur die 16 genutzten Schichten. 3,5 GB
  Download statt 4,7 GB (Adapter + Basismodell), dieselben Antworten (Benchmark 86,7 % wie v0.6;
  App und Hub-Lader rechnen auf den Hub-Dateien bitgleich) und etwas schneller. Wer Big v0.6 oder
  älter hat, bekommt beim nächsten Start das neue Modell (wenn das automatische Update an ist);
  danach löscht PollySort das alte Basismodell (`basis/`, 4,6 GB) und den Adapter — nur, wenn das
  neue vollständig und geprüft daliegt.
- **„Sonstiges“ ist jetzt ein echtes Ziel.** Sagt BeeNara (klein oder Big) „keiner passt“ und das
  Projekt hat genau einen Sammelordner (Sonstiges, Diverses, Verschiedenes, Misc, Other …, auch mit
  Nummer davor wie `99_Sonstiges`), kommt das Dokument dorthin: selbst einsortiert, wenn BeeNara
  sich so sicher ist wie bei jedem anderen Ordner (dieselbe Risiko-Schwelle), sonst als Vorschlag
  in der Rückfrage. Ohne Sammelordner bleibt „keiner passt“ immer eine Rückfrage; bei mehreren
  Sammelordnern auch. „Scans“, „Downloads“ und „Neuer Ordner“ zählen nicht — das sind
  Eingangskörbe. Ein widersprechendes Gedächtnis bremst wie überall.
- **Ordner-Steckbriefe: BeeNara sieht, was schon in einem Ordner liegt.** Beim Einsortieren merkt
  sich das Gedächtnis die ersten Stichwörter jedes Dokuments (Briefkopf, Empfänger, Art des
  Schreibens). Hat ein Ordner mindestens drei bestätigte oder sicher einsortierte Dokumente, liest
  BeeNara (klein und Big) dazu die Wörter mit, die in vielen davon stehen und nicht genauso in
  einem anderen Ordner, etwa „rechnungen — rechnung, rechnungsdatum, …“. So zählt deine
  Ablage-Gewohnheit, etwa ob eine Versicherungsrechnung bei den Rechnungen oder bei den
  Versicherungen liegt. Die
  Stichwörter bleiben lokal im Gedächtnis des Projekts und verschwinden mit dem Dokument. Ordner
  ohne genug Dokumente stehen wie bisher nur mit ihrem Namen da. Dokumente aus der Zeit vor diesem
  Update haben noch keine Stichwörter; die Steckbriefe füllen sich mit den nächsten Läufen.
- **BeeNara Big kann Modelle mit weniger Schichten laden** (`schichten` in `big_config.json`, ab
  v0.6): Die gekappte Basis rechnet schneller und braucht weniger Grafikspeicher. Ältere Modelle
  laden wie bisher.
- **Wie weit Big selbst einsortiert, liest die Werkstatt jetzt aus dem geladenen Modell** statt
  „3 bis 49 Ordner“ fest im Text.
- **Das kleine BeeNara liest so viel Text, wie sein Modell kann** (`max_tokens` in der Kalibrierung);
  Modelle ohne diese Angabe, auch das ausgelieferte v0.4, bleiben bei 3000 Zeichen.

### Texterkennung (OCR) für Scans und Fotos
- **Neu: PollySort liest gescannte PDFs und Fotos.** Bisher hatten sie keinen lokalen Text: Im
  Modus Lokal wurde ein Scan zur Rückfrage („Analyse abgelehnt“), ein Foto ging als Bild an das
  Sprachmodell, und Gedächtnis, BeeNara und BeeNara Big sahen beide nie. Jetzt liest die
  Texterkennung die ersten drei Seiten, und alles, was Text braucht, bekommt ihn.
- **RapidOCR auf der CPU**, auf allen Systemen gleich (PaddleOCR PP-OCRv6, Apache-2.0). Die drei
  Modelle (ca. 32 MB) lädt PollySort selbst, fest auf RapidOCR v3.10.0 und mit Prüfsumme; RapidOCR
  lädt nichts nach. **Werkstatt → Texterkennung → Herunterladen** oder `ocr laden` in der Konsole
  (`pollysort-cli ocr pull`) holt Modelle und Laufzeit (Extra `[ocr]`). `ocr aus` schaltet sie ab.
- Ein PDF gilt als Scan, wenn seine ersten Seiten zusammen weniger als 20 Zeichen Textebene haben.
  Jede Datei wird nur einmal gelesen, auch wenn Vorschau, Anwenden, BeeNara und Nacherfassung sie
  nacheinander brauchen. Eine unlesbare Datei hält den Lauf nicht an; der Stand nennt sie.

### BeeNara Big sieht bei Scans und Fotos die Seite
- Big ist mit Seitenbildern trainiert (Briefkopf, Logo, Layout), bekam in PollySort aber nie eines.
  Bei Scans und Fotos bekommt es jetzt zum erkannten Text die erste Seite als Bild — auf der
  Grafikkarte; auf der CPU bliebe es bei Minuten je Bild, dort entscheidet es weiter nur nach Text.
- **Gemessen** auf den 70 Testdokumenten als Scan und Handyfoto: Mit Seitenbild sortiert Big bei
  12 Ordnern 67–70 % selbst ein (nur OCR-Text: 53 %), bei 30 Ordnern 49–51 % (43–44 %), bei 3–6
  Ordnern alle — keines davon falsch; den richtigen Ordner hatte es immer vorn. Vorher wurde Big
  für Scans und Fotos nie gefragt. Ende zu Ende im Sparmodus (6 Ordner, 44 Scans und Fotos):
  vorher 44 Rückfragen ohne Vorschlag, jetzt 44 richtig selbst einsortiert, ca. 3 s je Datei.
- Die OCR selbst (PP-OCRv6 small): 5,6–7,6 % Zeichenfehler, fast nur in Trennlinien und
  Spaltenabständen; Wörter mit Umlaut zu 98–100 % richtig; 2,5–2,8 s je Seite auf einem Laptop.
  Das mittlere Modell war nicht genauer, aber dreimal so langsam.
- **Zustimmung im Sparmodus:** Ist BeeNara (klein oder Big) unsicher, schlägt aber denselben
  Ordner vor wie die Heuristik, entscheidet der bisherige Weg — wie ohne BeeNara. Vorher machte
  ein unsicheres BeeNara daraus eine Rückfrage, auch wo der Dateiname schon gereicht hätte. Sagt
  BeeNara „keiner passt“ oder einen anderen Ordner, bleibt es bei der Rückfrage; auch eine
  Korrektur im Gedächtnis bremst weiter. Gemessen an Kopien echter, schon einsortierter Dokumente
  (35 Dateien, davon 22 simulierte Scans und Fotos, 12 Ordner): ohne die Regel 0 selbst
  einsortiert, mit ihr 12, alle richtig. Big allein ist auf echten Dokumenten deutlich unsicherer
  als auf den Testprojekten (richtige Rechnungen 0,64–0,88, Schwelle bei 10–24 Ordnern 0,965).
- Der Text zu BeeNara Big in der Werkstatt war veraltet („nie automatisch“); seit v0.5 sortiert es
  bei 3 bis 49 Ordnern selbst ein.
- `tools/testprojekte.py --scans` rendert die 70 Testdokumente als Scan-PDF und Handyfoto,
  `tools/ocr_messung.py` misst Big darauf.

### Flugbrett: Feinschliff
- **Werkstatt, BeeNara:** „Entfernen“ steht in der Aktionszeile unter dem Status (wie bei
  BeeNara Big) statt schief neben dem Schalter „Beim Sortieren“.
- **Vorschläge der Königin:** Statt der Emojis 🐣 und 🔗 zeigen die Vorschläge eigene
  Pixel-Icons („schlupf“ für eine neue Kategorie, „kette“ fürs Zusammenführen). Der Knopf
  „Übernehmen“ steht bündig rechts.
- Hinweis-Kästchen und Fehlermeldungen zeigen keine Emojis mehr, auch wenn der Kern welche
  mitschickt.

### BeeNara Big v0.5
- **Neue Modellversion** (Hugging Face, Tag `v0.5`): PollySort lädt BeeNara Big aus
  `Kwokou/BeeNara-Big@56f3ea7`. Wer v0.4 geladen hat, bekommt die neue Version beim nächsten
  Start der App automatisch (164 MB; das Basismodell bleibt dasselbe und wird nicht neu geladen).
  Das kleine BeeNara bleibt bei v0.4.
- **Trifft öfter den richtigen Ordner:** auf denselben 2.400 ungesehenen Aufgaben 87,4 % statt
  83,6 % (v0.4). Am meisten gewinnen große Bäume: 50–99 Ordner 90,5 % (84,5 %), 100–199 Ordner
  90,2 % (83,5 %), ab 200 Ordnern 65,8 % (59,0 %). „Keiner passt“ erkennt es in 85,8 % der Fälle
  (75,7 %).
- **Sortiert jetzt bis 49 Ordner selbst ein**, wenn es sicher genug ist — bisher nur bei 3–9.
  Bei 10–24 Ordnern 57 % der Aufgaben (davon 0,9 % falsch), bei 25–49 Ordnern 49 % (1,0 %). Die
  Schwelle für 25–49 Ordner liegt knapp an der 1-%-Grenze. Ab 50 Ordnern bleibt jede Antwort ein
  Vorschlag mit Rückfrage.
- **Fragt nach, wenn zwei Ordner gleich gut passen.** v0.5 hat solche Dokumente im Training
  gesehen und teilt seine Sicherheit dann auf beide auf; im Test wurde 1 von 152 solchen
  Dokumenten selbst einsortiert.
- An der Laufzeit ändert sich nichts: Schwellen und Listengrößen stehen in der Kalibrierdatei.
  Geprüft mit den neuen Gewichten auf der CPU: 23 Eingaben mit 6 bis 30 Ordnern, Ergebnis
  bitgleich mit dem Lader auf Hugging Face.

### Discord: Anhänge aus dem Kanal eines Projekts in den Eingang holen
- **Ein Discord-Kanal je Projekt.** `discord liste` zeigt die Textkanäle, die der Bot sieht,
  `discord kanal <ID oder Link>` legt einen für das Projekt fest. Dateien, die dort hochgeladen
  oder hinein weitergeleitet werden, landen im Eingang des Projekts. `discord abholen` sieht
  sofort nach; läuft die Wache, sieht sie alle 10 Minuten nach. `discord aus` schaltet es ab.
- **Abgeholt wird mit dem Bot** der Discord-Flugroute (`flugrouten setup`). Ein Webhook reicht
  dafür nicht — er kann nur schreiben.
- 🔒 **Im Kanal wird nichts verändert.** PollySort liest nur: nichts wird geschrieben, gelöscht
  oder markiert. Das Bot-Token geht ausschließlich an die Schnittstelle von Discord, nie an
  dessen Dateispeicher; geladen wird nur von den Dateispeichern von Discord. Text, Verfasser und
  Zeit der Nachrichten werden nicht gespeichert.
- **Nichts doppelt, nichts überschrieben.** Je Projekt merkt sich PollySort, bis zu welcher
  Nachricht abgeholt wurde und welche Inhalte schon da waren (`.honig/discord.json`). Was größer
  ist als das Größenlimit des Projekts, wird gar nicht erst geladen und genannt. Dateinamen
  werden wie beim Postfach entschärft.
- **Zwei Dinge auf der Seite von Discord:** Der Bot braucht im Kanal die Rechte „Kanal ansehen“
  und „Nachrichtenverlauf anzeigen“, und im Discord-Entwicklerportal muss beim Bot „Message
  Content Intent“ eingeschaltet sein — sonst zeigt Discord einem Bot keine Anhänge. Fehlt das,
  sagt der Abruf es und überspringt nichts.
- Der Kanal steht in den Projekt-Einstellungen (`[discord] kanal` in `hive.toml`). Der Dienst
  des Flugbretts kann es schon (`discord_*`); die Oberfläche dazu fehlt noch.

### Microsoft-Anmeldung für Outlook.com, Hotmail und Microsoft 365
- **Anmelden auf der Microsoft-Seite statt mit Passwort.** Private Outlook- und Hotmail-Konten
  nehmen kein Passwort mehr an, bei Firmenkonten schaltet Microsoft es ab. `flugrouten setup`
  zeigt jetzt bei diesen Anbietern eine Adresse und einen kurzen Code; man gibt den Code im
  Browser ein, meldet sich dort an und erlaubt PollySort genau zwei Dinge: E-Mails senden und
  das Postfach lesen. Damit gehen Erinnerungen per E-Mail und das Abholen von Anhängen
  (`postfach`) auch mit diesen Konten.
- 🔒 **PollySort bekommt kein Passwort.** Es behält ein Erneuerungstoken, das wie ein Passwort im
  Tresor des Betriebssystems liegt, und holt sich damit bei Bedarf ein Zugriffstoken, das nur im
  Arbeitsspeicher lebt. Kein Token steht in einer Meldung, einem Journal oder einem Prompt.
  `flugrouten microsoft` meldet neu an, wenn Microsoft es verlangt (lange unbenutzt, Passwort
  geändert, Zugriff entzogen).
- **Einmalige Voraussetzung:** PollySort muss bei Microsoft als Anwendung angemeldet sein. Bis
  eine gemeinsame Anmeldung mitgeliefert wird, legt man eine eigene an (kostenlos); die README
  beschreibt die Schritte unter „Microsoft sign-in“. Die dabei entstehende Anwendungs-ID fragt
  der Assistent ab, oder man setzt `POLLYSORT_MICROSOFT_CLIENT_ID`.
- **Tresor: lange Werte.** Die Windows-Anmeldeinformationsverwaltung nimmt je Eintrag höchstens
  1280 Zeichen an; Anmelde-Token sind oft länger. Solche Werte werden jetzt auf mehrere Einträge
  verteilt und beim Lesen wieder zusammengesetzt.
- Der Dienst des Flugbretts kann die Anmeldung in zwei Schritten
  (`flugrouten_microsoft_start`, `flugrouten_microsoft_abschluss`); das Formular dazu fehlt noch.

### Postfach: Anhänge aus einem E-Mail-Ordner in den Eingang holen
- **Ein Ordner im Postfach je Projekt.** `postfach liste` zeigt die Ordner des Postfachs,
  `postfach ordner <Name>` legt einen für das Projekt fest. Was dort hineingeschoben oder per
  Regel einsortiert wird, landet als Datei im Eingang und wird wie jede andere Datei sortiert.
  `postfach abholen` sieht sofort nach; läuft die Wache, sieht sie alle 10 Minuten nach.
- 🔒 **Im Postfach wird nichts verändert.** Der Ordner wird schreibgeschützt geöffnet: nichts wird
  gelöscht, verschoben oder als gelesen markiert.
- **Nichts doppelt, nichts überschrieben.** PollySort merkt sich je Projekt, bis wohin abgeholt
  wurde und welche Inhalte schon da waren (`.honig/postfach.json`). Liegt im Eingang schon eine
  Datei gleichen Namens, bekommt die neue eine Nummer. Bricht ein Abruf ab, macht der nächste
  dort weiter.
- 🔒 **Dateinamen aus E-Mails werden entschärft**, bevor sie die Platte sehen: kein Pfad, keine
  von Windows abgelehnten Zeichen, keine Gerätenamen, kein führender Punkt. Ein Anhang kann nur
  im Eingang landen. Logos aus Signaturen und kryptografische Signaturen zählen nicht als Anhang;
  was größer ist als das Größenlimit des Projekts, bleibt im Postfach und wird genannt.
- **Zugang:** das E-Mail-Konto aus `flugrouten setup`, über eine verschlüsselte Verbindung mit
  geprüftem Zertifikat. Die Anbieter aus der Liste bringen ihren Posteingangsserver mit; beim
  eigenen Server fragt der Assistent danach (leer = nur melden, nichts abholen). Abholen geht
  auch, wenn das Melden per E-Mail ausgeschaltet ist. Passwort, Absender und Betreff stehen in
  keiner Meldung und in keinem Journal.
- **Noch nicht:** private Outlook-/Hotmail-Konten (dort gibt es keine Anmeldung mit Passwort
  mehr), Absender und Betreff als Hilfe für die Zuordnung, die Oberfläche im App-Fenster. Der
  Dienst des Flugbretts kann es schon (`postfach_*`).

### Flugrouten: Discord-Webhook, Direktnachrichten, mehr E-Mail-Anbieter
- **Discord per Webhook.** Der einfachste Weg: In Discord unter Kanal → Integrationen → Webhooks
  eine Adresse anlegen und in `flugrouten setup` eintragen. Ein eigener Bot ist dafür nicht nötig.
  Die Adresse gilt als Geheimnis und liegt im Tresor.
- **Der Bot schreibt einzelne Nutzer direkt an.** Ist weder Kanal noch Webhook gesetzt, bekommen
  die eingetragenen Nutzer-IDs die Erinnerung als Direktnachricht. Nutzer kommen dazu oder fallen
  weg, indem man die Liste ändert. Discord stellt das nur Nutzern zu, die mit dem Bot auf einem
  gemeinsamen Server sind und Direktnachrichten von Servermitgliedern erlauben; lehnt Discord ab,
  sagt PollySort das für genau diesen Nutzer.
- **Nutzer erwähnen.** Bei Webhook und Kanal werden die eingetragenen Nutzer in der Nachricht
  erwähnt und so benachrichtigt. Benachrichtigt werden nur sie: Ein `@everyone` in einem
  Deadline-Titel bleibt bloßer Text.
- **E-Mail-Anbieter:** Gmail, GMX, WEB.DE, T-Online, freenet, Posteo, mailbox.org, iCloud, Yahoo,
  IONOS, Strato und Microsoft 365 stehen zur Auswahl, dazu der eigene Server mit frei wählbarem
  Port. Der Assistent sagt je Anbieter, was es braucht (App-Passwort, eingeschalteter
  IMAP-Abruf, eigenes Passwort für E-Mail-Programme), und dieselben Hinweise stehen dabei, wenn
  der Mailserver die Anmeldung ablehnt.
- **Jede Flugroute wird einzeln nachgehalten.** Bisher galt eine Deadline erst als gemeldet, wenn
  alle Flugrouten geklappt hatten; scheiterte eine, bekamen die anderen dieselbe Erinnerung beim
  nächsten Versuch noch einmal. Jetzt bekommt nur die gescheiterte einen neuen Versuch. Lehnt ein
  Empfänger dauerhaft ab, bleibt die Deadline nicht ewig offen, sofern sie wenigstens einen
  anderen erreicht hat. Der Stand liegt in `.honig/kalender.zustellung.json`, ohne Adressen und
  IDs; `kalender.jsonl` bleibt unverändert.
- **Eingaben werden geprüft, bevor etwas gespeichert wird** (Webhook-Adresse, Kanal- und
  Nutzer-IDs, E-Mail-Adresse, Server, Port). Ein Fehler lässt die bisherigen Flugrouten stehen.
- **Für die Werkstatt vorbereitet:** Der Dienst des Flugbretts kann Flugrouten jetzt anzeigen,
  speichern, aus- und einschalten, entfernen und testen. Das Formular dazu im App-Fenster gibt es
  noch nicht; bis dahin bleibt `flugrouten setup` der Weg.

### Zugangsdaten im Tresor des Betriebssystems
- 🔒 **Schlüssel und Passwörter liegen nicht mehr im Klartext auf der Platte.** Der
  OpenRouter-Schlüssel, das Discord-Bot-Token und das E-Mail-Passwort stehen jetzt in der
  Windows-Anmeldeinformationsverwaltung (macOS: Schlüsselbund, Linux: Schlüsselbund des Desktops).
  In `~/.pollysort/credentials` und `flugrouten.toml` bleibt nur der Platzhalter `@tresor`; Adresse,
  Mailserver und Channel stehen weiter lesbar dort.
- **Bestehende Einträge ziehen von selbst um**, beim ersten Start nach dem Update, ohne dass man
  etwas neu eintippt. Der Klartext verschwindet erst aus der Datei, wenn der Wert nachweislich
  wieder aus dem Tresor herauskommt. Der alte Ordner `~/.beehive` aus Zeiten vor der Umbenennung
  wird dabei nicht angefasst; liegen dort noch Zugangsdaten, kann man ihn von Hand löschen.
- **Ohne Tresor bleibt alles wie bisher, und PollySort sagt es dazu.** Auf Servern und in
  Containern gibt es keinen solchen Speicher; mit `POLLYSORT_TRESOR=aus` lässt er sich auch
  abschalten. Dann stehen die Zugangsdaten weiter in der Datei, und `schluessel`, `flugrouten`,
  `doctor` und die Werkstatt nennen Ort und Grund. Umgebungsvariablen haben weiter Vorrang und
  werden nie gespeichert.
- Jede Ablage (`POLLYSORT_HOME`) hat ihre eigenen Einträge im Tresor. `schluessel entfernen` und
  `flugrouten aus` räumen sie dort auch wieder weg.
- Neue Abhängigkeit im Kern: `keyring` (reines Python). Wer danach auf eine ältere
  PollySort-Version zurückgeht, trägt Schlüssel und Flugrouten dort neu ein — sie liest den
  Tresor nicht.

### Benachrichtigungen (Flugrouten) repariert
- **Ansehen verhindert den Versand nicht mehr.** Bisher galt eine Deadline schon als „gemeldet“,
  wenn man `kalender` nur ansah oder die Wache ohne Flugrouten lief. Wer danach Discord oder
  E-Mail einrichtete, bekam für diese Deadlines nie eine Nachricht. „Gemeldet“ heißt jetzt:
  wirklich verschickt. Zu Unrecht gesetzte Merker nimmt PollySort einmal je Projekt zurück; als
  Beleg dient das Journal, in dem jeder echte Versand steht.
- **Die Wache wiederholt sich nicht mehr im Sekundentakt.** Ohne Flugrouten zeigt sie eine fällige
  Deadline einmal je Programmlauf an statt bei jedem Takt. Scheitert ein Versand (Netz weg, Token
  falsch), probiert sie es nach 15 Minuten wieder; `kalender melden` und der Knopf „Wächterbienen
  ausschicken“ versuchen es sofort.
- 🔒 **E-Mail-Versand prüft das Zertifikat des Mailservers.** Die Verbindung war verschlüsselt,
  aber ungeprüft: Das Passwort wäre auch an einen Server gegangen, der sich nur als Mailserver
  ausgibt. Bei einem nicht vertrauenswürdigen Zertifikat wird jetzt nichts verschickt.
- **Port 465** (von Anfang an verschlüsselt) funktioniert neben 587; im Assistenten unter
  „Benutzerdefiniert“ einfach den Port eintragen.
- **Klarere Fehlermeldungen:** Lehnt der Mailserver die Anmeldung ab, sagt PollySort das, bei
  Microsoft und Gmail mit dem üblichen Grund. Private Outlook-/Hotmail-Konten nehmen seit 2024
  kein Passwort mehr an; `flugrouten setup` weist bei der Auswahl darauf hin. Eine Anmeldung über
  die Microsoft-Anmeldeseite folgt später.
- **Schwarm-Seite:** Sind Flugrouten eingerichtet, die Wache aber aus, steht dort, dass die
  Wächterbienen dann nicht von selbst erinnern. Der Knopf im Kalender schickt sie von Hand los.
- **Die „Kalender-Flugroute“ ist entfernt.** Sie war eine Frage im Assistenten und ein Schildchen
  in der Werkstatt ohne Wirkung. Die abonnierbare `.honig/kalender.ics` gibt es unverändert.
- Umgebungsvariablen heißen `POLLYSORT_DISCORD_TOKEN` und `POLLYSORT_EMAIL_PASSWORD`; die Altnamen
  `BEEHIVE_…` gelten weiter. Discord: Nachrichten über 2000 Zeichen werden gekürzt, ein
  „429 Too Many Requests“ wird als solches gemeldet.

### Modelle aktualisieren sich selbst
- **Nach einem PollySort-Update sortiert BeeNara ohne Zutun weiter.** Jede PollySort-Version ist an
  genau eine geprüfte Modellversion gebunden. Bisher sortierte ein schon geladenes, älteres BeeNara
  nach dem Update gar nicht mehr mit, bis man in der Werkstatt von Hand neu lud. Jetzt holt die App
  die passende Version beim Start im Hintergrund: nur für Modelle, die schon da sind (Big also nur,
  wenn Big geladen ist), über denselben Download wie „Herunterladen“ (fester Commit, Prüfsummen,
  Fortsetzen, Tausch erst am Ende), mit Fortschritt in der Werkstatt und Meldung im Protokoll.
  Pakete installiert das Update nicht; fehlt eine Laufzeit, sagt das der Stand wie bisher.
- **Neuere Modelle werden gemeldet, nicht geladen.** Einmal am Tag fragt die App Hugging Face nach
  den Versions-Tags der geladenen Modelle (ohne Dokumentdaten). Gibt es einen neueren als den, den
  dieses PollySort kennt, steht ein Hinweis in Werkstatt und `beenara`; ungeprüfte Modelle sortieren
  nie.
- **Schalter:** Werkstatt → BeeNara → „Automatisch aktualisieren“ (Standard: an), in der Konsole
  `beenara autoupdate an|aus`, Skript-CLI `pollysort-cli beenara autoupdate on|off`.
- Startet jemand „Herunterladen“, während das Update denselben Ordner lädt, meldet PollySort das,
  statt zwei Downloads in dieselben Dateien schreiben zu lassen.

### BeeNara v0.4 und BeeNara Big v0.4
- **Neue Modellversionen** (Hugging Face, Tag `v0.4`): PollySort lädt BeeNara aus
  `Kwokou/BeeNara@d381371` und BeeNara Big aus `Kwokou/BeeNara-Big@575cd42`. Wer v0.3 geladen hat,
  bekommt die neue Version beim nächsten Start der App automatisch (siehe oben).
- **BeeNara (3–9 Ordner):** Auf ungesehenen Ordnerbäumen und Namen trifft es 91,5 % (v0.3: 85,5 %)
  und sortiert 59 % der Aufgaben selbst ein, davon 0,3 % falsch (v0.3: 21,5 % und 2,5 %, also über
  der 1-%-Grenze). Im eigenen Test mit 70 Dokumenten landen bei fehlendem Ordner *versicherung*
  vier Versicherungsscheine selbstständig in *vertraege*; mit Ordnerbeschreibungen keiner.
- **BeeNara Big sortiert bei 3–9 Ordnern selbst ein**, wenn es sicher genug ist (57 %, davon
  0,9 % falsch). Bei größeren Bäumen bleibt jede Antwort ein Vorschlag mit Rückfrage. Relevant in
  der Modellwahl „Nur BeeNara Big“; automatisch sortiert bei 3–9 Ordnern weiter das kleine BeeNara.
- **Risiko-Schwellen je Listengröße aus der Kalibrierdatei:** Beide Laufzeiten lesen die Buckets
  jetzt aus der Kalibrierung (v0.4 fasst große Bäume zu „200+“ zusammen); ältere Kalibrierungen
  ohne Buckets verhalten sich wie bisher.

### Ollama-Modelle per Knopfdruck
- **Werkstatt → Ollama (Modus Lokal):** Der Modus Lokal braucht zwei Ollama-Modelle, das
  **Sprachmodell** `qwen3.5:9b` (ca. 6,6 GB), das Dokumente liest und den Ordner wählt, und das
  **Gedächtnis-Modell (RAG)** `nomic-embed-text-v2-moe` (ca. 1 GB), mit dem das Gedächtnis ähnliche
  Dokumente wiedererkennt. Fehlte das Sprachmodell, ging der Modus Lokal gar nicht; fehlte das
  Gedächtnis-Modell, lernte PollySort still nichts dazu. Der Rat war `ollama pull …` im Terminal.
  Jetzt hat jedes Modell in der Karte seinen Stand und einen eigenen Knopf mit Größe. PollySort holt
  es selbst über Ollama, mit demselben Ablauf wie der BeeNara-Download: Fortschritt in MB,
  Meldungen im Protokoll, Fehler werden gemeldet statt geworfen. Den Stand lädt die Seite nach,
  damit die Werkstatt ohne laufendes Ollama nicht hängt.
- **Konsole:** `ollama` zeigt den Stand beider Modelle, `ollama laden` (`ollama pull`) lädt, was
  fehlt, `ollama laden sprache|gedaechtnis` (`pull language|memory`, auch `rag`) das eine Modell.
  Mit Modellnamen lädt es ein anderes, z. B. `ollama pull qwen3.5:9b` — so klappt der Rat von
  `doctor` auch direkt in der PollySort-Konsole. Skript-CLI: `pollysort-cli ollama [status|pull]
  [language|memory|<modell>]` (Exit 0 = beide Modelle da bzw. Download fertig).
- `doctor` nennt bei fehlenden Modellen zusätzlich die Werkstatt.

### Gedächtnis — Herkunft je Eintrag
- **Zwei Vermutungen sortieren kein drittes Dokument mehr ein.** Das Gedächtnis merkt sich jedes
  analysierte Dokument mit Label, auch Rückfragen und jeden Vorschlag von BeeNara Big. Bisher
  zählten diese Einträge wie bestätigte: Bekamen zwei ähnliche Dokumente denselben falschen,
  unsicheren Vorschlag, sortierte das Gedächtnis ein drittes ohne Rückfrage ein (Test:
  `tests/test_gedaechtnis_herkunft.py`). Im vollen Analyse-Weg reichte schon eine Rückfrage, um
  die Konfidenz des nächsten Dokuments über die Schwelle zu heben.
- Jeder Eintrag trägt jetzt seine **Herkunft**: `bestaetigt` (Rückfrage beantwortet,
  `zuordnen`, Umsortieren nach `analysiere`, Saat aus dem Vorwärmen), `sicher` (automatisch über
  der Schwelle) oder `unsicher` (Rückfrage). Selbst entscheiden (Stufe A), als Beispiel für die
  Mindestzahl zählen und im Assigner die Konfidenz heben oder ein fehlendes Label ersetzen dürfen
  nur bestätigte und sichere Einträge. Unsichere wirken weiter als **Gegenstimme**: Liegt ein
  unsicherer Eintrag einer anderen Kategorie näher, fragt PollySort nach wie bisher.
- Wird ein unsicherer Eintrag später bestätigt oder automatisch sicher einsortiert, steigt seine
  Herkunft; herabgestuft wird sie nie, solange die Kategorie bleibt. `gedaechtnis neu` behält sie.
- **Bestehende Gedächtnisse** werden beim ersten Start einmal eingestuft, aus Katalog und
  Korrekturen: einsortiert → sicher, Rückfrage → unsicher, korrigiert → bestätigt, im Index-Modus
  nach Konfidenz und Schwelle. Nennt der Katalog inzwischen eine andere Kategorie (von Hand
  verschoben), gilt das alte Label als unsicher; Saat ohne Katalog-Eintrag als bestätigt.
- **Von Hand verschieben korrigiert jetzt auch das Gedächtnis.** Zieht man eine Datei im
  Dateimanager selbst von Wabe A nach B, setzte `scan` bisher nur den Katalog auf B und schrieb
  eine Korrektur. Im Gedächtnis hieß der Eintrag weiter A: Er stützte A für ähnliche Dokumente
  und stand als Gegenstimme gegen B. Jetzt heißt er B und gilt als bestätigt. Der Scan bettet
  dafür nichts neu ein und bleibt kostenfrei: Der Vektor bleibt stehen, nur Label und Herkunft
  ändern sich; hat die Datei keinen, passiert nichts. Ziehen & Ablegen im Flugbrett, `zuordnen`
  und Rückfragen liefen schon über die Korrektur mit neuem Vektor und bleiben, wie sie sind.
- **Eine Rückfrage von Hand in die vorgeschlagene Wabe ziehen beantwortet sie.** Bisher passierte
  dabei nichts: Die Datei blieb eine Rückfrage, und das Gedächtnis hielt ihren Eintrag weiter für
  unsicher. Jetzt zählt das wie eine beantwortete Rückfrage: einsortiert (Quelle `manuell`), im
  Gedächtnis bestätigt, und in `korrekturen.jsonl` eine Bestätigung (alte = neue Kategorie) samt
  Feldmessung, welche Stufe richtig vorgeschlagen hatte. Dasselbe gilt im Index-Modus, wo jede
  Kategorie nur ein Vorschlag ist. Schon einsortierte Dateien bleiben unberührt, auch wenn sie
  innerhalb ihrer Wabe den Ort wechseln. Der Scan bettet weiter nichts neu ein.

### Feldmessung — welche Stufe lag daneben?
- **Jede Korrektur hält fest, wer vorher entschieden hatte** und wie sicher: `quelle_vorher`
  (`gedaechtnis`, `beenara`, `beenara-big`, `nummer`, `label`, `zweitmeinung`, `keine`, oder eine
  frühere Korrektur), `konfidenz_vorher` und `status_vorher` in `korrekturen.jsonl`.
  `status_vorher: assigned` heißt: Die Datei war schon automatisch einsortiert, ein echter Fehler
  dieser Stufe. So zeigt die Beta, ob BeeNaras „höchstens 1 % falsch" auch draußen hält. Es wird
  nur gemessen; nichts regelt sich danach von selbst nach.
- Dafür steht im Katalog jetzt bei jeder Datei, wer ihre Kategorie gesetzt hat (Spalte `quelle`,
  wird beim ersten Start nachgerüstet; ältere Einträge bleiben ohne). In der Lauf-Zusammenfassung
  zählen BeeNara und BeeNara Big weiter gemeinsam als „BeeNara".
- Ältere Zeilen in `korrekturen.jsonl` bleiben gültig; Wachstafel und Few-Shots lesen sie wie
  bisher.

## [0.4.0b2] — 2026-10-18 — öffentlicher Start

### Dokumentation — README für den öffentlichen Start
- **Neue Kopfzeile:** Logo in der Pixel-Schrift des Flugbretts, Badges (CI, Lizenz, Python, Beta,
  BeeNara-Modelle). Feature- und Extras-Tabellen tragen jetzt die Pixel-Icons der App statt
  Emojis; Hinweise sind GitHub-Hinweisboxen.
- **BeeNara-Abschnitt neu:** v0.3 mit Risiko-Regel und den Zahlen aus der Modellkarte, dazu
  BeeNara Big (Vorschau), die Modellwahl und was Big braucht. Befehle, Extras, Fehlerhilfe, Ablage
  und FAQ ergänzt.
- **Bilder neu:** Screenshots mit Pixel-Icons und mit BeeNara Big in der Werkstatt;
  `tools/readme_bilder.py` bindet ein geladenes Big per Hardlink ein und fotografiert hohe Karten
  vollständig. Neu: `tools/readme_grafiken.py` zeichnet Logo und Icons aus `pixel.js` als SVG.
- **Finanzierung:** Die README beschreibt jetzt PollySort Server (Arbeitstitel, eigenes Repo,
  source-available, intern frei) statt des früheren Web-Cockpits.
- **Realistischere Demo-Dokumente** für die Screenshots: Rechnungen, Verträge, Policen, Bescheid,
  Gehaltsabrechnungen und Kontoauszüge mit Briefkopf, Positionen und Fußzeile wie im Alltag
  (alles erfunden). BeeNara v0.3 sortiert davon 9 von 14 richtig ein und fragt bei 5 nach, zwei
  davon passen bewusst in keinen Ordner.

### BeeNara v0.3
- **Neues Modell:** PollySort lädt jetzt BeeNara v0.3 (Hub-Commit `8597874`, Tag `v0.3`). Auf
  einem neuen Testsatz mit unbekannten Ordnerbäumen und Namen trifft es 84–85 % statt 69 %, auf
  dem alten v0.2-Benchmark 95,9 % statt 94,1 %. Wer v0.2 schon geladen hat, bekommt mit
  `beenara laden` nur die geänderten Dateien.
- **Selbst einsortiert wird nur noch über der Risiko-Schwelle:** höchstens 1 % der automatischen
  Entscheidungen falsch (Learn-then-Test, δ = 0,1, kalibriert für 3–9 Ordner). Im unabhängigen
  Test mit 70 Dokumenten: Fehlt der richtige Ordner, wurden 0 statt 4 Dokumente falsch
  einsortiert; dafür fragt PollySort 7–15 Punkte öfter nach.
- **Anfang und Ende des Dokuments:** BeeNara bekommt bei langen Dokumenten jetzt Anfang und
  Ende statt nur den Anfang, wie im Training von v0.3 (Summe, Unterschrift, Grußformel).
- **Zu alte Laufzeit wird erkannt:** `beenara laden` prüft jetzt auch die Versionen, nicht nur ob
  die Pakete da sind. Unter Windows zog `markitdown` magika 0.6.3 und hielt damit onnxruntime auf
  1.20.1; BeeNara v0.3 ließ sich so nicht öffnen und galt trotzdem als bereit. Das Extra `extract`
  begrenzt magika unter Windows deshalb auf < 0.6.3.
- **BeeNara Big (Vorschau):** das große Modell für ganze Ordnerbäume (3 bis etwa 300 Ordner,
  [Kwokou/BeeNara-Big](https://huggingface.co/Kwokou/BeeNara-Big)). `beenara big laden` bzw. der
  Knopf in der Werkstatt prüft zuerst die Grafikkarte (NVIDIA ab 8 GB; `POLLYSORT_BEENARA_BIG_CPU=1`
  erzwingt die CPU), lädt dann LoRA und Kopf (~164 MB) und das Basismodell Qwen3.5-2B-Base
  (~4,6 GB), je aus einem festen Commit mit Prüfsumme, und installiert torch passend zum
  Grafiktreiber — eine schon installierte CPU-Fassung von torch wird dabei gegen die CUDA-Fassung
  getauscht. Big macht in v0.3 nur Vorschläge: Sein Favorit wird immer eine Rückfrage.
- **Modellwahl, wenn beide da sind** (`beenara modell auto|klein|big`, Schalter in der Werkstatt):
  Automatisch nimmt BeeNara bei 3–9 Ordnern und Big bei mehr. Ohne Big ändert sich nichts.
  Der Schalter steht schon vor dem Download in der Werkstatt; Konsole und `pollysort-cli`
  zeigen, ob Big auf der Grafikkarte oder der CPU rechnet.

### Dokumentation — README für die Beta
- **Screenshots:** Vorschau als Titelbild, dazu Zuhause, Rückfragen, Waben und die BeeNara-Karte —
  jeweils hell und dunkel; GitHub zeigt das passende Bild zum eigenen Thema (`docs/bilder/`).
- **`tools/readme_bilder.py`** erzeugt sie neu: Demo-Projekt mit erfundenen englischen Dokumenten
  in einem temporären `POLLYSORT_HOME`, Aufnahme mit Edge/Chrome über Playwright. Echte Pfade
  werden vor jedem Bild durch Demo-Pfade ersetzt; steht der eigene Benutzername noch auf der
  Seite, bricht das Skript ab, statt ein Bild zu speichern.
- **Installationsanleitung neu:** Schnellstart in vier Schritten (Python → ZIP oder `git clone` →
  Installer → Desktop-Symbol), Python je Betriebssystem, was der Installer genau tut, welche
  Befehle es danach gibt, optionale Zusätze (BeeNara, Ollama, OpenRouter), Aktualisieren,
  Extras-Tabelle, Fehlerbehebung (Befehl nicht gefunden, Store-Platzhalter, Ausführungsrichtlinie,
  gesperrte ZIP-Dateien, App im Browser-Tab, abgebrochener Download).
- Richtiggestellt: Verweise auf `TODO.md` und den Projektbrief entfernt (beide liegen nicht im
  Repository); der Sprachhinweis nennt jetzt genau, was noch deutsch ist (Installer,
  Teile von `pollysort-cli`); die Roadmap führt das inzwischen veröffentlichte BeeNara nicht
  mehr als Forschungsvorhaben. BeeNara-Abschnitt: Tempo und der Hinweis, dass Sammelordner wie
  „Letters" oder „Correspondence" nicht erkannt werden (gemessen: „keiner passt" bei beiden
  Briefen der Demo, mit 0,97–0,98).

### Schneller — Sortieren mit BeeNara etwa doppelt so schnell
- Gemessen über den Dienst des Flugbretts, 70 Testdokumente, Laptop auf Akku, abwechselnd in
  vier Runden: **vorher 734–860 ms je Datei (Median 752), jetzt 350–476 ms (Median 353)**.
  Die Entscheidungen bleiben gleich: Stufe-0 mit 6 Threads 420/420 wie die PyTorch-Referenz.
- **BeeNara rechnet mit 6 statt 4 Threads** (Core Ultra 7 255H: 4 → 481 ms, 6 → 368 ms,
  8 → 380 ms mit mehr Streuung, 16 → 861 ms). Höchstens 6, nie mehr als Kerne da sind;
  `POLLYSORT_BEENARA_THREADS` überschreibt.
- **Das Gedächtnis wird einmal je Lauf geladen** statt für jede Datei aus SQLite und JSON; was
  der Lauf lernt, wird nachgetragen. Jede andere Änderung (Korrektur, Papierkorb, Umbenennen,
  Neuaufbau) erhöht `HiveMind.version` und lädt neu. Mit numpy rechnet der Vergleich als
  Matrix-Produkt. Das hilft auch dem Modus Lokal.
- **Jede Datei wird je Analyse nur einmal gelesen** (`extractor.einmal_lesen`) — vorher lasen
  Heuristik und BeeNara sie im Sparmodus nacheinander.
- Flugbrett: Während einer langen Aktion sind die Knöpfe ihrer Karte gesperrt — „Herunterladen"
  lässt sich während des Downloads nicht noch einmal anklicken.

### Hinzugefügt — BeeNara im Flugbrett
- **Werkstatt:** BeeNara-Karte mit demselben Stand wie `beenara` in der Konsole; herunterladen
  (mit Fortschritt in MB, Laufzeit wird mitinstalliert), an/aus, entfernen mit Bestätigung.
- **Assistent:** Im Schritt „Modus" ein Haken „BeeNara mit herunterladen" (Vorauswahl: aus).
  Bisher sah, wer über die App einstieg, die BeeNara-Frage nie.
- **Flugloch:** „Entschieden: 5 von BeeNara" statt „{teile}"; im Plan steht je Datei, wer
  entschieden hat. Die Modus-Auswahl sagt „mit BeeNara", wenn es mitsortiert.
- Kern: `beenara.bericht()` und `pipeline.quellen_text()` — je eine Quelle für Konsole, CLI und
  Flugbrett. `WebKonsole.progress(transfer=True)`, gedrosselt auf ein Ereignis je Prozent.
  Beim ersten Lauf meldet PollySort „BeeNara wird geladen …".
- Wächter-Tests: Jeder Aufruf der Seite hat einen Endpunkt (und umgekehrt), jeder Text bekommt
  alle seine Platzhalter.

### Hinzugefügt — das Flugbrett: PollySort im Browser
- **`pollysort-web`** (oder `oberflaeche` / `web` in der Konsole) startet eine lokale
  Browser-Oberfläche auf demselben Kern: Zuhause, Flugloch (Vorschau → Anwenden mit Live-
  Fortschritt), Rückfragen (Tasten 1–9 · ⏎ · s · v wie in der Konsole), Waben (Umsortieren per
  Auswahl oder Ziehen), Schwarm & Kalender, Wachstafel & Gedächtnis, Quarantäne, Werkstatt und
  ein Einrichtungs-Assistent, der auch den Erststart übernimmt.
- **Retro-Pixel, aber ruhig:** eigene 5×7-Pixel-Schrift und Pixel-Sprites (selbst gezeichnet,
  ohne Fremd-Schrift oder Downloads), Farb-Semantik aus der Konsole, Kontraste nach WCAG AA,
  Hell/Dunkel/Automatik. Stil-Tafel unter `/musterbuch.html`.
- **Gamification in Maßen:** Stufen und Abzeichen ausschließlich aus `spiel.py`; Animationen
  nur dort, wo auch die Konsole reagiert, und abschaltbar (Voll · Dezent · Aus). Der
  **Arbeitsmodus** stellt mit einem Klick auf dezent, blendet Fortschritt aus und setzt den
  Klartext vor die Bienen-Begriffe.
- **Keine neue Abhängigkeit:** Server aus der Standardbibliothek, nur `127.0.0.1`, Sitzungs-
  Token, Host- und Origin-Prüfung, strenge Content-Security-Policy. Schlüssel und Flugrouten
  zeigt der Browser nur maskiert — eingetragen werden sie weiter in der Konsole.
- Dokumentation für das Team: `docs/flugbrett.md` (Begriffe, Gestaltung, Technik, Testplan).

### Hinzugefügt — PollySort als eigene Anwendung
- **`pollysort-app`** (oder `anwendung` / `app` in der Konsole): das Flugbrett im eigenen
  Programmfenster statt im Browser-Tab. Natives Fenster über das optionale Extra **`[app]`**
  (pywebview), sonst ein randloses Edge-/Chrome-App-Fenster, notfalls der Browser.
  **Fenster zu = PollySort beendet** (Server und Wache fahren herunter).
- Unter Windows ein **GUI-Programm ohne Konsolenfenster** mit eigenem Symbol und eigener
  App-Kennung in der Taskleiste; Diagnose in `~/.pollysort/app.log`, Startfehler als
  Meldungsfenster.
- **Installer legen Starter an:** Startmenü + Desktop (Windows, auch aus Git-Bash), Eintrag im
  Anwendungsmenü (Linux), `~/Applications/PollySort.app` (macOS) — abschaltbar mit
  `--no-shortcut` / `-NoShortcut`. Die Deinstaller entfernen nur, was erkennbar von PollySort
  stammt (Verknüpfung, Symbol, Fensterprofil).
- **App-Symbol** aus der Pixel-Biene (`.ico`, `.png`, `.icns`), reproduzierbar mit
  `python tools/app_icon.py`.
- Der Ereignisstrom bemerkt geschlossene Fenster jetzt binnen Sekunden statt erst beim nächsten
  Lebenszeichen.

### Geändert
- `CycleSummary.plan` hält je Datei fest, was ein Lauf getan hat bzw. tun würde (nur
  Metadaten) — Grundlage der Liste „Datei → Wabe" im Browser.
- Fortschritt buchen ist jetzt eine gemeinsame Funktion (`spiel.buchen`) für Konsole und Browser.
- Beantwortete **Rückfragen zählen als beigebrachte Korrektur** (Abzeichen „Lehrmeister"),
  genau wie `zuordnen` — jede Antwort trainiert das Gedächtnis.

### Behoben
- **„Weise Königin" war unerreichbar:** Die Konsole fragte `Wachstafel.rules()` ab, die
  Methode heißt `regeln()`; der Fehler wurde still geschluckt und die Zahl der gelernten Regeln
  kam nie im Fortschritt an.
### Neu — BeeNara von Hugging Face laden
- **`beenara laden` / `beenara pull`** holt das lokale Entscheider-Modell
  [Kwokou/BeeNara](https://huggingface.co/Kwokou/BeeNara) (ONNX + Tokenizer, ca. 370 MB) nach
  `~/.pollysort/modelle/BeeNara/`. Alle Dateien stammen aus einem Commit; jede wird gegen die
  Prüfsumme des Hubs geprüft, bevor sie ihren Namen bekommt. Ein abgebrochener Download setzt
  an derselben Stelle fort, ein Update lädt nur geänderte Dateien. `beenara.py` aus dem Repo
  wird bewusst nicht geladen. Ohne neue Abhängigkeit (httpx statt `huggingface_hub`).
- **Erststart fragt nach** (neuer Schritt 4/5). Enter heißt „später" — 370 MB laufen nie
  durch bloßes Durchklicken.
- `beenara` zeigt den Stand, `beenara entfernen` löscht das Modell nach Rückfrage;
  `pollysort-cli beenara [status|pull]` für Skripte; `doctor` meldet Version und Größe.

### Neu — BeeNara entscheidet beim Sortieren mit
- **Sparmodus:** BeeNara wählt den Ordner statt der Heuristik (Titel und Zusammenfassung
  bleiben heuristisch). **Lokal:** nach dem Gedächtnis, statt des KI-Kurzentscheids — das 9B
  wird für die Wahl nicht mehr gebraucht. **Cloud:** unverändert.
- Sortiert wird nur, wenn BeeNaras konforme Vorhersagemenge genau einen Ordner enthält
  (kalibriert ≥ 0,97). „Keiner passt" und Unsicherheit werden Rückfragen, mit BeeNaras
  Favorit als Vorschlag; kein zweites Modell rät nach. Eine gelernte Wachstafel-Regel und ein
  widersprechendes Gedächtnis haben Vorrang. Gilt bei 3–9 Ordnern (so trainiert und
  kalibriert), sonst der bisherige Weg.
- Gemessen auf den 70 Testdokumenten (57 verschiedene): Sparmodus 57 von 57 richtig statt 55;
  fehlen die Ordner Versicherung und Steuer, sortiert BeeNara 4 Dokumente falsch statt 8 und
  fragt bei den Steuerbescheiden nach. Die 4 sind Versicherungspolicen unter „Verträge" — die
  bekannte Schwäche bei Ordnern ohne Beschreibung.
- **Laufzeit:** neues Extra `[beenara]` (`onnxruntime`, `tokenizers`, `numpy`); `beenara laden`
  installiert es in die Umgebung, in der PollySort läuft (pip, sonst `uv pip`). Die
  Laufzeit liegt als Kopie im Paket (`beenara_laufzeit.py`), Code vom Hub wird nie geladen.
- **Fester Modell-Commit** (`beenara.REVISION`, v0.2): Ein neues BeeNara kommt mit einem
  PollySort-Update, nie still über `main`. Liegt eine andere Version da, sortiert BeeNara
  nicht mit, bis `beenara laden` die passende geholt hat.
- `beenara an` / `beenara aus` schaltet es ab, ohne es zu löschen. `beenara` sagt, ob es
  mitsortiert und warum nicht (aus, nicht geladen, Version, Laufzeit, Cloud, Ordnerzahl).
- Ein Ausfall beim Rechnen wird einmal gemeldet; der Rest des Laufs entscheidet ohne BeeNara.
- Lauf-Zusammenfassung nennt nur die Quellen, die vorkamen („2 aus dem Gedächtnis · 5 von
  BeeNara"), im Sparmodus „per Heuristik" statt „per Vollanalyse".
- Tests: Kein Test sieht mehr ein echtes BeeNara auf dem Rechner (eigene `POLLYSORT_HOME` je
  Test). Live-Test mit dem echten Modell über `BEENARA_MODELL=<ordner>`.

### Geändert — alle offenen Punkte aus TEIL 3 der TODO
- **Vollständig zweisprachig:** alle 155 Befehlsmeldungen der Konsole und die Ausgaben von
  Rückfragen, Daemon, Wächter-/Baubienen, Scan und Empfehlungen laufen über `i18n.t()`. Ein
  Test verhindert, dass neue feste Texte dazukommen. Offen bleiben nur die Hilfetexte der
  Skript-CLI.
- **Unterordner nach dem echten Dokumentdatum:** beschriftetes Datum („Rechnungsdatum:",
  „Kontoauszug vom 3. März 2026") schlägt Dateiname und erstes Datum; Fristen und Zeiträume
  („zahlbar bis", „Leistungszeitraum") zählen nicht mehr. Vorher landete eine Rechnung im Monat
  ihrer Zahlungsfrist.
- **`doctor` meldet die GPU-Belegung** (warnt, wenn das Modell teilweise auf der CPU läuft) und
  die Ollama-Version.
- **Neu: `analysiere <id>` / `reanalyze <id>`** — einen Altfall neu analysieren; fragt, bevor
  umsortiert wird, und lernt dann daraus.
- **`kalender` schreibt die abonnierbare `.ics` jedes Mal neu** — auch wenn alles erledigt ist.

### Behoben
- **Konsolidierung wählte den engeren Namen:** 4× „arbeitsvertraege" + 3× „vertraege" wurden
  ein Ordner „Arbeitsvertraege" — samt Mietverträgen. Jetzt gewinnt der Name, der alle deckt.
- Wächterbienen: „ist 3 Tag(e) überfällig fällig" → zwei saubere Sätze.
- Empfehlungen verwiesen auf nicht existierende Befehle und trugen noch „Beebliothek".
- Der Sweep-Bericht nannte „LLM-Calls · ~0,0000 €" auch im Sparmodus.

### Geändert — die Modi heißen jetzt Sparmodus · Lokal · Cloud
- **Sparmodus** (bisher „offline"): reine Heuristik — sofort, kostenlos, läuft auf jedem
  Rechner. **Lokal** (bisher „ollama"): KI auf dem eigenen Rechner. **Cloud** (bisher
  „online"/„openrouter"): KI über eine API. Der alte Name „offline" war irreführend — ein
  lokales Sprachmodell arbeitet genauso offline.
- Nur die sichtbaren Namen ändern sich: In `hive.toml` und der Config stehen weiter
  `offline`/`ollama`/`openrouter`, bestehende Projekte laufen ohne Umbau. `modus`/`mode`
  versteht die neuen Wörter (`spar`, `lokal`, `cloud`, auch `low`, `local`, `api`) **und** die
  alten; die CLI kennt `--spar` neben `--offline`.
- Angepasst: Erststart, Projekt-Einrichtung, `modus`, Kopfzeile, `home`/`status`, `doctor`,
  Sortierlauf-Meldungen, README. Die Meldungen des `modus`-Befehls sind jetzt zweisprachig.
- README bereinigt: eine sinnlose FAQ aus der automatischen Umbenennung („Why is the command
  `pollysort` and not `pollysort`?") und zwei überholte Roadmap-Punkte (Lizenz-Aktivierung —
  widerspricht Open Core; Release-Workflow — erledigt) entfernt.

### Geändert — der Ollama-Modus entscheidet dreistufig (Plan §8.3, gemessen §8.13)
- **Gedächtnis → Nummer → Rückfrage** (`entscheidung.py`). Das Gedächtnis entscheidet allein,
  wenn das ähnlichste bekannte Dokument ≥ 0,75 ähnlich ist, 0,05 vor der nächsten Kategorie
  liegt und die Kategorie schon zwei Beispiele hat — die Schwellen sind gemessen: Fehlte eine
  Kategorie ganz, kam kein fremdes Dokument über 0,67. Sonst wählt das Modell die Kategorie
  mit **einem** Token; die Konfidenz kommt aus den Logprobs (nicht aus dem gezogenen Token —
  `presence_penalty` bestraft Ziffern, die im Prompt stehen).
- **Gemessen, echter Sortierlauf, 70 Testdokumente, `qwen3.5:9b`:** GPU 0,21 s statt 22,2 s
  je Dokument, **nur CPU 4,0 s statt 48,7 s**; 56 von 57 eindeutigen Dokumenten richtig, keine
  Rückfrage. 30 davon entschied das Gedächtnis ohne KI-Aufruf.
- **Nacherfassung** (`nacherfassung.py`, Befehl `nacherfassen [an|aus|jetzt]` / `enrich`):
  Titel und Zusammenfassung entstehen erst heuristisch und werden nach dem Sortieren von der
  KI verfeinert — die Kategorie bleibt dabei unangetastet. Strg-C überspringt, der nächste Lauf
  macht weiter. Beim automatischen Sortieren (Projekt öffnen, `wache`) läuft sie nicht.
- **Das Gedächtnis bettet im Ollama-Modus den Dokument-Anfang ein** statt der
  KI-Zusammenfassung — nur so kann es vor der KI entscheiden. Saat, Einträge, Korrekturen und
  `gedaechtnis neu` nutzen dieselbe Textbasis (`extractor.gedaechtnis_text`). Bestehende
  Gedächtnisse werden erkannt und bleiben aus den Entscheidungen heraus, bis `gedaechtnis neu`
  sie einmal umbaut (lokal, kostenlos).
- Geprüft und **verworfen**: ein Hinweis „nach Dokumenttyp, nicht Absender" im Prompt. Er
  behob einen Fehlgriff, senkte aber die Erkennung von „passt nichts" beim 9B von 44 auf 26 %.

### Behoben — der lokale Modus war unnötig langsam
- **Jede Anfrage an Ollama kostete unter Windows ~2,4 s Verbindungsaufbau:** `localhost` löst
  zuerst auf `::1` auf, Ollama lauscht nur auf IPv4, und für jede Anfrage wurde eine neue
  Verbindung geöffnet. Jetzt hält jeder Client **eine** Verbindung, Standard-Endpunkt ist
  `127.0.0.1`.
- **Ollama 0.34 lädt Modelle mit 65 536 Tokens Kontext** — das 9B passte nicht mehr in 8 GB
  VRAM und lief zu 42 % auf der CPU (22 s statt 12–16 s je Dokument). Der Ollama-Client nutzt
  jetzt die native API mit `num_ctx 4096` (100 % GPU, 6,0 s je voller Analyse) und
  `temperature 0`; der Dokumenttext wird passend gekappt, damit Ollama nicht die Anweisungen
  am Prompt-Anfang abschneidet.
- **Das Gedächtnis führt das Modell je Vektor.** Vorher gab es nur einen Wert für alle — der
  erste neue Vektor überschrieb ihn, und ab da galt ein Altbestand aus einem anderen Modell
  als passend. Alte Datenbanken werden beim Öffnen nachgerüstet.
- **Kein Test geht mehr ins Netz** (`tests/conftest.py`). Beim Umstellen auf die gehaltene
  Verbindung zeigte sich, dass drei Tests noch `httpx.post` patchten und ihre
  Platzhalter-Schlüssel tatsächlich an OpenRouter schickten.

### Hinzugefügt — Zweitmeinung, Modell-Prüfung, Tippfehler-Vorschläge (2026-09-10)
- **Zweitmeinung der Heuristik** (`assigner.py`): Rastet das Modell-Label auf keine
  Projekt-Kategorie ein (das Modell antwortet etwa „gehaltsabrechnung" für eine
  Reisekostenabrechnung), schaut die Offline-Heuristik auf die Zusammenfassung, die das
  Modell selbst geschrieben hat. Steht dort ein spezifischer Fachbegriff, wird einsortiert
  statt nachgefragt. Greift **nur** bei einem unbrauchbaren Label, nie gegen eine
  Entscheidung des Modells — und wird in Konsole und Journal als Quelle ausgewiesen.
- **`doctor` prüft im Ollama-Modus, ob Analyse- und Embedding-Modell gezogen sind.** Fehlt
  das Embedding-Modell, sortiert PollySort zwar, aber das Gedächtnis lernt still nichts
  dazu — jeder Lauf bleibt ein Kaltstart. Jetzt steht der passende `ollama pull`-Befehl
  in der Ausgabe; fehlt das Analyse-Modell, ist es ein `fail`.
- **Tippfehler-Vorschläge:** „sortire" → „Meintest du 'sortiere' / 'sort'?" — deutsche wie
  englische Namen zählen.
- Aliase, die das README schon versprach, die es aber nicht gab: `swarm`, `charter` (für
  `wabenbau`), `find`, `calendar notify`.

### Geändert — der Alltagspfad spricht die gewählte Sprache
- `hilfe`/`help` ist datengetrieben und zeigt in Englisch die englischen Befehlsnamen
  (`sort  (s)` statt `sortiere  (s)`), inklusive `{year}/{month}`. Ein Test stellt sicher,
  dass jeder in der Hilfe genannte Name auch ein echter Befehl ist.
- Projekt öffnen, Kopfzeile/Prompt, `home`, `status`, `doctor` (REPL **und** CLI) sind
  zweisprachig.
- README: `~/.beehive/` → `~/.pollysort/`, `BEEHIVE_HOME` → `POLLYSORT_HOME` — der Text war
  seit dem Paket-Rename veraltet.

### Hinzugefügt — Release-Workflow und CLA
- **`.github/workflows/release.yml`**: Tag → bauen → auf allen drei Betriebssystemen aus dem
  **Wheel** installieren und starten → GitHub-Release. Bewusst dreistufig: Ein Wheel, das
  sich nicht installieren lässt, darf nie auf PyPI landen — dort ist eine Version nicht
  ersetzbar, nur zurückziehbar. Eine Sperre bricht ab, wenn Tag und `pyproject`-Version
  auseinanderlaufen. Der PyPI-Schritt bleibt **inaktiv**, bis dort ein Trusted Publisher
  eingerichtet und `PUBLISH_TO_PYPI=true` gesetzt ist.
- **`CLA.md` + `.github/workflows/cla.yml`** (Entwurf, juristisch noch ungeprüft, Workflow
  inaktiv bis `REQUIRE_CLA=true`). Ohne CLA bleiben die Rechte an einem Beitrag bei der
  beitragenden Person — Akinara dürfte ihn dann nicht ins kommerzielle Cockpit übernehmen,
  und rückwirkend einholen lässt sich das praktisch nie.

### Geändert — der Sortierlauf spricht jetzt die gewählte Sprache
- Damit ist der Weg **durchgängig** zweisprachig: Erststart, Projekt-Einrichtung,
  Struktur-Vorschlag, Sortierlauf, Abschluss, Abzeichen, Verabschiedung. Vorher wählte man
  Englisch, richtete auf Englisch ein — und der erste Sortierlauf antwortete auf Deutsch.
- Auch der Unterordner-Vorschlag: `{year}/{month}` statt `{jahr}/{monat}`. Beide
  Schreibweisen löst `resolve_subpath` identisch auf, gespeicherte Muster funktionieren
  also unverändert weiter.
- `dubletten` versteht jetzt auch `cleanup`/`clean`/`tidy` — sonst hätte die englische
  Meldung auf ein Wort verwiesen, das der Befehl gar nicht kennt.
- Der Projekt-Journaleintrag (`journal.md`) bleibt bewusst deutsch: Eine über die Zeit
  gemischtsprachige Logdatei wäre schlechter lesbar als eine durchgängig deutsche.

### Behoben — das erste Dokument einer neuen Sorte landete in der Rückfrage
- **`vorwaermen.py`** (neu): Der Einrichtungs-Assistent schaut sich die Dokumente an und
  leitet daraus die Kategorien ab — dieses Wissen wurde danach **weggeworfen**. Jetzt legt
  er von **jeder** akzeptierten Kategorie bis zu zwei Vertreter ins Gedächtnis, bevor der
  erste Sortierlauf startet.
- **Die Ursache war nicht das leere Gedächtnis, sondern das einseitig gefüllte.** Ist das
  Gedächtnis leer, greift in `assigner.py` der Zweig „kein aussagekräftiges Gedächtnis →
  dem klaren Label vertrauen" (`BASE_KNOWN` = 0,80) und die Datei wird einsortiert. Sind
  aber erst zwei Rechnungen gespeichert, ist „rechnungen" für **jedes** weitere Dokument
  der kNN-Gewinner — und die erste Reisekostenabrechnung bekommt Widerspruch statt
  Bestätigung. Widerspruch wertet der Assigner als Mehrdeutigkeit (`CONFLICT` = 0,55), also
  Rückfrage, obwohl die Kategorie stimmt und der Nutzer sie Sekunden vorher bestätigt hat.
- Zwei Eigenschaften, auf die es dabei ankommt: Die Saat liegt unter **derselben ID**, die
  der echte Eintrag später bekommt (aus dem Inhalts-Hash) — der reale Lauf überschreibt sie,
  statt Dubletten anzulegen. Und gesät wird nur, was per `snap_category` auf eine
  **tatsächlich gewählte** Kategorie passt: Wer den Vorschlag verwirft und eigene Kategorien
  eingibt, bekommt kein Gedächtnis voller Labels, die es gar nicht mehr gibt.
- Der Embedding-Text hat jetzt **eine** Definition (`models._embedding_text`), die Saat und
  Echteintrag teilen — sonst lägen sie in verschiedenen Räumen und die Saat wäre wirkungslos.
- Scheitert eine Einbettung (Provider weg, Embedding-Modell nicht gezogen), wird sie
  übersprungen: Vorwärmen ist eine Verbesserung, kein Muss, und darf die Einrichtung nie
  abbrechen.
- **Gilt auch offline.** Dafür läuft der Struktur-Vorschlag jetzt für **jeden** Provider
  über den Client statt über eine abgekürzte Heuristik. Nur so entstehen vollwertige
  Analysen (Titel, Aufgabe, Summary, Keywords) — aus Label und Stichworten allein gebaute
  Vektoren lägen in einem anderen Textraum als die späteren echten Einträge und wären als
  Nachbarn wertlos. Der `OfflineClient` versteht dafür jetzt `categories=None` als „alle
  Regeln"; eine **leere Liste** bedeutet weiterhin „keine Kategorie erlaubt" und hätte für
  jedes Dokument `_unassigned` geliefert — genau daran scheiterte der erste Anlauf.
- **Gemessen mit `qwen3.5:9b`**, 6 Dokumente in 3 Kategorien: vorher 3 von 6 in der
  Rückfrage (zwei mit 0,55, eines als `_unassigned` mit 0,26), nachher **keine einzige** —
  alle zwischen 0,80 und 0,88. **Offline** dieselben Dokumente: alle 6 einsortiert mit
  0,90–0,93. Im Gedächtnis liegen danach jeweils 6 Vektoren, nicht 11: die Saat wurde von
  den echten Einträgen überschrieben.
- Zwei irreführende Meldungen dabei behoben: Der Vorschlag meldete offline „die KI
  begutachtet Dokumente" und hätte das Ergebnis als „KI-Analyse" ausgewiesen, obwohl offline
  keine KI rechnet.

### Hinzugefügt — Deinstallation
- **`uninstall.sh`, `uninstall.ps1`, `uninstall.bat`** (neu). Standardmäßig wird nur die
  **Anwendung** entfernt: die Befehle `pollysort`/`pollysort-cli` und der PATH-Eintrag des
  Installers — letzterer nur, wenn in dem Ordner nichts anderes mehr liegt (`~/.local/bin`
  gehört uv und pipx gemeinsam, nicht PollySort allein).
- **`--alles`** (PowerShell: `-Alles`) entfernt zusätzlich die globale Ablage
  `~/.pollysort` samt Einstellungen, OpenRouter-Schlüssel, Projektliste, Flugrouten und
  Historie — mit Rückfrage, und die alte `~/.beehive` gleich mit.
- **Nutzerdaten werden unter KEINER Option angefasst**: weder die Projektordner noch die
  versteckten `.honig`-Ordner darin. In `.honig/papierkorb/` liegt die Quarantäne, die noch
  echte Dateien enthalten kann, die aussortiert, aber nie endgültig gelöscht wurden. Der
  Deinstaller listet diese Ordner stattdessen auf. Ein Deinstaller, der ungefragt
  Nutzerdaten mitnimmt, ist Datenverlust mit gutem Gewissen.
- Beide kennen `--dry-run`.

### Behoben — stderr fremder Programme brach die PowerShell-Skripte ab
- Mit `$ErrorActionPreference = 'Stop'` macht PowerShell aus jeder stderr-Zeile eines
  aufgerufenen Programms einen Abbruch. Ein `pip show` für ein nicht installiertes Paket
  schreibt eine Warnung dorthin — und beendete die Deinstallation mitten im Lauf. Alle
  Aufrufe fremder Programme laufen jetzt durch einen Helfer, der stderr einsammelt und nur
  den Exit-Code weiterreicht. Dieselbe Falle steckte auch in `install.ps1`.

### Behoben — Mindestgröße einer Kategorie war absolut statt relativ
- Aufgefallen in einem echten Ollama-Lauf: sechs Dokumente in drei sauber getrennten
  Gruppen zu je zwei wurden zu **einer** Wabe zusammengefaltet, weil eine Kategorie starr
  drei Dokumente brauchte. Bei sechs Dokumenten sind drei Ordner aber genau richtig. Die
  Untergrenze skaliert jetzt mit dem Bestand: nie mehr als ein Viertel, nie weniger als zwei.

### Behoben — erfundene Kosten im lokalen Betrieb
- Der Sortierlauf meldete auch offline und mit Ollama „N KI-Anfragen · ~0.0006 €". Offline
  gibt es gar keine KI-Anfrage, und lokale Inferenz kostet nichts. Jetzt sagt die Zeile, was
  wirklich passiert ist — Vertrauen ist bei einem Werkzeug, das die eigenen Dokumente liest,
  die ganze Währung.

### Hinzugefügt — Klare Regeln gegen Doppelordner
- **`taxonomie.py`** (neu): Bisher wurde jedes Dokument **einzeln** analysiert und die
  Labels nur gezählt — niemand schaute je auf die Gesamtmenge. Dasselbe Bündel Rechnungen
  bekam so mal „rechnungen", mal „finanzen", mal „belege": drei Ordner für einen Stapel.
  Jetzt gibt es eine Konsolidierung mit sieben verbindlichen Regeln, die in **zwei** Ebenen
  wirken: als System-Message für das Modell **und** als deterministische Nachkontrolle im
  Code. Ein Sprachmodell hält sich nicht zuverlässig an Vorgaben; die Ordnerstruktur des
  Nutzers ist kein Ort für „meistens".
- Die Leitregel: **Zwei Ordner dürfen nie dieselbe Frage beantworten.** Ein Oberbegriff
  („Finanzen") verschwindet neben seinem Unterbegriff („Rechnungen"); umgekehrt bleiben
  echte Gruppen (Rechnungen · Reisekosten · Kontoauszüge) getrennt. Jede Zusammenlegung
  wird im Klartext protokolliert — der Nutzer soll sehen, *warum* aus fünf Vorschlägen
  drei Ordner wurden.
- **Deutsche Komposita** werden erkannt: „eingangsrechnungen" ist dasselbe wie
  „rechnungen", „reisekostenabrechnung" aber ausdrücklich **nicht** — entschieden über den
  Fugenlaut vor dem Kopf-Nomen, nicht über einen naiven Teilstring-Vergleich.

### Behoben — `classify` nahm die erstbeste statt der besten Kategorie
- Die Offline-Klassifikation lief `RULES` in Dict-Reihenfolge durch und nahm den **ersten**
  Treffer. Weil `rechnungen` der erste Schlüssel ist und dort Allerweltswörter wie „betrag",
  „beleg" oder „gutschrift" stehen, landete praktisch jedes Geschäftsdokument dort: ein
  Kontoauszug wegen „Gutschriften", eine Reisekostenabrechnung wegen „laut Beleg". Jetzt
  wird bewertet — längere (spezifischere) Begriffe wiegen mehr, der Kategoriename im Text
  am schwersten.
- Neue Kategorien **`kontoauszuege`**, **`steuer`** und **`spesen`**; `finanzen` behält die
  Begriffe bewusst mit, damit ein Projekt mit nur einer „Finanzen"-Wabe weiterhin alles
  dorthin einsortiert bekommt.

### Hinzugefügt — Testprojekte und automatische Prüfung
- **`tools/testprojekte.py`** erzeugt vier reproduzierbare Szenarien (70 Dokumente, ohne
  verräterische Dateinamen — die Zuordnung muss allein über den Inhalt gelingen).
- **`tools/taxonomie_check.py`** prüft sie gegen hinterlegte Erwartungen und misst beide
  Richtungen: keine Doppelordner, aber echte Gruppen bleiben getrennt.
  Offline **von 2/4 auf 4/4**.

### Hinzugefügt — Der wachsende Bienenstock (Gamification)
- **`spiel.py`**: Stufen, acht Abzeichen, Tagesserie und ein Fortschrittsbalken; neuer
  Befehl **`fortschritt`** (`progress`, `level`).
- Bewusst **ohne dunkle Muster**: keine Punkte fürs Starten des Programms, keine täglichen
  Anmelde-Belohnungen, keine Erinnerungen mit schlechtem Gewissen. Jeder Punkt steht für
  ein Dokument, das wirklich einsortiert wurde. Eine Vorschau zählt nicht mit.

### Behoben — Lokale KI war 4× langsamer als nötig
- `qwen3.5:9b` ist ein Reasoning-Modell und grübelt vor jeder Antwort mehrere tausend
  Zeichen — für ein kurzes Klassifikations-JSON reine Wartezeit. Der native CPU-Fallback
  schaltete das schon ab (`think: False`), der normale `/v1`-Pfad aber nicht; dort wird
  `think` ignoriert und nur `reasoning_effort` wirkt.
- Gemessen mit warmem Modell, vier Dokumente je Variante: **12,2 s je Dokument mit Denken,
  2,8 s ohne — bei identischen Antworten.**

### Hinzugefügt — Installer, die den PATH wirklich setzen
- **`install.ps1`** (neu, Windows/PowerShell): trägt den Programm-Ordner dauerhaft in den
  **Benutzer-PATH** ein — nie systemweit, keine Administratorrechte nötig. Idempotent: ein
  zweiter Lauf legt keinen Doppeleintrag an. `install.bat` ist jetzt ein dünner Starter dafür
  (Doppelklick funktioniert weiter), weil sich der PATH nur in PowerShell sauber setzen lässt.
- **`install.sh`** (überarbeitet, Linux/macOS/Git-Bash): schreibt den PATH-Eintrag in die
  Startdatei, die die Shell des Nutzers **tatsächlich liest** — `~/.zshrc`, `~/.bashrc`, unter
  macOS `~/.bash_profile`, für fish `~/.config/fish/config.fish` (mit fish-eigener Syntax).
  Der Block ist markiert, ein zweiter Lauf ergänzt nichts doppelt. Vorher meldete das Skript
  nur, dass der PATH fehlt, und überließ es dem Nutzer.
- Beide kennen **`--dry-run`** (zeigt nur, was passieren würde) und **`--no-path`**.
- **Robuste Python-Erkennung:** Unter Windows sind `python3`/`python` oft nur
  Microsoft-Store-Platzhalter, die beim Aufruf lediglich eine Werbemeldung ausgeben. Die
  Installer erkennen das und nehmen den nächsten Kandidaten, statt daran zu scheitern.

### Geändert — Paket-Rebranding auf `pollysort`
- **Paket `bumble` → `pollysort`.** Der Produktname und der Code-Name sind endlich dieselben.
  Bewusst **jetzt**, vor dem ersten PyPI-Release: danach wäre der Wechsel ein Bruch für jede
  bestehende Installation.
- **Befehle:** `bumble` → **`pollysort`**, `bumble-cli` → **`pollysort-cli`**.
- **Repo-Starter:** `Beehive.py` → **`polly.py`** (nicht `pollysort.py` — eine gleichnamige
  Datei neben dem Paket würde beim Start aus dem Repo den Import überschatten).
- **Globale Ablage:** `~/.beehive` → **`~/.pollysort`**. Eine vorhandene alte Ablage wird beim
  ersten Start **einmalig übernommen** — sie wird **kopiert, nie verschoben und nie gelöscht**;
  eine Notiz `UEBERNOMMEN.txt` erklärt, was passiert ist. Neue Env-Variable `POLLYSORT_HOME`;
  der Altname `BEEHIVE_HOME` wird weiterhin akzeptiert, damit bestehende Skripte nicht brechen.
- **Der versteckte Projektordner `.honig/` bleibt unverändert** — er liegt in den Ordnern der
  Nutzer, und ein Rename dort hieße, in fremden Daten aufzuräumen.
- Alle verbliebenen „Bumble Beebliothek"-Strings gezogen: ICS-`PRODID` und Kalendername,
  OpenRouter-`X-Title` und `HTTP-Referer`, Charter-, Export- und Config-Header, Docstrings.

### Geändert — Open Core (Apache-2.0)
- **Lizenz von Fair-Code auf [Apache-2.0](LICENSE) umgestellt.** PollySort ist damit echtes,
  OSI-anerkanntes Open Source. Grund: Der Wert des Projekts für Akinara liegt in Sichtbarkeit
  und Vertrauen, nicht in Lizenzumsatz — den trägt später das kommerzielle Web-Cockpit.
- **Lizenz-Gate vollständig aus dem Kern entfernt** (`licensing.py`, `lizenz`,
  `pollysort-cli activate`, Doctor-Lizenzzeile, Projektzähler). Es gibt keine Freigrenze mehr.
- **Ultra Swarm (`sortiere turbo`) ist jetzt frei** — vorher lizenzpflichtig.
- `NOTICE`, `TRADEMARK.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`,
  Issue-/PR-Vorlagen ergänzt. `LICENSE-KONZEPT.md` entfällt (Fair-Code-Modell hinfällig).
- `pyproject.toml`: `License-Expression: Apache-2.0`, Projekt-URLs, Klassifizierer.

### Geändert — Erststart
- **Erststart-Assistent neu gebaut** (`firstrun.py`): vier Schritte in fester Reihenfolge —
  **Sprache → Darstellung → KI-Backend → Überblick**. Die Sprache kommt zuerst, damit jede
  weitere Frage schon in der gewählten Sprache steht; das Thema wird sofort angewandt.
- **Sprache und Thema werden überhaupt erst gefragt** — vorher startete jeder Nutzer
  unwiderruflich auf Deutsch im Dunkel-Modus, ohne je gefragt worden zu sein.
- **Englisch ist die Vorauswahl** (Enter = English); Deutsch bleibt voll gleichwertig.
- **KI-Auswahl zeigt die Verfügbarkeit ehrlich an** (Ollama erkannt / nicht erreichbar, Key
  hinterlegt / nötig) und schlägt nur eine Option vor, die auch funktioniert. Wer trotzdem
  ein nicht erreichbares Ollama wählt, landet in Offline statt im ersten Sortierlauf zu scheitern.
- **Der komplette Projekt-Assistent ist übersetzt** (Pfad, Name, KI-Modus, Kategorien,
  Unterordner, Überwachung) — ein englischer Nutzer fällt nicht mehr nach dem zweiten Schritt
  zurück ins Deutsche. `yes` wird jetzt als Zustimmung verstanden.
- **Flugrouten-Frage aus dem Erststart entfernt**: ohne Projekt gibt es noch keine Deadlines,
  über die jemand benachrichtigt werden könnte. Der Hinweis steht jetzt im Abschluss-Überblick.
- Das getrennte 3-Schritt-Tutorial entfällt; es ist Schritt 4 des Assistenten geworden.

### Behoben
- **Ollama wurde bei jedem Start geprüft**, auch wenn die Einrichtung längst stand — ohne
  laufenden Ollama kostete das jeden Start den vollen Verbindungs-Timeout, bevor auch nur das
  Banner erschien. Die Prüfung läuft jetzt erst, wenn die Antwort gebraucht wird, und wird
  für die Sitzung gemerkt.

### Qualität
- **201 Tests grün** (vorher 124), `ruff` clean. Neu: `test_vorwaermen.py` (18), `test_taxonomie.py` (15),
  `test_spiel.py` (15), `test_firstrun.py` (20),
  `test_doctor.py` (5, inkl. Wächter gegen ein zurückkehrendes Lizenz-Gate) und
  `test_rename_migration.py` (9 — vor allem: die alte Ablage wird kopiert, nicht verschoben).
- i18n-Wächter: jeder Katalog-Eintrag muss DE **und** EN haben, mit identischen Platzhaltern.
- **Wheel-Build erstmals real verifiziert** (`uv build` → Installation in frischem venv →
  `pollysort` und `pollysort-cli doctor` laufen). Damit ist der letzte offene Beta-SOLL-Punkt erledigt.

## [0.4.0b1] — 2026-07-15 — erste öffentliche Beta

Erste öffentlich getestete Version. Bündelt die gesamte bisherige Entwicklung (Kern, Schwarm,
Stufe 2, Rebranding auf PollySort) und macht das Paket beta-tauglich.

### Hinzugefügt
- **Ultra Swarm** (`sortiere turbo [N]`): teure KI-Analysen laufen parallel und wärmen den
  Analyse-Cache vor; das Einlagern bleibt einthreadig → keine Races, gleiches Ergebnis. Lizenzpflichtig.
- **Live-Preview & Apply** (`vorschau`): zeigt den Plan und wendet ihn direkt an — der Analyse-Cache
  spart die zweiten KI-Calls; nebenwirkungsfrei bis zum „Ja".
- **Echtzeit-Wache** (`wache`): watchdog-Observer auf dem Eingang, reagiert sofort auf neue Dateien;
  Polling als Rückfallebene.
- **Scan/Sweep** (`scan`): Drift-Bericht über den ganzen Ordner und **Lernen aus manuellen Moves**
  zwischen Waben (kostenfrei, kein KI-Call).
- **Sub-Routing** (`unterordner <kat> {jahr}/{monat}`): dynamische Unterordner pro Kategorie; der
  Setup-Assistent schlägt datums-laufende Kategorien selbst vor.
- **Gedächtnis-Reindex** (`gedaechtnis neu`): erkennt einen Wechsel des Embedding-Modells (nur per
  Config-Datei möglich) an gespeichertem Modellnamen bzw. gemischten Vektor-Dimensionen, warnt bei
  `sortiere`/`doctor`/`gedaechtnis` und bettet das Gedächtnis mit dem aktuellen Modell neu ein. [F1]
- **ENG-Mode** (`sprache de|en`): umschaltbare UI-Sprache (`i18n`) und englische Befehls-Aliase
  (`sort`, `preview`, `list`, `watch`, `scan`, `new` …).
- **Start-/Zuhause-Bildschirm** (`home`), **3-Ebenen-Hilfe** (Täglich · Anwendungsfälle · Profis),
  **Erststart-Tutorial** und **Abbruch** aus jeder Abfrage (`abbruch`/`bye`/`exit`/Strg-C).
- **Fair-Code-Lizenzmodul** (`lizenz`): bis 5 Projekte gratis, Ultra-Swarm-Gate, Key nur maskiert
  gespeichert; **`doctor`** Health-Check (Interpreter, Provider, DB, Extras, Lizenz, Gedächtnis).
- **Offline-Heuristik** ausgebaut: 254 Begriffe über 12 Kategorien; nahtloser Mid-Run-Fallback
  (≥ 3 KI-Fehler in Folge → Rest des Laufs offline).
- **CI-Matrix** (`.github/workflows/ci.yml`: ruff + pytest auf {Windows, macOS, Ubuntu} × {3.12, 3.13}).
- **Installationsanleitung** in der README (clone → `pipx install ".[extract]"` → `pollysort`).

### Geändert
- **Rebranding** des sichtbaren Namens: *PollySort* → *BumbleNara* → **PollySort**
  (neues ASCII-Banner, „Developed by Akinara", alle sichtbaren Titel, README). Paketname `pollysort`,
  Befehle (`pollysort`/`pollysort-cli`), `~/.beehive` und `.honig` bleiben bewusst unverändert.
- **Paket-Metadaten** für die Beta: Distributionsname `pollysort`, Version `0.4.0b1`, Autor „Akinara".
- **Hilfe** zeigt jetzt die Optionen von `thema [dunkel|hell|auto]` und `ansicht [statisch|log]`
  (vorher verschluckt), plus `gedaechtnis [approve|neu]`.
- **`neu`** überspringt bei einem bereits konfigurierten (kopierten) Ordner das Setup nicht mehr
  still, sondern fragt „neu einrichten?" (altes `.honig` wird gesichert, nichts gelöscht).

### Behoben
- **Rogue-Ordner**: das LLM rastet gelieferte Labels auf die bekannten Kategorien ein
  (`snap_category`) — kein Ordner außerhalb der Projekt-Menge mehr.
- **F1**: stille Gedächtnis-Degradation nach einem Embedding-Modellwechsel (Alt-Vektoren fremder
  Dimension wurden totes Gewicht) — jetzt erkannt und per Reindex behebbar.
- Zahlreiche QA-Fixes (BUG-1…12): centroid-Absturz bei gemischten Dimensionen, fehlende REPL-Fehler-
  Isolation, Dry-run-Nebenwirkung, Retry von `error`-Einträgen, Wachstafel-Stoppwortfilter,
  `rueckflug`/`zurueckholen`-Zielpfade, Dubletten-Aufräumen, Font-Lizenz-Filter (DOCX), Repair-Retry
  + Fallback-Modell bei kaputtem LLM-JSON, BOM-Toleranz auf Pipes, zentrale Timeouts.
- **Ollama** robust: 4xx nicht mehr endlos wiederholt, klare Fehlermeldung, lokale PDF-Extraktion,
  automatischer **CPU-Fallback** bei GPU-Backend-Crash, Embedding-Task-Prefix.

### Sicherheit
- 🔒 **Kein Master-/Dev-Schlüssel mehr im Code**: die Dev-Freischaltung läuft nur noch über die
  Umgebung (`POLLYSORT_DEV_LICENSE=1` bzw. optional `POLLYSORT_MASTER_KEY`) — kein auslieferbares
  Backdoor-Geheimnis im Repo/Wheel.
- 🔒 **Wachssiegel**: API-Keys, SMTP-/Bot-Zugänge und der Lizenzschlüssel liegen nur lokal und
  maskiert, nie im Klartext, nie in Logs oder LLM-Prompts.

### Bekannte Einschränkungen
- Lizenz-Validierung ist noch offline/lokal (jeder wohlgeformte Key aktiviert eine bezahlte Stufe);
  die echte License-API + Signatur folgt nach der Beta. Für die Gratis-Beta bewusst so.
- Ollamas GPU-Backend crasht auf manchen Maschinen (Treiber); das Tool weicht sauber auf CPU aus.
- `LICENSE.md` ist ein Proprietary-Beta-Platzhalter; der finale Fair-Code-Text (siehe
  `LICENSE-KONZEPT.md`) wird nach der Beta juristisch geprüft eingesetzt.

---

## Entwicklungshistorie (vor der Beta, nicht öffentlich veröffentlicht)

### [0.3.0] — 2026-07-14 — Schwarm, Stufe 2 & Außenwelt
- Schwarm-Architektur (`swarm/`: Königin, Spur-/Bau-/Sammel-/Wächterbienen; `schwarm`).
- **Stufe 2 Wabenbau**: `Bienenstock.md`-Charter mit Stakeholdern und Deadlines.
- **Pollen-Uhr**: abonnierbarer Kalender-Export `.honig/kalender.ics` (RFC 5545).
- **Flugrouten**: Discord-Bot + SMTP-E-Mail (opt-in, Anti-Spam, gemockt getestet).
- **Wachstafel-Meta-Learning** (ACE+RISE): Korrekturen → Regeln in `wachstafel.md` → Prompt-Injection
  bzw. Offline-Anwendung; projekt-isoliert, kein Code-Gen.
- Migration eines v0.1-Stocks auf den aktuellen Stand ohne Datenverlust verifiziert (QA-Runde 3+4).

### [0.2.0] — 2026-07-08 — Deployment & lokale KI
- Paketierung für `pipx` / `uv tool install` (Entry-Points `pollysort`, `pollysort-cli`).
- Kern-Dependencies entschlackt (Extraktion via Extra `[extract]`).
- Lokale KI über Ollama (`/v1`-API). QA-Runden 1+2: BUG-1…4 + OPT-1…6 behoben.

### [0.1.0] — Kern
- Interaktive REPL, Mehrprojekt-Verwaltung, Einrichtungs-Assistent.
- `sortiere`/`vorschau`/`importiere`, SHA-256-Dedupe, **nie löschen/überschreiben** (Kollisions-Suffixe).
- SQL-Index + Markdown/JSON-Einträge (PKM-ready), Hive-Mind-Vektorgedächtnis mit Confidence-Logik.
- Rückfragen, Zuordnen, Gedächtnis, Empfehlungen, Überwachung (`wache`), Quarantäne (`papierkorb`),
  Undo (`rueckflug`).
