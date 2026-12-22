# 🎬 Film, TV & Kamera Jobs – Automatischer RSS-Feed

Dieses Git-Repository erstellt automatisch einen **RSS-2.0-Feed** (inkl. getrennter Rollen-Feeds und Web-Übersicht), der über **GitHub Actions zweimal täglich** nach neuen Stellenangeboten und Crew-Gesuchen in diesen Bereichen sucht:

- **Mediengestalter Bild und Ton** (inkl. Broadcast Operator, Sendestudio, Hauptschaltraum)
- **Kamera Operator** (Camera Operator, Kameramann/Kamerafrau, EB-Kamera, Live-/Studiokamera, DoP)
- **1. AC (Focus Puller)** & **2. AC** (1./2. Kameraassistent, Kameraassistenz, Schärfeassistenz, Materialassistent)

Läuft komplett **kostenlos auf GitHub** und nutzt ausschließlich die **Python-Standardbibliothek** (keine externen Pakete, keine API-Keys erforderlich).

---

## 📡 Angebundene Quellen

| Quelle | Typ | Fokus |
| --- | --- | --- |
| **Bundesagentur für Arbeit** | Offizielle REST API (`v6`) | Deutschlandweite Stellen bei Sendern, Studios, Dienstleistern & Produktionen |
| **dasauge (DE / AT / CH)** | Offizielle Atom-Feeds | Kreativ-, Film-, TV-, Streaming- & Videoproduktionen (DACH) |
| **XING Jobs** | Jobsuche (nach Datum) | ÖRR (z. B. SWR/ARD), TV-Studios, Kurzfilm-, Musical- & Broadcast-Jobs |
| **Kimeta** | Meta-Suchmaschine | Aggregiert u. a. UFA, Broadcast-Operators, StepStone & Firmenportale |
| **Jobware** | Fach-Stellenbörse | Sender (z. B. Deutsche Welle), Medienhäuser & Produktionsfirmen |
| **RTL / UFA Karriere** | Direktes Konzernportal | Direkte Ausschreibungen inkl. Hauptschaltraum / Tagessatzbasis |
| **slashCAM Forum (`f=50`)** | Crew- & Job-Börse | Freiberufliche Set-Jobs (Kameraassistenz, Backup-Kameramann, Live-Kamera) |
| **film-tv-video.de** | Offizielle WP REST API | Fachportal für Broadcast-, Film- & Videotechnik |
| **StagePool Deutschland** | Offizieller RSS-Feed | Film-/TV-Crew-Ausschreibungen (strikt gefiltert, ohne Darsteller-Noise) |
| **Adzuna DE** *(optional)* | REST API via Secrets | Zusätzliche Reichweite, falls `ADZUNA_APP_ID` & `ADZUNA_APP_KEY` gesetzt werden |

> **Wichtiger Branchen-Hinweis zu Crew United:**
> Für kurzfristige freiberufliche Set-Buchungen als **1. AC (Focus Puller)** oder **2. AC** ist [Crew United](https://www.crew-united.com/de/jobs/) im DACH-Raum die wichtigste Plattform. Da die Crew-United-Jobbörse einen eingeloggten Account voraussetzt, kann sie nicht anonym gescrapt werden – dieser RSS-Feed ergänzt Crew United optimal um alle öffentlich zugänglichen Quellen.

---

## 🚀 Einrichtung auf GitHub (in 3 Minuten)

### 1. Neues GitHub-Repository anlegen und Code pushen

```bash
cd film-jobs-rss
git remote add origin https://github.com/<DEIN-USERNAME>/film-jobs-rss.git
git push -u origin main
```

### 2. GitHub Pages aktivieren (für die RSS-Feed-URLs)

1. Öffne dein Repo auf GitHub → **Settings** → **Pages**.
2. Wähle unter **Build and deployment**:
   - **Source:** `Deploy from a branch`
   - **Branch:** `main` und Ordner `/docs`
3. Klicke auf **Save**.

### 3. RSS-Feed im Reader abonnieren

Nach ca. 1 Minute stehen deine Feeds unter folgenden URLs bereit (in NetNewsWire, Feedly, Reeder, Inoreader, Thunderbird, FreshRSS usw.):

- **Alle Jobs (Kombi-Feed):**
  `https://<DEIN-USERNAME>.github.io/film-jobs-rss/feed.xml`
- **Nur Mediengestalter Bild & Ton:**
  `https://<DEIN-USERNAME>.github.io/film-jobs-rss/feed-mediengestalter.xml`
- **Nur Kamera Operator / DoP:**
  `https://<DEIN-USERNAME>.github.io/film-jobs-rss/feed-camera-operator.xml`
- **Nur 1. AC (Focus Puller) & 2. AC:**
  `https://<DEIN-USERNAME>.github.io/film-jobs-rss/feed-ac.xml`
- **Web-Übersicht mit Such- & Filterfunktion:**
  `https://<DEIN-USERNAME>.github.io/film-jobs-rss/`

*(Alternativ funktioniert auch ohne GitHub Pages direkt die Raw-URL: `https://raw.githubusercontent.com/<DEIN-USERNAME>/film-jobs-rss/main/docs/feed.xml`)*

---

## ⏰ Zeitplan (2× täglich)

In [`.github/workflows/update-feed.yml`](.github/workflows/update-feed.yml) ist der Cron-Job vorkonfiguriert:

- **07:00 UTC** (08:00 MEZ / 09:00 MESZ)
- **17:00 UTC** (18:00 MEZ / 19:00 MESZ)

Außerdem kannst du den Lauf jederzeit manuell unter **Actions → Update Film & Camera Jobs RSS Feed → Run workflow** starten.

---

## ⚙️ Anpassungen (`config.json`)

Alle Filter lassen sich ohne Programmierkenntnisse in [`config.json`](config.json) anpassen:

- **`exclude_ausbildung_and_praktikum`**: Standardmäßig `true` (blendet Ausbildungs- & Praktikumsstellen aus). Auf `false` setzen, falls du auch Ausbildungen/Praktika sehen möchtest.
- **`include_locations`**: Leer `[]` = gesamter DACH-Raum. Beispiel für gezielte Regionen: `["Berlin", "Köln", "München", "Hamburg"]`.
- **`extra_include_keywords` / `extra_exclude_keywords`**: Zusätzliche Such- oder Ausschlussbegriffe.
- **`sources`**: Einzelne Quellen bequem per `true` / `false` aktivieren oder deaktivieren.

---

## 💻 Lokal ausführen & testen

```bash
# Feeds lokal aktualisieren
python3 -m src.main

# Unit-Tests ausführen
python3 -m unittest discover -s tests -v
```
