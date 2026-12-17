#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import asyncio, base64, json, logging, os, re, sys, subprocess, unicodedata
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Dict, Tuple, Optional
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

# ============================================================
# CONFIG
# ============================================================
BASE_URLS = ["https://streamxhd.com/", "https://streamxhd.st/", "https://streamxhd.click/", "https://streamxhd.sbs/"]
WSL_STREAMS_URL = "https://www.youtube.com/@wsl/streams"
WSL_LIVE_URL = "https://www.youtube.com/@wsl/live"
LOCAL_OUT = Path(__file__).parent / "output"
LOCAL_OUT.mkdir(exist_ok=True)
DEBUG_DIR = Path(__file__).parent / "output_debug"
DEBUG_DIR.mkdir(exist_ok=True)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
TIMEOUT_MS = 30000
WAIT_AFTER_LOAD = 5000

# ============================================================
# AGENDA SURF (WSL) — ventana de publicación
# ============================================================
AGENDA_SURF_PATH = LOCAL_OUT / "agenda_surf.json"
SURF_VENTANA_ANTES = timedelta(minutes=15)   # publicar 15 min antes del scheduledStart
SURF_VENTANA_DESPUES = timedelta(hours=6)    # mantener mientras esté en vivo

# Huso horario de la fuente (Colombia/Perú/Ecuador por defecto, -05:00)
FUENTE_OFFSET_STR = "-05:00"
FUENTE_TZ = timezone(timedelta(hours=-5))

CANALES_NOMBRES = {
    "disney": "DISNEY+", "disney1": "DISNEY+ 1", "disney2": "DISNEY+ 2", "disney3": "DISNEY+ 3", "disney4": "DISNEY+ 4", "disney5": "DISNEY+ 5", "disney6": "DISNEY+ 6", "disney7": "DISNEY+ 7", "disney8": "DISNEY+ 8", "disney9": "DISNEY+ 9", "disney10": "DISNEY+ 10", "disney11": "DISNEY+ 11", "disney12": "DISNEY+ 12", "disney13": "DISNEY+ 13", "disney14": "DISNEY+ 14", "disney15": "DISNEY+ 15", "disney16": "DISNEY+ 16",
    "espn": "ESPN", "espn2": "ESPN 2", "espn3": "ESPN 3", "espn4": "ESPN 4", "espn5": "ESPN 5", "espn6": "ESPN 6", "espn7": "ESPN 7", "espn2ar": "ESPN 2 AR", "espnar": "ESPN AR", "espnpremium": "ESPN PREMIUM", "espnplus1": "ESPN +", "espnplus2": "ESPN + 2", "espndeportes": "ESPN DEPORTES", "espnknockout": "ESPN KNOCKOUT",
    "fox1ar": "FOX SPORTS 1 AR", "fox2ar": "FOX SPORTS 2 AR", "fox3ar": "FOX SPORTS 3 AR", "foxone": "FOX ONE", "fox_deportes_usa": "FOX DEPORTES USA",
    "l1max": "LIGA 1 MAX", "max1": "MAX 1", "max2": "MAX 2", "premiere1": "PREMIERE 1", "premiere2": "PREMIERE 2", "tigo1": "TIGO SPORTS 1", "tudn_usa": "TUDN USA", "winplus": "WIN SPORTS +", "winsports": "WIN SPORTS", "zapping_ec": "ZAPPING EC", "vix1": "VIX 1",
    "nba": "NBA TV", "nba1": "NBA LEAGUE PASS 1", "nba2": "NBA LEAGUE PASS 2", "nba3": "NBA LEAGUE PASS 3", "nba4": "NBA LEAGUE PASS 4", "nba5": "NBA LEAGUE PASS 5", "nba6": "NBA LEAGUE PASS 6", "nba7": "NBA LEAGUE PASS 7", "nba8": "NBA LEAGUE PASS 8", "nba9": "NBA LEAGUE PASS 9",
    "amazon1": "PRIME VIDEO 1", "amazon2": "PRIME VIDEO 2", "dsports": "DSPORTS", "daznlaliga": "DAZN LALIGA", "sporttvbr1": "SPORTV 1", "sporttvbr3": "SPORTV 3", "fanatiz1": "FANATIZ 1", "universo": "UNIVERSO", "tntsports": "TNT SPORTS", "laligahypermotion": "LALIGA HYPERMOTION"
}

LOG = logging.getLogger("extractor")
LOG.setLevel(logging.INFO)
sh = logging.StreamHandler()
sh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
LOG.addHandler(sh)

def normalizar(texto: str) -> str:
    if not texto: return ""
    return unicodedata.normalize("NFKD", texto).encode("ASCII", "ignore").decode("utf-8").upper().strip()

def clave_dedup(titulo: str, hora: str, fecha_completa: Optional[str] = None) -> str:
    """
    Clave de dedup robusta:
      - Normaliza título: sin acentos, mayúsculas, colapsa espacios,
        unifica separadores de equipos (vs / v / - / – / — / · / /) a " VS ".
      - Usa la fecha_completa normalizada (ISO → UTC) si está disponible;
        si no, cae a la hora HH:MM.
    """
    t = normalizar(titulo)
    # Unificar separadores de "vs"
    t = re.sub(r"\b(V|VS|VRS|VS\.|V\.S\.|V/S)\b", "VS", t)
    # Eliminar guiones/separadores y colapsar espacios
    t = re.sub(r"[\-–—_,\.\|·/]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()

    if fecha_completa:
        try:
            dt = datetime.fromisoformat(fecha_completa.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=FUENTE_TZ)
            dt_utc = dt.astimezone(timezone.utc)
            fecha_key = dt_utc.strftime("%Y-%m-%dT%H:%M")
        except Exception:
            fecha_key = (hora or "00:00").zfill(5)
    else:
        fecha_key = (hora or "00:00").zfill(5)

    return f"{t}__{fecha_key}"


def _clave_evento(e: Dict) -> str:
    """
    Clave de dedup por evento. Prioriza `card_id` (idéntico entre dominios
    para el mismo partido). Si no hay card_id, cae a la clave heurística.
    """
    if e.get("card_id"):
        return f"card__{e['card_id']}"
    return clave_dedup(e.get("titulo", ""), e.get("hora", ""), e.get("fecha_completa"))


def _add_flag(evento: Dict, flag: str) -> None:
    """Añade un flag a la lista `flags` sin duplicar."""
    flags = evento.setdefault("flags", [])
    if flag not in flags:
        flags.append(flag)

def _normalizar_fecha(raw: Optional[str]) -> Optional[str]:
    """
    Normaliza una fecha de la fuente a ISO-8601 con offset local de la fuente.
    Preserva el formato actual (-05:00) y añade robustez para:
      - fechas con Z (UTC) → convertidas a -05:00
      - fechas solo día (YYYY-MM-DD) → 00:00:00-05:00
      - fechas con segundos fraccionarios
    """
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.astimezone(FUENTE_TZ).strftime("%Y-%m-%dT%H:%M:%S") + FUENTE_OFFSET_STR
        if "T" in raw or " " in raw:
            resto = raw.replace(" ", "T").partition("T")[2]
            if "+" in resto or "-" in resto:
                return raw.replace(" ", "T")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return f"{raw}T00:00:00{FUENTE_OFFSET_STR}"
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", raw):
            return f"{raw.replace(' ', 'T')}:00{FUENTE_OFFSET_STR}"
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?", raw):
            return f"{raw.replace(' ', 'T')}{FUENTE_OFFSET_STR}"
        return raw
    except Exception as e:
        LOG.warning(f"fecha no normalizable: {raw!r} ({e})")
        return raw

# ============================================================
# KEYWORDS POR DEPORTE
# ============================================================
# Identidad fuerte de F1 y categorías asociadas: matchean siempre.
F1_STRONG_KEYWORDS = [normalizar(k) for k in [
    "F1", "FORMULA 1", "FIA F1", "F1 ACADEMY", "FORMULA 2", "F2", "FORMULA 3", "F3",
    "INDYCAR", "FORMULA E", "MOTOGP", "MOTO GP", "MOTO2", "MOTO3",
    "GRAND PRIX", "GRAN PREMIO",
    "VERSTAPPEN", "HAMILTON", "LECLERC", "SAINZ", "ALONSO", "PEREZ",
    "RED BULL", "FERRARI", "MCLAREN", "FP1", "FP2", "FP3", "COLAPINTO",
]]

# Términos de sesión: solo agrupan con contexto (F1_STRONG o torneo F1).
F1_SESSION_KEYWORDS = [normalizar(k) for k in [
    "PRACTICA", "FREE PRACTICE", "CLASIFICACION", "QUALY", "SPRINT",
]]

NBA_KEYWORDS = [normalizar(k) for k in ["NBA", "BASKET", "BALONCESTO", "LAKERS", "CELTICS", "BULLS", "HEAT", "WARRIORS", "BUCKS", "SUNS", "MAVERICKS", "KNICKS", "BLAZERS", "NETS", "76ERS", "SIXERS", "NUGGETS", "CLIPPERS", "SPURS", "ROCKETS", "GRIZZLIES", "PELICANS", "THUNDER", "TIMBERWOLVES", "CAVALIERS", "PISTONS", "PACERS", "HORNETS", "WIZARDS", "MAGIC", "HAWKS", "RAPTORS", "KINGS", "JAZZ"]]
NFL_KEYWORDS = [normalizar(k) for k in ["NFL", "RAVENS", "JAGUARS", "CHIEFS", "PATRIOTS", "COWBOYS", "PACKERS", "49ERS", "EAGLES", "STEELERS", "BRONCOS", "VIKINGS", "BILLS", "DOLPHINS", "LIONS", "BENGALS", "TEXANS", "SEAHAWKS", "FALCONS", "SAINTS", "RAMS", "CHARGERS", "RAIDERS", "BEARS", "COMMANDERS", "BUCCANEERS", "CARDINALS", "TITANS", "COLTS", "GIANTS", "JETS", "PANTHERS", "BROWNS"]]
MLB_KEYWORDS = [normalizar(k) for k in ["MLB", "BASEBALL", "BEISBOL", "YANKEES", "DODGERS", "RED SOX", "METS", "ASTROS", "BRAVES", "PADRES", "PHILLIES", "CUBS", "CARDINALS", "MARINERS", "ORIOLES", "RANGERS", "GUARDIANS", "TWINS", "BREWERS", "BLUE JAYS", "GIANTS", "WHITE SOX", "TIGERS", "ROYALS", "PIRATES", "REDS", "ROCKIES", "DIAMONDBACKS", "ATHLETICS", "ANGELS", "RAYS", "MARLINS", "NATIONALS"]]
NHL_KEYWORDS = [normalizar(k) for k in ["NHL", "HOCKEY", "AVALANCHE", "MAPLE LEAFS", "WILD", "CANADIENS", "CAPITALS", "SENATORS", "DEVILS", "JETS", "PANTHERS", "BLUE JACKETS", "PREDATORS", "ISLANDERS", "SHARKS", "OILERS", "RANGERS", "FLYERS", "CANUCKS", "BRUINS", "LIGHTNING", "STARS", "GOLDEN KNIGHTS", "HURRICANES", "PENGUINS", "BLACKHAWKS", "BLUES", "FLAMES", "KRAKEN", "DUCKS", "COYOTES", "SABRES"]]
UFC_KEYWORDS = [normalizar(k) for k in ["UFC", "MMA", "PELEA", "FIGHT", "BELLATOR", "PFL", "ONE CHAMPIONSHIP", "CANELO", "MCGREGOR", "MAKHACHEV", "JONES", "NOCHE DE PELEA", "UFC FIGHT NIGHT", "UFC NOCHE"]]
WRESTLING_KEYWORDS = [normalizar(k) for k in ["WWE", "AEW", "TNA", "NJPW", "IMPACT", "SMACKDOWN", "RAW", "WRESTLEMANIA", "ROYAL RUMBLE", "SUMMERSLAM", "SURVIVOR SERIES", "DYNAMITE", "RAMPAGE", "COLLISION", "WRESTLING"]]
BOXEO_KEYWORDS = [normalizar(k) for k in ["BOXING", "BOXEO", "KNOCKOUT", "ESPN KNOCKOUT", "ESPN KO", "GOLDEN BOY", "MATCHROOM", "TOP RANK", "QUEENSBERRY", "PBC", "PREMIER BOXING CHAMPIONS", "TITULO MUNDIAL"]]
TENIS_KEYWORDS = [normalizar(k) for k in ["TENIS", "TENNIS", "ATP", "WTA", "WTP", "GRAND SLAM", "WIMBLEDON", "ROLAND GARROS", "US OPEN", "AUSTRALIAN OPEN", "MASTERS 1000", "DAVIS CUP", "COPA DAVIS", "BILLIE JEAN KING", "NITTO ATP"]]
RUGBY_KEYWORDS = [normalizar(k) for k in ["RUGBY", "SIX NATIONS", "SEIS NACIONES", "THE RUGBY CHAMPIONSHIP", "SUPER RUGBY", "PREMIERSHIP RUGBY", "TOP 14", "PRO14", "CURRIE CUP", "MUNDIAL DE RUGBY"]]
MOTOR_OTROS_KEYWORDS = [normalizar(k) for k in ["WRC", "RALLY", "RALLYCROSS", "WORLD RALLY", "DAKAR", "NASCAR", "SUPERCARS", "DTM", "WTCC", "WEC", "LE MANS", "24 HORAS"]]
SURF_KEYWORDS = [normalizar(k) for k in ["SURF", "SURFING", "WSL", "WORLD SURF LEAGUE", "CHAMPIONSHIP TOUR", "CHALLENGER SERIES", "BIG WAVE", "PIPE MASTERS", "HEAT"]]

# ============================================================
# EQUIPOS POR DEPORTE (para desambiguar nombres repetidos)
# ============================================================
EQUIPOS_POR_DEPORTE: Dict[str, List[str]] = {
    "NBA": ["LAKERS", "CELTICS", "BULLS", "HEAT", "WARRIORS", "BUCKS", "SUNS", "MAVERICKS", "KNICKS", "BLAZERS", "NETS", "76ERS", "SIXERS", "NUGGETS", "CLIPPERS", "SPURS", "ROCKETS", "GRIZZLIES", "PELICANS", "THUNDER", "TIMBERWOLVES", "CAVALIERS", "PISTONS", "PACERS", "HORNETS", "WIZARDS", "MAGIC", "HAWKS", "RAPTORS", "KINGS", "JAZZ"],
    "NFL": ["RAVENS", "JAGUARS", "CHIEFS", "PATRIOTS", "COWBOYS", "PACKERS", "49ERS", "EAGLES", "STEELERS", "BRONCOS", "VIKINGS", "BILLS", "DOLPHINS", "LIONS", "BENGALS", "TEXANS", "SEAHAWKS", "FALCONS", "SAINTS", "RAMS", "CHARGERS", "RAIDERS", "BEARS", "COMMANDERS", "BUCCANEERS", "CARDINALS", "TITANS", "COLTS", "GIANTS", "JETS", "PANTHERS", "BROWNS"],
    "MLB": ["YANKEES", "DODGERS", "RED SOX", "METS", "ASTROS", "BRAVES", "PADRES", "PHILLIES", "CUBS", "CARDINALS", "MARINERS", "ORIOLES", "RANGERS", "GUARDIANS", "TWINS", "BREWERS", "BLUE JAYS", "GIANTS", "WHITE SOX", "TIGERS", "ROYALS", "PIRATES", "REDS", "ROCKIES", "DIAMONDBACKS", "ATHLETICS", "ANGELS", "RAYS", "MARLINS", "NATIONALS"],
    "NHL": ["AVALANCHE", "MAPLE LEAFS", "WILD", "CANADIENS", "CAPITALS", "SENATORS", "DEVILS", "JETS", "PANTHERS", "BLUE JACKETS", "PREDATORS", "ISLANDERS", "SHARKS", "OILERS", "RANGERS", "FLYERS", "CANUCKS", "BRUINS", "LIGHTNING", "STARS", "GOLDEN KNIGHTS", "HURRICANES", "PENGUINS", "BLACKHAWKS", "BLUES", "FLAMES", "KRAKEN", "DUCKS", "COYOTES", "SABRES"],
}
EQUIPO_A_DEPORTES: Dict[str, set] = {}
for _dep, _equipos in EQUIPOS_POR_DEPORTE.items():
    for _eq in _equipos:
        EQUIPO_A_DEPORTES.setdefault(_eq, set()).add(_dep)

ONBOARD_RE = re.compile(r"\bON\s*-?\s*BOARD\b", re.IGNORECASE)

# ============================================================
# EXTRACCIÓN DE URLs DE STREAM (CDN streamXX.xyz, etc.)
# ============================================================
# Acepta cualquier dominio con path terminado en .php?query.
# Ejemplos válidos:
#   https://stream04.xyz/libre/live1.php?stream=fox_deportes_usa
#   https://stream01.xyz/live/3.php?stream=disney1&token=abc
STREAM_URL_RE = re.compile(r"(https?://[a-zA-Z0-9.-]+/[^\s\"'<>]*\.php\?[^\s\"'<>]+)")

def es_url_stream(url: str) -> bool:
    """True si la cadena contiene una URL de stream válida."""
    return bool(url and STREAM_URL_RE.search(url))

def extraer_url_stream(texto: str) -> Optional[str]:
    """Extrae la primera URL de stream encontrada en un texto."""
    if not texto:
        return None
    m = STREAM_URL_RE.search(texto)
    return m.group(1) if m else None

def extraer_stream_id(full_url: str) -> str:
    try:
        qs = full_url.split("?")[1] if "?" in full_url else ""
        for part in qs.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k in ("stream", "channel", "id"):
                    return v.lower()
        return full_url.split("/")[-1].split("?")[0].lower()
    except Exception:
        return ""

def _match_kw(text: str, keywords: List[str]) -> bool:
    """Busca keywords con límite de palabra (evita PRACTICAMOS vs PRACTICA)."""
    if not text:
        return False
    return any(re.search(rf"\b{re.escape(k)}\b", text) for k in keywords)

def _clasificar_por_equipo(t: str, tor_up: str, hint: str) -> Tuple[Optional[str], bool]:
    """
    Devuelve (deporte, ambiguo).
      - (None, False): no se menciona ningún equipo conocido
      - (deporte, False): equipo(s) desambiguan a un único deporte
      - (None, True): menciona equipos de varios deportes sin desambiguar
    """
    matches: set = set()
    for eq, deps in EQUIPO_A_DEPORTES.items():
        if re.search(rf"\b{re.escape(eq)}\b", t):
            matches |= deps
    if not matches:
        return None, False
    if len(matches) == 1:
        return next(iter(matches)), False

    if hint in matches:
        return hint, False
    for sport in matches:
        if sport in tor_up:
            return sport, False
    return None, True

# ============================================================
# AGENDA SURF: lectura + ventana + estado
# ============================================================
def _parse_iso_utc(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def cargar_agenda_surf() -> List[Dict]:
    """Lee output/agenda_surf.json. Si no existe o está corrupto, devuelve []."""
    if not AGENDA_SURF_PATH.exists():
        LOG.warning(f"No existe {AGENDA_SURF_PATH}; se omite la agenda de surf.")
        return []
    try:
        data = json.loads(AGENDA_SURF_PATH.read_text(encoding="utf-8"))
        return data.get("eventos", []) if isinstance(data, dict) else []
    except Exception as e:
        LOG.warning(f"Agenda surf ilegible ({e}); se omite.")
        return []


def _surf_en_ventana(ev: Dict, ahora: datetime) -> bool:
    """True si ahora está dentro de [scheduledStart - VENTANA_ANTES, scheduledStart + VENTANA_DESPUES]."""
    sched = _parse_iso_utc(ev.get("scheduledStart"))
    if not sched:
        return False
    return (sched - SURF_VENTANA_ANTES) <= ahora <= (sched + SURF_VENTANA_DESPUES)


async def _estado_stream_yt(video_id: str) -> Optional[str]:
    """Consulta el estado actual con Playwright (evita bloqueos de yt-dlp)."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            context = await browser.new_context(user_agent=UA, locale="en-US")
            page = await context.new_page()
            await page.goto(f"https://www.youtube.com/watch?v={video_id}", wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            await page.wait_for_timeout(3000)

            # Extraer estado desde ytInitialPlayerResponse
            status = await page.evaluate("""
                () => {
                    try {
                        const pr = window.ytInitialPlayerResponse;
                        if (pr && pr.videoDetails) {
                            if (pr.videoDetails.isLive === true) return "is_live";
                            if (pr.videoDetails.isLiveContent === false) return "was_live";
                            if (pr.playabilityStatus && pr.playabilityStatus.status === "LIVE_STREAM_OFFLINE") return "is_upcoming";
                        }
                        // Fallback visual
                        const html = document.body.innerText;
                        if (html.includes("EN VIVO") || html.includes("LIVE NOW")) return "is_live";
                        if (html.includes("PRÓXIMAMENTE") || html.includes("UPCOMING")) return "is_upcoming";
                    } catch (e) {}
                    return "unknown";
                }
            """)
            return status
        except Exception as e:
            LOG.warning(f"Playwright estado falló para {video_id}: {e}")
            return None
        finally:
            await browser.close()


async def obtener_surf_por_agenda() -> List[Dict]:
    """
    Lee la agenda y, para cada evento dentro de la ventana, consulta su estado real.
    Solo devuelve los que estén is_live ahora mismo.

    IMPORTANTE: se devuelven con source='youtube_wsl_agenda' y sport_hint='SURF',
    de modo que clasificar_evento() los enruta SIEMPRE a 'otros' y, por tanto,
    aparecen en output/agenda_otros.json.
    """
    agenda = cargar_agenda_surf()
    if not agenda:
        return []

    ahora = datetime.now(timezone.utc)
    eventos_surf: List[Dict] = []

    for ev in agenda:
        if not _surf_en_ventana(ev, ahora):
            continue
        vid = ev.get("videoId")
        if not vid:
            continue

        estado = await _estado_stream_yt(vid)
        if estado == "is_live":
            eventos_surf.append({
                "id": f"wsl_live_{vid}",
                "titulo": ev.get("title") or f"WSL Live ({vid})",
                "hora": ahora.strftime("%H:%M"),
                "fecha_completa": ahora.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "status": "EN VIVO",
                "servidores": [{
                    "nombre": "YOUTUBE WSL LIVE",
                    "url": ev.get("url") or f"https://www.youtube.com/watch?v={vid}",
                    "tipo": "youtube",
                }],
                "torneo": "WSL · World Surf League",
                "sport_hint": "SURF",
                "source": "youtube_wsl_agenda",
            })
            LOG.info(f"🏄 Surf en vivo por agenda: {ev.get('title')} ({vid})")
        else:
            LOG.info(f"⏳ Surf aún no en vivo ({estado}): {ev.get('title')} ({vid})")

    return eventos_surf

# ============================================================
# WSL: SOLO TRANSMISIONES EN VIVO
# ============================================================
async def _aceptar_cookies_yt(page) -> None:
    for selector in [
        "button[aria-label*='Accept']",
        "button[aria-label*='Aceptar']",
        "ytd-button-renderer:has-text('Aceptar todo')",
        "ytd-button-renderer:has-text('Accept all')",
        "form[action*='consent'] button",
    ]:
        try:
            btn = page.locator(selector).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                await page.wait_for_timeout(1200)
                return
        except Exception:
            pass

async def obtener_wsl_en_vivo() -> List[Dict]:
    """
    Extrae ÚNICAMENTE las transmisiones actualmente EN VIVO ('Live' / 'En vivo')
    desde https://www.youtube.com/@wsl/streams (y respaldo en /@wsl/live).
    """
    eventos_wsl: List[Dict] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            context = await browser.new_context(
                user_agent=UA,
                locale="en-US",
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9,es;q=0.8"},
            )
            page = await context.new_page()

            # ------------------------------------------------------------
            # CAPA 1 y 2: /@wsl/streams (ytInitialData + DOM)
            # ------------------------------------------------------------
            LOG.info(f"Consultando transmisiones en vivo WSL: {WSL_STREAMS_URL}")
            await page.goto(WSL_STREAMS_URL, wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            await page.wait_for_timeout(WAIT_AFTER_LOAD)
            await _aceptar_cookies_yt(page)
            await page.evaluate("window.scrollBy(0, 600)")
            await page.wait_for_timeout(1500)

            raw_live = await page.evaluate("""
                () => {
                    const items = [];
                    const seen = new Set();

                    function extractText(obj) {
                        if (!obj) return '';
                        if (typeof obj === 'string') return obj;
                        if (obj.simpleText) return obj.simpleText;
                        if (Array.isArray(obj.runs)) return obj.runs.map(r => r.text || '').join('');
                        if (obj.content) return obj.content;
                        return '';
                    }

                    function scanYtData(node) {
                        if (!node || typeof node !== 'object') return;
                        if (Array.isArray(node)) {
                            for (const el of node) scanYtData(el);
                            return;
                        }

                        if (node.videoId && typeof node.videoId === 'string') {
                            const vid = node.videoId;
                            const badges = Array.isArray(node.badges) ? node.badges : [];
                            const overlays = Array.isArray(node.thumbnailOverlays) ? node.thumbnailOverlays : [];

                            const isLiveBadge = badges.some(b => {
                                const m = b && b.metadataBadgeRenderer;
                                return m && (m.style === 'BADGE_STYLE_TYPE_LIVE_NOW' || (m.label || '').toUpperCase().includes('LIVE'));
                            });
                            const isLiveOverlay = overlays.some(o => {
                                const t = o && o.thumbnailOverlayTimeStatusRenderer;
                                return t && t.style === 'LIVE';
                            });
                            const isUpcoming = Boolean(node.upcomingEventData);

                            if ((isLiveBadge || isLiveOverlay) && !isUpcoming && !seen.has(vid)) {
                                const title = extractText(node.title).trim();
                                seen.add(vid);
                                items.push({
                                    video_id: vid,
                                    titulo: title || `WSL Live (${vid})`,
                                    url: `https://www.youtube.com/watch?v=${vid}`
                                });
                            }
                        }

                        for (const key of Object.keys(node)) {
                            scanYtData(node[key]);
                        }
                    }

                    try {
                        if (window.ytInitialData) {
                            scanYtData(window.ytInitialData);
                        }
                    } catch (e) {}

                    const anchors = Array.from(document.querySelectorAll('a[href*="/watch?v="], a[href*="/live/"]'));
                    for (const a of anchors) {
                        const href = a.getAttribute('href') || '';
                        let videoId = '';
                        const watchMatch = href.match(/[?&]v=([a-zA-Z0-9_-]{11})/);
                        const liveMatch = href.match(/\\/live\\/([a-zA-Z0-9_-]{11})/);
                        if (watchMatch) videoId = watchMatch[1];
                        else if (liveMatch) videoId = liveMatch[1];
                        if (!videoId || seen.has(videoId)) continue;

                        const card = a.closest(
                            'ytd-rich-item-renderer, yt-lockup-view-model, ytd-grid-video-renderer, ytd-video-renderer'
                        ) || a.parentElement;
                        if (!card) continue;

                        const allNodes = [card, ...Array.from(card.querySelectorAll('*'))];
                        let hasLiveSignal = false;
                        let hasUpcomingSignal = false;

                        for (const el of allNodes) {
                            const txt = (el.textContent || '').trim().toUpperCase();
                            const aria = (el.getAttribute && (el.getAttribute('aria-label') || '')).toUpperCase();
                            const cls = (el.className && typeof el.className === 'string' ? el.className : '').toUpperCase();
                            const tag = (el.tagName || '').toUpperCase();

                            if (
                                aria.includes('UPCOMING') ||
                                aria.includes('PREMIERE') ||
                                aria.includes('PRÓXIMO') ||
                                aria.includes('PROXIMO') ||
                                cls.includes('UPCOMING')
                            ) {
                                hasUpcomingSignal = true;
                            }

                            const shortTxt = txt.length <= 20 ? txt : '';
                            if (
                                shortTxt === 'LIVE' ||
                                shortTxt === 'EN VIVO' ||
                                shortTxt === 'LIVE NOW' ||
                                shortTxt === 'DIRECTO' ||
                                aria.includes('LIVE NOW') ||
                                aria.includes('WATCHING') ||
                                aria.includes('EN VIVO') ||
                                cls.includes('LIVE-NOW') ||
                                cls.includes('BADGE-STYLE-TYPE-LIVE') ||
                                (tag.includes('BADGE') && (cls.includes('LIVE') || aria.includes('LIVE')))
                            ) {
                                hasLiveSignal = true;
                            }
                        }

                        if (hasLiveSignal && !hasUpcomingSignal) {
                            const titleEl = card.querySelector('#video-title, a#video-title-link, h3 a, span[role="text"]');
                            let title = '';
                            if (titleEl && titleEl.innerText) {
                                title = titleEl.innerText.split('\\n')[0].trim();
                            }
                            if (!title) {
                                title = (a.getAttribute('aria-label') || '').split('\\n')[0].trim();
                            }
                            if (title && title.length >= 2) {
                                seen.add(videoId);
                                items.push({
                                    video_id: videoId,
                                    titulo: title,
                                    url: `https://www.youtube.com/watch?v=${videoId}`
                                });
                            }
                        }
                    }

                    return items;
                }
            """)

            # ------------------------------------------------------------
            # CAPA 3: Respaldo directo en /@wsl/live
            # ------------------------------------------------------------
            if not raw_live:
                LOG.info(f"Sin detecciones en /streams; verificando respaldo {WSL_LIVE_URL}")
                try:
                    await page.goto(WSL_LIVE_URL, wait_until="domcontentloaded", timeout=TIMEOUT_MS)
                    await page.wait_for_timeout(3500)
                    live_fallback = await page.evaluate("""
                        () => {
                            try {
                                const pr = window.ytInitialPlayerResponse;
                                const vd = pr && pr.videoDetails;
                                if (vd && vd.videoId && vd.isLive === true) {
                                    return {
                                        video_id: vd.videoId,
                                        titulo: vd.title || `WSL Live (${vd.videoId})`,
                                        url: `https://www.youtube.com/watch?v=${vd.videoId}`
                                    };
                                }
                            } catch (e) {}
                            return null;
                        }
                    """)
                    if live_fallback:
                        raw_live.append(live_fallback)
                except Exception as e:
                    LOG.warning(f"Respaldo /@wsl/live no disponible: {e}")

            ahora_dt = datetime.now(timezone.utc)
            hora_utc = ahora_dt.strftime("%H:%M")
            fecha_iso = ahora_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

            for idx, item in enumerate(raw_live):
                eventos_wsl.append({
                    "id": f"wsl_live_{item['video_id']}_{idx}",
                    "titulo": item["titulo"],
                    "hora": hora_utc,
                    "fecha_completa": fecha_iso,
                    "status": "EN VIVO",
                    "servidores": [
                        {
                            "nombre": "YOUTUBE WSL LIVE",
                            "url": item["url"],
                            "tipo": "youtube"
                        }
                    ],
                    "torneo": "WSL · World Surf League",
                    "sport_hint": "SURF",
                    "source": "youtube_wsl"
                })

            LOG.info(f"🏄 WSL en vivo detectados: {len(eventos_wsl)}")
            await context.close()
        except Exception as e:
            LOG.error(f"Error consultando WSL en vivo: {e}")
        finally:
            await browser.close()

    return eventos_wsl

# ============================================================
# SCRAPING STREAMXHD (LÓGICA DESACOPLADA DEL NAVEGADOR)
# ============================================================
async def _scrape_url_logic(url: str, context) -> List[Dict]:
    """Scraping puro sobre un contexto Playwright ya creado. Cierra su propia page."""
    eventos: List[Dict] = []
    stats = {"total_articles": 0, "sin_titulo": 0, "sin_servidores": 0, "ok": 0}
    page = await context.new_page()
    try:
        LOG.info(f"Probando: {url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=TIMEOUT_MS)
        await page.wait_for_timeout(WAIT_AFTER_LOAD)

        html_content = await page.content()
        soup = BeautifulSoup(html_content, "lxml")
        articles = soup.find_all("article", class_="event")
        stats["total_articles"] = len(articles)
        LOG.info(f"Encontrados {len(articles)} partidos válidos en {url}")

        for idx, art in enumerate(articles):
            event_id = art.get("data-event-card")
            meta_text = ""
            if event_id:
                try:
                    meta_text = base64.b64decode(event_id).decode('utf-8', errors='ignore')
                except Exception:
                    pass

            # ==== TÍTULO ====
            titulo = None
            h2 = art.find("h2", class_="event-title")
            if h2 and h2.text.strip():
                titulo = h2.text.strip()
            if not titulo:
                any_h2 = art.find("h2")
                if any_h2 and any_h2.text.strip():
                    titulo = any_h2.text.strip()
            if not titulo and meta_text:
                partes = meta_text.split('|')
                if len(partes) > 0 and partes[0].strip():
                    titulo = partes[0].strip()
            if not titulo:
                name_div = art.find(class_="compact-list-name")
                if name_div and name_div.text.strip():
                    titulo = name_div.text.strip()

            if not titulo or len(titulo) < 3:
                stats["sin_titulo"] += 1
                continue

            # ==== FECHA/HORA ====
            time_div = art.find("div", class_="event-time") or art.find("span", class_="compact-list-time")
            fecha_completa = None
            time_str = "00:00"
            if time_div:
                raw_date = time_div.get("data-full-time") or time_div.get("data-time")
                if raw_date:
                    fecha_completa = _normalizar_fecha(raw_date)
                match = re.search(r"(\d{1,2}:\d{2})", time_div.text)
                if match:
                    time_str = match.group(1).zfill(5)

            # ==== STATUS ====
            status_elem = art.find(class_="status") or art.find(class_="compact-list-status")
            status_text = status_elem.text.strip().upper() if status_elem else "PRONTO"
            if "VIVO" in status_text: status_text = "EN VIVO"
            elif "FINAL" in status_text: status_text = "FINALIZADO"
            elif "PRONTO" in status_text: status_text = "PRONTO"

            # ==== TORNEO ====
            torneo = "DEPORTE"
            if meta_text:
                partes = meta_text.split('|')
                if len(partes) >= 4:
                    torneo = partes[-1]
            if torneo == "DEPORTE":
                league_tag = art.find("span", class_="compact-list-league")
                if league_tag: torneo = league_tag.text.strip()

            # ==== SPORT HINT ====
            sport_hint = ""
            for tag in art.find_all("span", class_="tag"):
                tag_txt = tag.text.strip()
                tag_up = tag_txt.upper()
                if "FOOTBALL" in tag_up or "SOCCER" in tag_up or "FUTBOL" in tag_up: sport_hint = "FUTBOL"
                elif "BASKETBALL" in tag_up: sport_hint = "NBA"
                elif "HOCKEY" in tag_up: sport_hint = "NHL"
                elif "BASEBALL" in tag_up or "BEISBOL" in tag_up: sport_hint = "MLB"
                elif "NFL" in tag_up or "AMERICAN FOOTBALL" in tag_up: sport_hint = "NFL"
                elif "F2" in tag_up or "FORMULA 2" in tag_up: sport_hint = "F2"
                elif "MOTOGP" in tag_up or "MOTO GP" in tag_up: sport_hint = "MOTOGP"
                elif "RACING" in tag_up or "MOTOR" in tag_up or "FORMULA" in tag_up: sport_hint = "F1"
                elif "WRESTLING" in tag_up: sport_hint = "WRESTLING"
                elif "MMA" in tag_up: sport_hint = "MMA"
                elif "UFC" in tag_up: sport_hint = "UFC"
                elif "BOXING" in tag_up or "BOXEO" in tag_up or "KNOCKOUT" in tag_up: sport_hint = "BOXEO"
                elif "TENNIS" in tag_up or "TENIS" in tag_up or "ATP" in tag_up or "WTP" in tag_up or "WTA" in tag_up: sport_hint = "TENIS"
                elif "RUGBY" in tag_up: sport_hint = "RUGBY"
                elif "SURF" in tag_up or "SURFING" in tag_up: sport_hint = "SURF"
                elif "RALLY" in tag_up or "WRC" in tag_up or "DAKAR" in tag_up or "NASCAR" in tag_up: sport_hint = "MOTOR_OTROS"

            # ==== SERVIDORES ====
            servidores = []
            seen = set()

            # Fuente principal: filas .compact-server-row
            rows = art.find_all("div", class_="compact-server-row")
            for row in rows:
                # Nombre (viene del title del div, o del texto)
                name_div = row.find(class_="compact-server-name")
                name = ""
                if name_div:
                    name = name_div.get("title") or name_div.text.strip()
                    name = re.sub(r"^\d+\s*", "", name).strip()

                # URL — probar fuentes en orden de fiabilidad.
                # OJO: el elemento .compact-server-url es un <button> (no <div>),
                # y la URL real vive en el CDN streamXX.xyz (no en streamxhd.*).
                stream_url = ""

                url_elem = row.find(class_="compact-server-url")  # <button> o <div>
                if url_elem:
                    stream_url = (
                        url_elem.get("data-copy")
                        or extraer_url_stream(url_elem.get("title") or "")
                        or url_elem.text.strip()
                        or ""
                    )

                if not stream_url:
                    btn = row.find("button", class_="compact-server-action")
                    if btn:
                        stream_url = btn.get("data-url") or btn.get("data-copy") or ""

                full_url = extraer_url_stream(stream_url)
                if full_url:
                    stream_id = extraer_stream_id(full_url)  # ej. "fox_deportes_usa"
                    display_name = CANALES_NOMBRES.get(stream_id, name or stream_id.upper())
                    if full_url not in seen:
                        seen.add(full_url)
                        servidores.append({"nombre": display_name, "url": full_url})

            # Fallback 1: cualquier botón con data-url / data-copy (incluye iframes anidados)
            if not servidores:
                candidatos = (
                    art.find_all("button", class_="compact-server-action")
                    + art.find_all("button", class_="server")
                    + art.find_all("div", class_="compact-server-action")
                )
                for btn in candidatos:
                    stream_url = btn.get("data-url") or btn.get("data-copy") or ""
                    if "iframe" in stream_url or "<" in stream_url:
                        m = re.search(r'src=["\']([^"\']+)["\']', stream_url)
                        if m:
                            stream_url = m.group(1)
                    full_url = extraer_url_stream(stream_url)
                    if full_url and full_url not in seen:
                        seen.add(full_url)
                        stream_id = extraer_stream_id(full_url)
                        servidores.append({
                            "nombre": CANALES_NOMBRES.get(stream_id, stream_id.upper()),
                            "url": full_url,
                        })

            # Fallback 2: cualquier .compact-server-url en texto plano o atributos
            if not servidores:
                for el in art.find_all(class_="compact-server-url"):
                    stream_url = el.get("data-copy") or el.get("title") or el.text.strip()
                    full_url = extraer_url_stream(stream_url or "")
                    if full_url and full_url not in seen:
                        seen.add(full_url)
                        stream_id = extraer_stream_id(full_url)
                        servidores.append({
                            "nombre": CANALES_NOMBRES.get(stream_id, stream_id.upper()),
                            "url": full_url,
                        })

            # Fallback 3 (último recurso): iframe del player (por si algún día trae src)
            if not servidores:
                player_div = art.find("div", class_="player")
                if player_div:
                    ifr_tag = player_div.find("iframe")
                    if ifr_tag and ifr_tag.get("src"):
                        full_url = extraer_url_stream(ifr_tag["src"])
                        if full_url and full_url not in seen:
                            seen.add(full_url)
                            stream_id = extraer_stream_id(full_url)
                            servidores.append({
                                "nombre": CANALES_NOMBRES.get(stream_id, stream_id.upper()),
                                "url": full_url,
                            })

            if not servidores:
                stats["sin_servidores"] += 1
                continue

            stats["ok"] += 1
            eventos.append({
                "id": f"evt_{idx}",
                "titulo": titulo,
                "hora": time_str,
                "fecha_completa": fecha_completa,
                "status": status_text,
                "servidores": servidores,
                "torneo": torneo,
                "sport_hint": sport_hint,
                "source": "json",
                "card_id": event_id,        # ← NUEVO: base64 canónico entre dominios
                "card_meta": meta_text,     # ← NUEVO: texto decodificado
            })

        if eventos:
            LOG.info(f"✅ {url}: {stats['ok']} eventos válidos (descartados: {stats['sin_titulo']} sin título, {stats['sin_servidores']} sin servidores)")
            return eventos

        LOG.warning(f"⚠️ {url}: 0 eventos válidos. Stats: {stats}")
        debug_file = DEBUG_DIR / f"debug_{url.replace('https://','').replace('/','_').replace('.','_')}.html"
        try:
            debug_file.write_text(html_content, encoding="utf-8")
            LOG.warning(f"📄 HTML guardado en {debug_file}")
        except Exception as e:
            LOG.error(f"No se pudo guardar HTML de debug: {e}")

        return eventos
    except Exception as e:
        LOG.error(f"Error en {url}: {e}")
        return eventos
    finally:
        try:
            await page.close()
        except Exception:
            pass


async def _scrape_varios(urls: List[str]) -> List[Tuple[str, List[Dict]]]:
    """Scrapea todos los dominios en paralelo con un único navegador."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            async def one(url: str) -> List[Dict]:
                ctx = await browser.new_context(user_agent=UA, locale="es-ES")
                try:
                    return await _scrape_url_logic(url, ctx)
                finally:
                    try:
                        await ctx.close()
                    except Exception:
                        pass

            resultados = await asyncio.gather(*[one(u) for u in urls], return_exceptions=True)
            pares: List[Tuple[str, List[Dict]]] = []
            for url, res in zip(urls, resultados):
                if isinstance(res, Exception):
                    LOG.error(f"Fallo total en {url}: {res}")
                    pares.append((url, []))
                else:
                    pares.append((url, res))
            return pares
        finally:
            await browser.close()


async def _scrape_url(url: str) -> List[Dict]:
    """Wrapper de compatibilidad para un único dominio."""
    pares = await _scrape_varios([url])
    return pares[0][1] if pares else []


async def obtener_eventos() -> List[Dict]:
    from collections import defaultdict

    pares = await _scrape_varios(BASE_URLS)
    todos: List[Dict] = []
    origenes_por_clave: Dict[str, set] = defaultdict(set)
    dominios_con_eventos = 0

    for url, eventos in pares:
        if eventos:
            dominios_con_eventos += 1
        for e in eventos:
            todos.append(e)
            origenes_por_clave[_clave_evento(e)].add(url)

    # Anotar origen y marcar "único origen" SOLO si hay ≥2 dominios con datos
    for e in todos:
        k = _clave_evento(e)
        origenes = sorted(origenes_por_clave[k])
        e["confirmado_en"] = origenes
        if dominios_con_eventos >= 2 and len(origenes) == 1:
            _add_flag(e, "unico_origen")

    LOG.info(f"Dominios con eventos: {dominios_con_eventos}/{len(BASE_URLS)} · eventos crudos: {len(todos)}")

    # WSL (fuente única por diseño, no se marca)
    try:
        wsl_live = await obtener_wsl_en_vivo()
        for w in wsl_live:
            w["confirmado_en"] = ["youtube_wsl"]
        todos.extend(wsl_live)
    except Exception as e:
        LOG.error(f"Fallo al obtener WSL en vivo: {e}")

    # WSL por agenda: publica cuando el evento está dentro de la ventana y ya is_live.
    # Se marca con source='youtube_wsl_agenda' para forzar su clasificación en 'otros'.
    try:
        surf_agenda = await obtener_surf_por_agenda()
        for w in surf_agenda:
            w["confirmado_en"] = ["youtube_wsl_agenda"]
        todos.extend(surf_agenda)
    except Exception as e:
        LOG.error(f"Fallo al obtener WSL por agenda: {e}")

    return todos


def deduplicar_eventos(eventos: List[Dict]) -> List[Dict]:
    dedup: Dict[str, Dict] = {}
    for e in eventos:
        # Prioridad 1: card_id (idéntico entre dominios)
        # Fallback: clave heurística con título normalizado + fecha UTC
        clave = _clave_evento(e)
        if clave not in dedup:
            dedup[clave] = e
        else:
            existing = dedup[clave]
            urls_vistas = {s["url"] for s in existing["servidores"]}
            for srv in e["servidores"]:
                if srv["url"] not in urls_vistas:
                    existing["servidores"].append(srv)
                    urls_vistas.add(srv["url"])
            if e["status"] == "EN VIVO":
                existing["status"] = "EN VIVO"
            elif e["status"] == "PRONTO" and existing["status"] == "FINALIZADO":
                existing["status"] = "PRONTO"
            # Unir confirmado_en
            conf = existing.get("confirmado_en", [])
            for c in e.get("confirmado_en", []):
                if c not in conf:
                    conf.append(c)
            if conf:
                existing["confirmado_en"] = conf
            # Unir flags
            for f in e.get("flags", []):
                _add_flag(existing, f)
    return list(dedup.values())

# ============================================================
# AGRUPAR ON BOARD (ESTRICTO)
# ============================================================
def _extraer_base_onboard(titulo: str) -> str:
    partes = ONBOARD_RE.split(titulo, maxsplit=1)
    base = partes[0].strip(" -|·:→").strip()
    return base

def agrupar_onboard(eventos: List[Dict]) -> List[Dict]:
    bases: List[Dict] = []          # salida final (incluye onboards sueltos)
    bases_match: List[Dict] = []    # solo candidatos (eventos NO onboard) — no crece con sueltos
    onboards: List[Dict] = []

    for e in eventos:
        if ONBOARD_RE.search(e["titulo"]):
            onboards.append(e)
        else:
            bases.append(e)
            bases_match.append(e)

    if not onboards:
        return eventos

    STOPWORDS = {"THE", "AND", "DE", "LA", "EL", "LOS", "LAS", "DEL", "POR", "PARA", "Y", "A", "EN"}

    def _tokens_significativos(txt: str) -> List[str]:
        return [tok for tok in re.split(r"\s+", normalizar(txt)) if len(tok) >= 3 and tok not in STOPWORDS]

    for ob in onboards:
        base_titulo = _extraer_base_onboard(ob["titulo"])
        base_norm = normalizar(base_titulo).replace(" ", "")
        tokens_base = _tokens_significativos(base_titulo)
        tiene_digito = bool(re.search(r"\d", base_titulo))
        es_especifica = len(tokens_base) >= 2 or (len(tokens_base) >= 1 and tiene_digito)

        try:
            ob_ts = datetime.fromisoformat(ob["fecha_completa"].replace("Z", "+00:00")).timestamp() if ob.get("fecha_completa") else 0
        except Exception:
            ob_ts = 0
        ob_tor = normalizar(ob.get("torneo", ""))

        candidatos: List[Tuple[Dict, int]] = []
        for base in bases_match:
            base_norm2 = normalizar(base["titulo"]).replace(" ", "")
            if not base_norm or not base_norm2:
                continue
            try:
                base_ts = datetime.fromisoformat(base["fecha_completa"].replace("Z", "+00:00")).timestamp() if base.get("fecha_completa") else 0
            except Exception:
                base_ts = 0

            match_titulo = (base_norm in base_norm2) or (base_norm2 in base_norm)
            match_tiempo = bool(ob_ts and base_ts and abs(base_ts - ob_ts) <= 30 * 60)
            match_torneo = bool(ob_tor and ob_tor == normalizar(base.get("torneo", "")))

            if es_especifica:
                if match_titulo and (match_tiempo or match_torneo):
                    score = 2 + int(match_tiempo) + int(match_torneo)
                    candidatos.append((base, score))
            else:
                # Base genérica ("F1", "NBA", ...): exigir torneo coincidente Y timestamp próximo.
                if match_torneo and match_tiempo:
                    candidatos.append((base, 1))

        candidatos.sort(key=lambda x: x[1], reverse=True)

        ganador: Optional[Dict] = None
        if len(candidatos) == 1:
            ganador = candidatos[0][0]
        elif len(candidatos) > 1 and candidatos[0][1] > candidatos[1][1]:
            ganador = candidatos[0][0]

        if ganador is not None:
            partes = ONBOARD_RE.split(ob["titulo"], maxsplit=1)
            sufijo = partes[1].strip(" -|·:→").strip() if len(partes) > 1 else ""
            for srv in ob["servidores"]:
                srv_copia = dict(srv)
                srv_copia["tipo"] = "onboard"
                srv_copia["nombre"] = (f"OnBoard {sufijo} - {srv['nombre']}" if sufijo
                                       else f"OnBoard - {srv['nombre']}")
                ganador["servidores"].append(srv_copia)
        else:
            # Suelto: no se fusiona. Se publica con flag para revisión.
            ob["grupo"] = "onboard_suelto"
            _add_flag(ob, "onboard_sin_base" if not candidatos else "onboard_multiple_candidatos")
            if ob.get("torneo") and not normalizar(ob["torneo"]).startswith("ONBOARD"):
                ob["torneo"] = f"OnBoard · {ob['torneo']}"
            elif not ob.get("torneo"):
                ob["torneo"] = "OnBoard"
            bases.append(ob)
            # ⚠️ NO se añade a bases_match → no contamina agrupaciones posteriores

    return bases

# ============================================================
# CLASIFICACIÓN
# ============================================================
def clasificar_evento(titulo: str, torneo: str, sport_hint: str) -> Tuple[str, str, str]:
    t = normalizar(titulo)
    tor_up = normalizar(torneo)
    hint = normalizar(sport_hint)

    # Short-circuit: el surf por agenda WSL SIEMPRE va a 'otros' → agenda_otros.json
    if hint == "SURF":
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "SURF", "SURF"

    # 1) Hints explícitos del sitio
    if hint == "F1":          return "f1",     torneo, "F1"
    if hint == "F2":          return "f1",     torneo, "F2"
    if hint == "MOTOGP":      return "f1",     torneo, "MOTOGP"
    if hint == "MOTOR_OTROS": return "f1",     torneo, "MOTOR_OTROS"
    if hint == "NBA":         return "nba",    torneo, "NBA"
    if hint == "NFL":         return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "NFL", "NFL"
    if hint == "MLB":         return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "MLB", "MLB"
    if hint == "NHL":         return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "NHL", "NHL"
    if hint == "MMA":         return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "MMA", "MMA"
    if hint == "UFC":         return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "UFC", "UFC"
    if hint == "BOXEO":       return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "BOXEO", "BOXEO"
    if hint == "WRESTLING":   return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "WRESTLING", "WRESTLING"
    if hint == "TENIS":       return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "TENIS", "TENIS"
    if hint == "RUGBY":       return "otros",  torneo if tor_up and tor_up != "DEPORTE" else "RUGBY", "RUGBY"
    if hint == "FUTBOL":      return "futbol", torneo, "FUTBOL"

    # 2) F1 fuerte: identidad inequívoca
    if _match_kw(t, F1_STRONG_KEYWORDS) or _match_kw(tor_up, F1_STRONG_KEYWORDS):
        if "FORMULA 2" in t or re.search(r"\bF2\b", t) or re.search(r"\bF2\b", tor_up):
            return "f1", torneo, "F2"
        if "FORMULA 3" in t or re.search(r"\bF3\b", t):
            return "f1", torneo, "F3"
        if any(k in t for k in ["MOTOGP", "MOTO GP", "MOTO2", "MOTO3"]):
            return "f1", torneo, "MOTOGP"
        if any(k in t for k in ["INDYCAR", "FORMULA E", "WRC"]):
            return "f1", torneo, "MOTOR_OTROS"
        return "f1", torneo, "F1"

    # 3) Deportes de equipo (con desambiguación)
    dep_eq, ambiguo = _clasificar_por_equipo(t, tor_up, hint)
    if ambiguo:
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "OTROS", "OTROS"
    if dep_eq == "NBA": return "nba",   torneo, "NBA"
    if dep_eq == "NFL": return "otros", torneo if tor_up and tor_up != "DEPORTE" else "NFL", "NFL"
    if dep_eq == "MLB": return "otros", torneo if tor_up and tor_up != "DEPORTE" else "MLB", "MLB"
    if dep_eq == "NHL": return "otros", torneo if tor_up and tor_up != "DEPORTE" else "NHL", "NHL"

    # 4) Keywords genéricas por deporte
    if _match_kw(t, NBA_KEYWORDS) or _match_kw(tor_up, NBA_KEYWORDS):
        return "nba", torneo, "NBA"
    if _match_kw(t, NFL_KEYWORDS) or _match_kw(tor_up, NFL_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "NFL", "NFL"
    if _match_kw(t, MLB_KEYWORDS) or _match_kw(tor_up, MLB_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "MLB", "MLB"
    if _match_kw(t, NHL_KEYWORDS) or _match_kw(tor_up, NHL_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "NHL", "NHL"
    if _match_kw(t, UFC_KEYWORDS) or _match_kw(tor_up, UFC_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "UFC", "UFC"
    if _match_kw(t, WRESTLING_KEYWORDS) or _match_kw(tor_up, WRESTLING_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "WRESTLING", "WRESTLING"
    if _match_kw(t, BOXEO_KEYWORDS) or _match_kw(tor_up, BOXEO_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "BOXEO", "BOXEO"
    if _match_kw(t, TENIS_KEYWORDS) or _match_kw(tor_up, TENIS_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "TENIS", "TENIS"
    if _match_kw(t, RUGBY_KEYWORDS) or _match_kw(tor_up, RUGBY_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "RUGBY", "RUGBY"
    if _match_kw(t, SURF_KEYWORDS) or _match_kw(tor_up, SURF_KEYWORDS):
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "SURF", "SURF"
    if _match_kw(t, MOTOR_OTROS_KEYWORDS) or _match_kw(tor_up, MOTOR_OTROS_KEYWORDS):
        return "f1", torneo, "MOTOR_OTROS"

    # 5) Último recurso: sesión F1 sin contexto fuerte → F1 con flag (revisar luego)
    if _match_kw(t, F1_SESSION_KEYWORDS) or _match_kw(tor_up, F1_SESSION_KEYWORDS):
        return "f1", torneo, "F1"

    return "otros", torneo if tor_up and tor_up != "DEPORTE" else "OTROS", "OTROS"


def clasificar_eventos(eventos: List[Dict]) -> Dict[str, List[Dict]]:
    clasificados = {"futbol": [], "nba": [], "f1": [], "otros": []}
    for e in eventos:
        hint = e.get("sport_hint", "")
        hint_up = normalizar(hint)
        t_up = normalizar(e["titulo"])
        tor_up = normalizar(e.get("torneo", ""))

        deporte, torneo_final, subdeporte = clasificar_evento(e["titulo"], e.get("torneo", ""), hint)

        # Flag: F1 clasificado solo por keyword de sesión, sin identidad fuerte
        if subdeporte == "F1" and hint_up != "F1":
            fuerte = _match_kw(t_up, F1_STRONG_KEYWORDS) or _match_kw(tor_up, F1_STRONG_KEYWORDS)
            if not fuerte:
                _add_flag(e, "posible_f1_sesion_sin_contexto")

        # Flag: equipo ambiguo que terminó en OTROS
        if deporte == "otros" and subdeporte == "OTROS":
            _, ambiguo = _clasificar_por_equipo(t_up, tor_up, hint_up)
            if ambiguo:
                _add_flag(e, "equipo_ambiguo")

        e["torneo"] = torneo_final
        e["deporte"] = deporte.upper()
        e["subdeporte"] = subdeporte
        e.pop("sport_hint", None)
        clasificados[deporte].append(e)
    return clasificados

# ============================================================
# SALIDA
# ============================================================
def _ts(fecha_iso: str) -> float:
    if not fecha_iso: return 0
    try:
        return datetime.fromisoformat(fecha_iso.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0

def generar_agenda_all(clasificados: Dict[str, List[Dict]], ahora_iso: str) -> str:
    todos = []
    for deporte, lista in clasificados.items():
        for e in lista:
            ev = dict(e)
            ev["deporte_upper"] = deporte.upper()
            todos.append(ev)
    todos.sort(key=lambda x: _ts(x.get("fecha_completa") or ""))
    payload = {"fecha_actualizacion": ahora_iso, "total": len(todos), "eventos": todos}
    return json.dumps(payload, ensure_ascii=False, indent=2)


async def main():
    eventos_crudos = await obtener_eventos()
    if not eventos_crudos:
        LOG.error("❌ No se extrajeron eventos válidos.")
        return 1

    eventos = deduplicar_eventos(eventos_crudos)
    LOG.info(f"Después de dedup: {len(eventos)} eventos")

    eventos = agrupar_onboard(eventos)
    LOG.info(f"Después de agrupar OnBoard: {len(eventos)} eventos")

    clasificados = clasificar_eventos(eventos)

    # Refuerzo: cualquier evento de surf por agenda debe quedar en 'otros' (agenda_otros.json)
    for dep in ("futbol", "nba", "f1"):
        mover = [e for e in clasificados[dep] if e.get("source") == "youtube_wsl_agenda"]
        for e in mover:
            clasificados[dep].remove(e)
            clasificados["otros"].append(e)
            LOG.info(f"↪️ Movido a 'otros': {e.get('titulo')} (source=youtube_wsl_agenda)")

    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    LOG.info(f"Clasificación → Fútbol={len(clasificados['futbol'])} NBA={len(clasificados['nba'])} F1={len(clasificados['f1'])} OTROS={len(clasificados['otros'])}")

    subdeportes_count = {}
    for e in clasificados["otros"]:
        sub = e.get("subdeporte", "OTROS")
        subdeportes_count[sub] = subdeportes_count.get(sub, 0) + 1
    if subdeportes_count:
        LOG.info(f"   Subdeportes en OTROS: {subdeportes_count}")

    f1_sub = {}
    for e in clasificados["f1"]:
        sub = e.get("subdeporte", "F1")
        f1_sub[sub] = f1_sub.get(sub, 0) + 1
    if f1_sub:
        LOG.info(f"   Subdeportes en F1: {f1_sub}")

    flags_count: Dict[str, int] = {}
    for lista in clasificados.values():
        for e in lista:
            for f in e.get("flags", []):
                flags_count[f] = flags_count.get(f, 0) + 1
    if flags_count:
        LOG.info(f"   Flags detectados (para revisión): {flags_count}")

    for deporte, lista in clasificados.items():
        payload = {"fecha_actualizacion": ahora, "total": len(lista), "eventos": lista}
        contenido_json = json.dumps(payload, ensure_ascii=False, indent=2)
        (LOCAL_OUT / f"agenda_{deporte}.json").write_text(contenido_json, encoding="utf-8")
        LOG.info(f"✅ Guardado agenda_{deporte}.json ({len(lista)} eventos)")

    contenido_all = generar_agenda_all(clasificados, ahora)
    (LOCAL_OUT / "agenda_all.json").write_text(contenido_all, encoding="utf-8")
    LOG.info("✅ Guardado agenda_all.json (unificado)")

    # Limpieza: elimina de agenda_surf.json los eventos ya pasados (+6h) o was_live
    try:
        if AGENDA_SURF_PATH.exists():
            data = json.loads(AGENDA_SURF_PATH.read_text(encoding="utf-8"))
            ahora_dt = datetime.now(timezone.utc)
            vigentes = []
            for ev in data.get("eventos", []):
                if ev.get("live_status") == "was_live":
                    continue
                sched = _parse_iso_utc(ev.get("scheduledStart"))
                if sched and (ahora_dt - sched) > SURF_VENTANA_DESPUES:
                    continue
                vigentes.append(ev)
            if len(vigentes) != len(data.get("eventos", [])):
                data["eventos"] = vigentes
                data["total"] = len(vigentes)
                AGENDA_SURF_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                LOG.info(f"🧹 Agenda surf depurada: {len(vigentes)} eventos vigentes")
    except Exception as e:
        LOG.warning(f"No se pudo depurar agenda_surf.json: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
