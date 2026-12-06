# U14 Skorer – App für Skorerlisten und Tabellen (U14-Elit und U14-Top)

Eine kleine App fürs Handy. Sie zeigt die Skorerlisten der U14-Elit und
U14-Top (alle Regionen, Regular Season 2026/27) und die selbst berechneten
Tabellen der U14-Top. Die Daten holt eine GitHub Action automatisch beim SIHF
Game Center – jeden Abend und an Spieltagen (Sa/So) zusätzlich nachmittags und
abends.

## Einrichten (einmalig, ca. 10 Minuten)

1. Repository: https://github.com/eowyn1742/SkorerlisteU14_2627 (öffentlich,
   Inhalt bereits hochgeladen).
2. –
3. **Settings → Pages**: Source = *Deploy from a branch*, Branch = `main`,
   Ordner = `/ (root)` → Save. Nach 1–2 Minuten ist die App erreichbar unter
   https://eowyn1742.github.io/SkorerlisteU14_2627/.
4. **Settings → Actions → General → Workflow permissions**:
   *Read and write permissions* wählen → Save. (Damit die Action die neuen
   Daten speichern darf.)
5. **Actions → Daten aktualisieren → Run workflow** einmal von Hand starten.
   Der erste Lauf sucht den ganzen Spielplan ab und wertet alle Spiele aus –
   das dauert etwa 10–20 Minuten. Danach braucht ein Lauf nur noch wenige
   Minuten.

## Auf dem Handy installieren

- **Android (Chrome):** App-Adresse öffnen → Menü ⋮ → *App installieren* bzw.
  *Zum Startbildschirm hinzufügen*.
- **iPhone (Safari):** App-Adresse öffnen → Teilen-Symbol → *Zum
  Home-Bildschirm*.

## Bedienung

- **Aktualisieren** (oben rechts): lädt den neuesten Stand, den die Action
  geholt hat.
- **Sofort neue Daten holen** (z. B. direkt nach einem Spiel): unten in der App
  auf *Abruf auf GitHub starten* tippen → *Run workflow*. Nach ein paar
  Minuten in der App *Aktualisieren* drücken. Geht auch in der GitHub-App.
- **★** bei einem Spieler: kommt in die Liste *Meine* (wird auf dem Handy
  gespeichert).
- **Filter:** Region, Gruppe, Team, Jahrgang, Position, Zählweise.
- **Tabellen:** U14-Top (und U14-Elit nach dem ersten Lauf), pro Region und Gruppe.

## Jahrgänge eintragen

Die SIHF veröffentlicht keine Jahrgänge. Die App nutzt:

1. `data/jahrgaenge_manuell.json` – **eigene, sichere Angaben**, haben Vorrang.
   Einfach auf GitHub öffnen, auf den Stift klicken und eine Zeile ergänzen,
   z. B. `"Vorname Nachname": 2014,` → Commit. Beim nächsten Lauf übernommen.
2. `data/jahrgaenge.json` – abgeleitete Jahrgänge (Auswahlspiele U13/U14/U15,
   Vorsaison). `*` = abgeleitet, `?` = unsicher.

## Was wo liegt

| Datei | Inhalt |
|---|---|
| `index.html`, `manifest.webmanifest`, `sw.js`, `icons/` | die App |
| `data/stats.json` | aktuelle Skorerlisten und Tabellen (von der Action geschrieben) |
| `data/cache.json` | bereits ausgewertete Spiele (entsteht beim ersten Lauf) |
| `scraper/update.py` | Abrufprogramm |
| `tests/` | Tests mit gespeicherten SIHF-Antworten (`python tests/test_parser.py`) |
| `.github/workflows/update.yml` | Zeitplan der automatischen Abrufe |

## Hinweise

- Zählt nur die Regular Season. Penalty-Treffer im Shootout zählen nicht.
- Die Action ruft die öffentlichen Seiten des SIHF Game Center zurückhaltend ab
  (8 parallele Abrufe, nur offene und neue Spiele). Ändert die SIHF ihre
  Webseite, kann das Programm angepasst werden müssen – dann bleibt in der App
  einfach der letzte Stand stehen und die Action zeigt auf GitHub einen Fehler.
- Saisonwechsel: In `scraper/update.py` die Werte `ID_FIRST` / `ID_LAST_INITIAL`
  auf die neue Saison setzen (IDs beginnen mit dem Jahr, z. B. 2028…) und
  `data/cache.json` löschen.
