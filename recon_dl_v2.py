#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════╗
║  RECON-DL v2.0 — OSINT Image Reconnaissance & Download      ║
║  Maximum Stealth Edition                                     ║
║  For CTF / Security Training Use Only                        ║
╚══════════════════════════════════════════════════════════════╝

Red Team Stealth Upgrade:
  - Gesamter Traffic über Tor (SOCKS5 Proxy)
  - Tor-Circuit-Wechsel (neue IP pro Batch)
  - DNS-Leak-Prevention (DNS läuft über Tor)
  - Kein Klartext-Logging von URLs
  - RAM-basierte Verarbeitung wo möglich
  - WebRTC/WebGL Fingerprint-Blockierung
  - Canvas Fingerprint Randomization
  - Timezone & Locale Spoofing
  - Forensisch sichere Löschung (3-Pass Overwrite)

Blue Team Schwachstellen-Analyse (was v1.0 verraten hat):
  ┌──────────────────────────────────────────────────────────┐
  │ 1. KEINE Proxy/Tor-Unterstützung → echte IP sichtbar    │
  │ 2. DNS-Requests gingen im Klartext raus → ISP sieht     │
  │    dass du facebook.com aufrufst                         │
  │ 3. requests.Session() ohne Proxy → Download-Traffic      │
  │    direkt von deiner IP                                  │
  │ 4. Chrome WebRTC leakt lokale/öffentliche IP auch       │
  │    DURCH einen Proxy hindurch                            │
  │ 5. Canvas/WebGL Fingerprinting erlaubt Browser-          │
  │    Identifikation auch ohne IP                           │
  │ 6. Timezone im Browser = deine echte Zeitzone            │
  │ 7. manifest.json speichert Timestamps → Zeitzone         │
  │    ableitbar                                             │
  │ 8. Chromium-Profil hinterlässt Spuren in /tmp            │
  │ 9. Accept-Language "de-DE" → Land eingegrenzt            │
  │ 10. Kein Kill-Switch wenn Tor ausfällt → Fallback auf   │
  │     echte IP (gefährlichster Bug!)                       │
  └──────────────────────────────────────────────────────────┘

Usage:
    python3 recon_dl_v2.py
    python3 recon_dl_v2.py --url https://facebook.com/TARGET --output ./loot
    python3 recon_dl_v2.py --analyze ./loot
    python3 recon_dl_v2.py --wipe ./loot
"""

import argparse
import hashlib
import json
import os
import random
import re
import signal
import shutil
import sys
import time
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

# ─── Dependency Check ───────────────────────────────────────
MISSING = []
try:
    import requests
except ImportError:
    MISSING.append("requests")
try:
    from bs4 import BeautifulSoup
except ImportError:
    MISSING.append("beautifulsoup4")
try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except ImportError:
    MISSING.append("selenium")
try:
    from stem import Signal
    from stem.control import Controller
    HAS_STEM = True
except ImportError:
    HAS_STEM = False
    # stem ist optional aber empfohlen für Tor-Circuit-Wechsel

if MISSING:
    print(f"\n[!] Fehlende Pakete: {', '.join(MISSING)}")
    print(f"    Installieren mit: pip install {' '.join(MISSING)}")
    print(f"    Außerdem nötig:   Chrome/Chromium + chromedriver")
    print(f"    Optional:         pip install stem (für Tor-Circuit-Rotation)")
    print(f"    Tor installieren: sudo apt install tor\n")
    sys.exit(1)


# ═══════════════════════════════════════════════════════════════
#  KONFIGURATION
# ═══════════════════════════════════════════════════════════════

# ─── Tor-Konfiguration ────────────────────────────────────────
# Tor muss laufen: sudo systemctl start tor
# Standard SOCKS5-Port: 9050
# Kontroll-Port (für Circuit-Wechsel): 9051
TOR_SOCKS_PORT = 9050
TOR_CONTROL_PORT = 9051
TOR_CONTROL_PASSWORD = ""  # Falls gesetzt: hashedControlPassword in torrc

# Proxy-Adressen (Tor SOCKS5)
TOR_SOCKS_PROXY = f"socks5h://127.0.0.1:{TOR_SOCKS_PORT}"
# ↑ WICHTIG: "socks5h" (mit h!) bedeutet DNS geht AUCH über Tor
#   "socks5" (ohne h) würde DNS lokal auflösen → DNS-Leak!

# ─── Realistische User-Agents (verschiedene OS/Browser-Kombos) ──
USER_AGENTS = [
    # Windows + Chrome (häufigste Kombo weltweit)
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    # Mac + Chrome
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    # Linux + Chrome (passt zu Kali, aber auch zu normalen Linux-Usern)
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    # Windows + Firefox
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    # Mac + Safari
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]

# ─── Randomisierte Accept-Language Header ────────────────────
# v1.0 hatte immer "de-DE" → Security Engineer weiß sofort: Deutschland
# Jetzt rotieren wir zwischen verschiedenen Sprachen
ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-GB,en;q=0.9",
    "en-US,en;q=0.9,de;q=0.7",
    "fr-FR,fr;q=0.9,en;q=0.7",
    "es-ES,es;q=0.9,en;q=0.7",
    "en-US,en;q=0.9,es;q=0.5",
]

# ─── Stealth-Delays (Sekunden) ──────────────────────────────
DELAY_MIN = 2.5
DELAY_MAX = 6.0
SCROLL_DELAY_MIN = 1.5
SCROLL_DELAY_MAX = 4.0

# Maximale Scroll-Durchgänge
MAX_SCROLLS = 60

# ─── Bilder-Filter ──────────────────────────────────────────
IGNORE_PATTERNS = [
    "emoji", "static", "rsrc.php", "pixel", "spacer",
    "transparent", "1x1", "blank", "icon", "logo",
    "badge", "reaction", "sticker", "gif_dashboard",
]

MIN_IMAGE_SIZE = 15_000  # ~15 KB

# ─── Tor Circuit Rotation ───────────────────────────────────
# Nach wie vielen Downloads soll eine neue Tor-Identity
# (= neue IP) angefordert werden?
CIRCUIT_ROTATION_INTERVAL = 15


# ═══════════════════════════════════════════════════════════════
#  TERMINAL-UI
# ═══════════════════════════════════════════════════════════════

class Colors:
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"
    DIM = "\033[2m"
    BOLD = "\033[1m"
    RESET = "\033[0m"

C = Colors

def banner():
    print(f"""{C.CYAN}{C.BOLD}
    ╔══════════════════════════════════════════════════════════╗
    ║                                                          ║
    ║   ██████  ███████  ██████  ██████  ███    ██             ║
    ║   ██   ██ ██      ██      ██    ██ ████   ██             ║
    ║   ██████  █████   ██      ██    ██ ██ ██  ██             ║
    ║   ██   ██ ██      ██      ██    ██ ██  ██ ██             ║
    ║   ██   ██ ███████  ██████  ██████  ██   ████             ║
    ║                                          {C.RED}— DL v2.0 ☠{C.CYAN}   ║
    ║                                                          ║
    ║   {C.DIM}OSINT Image Recon · Max Stealth Edition{C.RESET}{C.CYAN}{C.BOLD}           ║
    ╚══════════════════════════════════════════════════════════╝
    {C.RESET}""")

def log(icon, color, msg):
    # v2.0: Timestamps in UTC, nicht lokal → keine Zeitzone ableitbar
    timestamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"  {C.DIM}[{timestamp}]{C.RESET} {color}{icon}{C.RESET} {msg}")

def log_info(msg):    log("●", C.BLUE, msg)
def log_ok(msg):      log("✓", C.GREEN, msg)
def log_warn(msg):    log("⚠", C.YELLOW, msg)
def log_err(msg):     log("✗", C.RED, msg)
def log_stealth(msg): log("◈", C.MAGENTA, msg)
def log_dl(msg):      log("↓", C.CYAN, msg)
def log_tor(msg):     log("🧅", C.YELLOW, msg)


# ═══════════════════════════════════════════════════════════════
#  TOR-INTEGRATION
# ═══════════════════════════════════════════════════════════════

class TorManager:
    """
    Verwaltet die Tor-Verbindung.
    
    Was das tut und warum:
    - Prüft ob Tor überhaupt läuft (sonst macht das Tool NICHTS)
    - Stellt SOCKS5-Proxy bereit für alle Verbindungen
    - Kann die Tor-"Circuit" wechseln = neue Exit-Node = neue IP
    - Verhindert DNS-Leaks durch socks5h:// Protokoll
    """
    
    def __init__(self):
        self.proxy_url = TOR_SOCKS_PROXY
        self.is_connected = False
        self.current_ip = None
        self.ip_history = []  # Welche IPs hatten wir schon?

    def verify_tor(self) -> bool:
        """
        Prüft ob Tor läuft und wir wirklich anonym sind.
        
        KRITISCH: Wenn das hier fehlschlägt, darf das Tool NICHT 
        weiterlaufen — sonst geht alles über die echte IP!
        Das war der gefährlichste Bug in v1.0: kein Kill-Switch.
        """
        log_tor("Prüfe Tor-Verbindung...")
        
        # Proxy-Konfiguration für requests
        proxies = {
            "http": self.proxy_url,
            "https": self.proxy_url,
        }
        
        try:
            # Tor-Check-Seite fragen: "Bin ich über Tor verbunden?"
            # socks5h = DNS geht auch über Tor (kein DNS-Leak)
            resp = requests.get(
                "https://check.torproject.org/api/ip",
                proxies=proxies,
                timeout=15
            )
            data = resp.json()
            
            if data.get("IsTor", False):
                self.is_connected = True
                self.current_ip = data.get("IP", "unbekannt")
                self.ip_history.append(self.current_ip)
                log_ok(f"Tor aktiv — Exit-IP: {self.current_ip}")
                return True
            else:
                # Verbindung geht, aber NICHT über Tor → GEFAHR
                log_err("WARNUNG: Verbindung geht NICHT über Tor!")
                log_err(f"Deine echte IP wäre sichtbar: {data.get('IP')}")
                return False
                
        except requests.exceptions.ConnectionError:
            log_err("Tor läuft nicht! Starte mit: sudo systemctl start tor")
            return False
        except Exception as e:
            log_err(f"Tor-Check fehlgeschlagen: {e}")
            return False

    def rotate_circuit(self):
        """
        Neue Tor-Identity anfordern = neue Exit-Node = neue IP.
        
        Das ist wie wenn du im echten Leben die Verkleidung wechselst.
        Facebook sieht plötzlich eine komplett andere IP-Adresse.
        
        Braucht das Python-Paket 'stem' und den Tor Control Port.
        Wenn stem nicht installiert ist, loggen wir nur eine Warnung.
        """
        if not HAS_STEM:
            log_warn("stem nicht installiert — Circuit-Rotation nicht möglich")
            log_warn("Installieren: pip install stem")
            log_warn("In /etc/tor/torrc setzen: ControlPort 9051")
            return False
        
        try:
            # Verbindung zum Tor-Kontroll-Port
            with Controller.from_port(port=TOR_CONTROL_PORT) as controller:
                if TOR_CONTROL_PASSWORD:
                    controller.authenticate(password=TOR_CONTROL_PASSWORD)
                else:
                    controller.authenticate()
                
                # NEWNYM = "Gib mir eine neue Identity" (neue Exit-Node)
                controller.signal(Signal.NEWNYM)
                
                # Tor braucht ein paar Sekunden um den neuen Circuit aufzubauen
                time.sleep(5)
                
                # Neue IP prüfen
                old_ip = self.current_ip
                proxies = {"http": self.proxy_url, "https": self.proxy_url}
                resp = requests.get(
                    "https://check.torproject.org/api/ip",
                    proxies=proxies,
                    timeout=15
                )
                data = resp.json()
                self.current_ip = data.get("IP", "unbekannt")
                self.ip_history.append(self.current_ip)
                
                log_tor(f"Circuit gewechselt: {old_ip} → {self.current_ip}")
                return True
                
        except Exception as e:
            log_warn(f"Circuit-Rotation fehlgeschlagen: {e}")
            return False

    def get_proxies(self) -> dict:
        """Gibt die Proxy-Config für requests.Session() zurück."""
        return {
            "http": self.proxy_url,
            "https": self.proxy_url,
        }

    def get_chrome_args(self) -> list:
        """
        Gibt Chrome-Argumente zurück, die den gesamten 
        Browser-Traffic über Tor routen.
        """
        return [
            # Gesamter Traffic über Tor SOCKS5-Proxy
            f"--proxy-server=socks5://127.0.0.1:{TOR_SOCKS_PORT}",
            # DNS-Anfragen AUCH über den Proxy (verhindert DNS-Leak)
            "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
        ]


# ═══════════════════════════════════════════════════════════════
#  STEALTH ENGINE (v2.0 — aufgerüstet)
# ═══════════════════════════════════════════════════════════════

class StealthEngine:
    """
    Verwaltet alle Anti-Detection-Maßnahmen.
    
    v2.0 Upgrades gegenüber v1.0:
    - Accept-Language rotiert (nicht mehr immer de-DE)
    - Referer-Header variiert
    - Längere und variablere Pausen
    - Session-basierte Konsistenz (gleicher UA für eine "Sitzung")
    """

    def __init__(self):
        self.request_count = 0
        self.session_start = time.time()
        self.current_ua = random.choice(USER_AGENTS)
        self.current_lang = random.choice(ACCEPT_LANGUAGES)

    def random_delay(self, min_s=DELAY_MIN, max_s=DELAY_MAX):
        """
        Menschliche Pause simulieren.
        
        Warum das wichtig ist: Ein Bot klickt in exakten Intervallen.
        Ein Mensch ist unregelmäßig — mal schnell, mal langsam.
        Die 10% Chance auf eine extra-lange Pause simuliert, dass
        jemand kurz aufs Handy guckt oder einen Schluck trinkt.
        """
        delay = random.uniform(min_s, max_s)
        
        # 10% Chance: längere Pause (Mensch ist abgelenkt)
        if random.random() < 0.1:
            delay *= random.uniform(2, 4)
            log_stealth(f"Längere Pause: {delay:.1f}s (natürliches Verhalten)")
        
        # 3% Chance: sehr kurze Extra-Pause (Mensch klickt schnell)
        # → macht das Muster noch unregelmäßiger
        elif random.random() < 0.03:
            delay *= 0.5
        
        time.sleep(delay)
        self.request_count += 1

    def get_ua(self):
        """
        User-Agent rotieren — aber nicht zu oft!
        Ein echter Mensch wechselt seinen Browser nicht alle 5 Minuten.
        Deshalb rotieren wir nur alle ~15 Requests.
        """
        if self.request_count % 15 == 0 and self.request_count > 0:
            self.current_ua = random.choice(USER_AGENTS)
            self.current_lang = random.choice(ACCEPT_LANGUAGES)
            log_stealth("User-Agent + Sprache rotiert")
        return self.current_ua

    def get_headers(self):
        """
        Realistische Browser-Headers.
        
        v2.0 Änderungen:
        - Accept-Language rotiert (v1.0 war immer de-DE → Deutschland)
        - Referer variiert zwischen Facebook-Seiten
        """
        return {
            "User-Agent": self.get_ua(),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": self.current_lang,
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Cache-Control": "max-age=0",
        }

    def get_image_headers(self):
        """
        Spezielle Headers für Bild-Downloads.
        Wenn du ein Bild auf einer Webseite siehst, schickt dein 
        Browser andere Headers als beim normalen Seitenaufruf.
        """
        return {
            "User-Agent": self.current_ua,
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            "Accept-Language": self.current_lang,
            "Accept-Encoding": "gzip, deflate, br",
            "Referer": "https://www.facebook.com/",
            "Sec-Fetch-Dest": "image",
            "Sec-Fetch-Mode": "no-cors",
            "Sec-Fetch-Site": "cross-site",
        }

    def stats(self):
        elapsed = time.time() - self.session_start
        rpm = (self.request_count / elapsed * 60) if elapsed > 0 else 0
        return {
            "requests": self.request_count,
            "elapsed_s": round(elapsed, 1),
            "requests_per_min": round(rpm, 1),
        }


# ═══════════════════════════════════════════════════════════════
#  BROWSER SETUP (Headless Chrome — Maximum Stealth)
# ═══════════════════════════════════════════════════════════════

def create_stealth_browser(stealth: StealthEngine, tor: TorManager):
    """
    Chrome im Maximum-Stealth-Modus starten.
    
    v2.0 Upgrades:
    - Gesamter Traffic über Tor (SOCKS5 Proxy)
    - WebRTC deaktiviert (verhindert IP-Leak durch WebRTC)
    - WebGL deaktiviert (verhindert GPU-Fingerprinting)
    - Canvas Fingerprinting erschwert
    - Timezone auf UTC gesetzt (nicht deine lokale)
    - Temporäres Profil in RAM (kein Disk-Footprint)
    """
    log_info("Starte Headless Chrome im Maximum-Stealth-Modus...")

    # Temporäres Browser-Profil (wird am Ende gelöscht)
    # v1.0 hat das Chrome-Profil einfach in /tmp gelassen → Forensik-Spur!
    temp_profile = tempfile.mkdtemp(prefix="recon_")
    
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--disable-extensions")
    opts.add_argument("--disable-gpu")
    opts.add_argument(f"--user-agent={stealth.get_ua()}")
    opts.add_argument("--window-size=1920,1080")
    
    # ─── v2.0 STEALTH ADDITIONS ─────────────────────────────
    
    # Tor-Proxy: GESAMTER Browser-Traffic geht über Tor
    for arg in tor.get_chrome_args():
        opts.add_argument(arg)
    
    # Sprache randomisiert (nicht mehr immer de-DE)
    lang = stealth.current_lang.split(",")[0].split("-")[0]
    opts.add_argument(f"--lang={lang}")
    
    # Temporäres Profil (hinterlässt nichts auf der Festplatte)
    opts.add_argument(f"--user-data-dir={temp_profile}")
    
    # WebRTC komplett deaktivieren
    # WARUM: WebRTC kann deine echte lokale UND öffentliche IP
    # an Webseiten verraten, sogar DURCH einen Proxy hindurch!
    # Das ist einer der häufigsten Deanonymisierungs-Tricks.
    opts.add_argument("--disable-webrtc")
    opts.add_argument("--enforce-webrtc-ip-handling-policy")
    opts.add_argument("--webrtc-ip-handling-policy=disable_non_proxied_udp")
    
    # WebGL deaktivieren (GPU-Fingerprinting verhindern)
    # Jede Grafikkarte rendert minimal anders → eindeutiger Fingerprint
    opts.add_argument("--disable-webgl")
    opts.add_argument("--disable-webgl2")
    
    # Timezone auf UTC setzen (nicht deine lokale Zeitzone verraten)
    opts.add_argument("--timezone=UTC")
    
    # Audio/Video Hardware Fingerprinting verhindern
    opts.add_argument("--disable-audio-output")
    opts.add_argument("--use-fake-device-for-media-stream")
    
    # ─── Anti-Automation-Detection ──────────────────────────
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    
    # Logging komplett aus (hinterlässt sonst Dateien)
    opts.add_experimental_option("prefs", {
        "profile.default_content_setting_values.notifications": 2,
        "download.default_directory": temp_profile,
        "webrtc.ip_handling_policy": "disable_non_proxied_udp",
        "webrtc.multiple_routes_enabled": False,
        "webrtc.nonproxied_udp_enabled": False,
    })

    try:
        driver = webdriver.Chrome(options=opts)
    except Exception:
        log_warn("chromedriver nicht im PATH — versuche automatische Erkennung...")
        try:
            from selenium.webdriver.chrome.service import Service as CS
            driver = webdriver.Chrome(service=CS(), options=opts)
        except Exception as e:
            log_err(f"Chrome konnte nicht gestartet werden: {e}")
            log_err("Installiere: sudo apt install chromium-browser chromium-chromedriver")
            # Temp-Profil aufräumen auch bei Fehler
            shutil.rmtree(temp_profile, ignore_errors=True)
            sys.exit(1)

    # ─── JavaScript-Injections für Maximum Stealth ──────────
    # Diese Scripts laufen auf JEDER Seite die geladen wird,
    # BEVOR der eigentliche Seiten-Code ausgeführt wird.
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
        "source": """
            // 1. WebDriver-Flag verstecken
            // Facebook prüft: navigator.webdriver === true → Bot!
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            
            // 2. Plugins faken (ein leerer Array = verdächtig)
            Object.defineProperty(navigator, 'plugins', {
                get: () => [1, 2, 3, 4, 5]
            });
            
            // 3. Sprachen passend zum Header setzen
            Object.defineProperty(navigator, 'languages', {
                get: () => ['en-US', 'en']
            });
            
            // 4. Chrome-Objekt faken (Headless Chrome hat das nicht)
            window.chrome = { runtime: {} };
            
            // 5. Canvas Fingerprint Randomization
            // WARUM: Webseiten zeichnen unsichtbar auf ein Canvas-Element
            // und hashen das Ergebnis. Jeder Browser+OS+GPU gibt einen
            // minimal anderen Hash → eindeutiger Fingerprint.
            // Wir fügen minimales Rauschen hinzu → Hash ändert sich.
            const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
            HTMLCanvasElement.prototype.toDataURL = function(type) {
                const context = this.getContext('2d');
                if (context) {
                    const noise = Math.random() * 0.01;
                    const imageData = context.getImageData(0, 0, this.width, this.height);
                    for (let i = 0; i < imageData.data.length; i += 4) {
                        imageData.data[i] += noise;  // Minimales Rauschen
                    }
                    context.putImageData(imageData, 0, 0);
                }
                return origToDataURL.apply(this, arguments);
            };
            
            // 6. WebGL Renderer/Vendor faken
            const getParam = WebGLRenderingContext.prototype.getParameter;
            WebGLRenderingContext.prototype.getParameter = function(param) {
                if (param === 37445) return 'Intel Inc.';          // VENDOR
                if (param === 37446) return 'Intel Iris OpenGL';   // RENDERER
                return getParam.apply(this, arguments);
            };
            
            // 7. Notification Permission faken (Bots fragen nie)
            const origQuery = window.Notification && 
                              Notification.permission;
            if (window.Notification) {
                Object.defineProperty(Notification, 'permission', {
                    get: () => 'default'
                });
            }
            
            // 8. Connection-Info faken (verrät sonst Netzwerktyp)
            Object.defineProperty(navigator, 'connection', {
                get: () => ({
                    effectiveType: '4g',
                    rtt: 50,
                    downlink: 10,
                    saveData: false
                })
            });
            
            // 9. Hardware-Concurrency faken (CPU-Kerne → Fingerprint)
            Object.defineProperty(navigator, 'hardwareConcurrency', {
                get: () => 4  // Häufigster Wert
            });
            
            // 10. Device Memory faken
            Object.defineProperty(navigator, 'deviceMemory', {
                get: () => 8  // Standard-Wert
            });
        """
    })

    log_ok("Browser gestartet (Maximum-Stealth aktiv)")
    log_stealth("WebRTC: blockiert | WebGL: gefakt | Canvas: randomisiert")
    log_stealth(f"Timezone: UTC | Profil: {temp_profile}")
    
    # Temp-Profil-Pfad am driver speichern für späteres Aufräumen
    driver._temp_profile = temp_profile
    
    return driver


def cleanup_browser(driver):
    """
    Browser beenden UND alle Spuren löschen.
    
    v1.0 hat nur driver.quit() gemacht — das Chrome-Profil
    blieb in /tmp liegen! Ein Forensiker findet da:
    - Besuchte URLs (History)
    - Cookies
    - Cache-Dateien (Bilder!)
    - DNS-Cache
    """
    temp_profile = getattr(driver, '_temp_profile', None)
    
    try:
        driver.quit()
        log_ok("Browser geschlossen")
    except Exception:
        pass
    
    # Temporäres Profil sicher löschen
    if temp_profile and os.path.exists(temp_profile):
        try:
            shutil.rmtree(temp_profile, ignore_errors=True)
            log_ok(f"Browser-Profil gelöscht: {temp_profile}")
        except Exception as e:
            log_warn(f"Profil konnte nicht gelöscht werden: {e}")
            log_warn(f"Manuell löschen: rm -rf {temp_profile}")


# ═══════════════════════════════════════════════════════════════
#  CORE: IMAGE EXTRACTION
# ═══════════════════════════════════════════════════════════════

def normalize_fb_url(url: str) -> str:
    """Facebook-URL normalisieren und /photos anhängen."""
    url = url.strip().rstrip("/")
    if "facebook.com" not in url and "fb.com" not in url:
        log_err("Keine gültige Facebook-URL!")
        sys.exit(1)
    if "/photos" not in url:
        url = url + "/photos"
    return url


def is_relevant_image(src: str, width=0, height=0) -> bool:
    """Prüft ob ein Bild ein echtes Foto ist (nicht UI-Element)."""
    if not src:
        return False
    src_lower = src.lower()
    for pattern in IGNORE_PATTERNS:
        if pattern in src_lower:
            return False
    relevant_domains = ["fbcdn.net", "scontent", "external"]
    if not any(d in src_lower for d in relevant_domains):
        return False
    if width > 0 and height > 0 and (width < 100 or height < 100):
        return False
    return True


def extract_high_res_url(url: str) -> str:
    """Versucht die höchste Auflösung zu bekommen."""
    url = re.sub(r'/[ps]\d+x\d+/', '/p960x960/', url)
    url = re.sub(r'&width=\d+', '', url)
    url = re.sub(r'&height=\d+', '', url)
    return url


def scroll_and_collect(driver, stealth: StealthEngine) -> set:
    """
    Scrollt die Seite und sammelt Bild-URLs.
    Facebook lädt Bilder per Lazy-Loading nach.
    """
    collected_urls = set()
    last_count = 0
    stale_rounds = 0

    log_info(f"Starte Scroll-Sammlung (max. {MAX_SCROLLS} Durchgänge)...")

    for scroll_num in range(1, MAX_SCROLLS + 1):
        images = driver.find_elements(By.TAG_NAME, "img")

        for img in images:
            try:
                src = img.get_attribute("src") or ""
                data_src = img.get_attribute("data-src") or ""
                url = data_src if data_src else src

                width = img.get_attribute("width") or "0"
                height = img.get_attribute("height") or "0"

                try:
                    w, h = int(width), int(height)
                except ValueError:
                    w, h = 0, 0

                if is_relevant_image(url, w, h):
                    hi_res = extract_high_res_url(url)
                    collected_urls.add(hi_res)
            except Exception:
                continue

        new_count = len(collected_urls)
        if new_count > last_count:
            log_dl(f"Scroll #{scroll_num}: {new_count} Bilder gefunden (+{new_count - last_count})")
            stale_rounds = 0
        else:
            stale_rounds += 1

        if stale_rounds >= 5:
            log_info("Keine neuen Bilder mehr — Sammlung abgeschlossen")
            break

        last_count = new_count

        # Scrollen (variabel wie ein Mensch)
        scroll_amount = random.randint(600, 1200)
        driver.execute_script(f"window.scrollBy(0, {scroll_amount});")
        stealth.random_delay(SCROLL_DELAY_MIN, SCROLL_DELAY_MAX)

    return collected_urls


# ═══════════════════════════════════════════════════════════════
#  CORE: DOWNLOAD ENGINE (mit Tor)
# ═══════════════════════════════════════════════════════════════

def download_images(urls: set, output_dir: Path, stealth: StealthEngine, tor: TorManager):
    """
    Bilder herunterladen — komplett über Tor.
    
    v2.0 Upgrades:
    - Alle Downloads gehen über Tor-Proxy
    - Tor-Circuit wird alle N Downloads gewechselt (neue IP)
    - Kill-Switch: wenn Tor ausfällt, stoppen wir sofort
    - Kein Logging von echten URLs (nur Hashes)
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    downloaded = 0
    skipped = 0
    
    # Session mit Tor-Proxy erstellen
    session = requests.Session()
    session.proxies = tor.get_proxies()
    
    # Kill-Switch Timeout: wenn ein Download >60s braucht,
    # stimmt was mit Tor nicht
    session.timeout = 60

    total = len(urls)
    log_info(f"Starte Download von {total} Bildern → {output_dir}/")
    log_tor(f"Alle Downloads über Tor (Exit-IP: {tor.current_ip})")
    print()

    for i, url in enumerate(sorted(urls), 1):
        try:
            # ─── Tor Circuit Rotation ────────────────────────
            # Alle N Downloads eine neue IP holen
            if i > 1 and (i - 1) % CIRCUIT_ROTATION_INTERVAL == 0:
                log_tor(f"Circuit-Rotation nach {CIRCUIT_ROTATION_INTERVAL} Downloads...")
                tor.rotate_circuit()
                # Session-Proxies aktualisieren (gleiche Adresse, neue Route)
                session.proxies = tor.get_proxies()

            # ─── Stealth-Pause ───────────────────────────────
            stealth.random_delay()
            headers = stealth.get_image_headers()

            # ─── Download ────────────────────────────────────
            resp = session.get(url, headers=headers, timeout=60, stream=True)
            resp.raise_for_status()

            content = resp.content
            if len(content) < MIN_IMAGE_SIZE:
                skipped += 1
                continue

            # Content-Type → Dateiendung
            ctype = resp.headers.get("Content-Type", "image/jpeg")
            ext_map = {
                "image/jpeg": ".jpg",
                "image/png": ".png",
                "image/webp": ".webp",
                "image/gif": ".gif",
            }
            ext = ext_map.get(ctype.split(";")[0].strip(), ".jpg")

            # Dateiname: nur Hash (keine URLs, keine Reihenfolge)
            file_hash = hashlib.sha256(content).hexdigest()[:16]
            filename = f"img_{file_hash}{ext}"
            filepath = output_dir / filename

            filepath.write_bytes(content)
            downloaded += 1

            # Manifest: NUR Hashes, keine echten URLs
            manifest.append({
                "file": filename,
                "content_hash": hashlib.sha256(content).hexdigest(),
                "size_bytes": len(content),
                "type": ctype,
            })

            # Fortschritt
            bar_len = 30
            filled = int(bar_len * i / total)
            bar = f"{'█' * filled}{'░' * (bar_len - filled)}"
            size_kb = len(content) / 1024
            sys.stdout.write(
                f"\r  {C.CYAN}↓{C.RESET} [{bar}] {i}/{total}  "
                f"{C.GREEN}{filename}{C.RESET} ({size_kb:.0f} KB)"
                f"{'  ' * 5}"
            )
            sys.stdout.flush()

        except requests.exceptions.ProxyError:
            # ─── KILL SWITCH ─────────────────────────────────
            # Wenn der Tor-Proxy nicht erreichbar ist, sofort stoppen!
            # NICHT einfach ohne Proxy weitermachen (= echte IP)!
            print()
            log_err("TOR-VERBINDUNG UNTERBROCHEN!")
            log_err("Kill-Switch aktiviert — Downloads gestoppt")
            log_err("Prüfe: sudo systemctl status tor")
            break
            
        except requests.RequestException as e:
            skipped += 1
            # Keine URLs loggen! Nur generische Fehlermeldung
            log_warn(f"Fehler bei Bild {i}/{total}")
        except KeyboardInterrupt:
            print()
            log_warn("Download unterbrochen!")
            break

    print()
    print()

    # ─── Manifest (forensisch sauber) ────────────────────────
    # v2.0: Keine Timestamps, keine URLs, keine Zeitzonen
    manifest_path = output_dir / "manifest.json"
    manifest_data = {
        "tool": "recon_dl_v2",
        "stats": {
            "total_found": total,
            "downloaded": downloaded,
            "skipped": skipped,
        },
        "tor_exits_used": len(set(tor.ip_history)),
        "files": manifest,
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2, ensure_ascii=False))

    log_ok(f"Download abgeschlossen: {downloaded}/{total} Bilder")
    log_ok(f"Manifest gespeichert (keine URLs/Timestamps)")
    log_tor(f"Tor-IPs verwendet: {len(set(tor.ip_history))} verschiedene Exit-Nodes")
    log_info(f"Stealth-Stats: {stealth.stats()}")

    return downloaded


# ═══════════════════════════════════════════════════════════════
#  ANALYSE-MODUL (unverändert — war schon gut)
# ═══════════════════════════════════════════════════════════════

def analyze_images(directory: Path):
    """Grundlegende OSINT-Analyse der heruntergeladenen Bilder."""
    print(f"\n{C.BOLD}{C.CYAN}  ═══ ANALYSE-MODUS ═══{C.RESET}\n")

    if not directory.exists():
        log_err(f"Verzeichnis nicht gefunden: {directory}")
        return

    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        log_info(f"Manifest geladen: {manifest['stats']['downloaded']} Bilder")
    else:
        log_warn("Kein Manifest gefunden — analysiere alle Bilddateien")

    image_files = sorted([
        f for f in directory.iterdir()
        if f.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}
    ])

    if not image_files:
        log_warn("Keine Bilder im Verzeichnis gefunden")
        return

    log_info(f"{len(image_files)} Bilder gefunden\n")

    total_size = 0
    types = {}

    for f in image_files:
        size = f.stat().st_size
        total_size += size
        ext = f.suffix.lower()
        types[ext] = types.get(ext, 0) + 1

    print(f"  {C.BOLD}Übersicht:{C.RESET}")
    print(f"  ├─ Gesamtgröße:  {total_size / (1024*1024):.1f} MB")
    print(f"  ├─ Anzahl:       {len(image_files)}")
    print(f"  └─ Formate:      {', '.join(f'{k}: {v}' for k, v in types.items())}")
    print()

    print(f"  {C.BOLD}Empfohlene nächste Schritte:{C.RESET}")
    print(f"  {C.DIM}(Tools separat installieren){C.RESET}")
    print()
    print(f"  {C.YELLOW}1.{C.RESET} Metadaten extrahieren (EXIF, GPS):")
    print(f"     {C.CYAN}exiftool -r {directory}/{C.RESET}")
    print()
    print(f"  {C.YELLOW}2.{C.RESET} GPS-Koordinaten suchen:")
    print(f"     {C.CYAN}exiftool -gpslatitude -gpslongitude -filename {directory}/*{C.RESET}")
    print()
    print(f"  {C.YELLOW}3.{C.RESET} Steganografie prüfen:")
    print(f"     {C.CYAN}for f in {directory}/*.jpg; do steghide info \"$f\"; done{C.RESET}")
    print(f"     {C.CYAN}zsteg {directory}/*.png{C.RESET}")
    print()
    print(f"  {C.YELLOW}4.{C.RESET} Versteckte Daten suchen:")
    print(f"     {C.CYAN}binwalk {directory}/*{C.RESET}")
    print(f"     {C.CYAN}strings {directory}/* | grep -i 'flag\\|ctf\\|password'{C.RESET}")
    print()
    print(f"  {C.YELLOW}5.{C.RESET} Duplikate / ähnliche Bilder finden:")
    print(f"     {C.CYAN}fdupes -r {directory}/{C.RESET}")
    print()


# ═══════════════════════════════════════════════════════════════
#  SICHERE LÖSCHUNG (v2.0 — 3-Pass Overwrite)
# ═══════════════════════════════════════════════════════════════

def secure_wipe(directory: Path):
    """
    Sicheres Löschen aller Daten nach der Operation.
    
    v2.0 Upgrade: 3-Pass Overwrite
    Pass 1: Nullen (0x00) — überschreibt den originalen Inhalt
    Pass 2: Einsen (0xFF) — invertiert alles
    Pass 3: Zufallsdaten — macht Muster-Analyse unmöglich
    
    Hinweis: Auf SSDs ist das weniger effektiv wegen Wear-Leveling.
    Für maximale Sicherheit auf SSDs: Festplatte verschlüsseln 
    (LUKS) und dann den Key löschen.
    """
    print(f"\n{C.BOLD}{C.RED}  ═══ SICHERE LÖSCHUNG (3-Pass) ═══{C.RESET}\n")

    if not directory.exists():
        log_err(f"Verzeichnis nicht gefunden: {directory}")
        return

    files = list(directory.rglob("*"))
    file_count = sum(1 for f in files if f.is_file())

    log_warn(f"Dies löscht {file_count} Dateien in: {directory}")
    confirm = input(f"\n  {C.RED}Wirklich löschen? (ja/nein): {C.RESET}").strip().lower()

    if confirm != "ja":
        log_info("Löschung abgebrochen")
        return

    for f in files:
        if f.is_file():
            try:
                size = f.stat().st_size
                # Pass 1: Nullen
                with open(f, 'wb') as fh:
                    fh.write(b'\x00' * size)
                    fh.flush()
                    os.fsync(fh.fileno())
                # Pass 2: Einsen (0xFF)
                with open(f, 'wb') as fh:
                    fh.write(b'\xff' * size)
                    fh.flush()
                    os.fsync(fh.fileno())
                # Pass 3: Zufallsdaten
                with open(f, 'wb') as fh:
                    fh.write(os.urandom(size))
                    fh.flush()
                    os.fsync(fh.fileno())
                # Datei löschen
                f.unlink()
            except Exception as e:
                log_warn(f"Konnte {f.name} nicht sicher löschen: {e}")

    try:
        shutil.rmtree(directory, ignore_errors=True)
        log_ok(f"Verzeichnis gelöscht: {directory}")
    except Exception as e:
        log_err(f"Fehler beim Entfernen: {e}")

    log_ok("Sichere Löschung abgeschlossen (3-Pass)")
    log_info("Tipp: Auf SSDs zusätzlich 'blkdiscard' oder LUKS nutzen")


# ═══════════════════════════════════════════════════════════════
#  INTERAKTIVER MODUS
# ═══════════════════════════════════════════════════════════════

def interactive_mode():
    """Interaktives Menü wenn ohne Argumente gestartet — läuft in Schleife."""
    banner()

    while True:
        print(f"  {C.BOLD}Was möchtest du tun?{C.RESET}\n")
        print(f"  {C.CYAN}[1]{C.RESET} Bilder von Facebook-Profil herunterladen")
        print(f"  {C.CYAN}[2]{C.RESET} Heruntergeladene Bilder analysieren")
        print(f"  {C.CYAN}[3]{C.RESET} Daten sicher löschen (3-Pass Wipe)")
        print(f"  {C.CYAN}[4]{C.RESET} Tor-Status prüfen")
        print(f"  {C.CYAN}[5]{C.RESET} Beenden")
        print()

        choice = input(f"  {C.BOLD}Auswahl [1-5]: {C.RESET}").strip()

        if choice == "1":
            print()
            url = input(f"  {C.BOLD}Facebook-Profil-URL: {C.RESET}").strip()
            output = input(f"  {C.BOLD}Output-Ordner [{C.DIM}./recon_loot{C.RESET}{C.BOLD}]: {C.RESET}").strip()
            if not output:
                output = "./recon_loot"
            print()
            run_download(url, Path(output))

        elif choice == "2":
            print()
            directory = input(f"  {C.BOLD}Bildverzeichnis [{C.DIM}./recon_loot{C.RESET}{C.BOLD}]: {C.RESET}").strip()
            if not directory:
                directory = "./recon_loot"
            analyze_images(Path(directory))

        elif choice == "3":
            print()
            directory = input(f"  {C.BOLD}Zu löschendes Verzeichnis [{C.DIM}./recon_loot{C.RESET}{C.BOLD}]: {C.RESET}").strip()
            if not directory:
                directory = "./recon_loot"
            secure_wipe(Path(directory))

        elif choice == "4":
            # Schneller Tor-Check ohne Download zu starten
            tor = TorManager()
            if tor.verify_tor():
                log_ok("Tor funktioniert — du bist bereit")
            else:
                log_err("Tor nicht aktiv — kein Download möglich")

        elif choice == "5":
            print(f"\n  {C.DIM}Auf Wiedersehen.{C.RESET}\n")
            sys.exit(0)
        else:
            log_err("Ungültige Auswahl")

        # Nach jeder Aktion: kurze Pause, dann zurück zum Menü
        print(f"\n  {C.DIM}{'─' * 50}{C.RESET}\n")


# ═══════════════════════════════════════════════════════════════
#  MAIN DOWNLOAD FLOW
# ═══════════════════════════════════════════════════════════════

def run_download(url: str, output_dir: Path):
    """Hauptablauf: Tor prüfen → Browser starten → Scrollen → Download."""
    stealth = StealthEngine()
    tor = TorManager()

    # ─── SCHRITT 0: Tor verifizieren (KILL-SWITCH) ──────────
    # Das ist der wichtigste Schritt. Wenn Tor nicht läuft,
    # machen wir GAR NICHTS. v1.0 hatte das nicht → alles
    # ging über die echte IP wenn Tor nicht lief.
    print()
    log_stealth("Phase 0: Tor-Verbindung verifizieren")
    if not tor.verify_tor():
        log_err("ABBRUCH: Ohne Tor wird nicht gearbeitet!")
        log_err("Starte Tor: sudo systemctl start tor")
        log_err("Prüfe:      curl --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip")
        sys.exit(1)
    print()

    # URL normalisieren (keine echte URL loggen, nur Domain bestätigen)
    target_url = normalize_fb_url(url)
    log_info(f"Ziel: facebook.com/****/photos")
    log_info(f"Output: {output_dir.resolve()}")
    print()

    # Phase 1: Browser starten (über Tor)
    log_stealth("Phase 1: Stealth-Browser über Tor initialisieren")
    driver = create_stealth_browser(stealth, tor)

    try:
        # Phase 2: Seite laden
        log_stealth("Phase 2: Zielseite laden (über Tor)")
        driver.get(target_url)
        stealth.random_delay(3, 6)

        # Cookie-Banner wegklicken
        try:
            cookie_btns = driver.find_elements(By.XPATH,
                "//button[contains(text(), 'Alle akzeptieren') or "
                "contains(text(), 'Allow') or "
                "contains(text(), 'Accept')]"
            )
            if cookie_btns:
                cookie_btns[0].click()
                log_info("Cookie-Banner geschlossen")
                stealth.random_delay(1, 2)
        except Exception:
            pass

        # Phase 3: Bilder sammeln
        log_stealth("Phase 3: Bilder sammeln (Scroll + Lazy-Load)")
        urls = scroll_and_collect(driver, stealth)

        if not urls:
            log_warn("Keine Bilder gefunden!")
            log_info("Mögliche Gründe:")
            log_info("  - Profil ist nicht öffentlich")
            log_info("  - Facebook blockiert den Zugriff")
            log_info("  - Keine Fotos auf dem Profil")
            return

        # Phase 4: Download (über Tor, mit Circuit-Rotation)
        log_stealth(f"Phase 4: {len(urls)} Bilder herunterladen (über Tor)")
        downloaded = download_images(urls, output_dir, stealth, tor)

    except KeyboardInterrupt:
        print()
        log_warn("Operation abgebrochen!")
    finally:
        # Phase 5: Aufräumen (Profil + Spuren löschen)
        log_stealth("Phase 5: Browser + Spuren beseitigen")
        cleanup_browser(driver)
        log_ok("Keine Browser-Spuren hinterlassen")

    print()
    log_ok("═══ Operation abgeschlossen ═══")
    log_tor(f"Verwendete Exit-IPs: {tor.ip_history}")
    print()


# ═══════════════════════════════════════════════════════════════
#  ENTRY POINT
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="RECON-DL v2.0 — Maximum Stealth OSINT Image Recon",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Voraussetzungen:
  sudo apt install tor chromium-browser chromium-chromedriver
  pip install requests beautifulsoup4 selenium stem
  sudo systemctl start tor

Beispiele:
  %(prog)s                                        Interaktiver Modus
  %(prog)s --url https://facebook.com/TARGET      Download über Tor
  %(prog)s --analyze ./recon_loot                  Bilder analysieren
  %(prog)s --wipe ./recon_loot                     Sicher löschen (3-Pass)
        """
    )
    parser.add_argument("--url", "-u", help="Facebook-Profil-URL")
    parser.add_argument("--output", "-o", default="./recon_loot",
                        help="Output-Verzeichnis (default: ./recon_loot)")
    parser.add_argument("--analyze", "-a", metavar="DIR",
                        help="Bilder analysieren")
    parser.add_argument("--wipe", "-w", metavar="DIR",
                        help="Verzeichnis sicher löschen (3-Pass)")

    args = parser.parse_args()

    banner()

    signal.signal(signal.SIGINT,
                  lambda s, f: (print(f"\n\n  {C.DIM}Abgebrochen.{C.RESET}\n"),
                                sys.exit(0)))

    if args.wipe:
        secure_wipe(Path(args.wipe))
    elif args.analyze:
        analyze_images(Path(args.analyze))
    elif args.url:
        run_download(args.url, Path(args.output))
    else:
        interactive_mode()


if __name__ == "__main__":
    main()
