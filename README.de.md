# PaperlessSplit

Teilt gescannte Papierstapel in Einzeldokumente und übergibt sie an
[paperless-ngx](https://github.com/paperless-ngx/paperless-ngx).

Aus dem Scanner kommt ein Stapel, in dem viele Dokumente hintereinander liegen. PaperlessSplit holt die Seiten direkt
vom Gerät (eSCL/AirScan), nimmt Stapel aus einem Eingangsordner entgegen oder nimmt fertige PDFs an. Es führt Vorder-
und Rückseiten zusammen, lässt ein KI-Modell (Claude) die Trennstellen vorschlagen, zeigt alles zur Prüfung an und
lädt die fertigen Dokumente über die Paperless-API hoch.

Dies ist die deutsche Kurzfassung mit der Bedienungsanleitung. Installation, Einstellungen und alles Weitere stehen
auf Englisch in [README.md](README.md) und unter [docs/](docs/).

**Erklärvideo** auf YouTube (englisch): was PaperlessSplit macht und wie die Oberfläche funktioniert.

[![PaperlessSplit: one scan, fifty documents for paperless-ngx](https://img.youtube.com/vi/qKxcZUF309A/hqdefault.jpg)](https://youtu.be/qKxcZUF309A)

> [!WARNING]
> **PaperlessSplit hat keinen eigenen Login.** Wer den Port erreicht, kann jede gescannte Seite lesen und Dokumente
> nach Paperless schicken. In der Grundeinstellung ist der Port nur an `127.0.0.1` gebunden. Vor der Freigabe im
> Netz gehört ein Reverse-Proxy mit Anmeldung davor: [docs/reverse-proxy.md](docs/reverse-proxy.md).

> [!IMPORTANT]
> **Seitenbilder gehen an einen KI-Dienst, in der Voreinstellung an die Anthropic-API.** Statt Anthropic lässt sich
> (experimentell) ein OpenAI-kompatibler Dienst oder ein lokales Modell über Ollama einstellen, siehe
> [docs/configuration.md](docs/configuration.md#ai-provider). Für Trenn- und Sortiervorschläge verlassen verkleinerte Bilder aller
> nicht leeren Seiten dein Netz; die Originale bleiben auf dem Server. Du brauchst einen eigenen API-Schlüssel und
> zahlst die Nutzung: gemessen rund 0,03 Cent je Seite für die Trennung mit dem voreingestellten Modell.

## Schnellstart

```bash
git clone https://github.com/eckham/paperless-split.git
cd paperless-split
cp .env.example .env        # PAPERLESS_BASE_URL, PAPERLESS_API_TOKEN, ANTHROPIC_API_KEY eintragen
docker compose up -d
```

Danach <http://127.0.0.1:8080> öffnen. Für deutsche Titel und Notizen in Paperless `DEFAULT_LANGUAGE=de` setzen;
die Oberfläche selbst folgt der Sprache des Browsers (Umschalter „DE | EN“ im Kopf).

## So läuft es ab

```
1 Stapel       Stapelname, „Vom Scanner“ oder „PDF-Dateien hochladen“ (oder: Datei im Eingangsordner, dann weiter bei 3)
2 Scannen      in Bündeln: Vorderseiten, Stapel wenden, Rückseiten (oder Upload: 2 PDFs bzw. 1 bis n PDFs)
3 Vorbereiten  Seiten verschränken → Vorschaubilder → Leerseiten vormerken, begradigen, blassen Druck anheben
4 KI-Analyse   die KI beurteilt je Seite: neues Dokument? wie sicher? Trennblatt?
5 Prüfen       Trennstellen setzen/entfernen, drehen, löschen, verschieben, zuschneiden, benennen
               (auf Wunsch: Seiten per KI in Lesereihenfolge bringen und aufrecht stellen)
6 Übernehmen   je Dokument ein PDF → Paperless-API → Status und Link je Dokument
```

## Scannen aus der Oberfläche

„Neuer Stapel“ → „Vom Scanner“. Der Server steuert den Einzug des Scanners selbst (eSCL/AirScan); am Gerät ist
nichts zu drücken.

1. Heftklammern entfernen und den Ordner in **Bündel** zu höchstens so vielen Blatt teilen, wie der Einzug fasst,
   immer an einer Dokumentgrenze. Ein Dokument darf nicht über zwei Bündel oder Stapel verteilt sein.
2. Bündel einlegen, „Vorderseiten scannen“. Die Seiten erscheinen als Miniaturen, sobald sie da sind. Ein Klick
   auf eine Miniatur zeigt die Seite groß (Pfeiltasten blättern, Esc schließt).
3. Den ganzen Stapel wenden, nicht umsortieren, wieder einlegen, „Rückseiten scannen“. Die Rückseite des letzten
   Blatts kommt dabei zuerst; das ist der Normalfall und vorausgewählt.
4. Der Dienst vergleicht sofort die Seitenzahlen. Passen sie, folgt „Nächstes Bündel scannen“ oder
   „Fertig, analysieren“.

Was bei Störungen hilft:

| Lage | Handgriff |
|---|---|
| Papierstau oder „Abbrechen“ | Die gescannten Seiten bleiben. Übrige Blätter einlegen, „Weiterscannen“ hängt an. |
| Weniger Rückseiten als Vorderseiten | Meist ein Doppeleinzug: „Rückseiten neu scannen“. Liegt der Rest noch im Einzug: „Weitere Rückseiten scannen“. |
| Mehr Rückseiten als Vorderseiten | Doppeleinzug bei den Vorderseiten: „Bündel verwerfen“ und beide Seiten neu scannen. |
| „Im Einzug liegt kein Papier“ | Blätter bis zum Anschlag einlegen und erneut starten. |

Ändern lässt sich nur das letzte Bündel; die Seiten abgeschlossener Bündel zeigt „Seiten zeigen“, auch sie lassen
sich vergrößern. Die Rückseiten stehen dort in Scan-Reihenfolge, Rückseite 1 gehört also zum letzten Blatt.
Ein angefangener Stapel steht als „Wird gescannt“ in der Übersicht und
lässt sich später fortsetzen. Im einseitigen Modus entfällt der Schritt „Rückseiten“; jeder Durchlauf hängt an.

### Vom Vorlagenglas

Was nicht durch den Einzug passt (Geheftetes, Kassenzettel, Ausweise, Empfindliches), kommt aufs Glas: „Vom
Vorlagenglas scannen“ scannt eine Seite und hängt sie an. Ein Glas-Bündel hält die Seiten **in Lesereihenfolge**:
erst die Vorderseite, bei Bedarf das Blatt wenden und die Rückseite als nächste Seite, dann das nächste Blatt. Es
gibt dort kein Wenden des ganzen Stapels und keinen Vergleich der Seitenzahlen. Bündel aus dem Einzug und vom Glas
lassen sich in einem Stapel mischen; „Letzte Seite verwerfen“ nimmt eine misslungene Seite zurück. Gescannt wird
immer A4, Kleineres schneidest du danach zu.

### Zuschneiden

In der großen Ansicht einer Seite (Scan-Ansicht und Prüfansicht) öffnet „Zuschneiden“ einen Rahmen, den du an den
Griffen ziehst oder verschiebst. „Inhalt erkennen“ legt ihn um den bedruckten Bereich, „Zuschnitt entfernen“ zeigt
wieder die ganze Seite. In der Prüfansicht gehört der Zuschnitt zum Prüfzustand und lässt sich rückgängig machen.

Der Zuschnitt **blendet aus, er entfernt nichts**: Im PDF wird die Seite auf den Ausschnitt begrenzt, Betrachter
und Paperless zeigen nur ihn, die Bilddaten des Rands bleiben unsichtbar in der Datei. Zum Schwärzen eignet er
sich deshalb nicht. Miniaturen zeigen einen Zuschnitt als Ausschnitt an seiner Stelle auf der Seite, nicht
vergrößert.

Farbe oder Graustufen und 300 oder 200 dpi wählst du je Stapel (Vorgabe: Farbe, 300 dpi). Der Scanner liefert je
Seite ein JPEG; es wird unverändert ins PDF eingebettet und landet so in Paperless.

## PDF-Dateien hochladen

Für Stapel, die schon als PDF vorliegen (am Gerät oder anderswo gescannt): „Neuer Stapel“ → „PDF-Dateien
hochladen“. Beidseitig sind es zwei Dateien (Vorderseiten, dann nach dem Wenden die Rückseiten), einseitig eine
oder mehrere Dateien in Scan-Reihenfolge. Haben Vorder- und Rückseiten unterschiedlich viele Seiten, hat der
Einzug meist zwei Blätter zugleich gezogen: den betroffenen Durchlauf neu scannen. Auch hier werden die Seiten nie
neu kodiert.

Wer mag, legt zwischen zwei Dokumente ein Trennblatt (z. B. ein Patch-T-Blatt oder ein leeres farbiges Blatt).
Die KI erkennt es am Bild, merkt es zum Löschen vor und trennt dort sicher.

## Vom Dokumentenscanner (Eingangsordner)

Ein Dokumentenscanner, der beidseitig in einem Durchlauf scannt und die PDF selbst in einem Netzwerkordner ablegt,
braucht an der Oberfläche keinen Handgriff (Einrichtung: [docs/scanners.md](docs/scanners.md)):

1. Die Datei landet im Eingangsordner. Solange sie ankommt, steht in der
   Stapelübersicht „Der Dokumentenscanner schickt gerade eine Datei“.
2. Etwa 10 Sekunden nach dem Ende der Übertragung wird daraus ein Stapel „Scan <Datum Uhrzeit>“ mit dem Vermerk
   „Aus dem Eingangsordner“. Vorbereitung und KI-Analyse laufen wie bei jedem Stapel von selbst.
3. **Stapel umbenennen:** Der Stift neben dem Namen (Übersicht, Verarbeitung, Prüfansicht) öffnet das Namensfeld.
   Der Name wird in Paperless zur Notiz „Herkunft“ (bei englischer Instanz „Source“), also am besten der Name des Papierordners. Das geht bis zum
   Start der Übernahme und für jeden Stapel, nicht nur für die aus dem Eingangsordner.

Jede Datei wird ein eigener Stapel; auch hier darf ein Dokument nicht über zwei Stapel verteilt sein. Die Seiten
kommen schon in Lesereihenfolge, leere Rückseiten merkt die Leerseitenerkennung zum Löschen vor.

**Einlegen:** bedruckte Seite nach unten, Oberkante voran. Lag ein Bündel falsch herum im Einzug, kommt es als
Ganzes rückwärts an: das letzte Blatt zuerst und bei beidseitigen Blättern die Rückseite vor der Vorderseite; je
nachdem, wie es lag, stehen die Seiten außerdem kopf. Das behebt „Seiten sortieren (KI)“ in der Prüfansicht (siehe
unten); neu scannen ist nicht nötig.

Was der Dienst nicht übernehmen kann (kein PDF, unvollständig angekommen, mehr als 400 Seiten), meldet die
Stapelübersicht. Die Datei liegt dann im Unterordner `rejected` des Eingangsordners; „Einstellungen“ → „Eingangsordner“
nennt den Grund und löscht sie auf Wunsch. Einzelne Dokumente, die nicht geteilt werden müssen, gehören nicht
hierher, sondern direkt in den Consume-Ordner von Paperless.

## Bedienung der Prüfansicht

- **Schere** zwischen zwei Seiten: dort trennen. „Mit vorherigem Dokument zusammenführen“ hebt eine Trennung auf.
- **Klick auf eine Seite:** Vorschau rechts mit Drehen, Löschen, Verschieben und Trennen.
- **Zuschneiden:** in der großen Ansicht, siehe oben unter „Zuschneiden“.
- **Begradigen:** Schief eingezogene Seiten stellt der Dienst beim Vorbereiten von selbst gerade (ohne KI,
  gemessen an den Textzeilen, bei einer Schräglage von 0,3° bis 5°). Unter den Knöpfen der Vorschau steht dann
  „Begradigt um 0,9°“; „Begradigung aus“ oder die Taste `G` zeigt und übernimmt die Seite, wie sie aus dem
  Scanner kam. Im PDF wird die Seite nur gedreht dargestellt, die Bilddaten bleiben unverändert; an den Rändern
  entstehen schmale leere Keile. Betroffen sind vor allem Scans aus dem Einzug von Multifunktionsgeräten.
- **Kontrast:** Seiten mit blassem Druck (Nadeldrucker, Durchschläge auf farbigem Papier) erkennt der Dienst
  beim Vorbereiten von selbst (ohne KI, gemessen an der Helligkeit der Seite) und hebt ihren Kontrast an. In der
  Vorschau steht dann „Kontrast verbessert“ mit drei Knöpfen; die Taste `K` schaltet weiter:
  **Weiß** (Voreinstellung) macht die Schrift dunkler und das Papier weiß, **Papierfarbe** macht nur die Schrift
  dunkler, **Aus** übernimmt die Seite, wie sie aus dem Scanner kam. Miniatur, Vorschau und große Ansicht zeigen
  die Seite so, wie sie übernommen wird. Im PDF bleiben die Bilddaten unverändert, das Bild bekommt nur eine
  Anweisung für die Darstellung. Zwei Eigenheiten: Bei „Weiß“ bekommt grauer Druck auf farbigem Papier einen
  Farbstich (auf gelbem Papier wird er bläulich und wirkt in der kleinen Vorschau dünner); bei „Papierfarbe“
  wird ungleichmäßig getöntes Papier fleckiger. Welche Art besser aussieht, hängt von der Seite ab. Leerseiten
  erkennt der Dienst am verbesserten Bild: Eine blass bedruckte Seite gilt nicht mehr als leer.
- **Seiten sortieren (KI):** Der Knopf bringt den ganzen Stapel nach Inhalt in Lesereihenfolge und stellt
  kopfstehende oder quer liegende Seiten aufrecht. Er ist für Stapel gedacht, die durcheinandergeraten sind:
  falsch herum eingelegt, Blätter verrutscht, ein Blatt an falscher Stelle. Die Sortierung läuft **nie von
  selbst**, nur auf diesen Knopf, nachdem du den Stapel gesichtet hast. Ablauf: Rückfrage, dann zeigt die Ansicht
  „Verarbeitung“ den Fortschritt (die KI liest erst jede Seite, bestimmt dann die Reihenfolge und schlägt danach
  die Trennstellen neu vor), dann geht es von selbst zurück in die Prüfansicht.
  - Liegt der Stapel oder ein Abschnitt davon als Ganzes rückwärts (Seitenzahlen 48, 47, 46 …, weil ein Bündel
    falsch herum im Einzug lag), kehrt der Dienst diesen Abschnitt Seite für Seite um, über alle Blätter und
    Dokumente hinweg. Die Seiten tragen dann den Grund „Abschnitt lag rückwärts im Stapel“. Die Dokumente des
    Abschnitts tauschen dabei auch untereinander die Plätze; für Paperless ist das ohne Belang.
  - Über der Seitenliste steht, was sich geändert hat. Umsortierte und gedrehte Seiten tragen eine Marke; ein
    Klick auf die Seite nennt in der Vorschau den Grund („Seitenzählung 2 von 3, lag vor der ersten Seite“).
  - **Sortierung zurücknehmen** stellt den Stand von vorher vollständig wieder her: Reihenfolge, Drehungen,
    Trennstellen und Bezeichnungen. Was du nach der Sortierung geändert hast, geht dabei verloren.
  - Trennstellen und Bezeichnungen werden durch die Sortierung verworfen und neu vorgeschlagen (wie bei
    „KI-Analyse neu starten“). Zuschnitte, Begradigung, Kontrast und gelöschte Seiten bleiben; gelöschte Seiten
    bleiben hinter der Seite, hinter der sie lagen.
  - Findet die KI nichts zu ändern oder scheitert sie, bleibt der Stapel samt Trennstellen, wie er war; eine
    Meldung sagt, was war.
  - **Nur einen Bereich sortieren:** Unten in der Vorschau markieren „Ab dieser Seite“ und „Bis zu dieser Seite“
    einen zusammenhängenden Bereich; schneller geht es mit Umschalt+Klick auf eine zweite Seite. Die Seiten des
    Bereichs bekommen einen gestrichelten Rahmen, über der Liste steht, was markiert ist, und der Knopf heißt
    dann **Bereich sortieren (KI)**. Die KI liest, ordnet und dreht nur diese Seiten; sie bleiben auf ihren
    Plätzen im Stapel. Trennstellen und Bezeichnungen schlägt sie nur im Bereich neu vor, außerhalb bleibt alles,
    wie es ist. Kosten und Dauer richten sich nach dem Bereich. Der Bereich braucht mindestens zwei Seiten, die
    nicht gelöscht sind. Die KI sieht nur die Seiten des Bereichs: Gehört eine Seite zu einem Dokument außerhalb,
    kann sie das nicht erkennen. Für den ganzen Stapel die Markierung aufheben.
  - Die KI ist zurückhaltend: Anlagen, die hinter ihrem Hauptdokument abgeheftet sind, lässt sie liegen, und eine
    Seite, deren Platz der Inhalt nicht klar zeigt, bleibt, wo sie ist. Das Ergebnis ist ein Vorschlag wie die
    Trennstellen: bitte an den Marken prüfen.
- **Vergrößern:** Klick auf die Vorschau, der Knopf „Vergrößern“ oder die Taste `V` zeigen die Seite groß. Dort
  wirken dieselben Tasten und Knöpfe (blättern, trennen, drehen, löschen), die Liste dahinter folgt mit.
- **Breite Ansicht:** In Fenstern ab 1700 px Breite steht in der Werkzeugleiste der Knopf „Breite Ansicht“
  (Taste `B`). Die Ansicht nutzt dann die ganze Fensterbreite: links die Dokumentliste, in der Mitte die gewählte
  Seite in voller Fensterhöhe, rechts daneben ihre Werkzeuge. „Vergrößern“ füllt in der breiten Ansicht das
  Fenster, die Knöpfe stehen rechts neben der Seite, auch beim Zuschneiden. Der Browser merkt sich die Wahl; sie
  gilt für alle Stapel. In schmaleren Fenstern gibt es den Knopf nicht, die Ansicht sieht dort aus wie sonst.
- **Ziehen:** Seite auf eine andere Seite ziehen = davor einfügen; auf „ans Ende“ ziehen = hinten an das Dokument.
- **Unsichere Stellen** sind gelb markiert. „Trennung passt“ oder „Gehört zusammen“ bestätigt den Vorschlag.
  „Nur unsichere“ blendet alles andere aus.
- **Stapel teilen:** „Stapel vor dieser Seite teilen“ unten in der Vorschau macht aus einem Stapel zwei, etwa um
  einen fertigen Teil schon zu übergeben oder einen durcheinandergeratenen Teil für sich zu sortieren. Der Knopf
  teilt nicht sofort: Eine Bestätigung nennt, wie viele Seiten bleiben, wie viele gehen und wie der neue Stapel
  heißt; erst „Stapel teilen“ dort teilt, „Abbrechen“ und `Esc` lassen alles, wie es ist. Die Seiten vor der
  gewählten bleiben im Stapel, die Seiten ab der gewählten werden ein eigener Stapel mit dem Zusatz „(Teil 2)“
  im Namen (bei weiteren Teilungen die nächste freie Nummer). Er steht in der Stapelübersicht direkt darunter
  in der Prüfung und lässt sich wie jeder Stapel umbenennen, sortieren, prüfen und übergeben.
  - Trennstellen, Bezeichnungen, Drehungen, Zuschnitte und gelöschte Seiten bleiben in beiden Stapeln. Die Seiten
    behalten ihre Seitennummern: Der neue Stapel beginnt zum Beispiel mit „Seite 97“.
  - Liegt die Teilung mitten in einem Dokument, beginnt die gewählte Seite im neuen Stapel ein Dokument ohne
    Bezeichnung.
  - **Das Teilen lässt sich nicht zurücknehmen**, zusammenführen kann der Dienst nicht. Eine KI-Sortierung von
    vorher lässt sich nach dem Teilen auch nicht mehr zurücknehmen; die Bestätigung weist darauf hin.
  - Die KI-Kosten bisher bleiben am alten Stapel stehen. Platz auf der Platte kostet das Teilen nicht.
- **Leerseiten und Trennblätter** sind ausgegraut und werden nicht übernommen. „Wiederherstellen“ holt sie zurück.
- **Bezeichnung:** vorläufiger Titel. Bleibt sie leer, heißt das Dokument „<Stapel> – Dokument n“, bis ein Werkzeug wie
  paperless-gpt den Titel vergibt.
- **Nicht übernehmen:** Das Dokument bleibt im Stapel, geht aber nicht nach Paperless.
- Tastatur: `←` `→` Seite wechseln, `T` trennen, `R` drehen, `G` Begradigung an/aus, `K` Kontrast, `Entf` löschen, `V` vergrößern, `Strg+Z` rückgängig,
  `Strg+Y` wiederholen, Umschalt+Klick markiert einen Bereich, `B` breite Ansicht (nur in breiten Fenstern).
- Änderungen werden nach kurzer Pause gespeichert. Rückgängig gilt bis zum Verlassen der Seite.

## Übernahme

Sind Tags für ein Werkzeug wie paperless-gpt eingerichtet (`TAG_MANUAL`, `TAG_AUTO`), wählst du vor dem Start,
wie es einordnet:

| Auswahl | Tag | Wirkung |
|---|---|---|
| Vorschläge einzeln prüfen | `TAG_MANUAL` | Vorschläge dort bestätigen |
| Automatisch einordnen | `TAG_AUTO` | Vorschläge werden ohne Rückfrage übernommen |
| Nicht einordnen | keiner | nur Posteingang |

Jedes Dokument bekommt die Notiz „Herkunft: <Stapelname>“. Lehnt Paperless ein Dokument als Duplikat ab, steht das
in der Liste mit Link zum vorhandenen Dokument. Bei einem Fehler lässt sich das einzelne Dokument erneut versuchen.
Nach dem Start der Übernahme ist die Aufteilung fest. Übergebene Stapel werden nach 30 Tagen gelöscht.

## Datenschutz und Kosten

Für die Trennvorschläge gehen verkleinerte Bilder aller nicht leeren Seiten an den eingestellten KI-Dienst (in der
Voreinstellung die Anthropic-API). Die Originale
bleiben auf dem Server. Die Kosten je Stapel zeigt die Übersicht, die Summe steht unter „Einstellungen“. Eine
Kostengrenze je Stapel (`SPLIT_MAX_COST_USD`, Standard 2 $) bricht die Analyse ab; der Stapel bleibt dann von Hand
trennbar.

„Seiten sortieren (KI)“ schickt dieselben verkleinerten Bilder noch einmal (gedrehte Seiten zweimal) und danach als
Text, was die KI je Seite abgelesen hat (Absender, Datum, Nummern, erste und letzte Wörter).

Gemessen im November 2026 an echten Haushaltsunterlagen mit `claude-haiku-5-5` und Denktiefe `high`: rund 0,03 Cent
je Seite für die Trennung, rund 0,1 Cent je Seite für die Sortierung.

## Lizenz

[MIT](LICENSE). PaperlessSplit steht in keiner Verbindung zu paperless-ngx oder Anthropic.
