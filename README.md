# RECON-DL v2.0 — OSINT Image Reconnaissance Tool (Max Stealth Edition)

CTF / Security Training Tool zum Herunterladen öffentlich zugänglicher Facebook-Profilbilder — mit vollständiger Tor-Integration und maximaler Anonymität.

## Was ist neu in v2.0

Die v2.0 wurde nach einer vollständigen Red Team / Blue Team Analyse des eigenen Codes erstellt. Die v1.0 hatte zehn kritische Schwachstellen, die ein Security Engineer sofort gefunden hätte. Alle sind jetzt gepatcht:

**Gesamter Traffic läuft über Tor** — Browser und Downloads nutzen den Tor SOCKS5-Proxy. Ohne laufenden Tor-Dienst verweigert das Tool die Arbeit (Kill-Switch). DNS-Requests gehen ebenfalls über Tor (`socks5h://`), sodass der ISP nicht sieht, welche Seiten aufgerufen werden. Die Tor-Circuit wird automatisch alle 15 Downloads gewechselt, was bedeutet, dass Facebook verschiedene IP-Adressen sieht.

**Browser-Fingerprinting blockiert** — WebRTC ist deaktiviert (verhindert IP-Leak durch Peer-to-Peer), Canvas-Fingerprinting wird durch minimales Rauschen verfälscht, WebGL-Renderer/Vendor sind gefakt, und Hardware-Informationen (CPU-Kerne, RAM) werden standardisiert.

**Forensische Spurenbeseitigung** — Das Chrome-Profil wird in einem temporären Verzeichnis erstellt und beim Beenden sicher gelöscht. Timestamps im Terminal sind UTC statt lokaler Zeitzone. Das Manifest speichert keine URLs und keine Zeitstempel. Die Löschfunktion nutzt 3-Pass Overwrite (Nullen → Einsen → Zufallsdaten).

**Verbesserte Stealth-Engine** — Accept-Language rotiert zwischen verschiedenen Sprachen (v1.0 war immer `de-DE`). Bild-Downloads verwenden eigene Headers, die dem Sec-Fetch-Profil eines echten Browsers entsprechen.

## Setup

```bash
# 1. Tor installieren und starten
sudo apt install tor
sudo systemctl start tor

# 2. Python-Abhängigkeiten installieren
pip install -r requirements.txt

# 3. Chrome + Chromedriver (falls nicht vorhanden)
# Debian/Ubuntu/Kali:
sudo apt install chromium-browser chromium-chromedriver
# Arch:
sudo pacman -S chromium
# macOS:
brew install --cask chromium

# 4. Optional: Tor Circuit-Rotation aktivieren
# In /etc/tor/torrc hinzufügen:
#   ControlPort 9051
#   CookieAuthentication 1
# Dann: sudo systemctl restart tor

# 5. Optional: Analyse-Tools
sudo apt install exiftool steghide binwalk
pip install zsteg
```

## Tor-Verbindung prüfen

```bash
# Prüfe ob Tor läuft
sudo systemctl status tor

# Prüfe ob Traffic über Tor geht
curl --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip

# Erwartete Ausgabe: {"IsTor":true,"IP":"xxx.xxx.xxx.xxx"}
```

## Verwendung

```bash
# Interaktiver Modus (Menü)
python3 recon_dl_v2.py

# Direkt mit URL (Tor wird automatisch geprüft)
python3 recon_dl_v2.py --url https://facebook.com/ZIELPROFIL

# Eigener Output-Ordner
python3 recon_dl_v2.py -u https://facebook.com/ZIELPROFIL -o ./mein_ordner

# Bilder analysieren
python3 recon_dl_v2.py --analyze ./recon_loot

# Alles sicher löschen (3-Pass Overwrite)
python3 recon_dl_v2.py --wipe ./recon_loot

# Nur Tor-Status prüfen (im interaktiven Menü: Option 4)
python3 recon_dl_v2.py
```

## Features

**Tor-Integration** — Gesamter Traffic über Tor, DNS-Leak-Prevention via `socks5h://`, automatische Circuit-Rotation (neue IP alle 15 Downloads), Kill-Switch wenn Tor ausfällt.

**Anti-Fingerprinting** — WebRTC blockiert, WebGL-Renderer gefakt, Canvas-Rauschen, Hardware-Concurrency/DeviceMemory standardisiert, Navigator-Flags versteckt.

**Stealth-Engine** — Rotierende User-Agents und Accept-Languages, menschliche Delays mit Zufallsvariation, Bild-spezifische Sec-Fetch-Headers.

**Forensische Sicherheit** — Temporäres Browser-Profil (automatisch gelöscht), UTC-Timestamps, URL-freies Manifest, 3-Pass Secure Wipe mit `fsync`.

**OSINT-Features** — Lazy-Load Support durch automatisches Scrollen, Smart-Filtering (nur echte Fotos, keine UI-Elemente), Hash-basierte Dateinamen.

## Für CTF-Analyse danach

```bash
# EXIF-Metadaten (GPS, Kamera, Zeitstempel)
exiftool -r ./recon_loot/

# GPS-Koordinaten extrahieren
exiftool -gpslatitude -gpslongitude -filename ./recon_loot/*

# Steganografie
steghide info ./recon_loot/img_abc123.jpg
zsteg ./recon_loot/img_def456.png

# Versteckte Dateien
binwalk ./recon_loot/*

# Flags suchen
strings ./recon_loot/* | grep -iE 'flag|ctf|key|secret|password'
```

## Architektur

```
recon_dl_v2.py
├── TorManager          Tor-Verbindung, Circuit-Rotation, Kill-Switch
├── StealthEngine       Anti-Detection (UA, Delays, Headers, Sprache)
├── create_stealth_browser()  Chrome mit Anti-Fingerprinting über Tor
├── scroll_and_collect()      Lazy-Load Scraping mit Selenium
├── download_images()         Tor-proxied Downloads mit Circuit-Rotation
├── analyze_images()          OSINT-Hinweise (exiftool, steghide, binwalk)
└── secure_wipe()             3-Pass Overwrite + Verzeichnis löschen
```

## Hinweis

Dieses Tool ist ausschließlich für CTF-Challenges und autorisiertes Security Training gedacht. Nutzung nur gegen Ziele, für die eine explizite Genehmigung vorliegt.
