#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import asyncio, base64, json, logging, os, re, sys, subprocess, time, unicodedata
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
SURF_VENTANA_ANTES = timedelta(minutes=5)
SURF_VENTANA_DESPUES = timedelta(hours=24)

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
    t = normalizar(titulo)
    t = re.sub(r"\b(V|VS|VRS|VS\.|V\.S\.|V/S)\b", "VS", t)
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
    if e.get("wsl_event_key"):
        return f"wsl__{e['wsl_event_key']}"
    if e.get("card_id"):
        return f"card__{e['card_id']}"
    return clave_dedup(e.get("titulo", ""), e.get("hora", ""), e.get("fecha_completa"))

def _add_flag(evento: Dict, flag: str) -> None:
    flags = evento.setdefault("flags", [])
    if flag not in flags:
        flags.append(flag)

def _normalizar_fecha(raw: Optional[str]) -> Optional[str]:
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

def _parse_timestamp(val) -> Optional[datetime]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{9,12}", s):
        try:
            return datetime.fromtimestamp(int(s), tz=timezone.utc)
        except Exception:
            return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None

# ============================================================
# KEYWORDS POR DEPORTE
# ============================================================
F1_STRONG_KEYWORDS = [normalizar(k) for k in [
    "F1", "FORMULA 1", "FIA F1", "F1 ACADEMY", "FORMULA 2", "F2", "FORMULA 3", "F3",
    "INDYCAR", "FORMULA E", "MOTOGP", "MOTO GP", "MOTO2", "MOTO3",
    "GRAND PRIX", "GRAN PREMIO",
    "VERSTAPPEN", "HAMILTON", "LECLERC", "SAINZ", "ALONSO", "PEREZ",
    "RED BULL", "FERRARI", "MCLAREN", "FP1", "FP2", "FP3", "COLAPINTO",
]]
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
# EQUIPOS POR DEPORTE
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
# EXTRACCIÓN DE URLs DE STREAM
# ============================================================
STREAM_URL_RE = re.compile(r"(https?://[a-zA-Z0-9.-]+/[^\s\"'<>]*\.php\?[^\s\"'<>]+)")

def es_url_stream(url: str) -> bool:
    return bool(url and STREAM_URL_RE.search(url))

def extraer_url_stream(texto: str) -> Optional[str]:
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
    if not text:
        return False
    return any(re.search(rf"\b{re.escape(k)}\b", text) for k in keywords)

def _clasificar_por_equipo(t: str, tor_up: str, hint: str) -> Tuple[Optional[str], bool]:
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
# WSL: utilidades
# ============================================================
def wsl_event_key(titulo: str) -> str:
    t = normalizar(titulo)
    t = re.sub(r"\b(AO VIVO|WATCH LIVE|EN VIVO|LIVE NOW|ASSISTA)\b", " ", t)
    t = re.sub(r"\bDIA\b", "DAY", t)
    t = re.sub(r"[^A-Z0-9]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t

def _parse_iso_utc(s: Optional[str]) -> Optional[datetime]:
    return _parse_timestamp(s)

def cargar_agenda_surf() -> List[Dict]:
    if not AGENDA_SURF_PATH.exists():
        return []
    try:
        data = json.loads(AGENDA_SURF_PATH.read_text(encoding="utf-8"))
        return data.get("eventos", []) if isinstance(data, dict) else []
    except Exception:
        return []

def guardar_agenda_surf(items: List[Dict]) -> None:
    ahora_dt = datetime.now(timezone.utc)
    existentes = cargar_agenda_surf()
    por_vid: Dict[str, Dict] = {}

    def _norm_item(it: Dict) -> Dict:
        vid = it.get("videoId") or it.get("video_id")
        ls = (it.get("live_status") or "").lower()
        if ls in ("en vivo", "en_vivo"):
            ls = "is_live"
        elif ls in ("pronto", "proximo", "próximo", "upcoming"):
            ls = "is_upcoming"
        return {
            "videoId": vid,
            "title": it.get("title") or it.get("titulo") or f"WSL ({vid})",
            "url": it.get("url") or f"https://www.youtube.com/watch?v={vid}",
            "scheduledStart": it.get("scheduledStart") or it.get("scheduled_start"),
            "live_status": ls or "is_upcoming",
        }

    for ev in existentes:
        it = _norm_item(ev)
        if it["videoId"]:
            por_vid[it["videoId"]] = it

    for new_ev in items:
        it = _norm_item(new_ev)
        vid = it["videoId"]
        if not vid:
            continue
        prev = por_vid.get(vid)
        if prev:
            for k in ("title", "url", "scheduledStart", "live_status"):
                if it.get(k):
                    prev[k] = it[k]
        else:
            por_vid[vid] = it

    vigentes = []
    for it in por_vid.values():
        ls = (it.get("live_status") or "").lower()
        if ls == "was_live":
            continue
        sched = _parse_timestamp(it.get("scheduledStart"))
        if ls == "is_live":
            if not sched or (ahora_dt - sched) > SURF_VENTANA_DESPUES:
                it["scheduledStart"] = ahora_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            vigentes.append(it)
        else:
            if sched and (ahora_dt - sched) > SURF_VENTANA_DESPUES:
                continue
            vigentes.append(it)

    payload = {
        "fecha_actualizacion": ahora_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total": len(vigentes),
        "eventos": vigentes,
    }
    AGENDA_SURF_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    LOG.info(f"💾 agenda_surf.json actualizado ({len(vigentes)} streams)")

async def _estado_stream_yt(video_id: str) -> Optional[Dict]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            context = await browser.new_context(user_agent=UA, locale="es-ES")
            page = await context.new_page()
            await page.goto(f"https://www.youtube.com/watch?v={video_id}", wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            await page.wait_for_timeout(3500)
            info = await page.evaluate(r"""
                () => {
                    try {
                        const pr = window.ytInitialPlayerResponse || {};
                        const vd = pr.videoDetails || {};
                        const mf = (pr.microformat && pr.microformat.playerMicroformatRenderer) || {};
                        const lbd = mf.liveBroadcastDetails || {};
                        const ps = pr.playabilityStatus || {};

                        const bodyTxt = (document.body.innerText || "").toUpperCase();
                        const isEnded = (
                            bodyTxt.includes("TRANSMISIÓN FINALIZADA") ||
                            bodyTxt.includes("TRANSMISION FINALIZADA") ||
                            bodyTxt.includes("STREAM ENDED") ||
                            bodyTxt.includes("TRANSMISSÃO FINALIZADA")
                        );
                        const isWaitingCountdown = (
                            bodyTxt.includes("COMENZARÁ") ||
                            bodyTxt.includes("COMENZARA") ||
                            bodyTxt.includes("COMENÇARÁ") ||
                            bodyTxt.includes("PRÓXIMAMENTE") ||
                            bodyTxt.includes("PROXIMAMENTE") ||
                            bodyTxt.includes("UPCOMING") ||
                            bodyTxt.includes("EN ESPERA") ||
                            bodyTxt.includes("WAITING")
                        );

                        if (
                            ps.status === "LIVE_STREAM_OFFLINE" ||
                            isWaitingCountdown ||
                            (lbd.startTimestamp && !lbd.isLiveNow && !lbd.endTimestamp)
                        ) {
                            return {
                                status: "is_upcoming",
                                video_id: vd.videoId || "",
                                title: vd.title || "",
                                start_timestamp: lbd.startTimestamp || null
                            };
                        }

                        if (isEnded || (vd.isLiveContent === true && lbd.isLiveNow !== true && lbd.endTimestamp)) {
                            return {
                                status: "was_live",
                                video_id: vd.videoId || "",
                                title: vd.title || "",
                                start_timestamp: lbd.startTimestamp || null
                            };
                        }

                        if (lbd.isLiveNow === true || (vd.isLive === true && !isWaitingCountdown)) {
                            return {
                                status: "is_live",
                                video_id: vd.videoId || "",
                                title: vd.title || "",
                                start_timestamp: lbd.startTimestamp || null
                            };
                        }

                        return {
                            status: "unknown",
                            video_id: vd.videoId || "",
                            title: vd.title || "",
                            start_timestamp: lbd.startTimestamp || null
                        };
                    } catch (e) {
                        return { status: "unknown", error: String(e) };
                    }
                }
            """)
            return info
        except Exception as e:
            LOG.warning(f"Playwright estado falló para {video_id}: {e}")
            return None
        finally:
            await browser.close()

async def obtener_surf_por_agenda() -> List[Dict]:
    agenda = cargar_agenda_surf()
    if not agenda:
        return []
    ahora = datetime.now(timezone.utc)
    eventos_surf: List[Dict] = []
    for ev in agenda:
        vid = ev.get("videoId")
        if not vid:
            continue
        sched_dt = _parse_timestamp(ev.get("scheduledStart"))
        if not sched_dt:
            continue
        if not ((sched_dt - SURF_VENTANA_ANTES) <= ahora <= (sched_dt + SURF_VENTANA_DESPUES)):
            continue
        info = await _estado_stream_yt(vid)
        estado = info.get("status") if info else None
        if estado == "was_live":
            continue
        if estado == "is_live":
            eventos_surf.append({
                "id": f"wsl_live_{vid}",
                "titulo": (info.get("title") if info else None) or ev.get("title") or f"WSL Live ({vid})",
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
                "card_id": f"youtube_{vid}",
                "wsl_event_key": wsl_event_key((info.get("title") if info else None) or ev.get("title") or vid),
            })
            LOG.info(f"🏄 Surf en vivo por agenda: {ev.get('title')} ({vid})")
        elif estado == "is_upcoming" and ahora >= sched_dt - SURF_VENTANA_ANTES:
            eventos_surf.append({
                "id": f"wsl_upcoming_{vid}",
                "titulo": ev.get("title") or f"WSL Programado ({vid})",
                "hora": sched_dt.strftime("%H:%M"),
                "fecha_completa": sched_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "status": "PRONTO",
                "servidores": [{
                    "nombre": "YOUTUBE WSL LIVE",
                    "url": ev.get("url") or f"https://www.youtube.com/watch?v={vid}",
                    "tipo": "youtube",
                }],
                "torneo": "WSL · World Surf League",
                "sport_hint": "SURF",
                "source": "youtube_wsl_agenda",
                "card_id": f"youtube_{vid}",
                "wsl_event_key": wsl_event_key(ev.get("title") or vid),
            })
            LOG.info(f"🏄 Surf programado (5m antes): {ev.get('title')} ({vid})")
        else:
            LOG.info(f"⏳ Surf fuera de estado/ventana ({estado}): {ev.get('title')} ({vid})")
    return eventos_surf

# ============================================================
# WSL: LIVE + UPCOMING DESDE @wsl/streams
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

async def obtener_wsl_en_vivo() -> Tuple[List[Dict], Dict]:
    eventos_wsl: List[Dict] = []
    live_by_id: Dict[str, Dict] = {}
    upcoming_by_id: Dict[str, Dict] = {}
    surf_json_items: List[Dict] = []

    # Fase 1.1: métricas para health.json
    wsl_metrics: Dict = {
        "url_streams": WSL_STREAMS_URL,
        "url_live_fallback": WSL_LIVE_URL,
        "candidates_live": 0,
        "candidates_upcoming": 0,
        "verified_live": 0,
        "verified_upcoming": 0,
        "rejected_false_positive": 0,
        "duration_ms": 0,
    }
    _wsl_t0 = time.time()
    verified_from_candidates = 0

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            context = await browser.new_context(
                user_agent=UA,
                locale="es-ES",
                extra_http_headers={"Accept-Language": "es-ES,es;q=0.9,en;q=0.8"},
            )
            page = await context.new_page()

            LOG.info(f"Consultando transmisiones en vivo/programadas WSL: {WSL_STREAMS_URL}")
            await page.goto(WSL_STREAMS_URL, wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            await page.wait_for_timeout(WAIT_AFTER_LOAD)
            await _aceptar_cookies_yt(page)
            await page.evaluate("window.scrollBy(0, 1200)")
            await page.wait_for_timeout(2500)

            raw = await page.evaluate(r"""
                () => {
                    const liveItems = [];
                    const upcomingItems = [];
                    const seenLive = new Set();
                    const seenUpcoming = new Set();
                    const ytMap = {};

                    const LIVE_LABELS_EXACT = new Set([
                        "EN VIVO", "LIVE", "LIVE NOW", "AO VIVO", "DIRECTO", "EN DIRECTE"
                    ]);

                    function extractText(obj) {
                        if (!obj) return '';
                        if (typeof obj === 'string') return obj;
                        if (obj.simpleText) return obj.simpleText;
                        if (Array.isArray(obj.runs)) return obj.runs.map(r => r.text || '').join('');
                        if (obj.content) return obj.content;
                        return '';
                    }

                    function isLiveBadgeObj(b) {
                        const m = b && (b.metadataBadgeRenderer || b.badgeRenderer);
                        if (!m) return false;
                        const style = (m.style || '').toUpperCase();
                        const label = (m.label || extractText(m.text) || '').trim().toUpperCase();
                        if (style === 'BADGE_STYLE_TYPE_LIVE_NOW') return true;
                        return LIVE_LABELS_EXACT.has(label);
                    }

                    function isLiveOverlayObj(o) {
                        const t = o && o.thumbnailOverlayTimeStatusRenderer;
                        if (!t) return false;
                        const style = (t.style || '').toUpperCase();
                        const txt = (extractText(t.text) || '').trim().toUpperCase();
                        if (style === 'LIVE') return true;
                        return LIVE_LABELS_EXACT.has(txt);
                    }

                    function scanYtData(node, depth) {
                        if (!node || typeof node !== 'object' || depth > 30) return;
                        if (Array.isArray(node)) {
                            for (const el of node) scanYtData(el, depth + 1);
                            return;
                        }

                        let vid = null;
                        if (typeof node.videoId === 'string' && node.videoId.length === 11) vid = node.videoId;
                        else if (typeof node.contentId === 'string' && node.contentId.length === 11) vid = node.contentId;

                        if (vid) {
                            const entry = ytMap[vid] || { video_id: vid, titulo: '', scheduled_start: null, live: false };
                            const title = extractText(node.title || node.headline || (node.metadata && node.metadata.title));
                            if (title && !entry.titulo) entry.titulo = title.trim();

                            const badges = Array.isArray(node.badges) ? node.badges : [];
                            const overlays = Array.isArray(node.thumbnailOverlays) ? node.thumbnailOverlays : [];
                            if (badges.some(isLiveBadgeObj) || overlays.some(isLiveOverlayObj)) {
                                entry.live = true;
                            }

                            if (node.upcomingEventData && node.upcomingEventData.startTime) {
                                entry.scheduled_start = String(node.upcomingEventData.startTime);
                                entry.live = false;
                            }
                            ytMap[vid] = entry;
                        }

                        for (const key of Object.keys(node)) {
                            scanYtData(node[key], depth + 1);
                        }
                    }
                    try {
                        if (window.ytInitialData) scanYtData(window.ytInitialData, 0);
                    } catch (e) {}

                    const anchors = Array.from(document.querySelectorAll('a[href*="/watch?v="], a[href*="/live/"]'));
                    for (const a of anchors) {
                        const href = a.getAttribute('href') || '';
                        let videoId = '';
                        const watchMatch = href.match(/[?&]v=([a-zA-Z0-9_-]{11})/);
                        const liveMatch = href.match(/\/live\/([a-zA-Z0-9_-]{11})/);
                        if (watchMatch) videoId = watchMatch[1];
                        else if (liveMatch) videoId = liveMatch[1];
                        if (!videoId) continue;

                        const card = a.closest(
                            'ytd-rich-item-renderer, yt-lockup-view-model, ytd-grid-video-renderer, ytd-video-renderer, ytd-rich-grid-media'
                        ) || a.parentElement;
                        if (!card) continue;

                        const titleEl = card.querySelector('#video-title, a#video-title-link, h3 a, span[role="text"], yt-formatted-string#video-title');
                        let titulo = '';
                        if (titleEl && titleEl.innerText) titulo = titleEl.innerText.split('\n')[0].trim();
                        if (!titulo) titulo = (a.getAttribute('aria-label') || '').split('\n')[0].trim();
                        const ytInfo = ytMap[videoId] || {};
                        if (!titulo) titulo = ytInfo.titulo || '';

                        let hasLiveBadge = !!ytInfo.live;
                        const badgeEls = card.querySelectorAll(
                            'ytd-thumbnail-overlay-time-status-renderer, badge-shape, ytd-badge-supported-renderer, .ytd-thumbnail-overlay-time-status-renderer, [class*="badge-style-type-live"]'
                        );
                        for (const el of badgeEls) {
                            const cls = (typeof el.className === 'string' ? el.className : '').toUpperCase();
                            const aria = (el.getAttribute && (el.getAttribute('aria-label') || '')).trim().toUpperCase();
                            const txt = (el.textContent || '').trim().toUpperCase();
                            if (
                                cls.includes('BADGE-STYLE-TYPE-LIVE') ||
                                cls.includes('LIVE-NOW') ||
                                LIVE_LABELS_EXACT.has(aria) ||
                                LIVE_LABELS_EXACT.has(txt)
                            ) {
                                hasLiveBadge = true;
                            }
                        }

                        let hasViewerLiveMeta = false;
                        const metaEls = card.querySelectorAll('#metadata-line, ytd-video-meta-block, .yt-content-metadata-view-model, span, div');
                        for (const el of metaEls) {
                            if (titleEl && (el === titleEl || titleEl.contains(el) || el.contains(titleEl))) continue;
                            const t = (el.textContent || '').trim().toUpperCase();
                            if (t.length > 80) continue;
                            if (t.includes('ESTUVIERON') || t.includes('WERE WATCHING') || t.includes('TRANSMITIDO HACE') || t.includes('STREAMED') || t.includes('COMENZARÁ') || t.includes('UPCOMING')) continue;
                            if (
                                /^\d[\d.,]*\s*[KM]?\s*(LO ESTÁN VIENDO|LO ESTAN VIENDO|PERSONAS MIRANDO|WATCHING NOW|ASSISTINDO)/i.test(t) ||
                                t.includes('PERSONAS MIRANDO AHORA') ||
                                t.includes('MIRANDO AHORA') ||
                                t.includes('LO ESTÁN VIENDO') ||
                                t.includes('LO ESTAN VIENDO') ||
                                t.includes('WATCHING NOW')
                            ) {
                                hasViewerLiveMeta = true;
                                break;
                            }
                        }

                        let hasUpcomingBadge = false;
                        for (const el of badgeEls) {
                            const aria = (el.getAttribute && (el.getAttribute('aria-label') || '')).toUpperCase();
                            const txt = (el.textContent || '').toUpperCase();
                            if (
                                txt.includes('PRÓXIMAMENTE') || txt.includes('PROXIMAMENTE') ||
                                txt.includes('UPCOMING') || txt.includes('EN ESPERA') ||
                                txt.includes('NOTIFICARME') || aria.includes('UPCOMING') ||
                                txt.includes('COMENZARÁ') || txt.includes('COMENZARA') ||
                                txt.includes('EN 3 HORAS')
                            ) {
                                hasUpcomingBadge = true;
                            }
                        }

                        if (ytInfo.scheduled_start || hasUpcomingBadge) {
                            if (!seenUpcoming.has(videoId)) {
                                seenUpcoming.add(videoId);
                                upcomingItems.push({
                                    video_id: videoId,
                                    titulo: titulo || `WSL Programado (${videoId})`,
                                    url: `https://www.youtube.com/watch?v=${videoId}`,
                                    scheduled_start: ytInfo.scheduled_start || null
                                });
                            }
                            continue;
                        }

                        if ((hasLiveBadge || hasViewerLiveMeta) && !seenLive.has(videoId)) {
                            seenLive.add(videoId);
                            liveItems.push({
                                video_id: videoId,
                                titulo: titulo || `WSL Live (${videoId})`,
                                url: `https://www.youtube.com/watch?v=${videoId}`
                            });
                        }
                    }

                    for (const vid of Object.keys(ytMap)) {
                        const info = ytMap[vid];
                        if (info.live && !seenLive.has(vid)) {
                            seenLive.add(vid);
                            liveItems.push({
                                video_id: vid,
                                titulo: info.titulo || `WSL Live (${vid})`,
                                url: `https://www.youtube.com/watch?v=${vid}`
                            });
                        }
                        if (info.scheduled_start && !seenUpcoming.has(vid) && !seenLive.has(vid)) {
                            seenUpcoming.add(vid);
                            upcomingItems.push({
                                video_id: vid,
                                titulo: info.titulo || `WSL Programado (${vid})`,
                                url: `https://www.youtube.com/watch?v=${vid}`,
                                scheduled_start: info.scheduled_start
                            });
                        }
                    }

                    return { live: liveItems, upcoming: upcomingItems };
                }
            """)

            live_candidates = raw.get("live", []) if isinstance(raw, dict) else []
            upcoming_list = raw.get("upcoming", []) if isinstance(raw, dict) else []
            wsl_metrics["candidates_live"] = len(live_candidates)
            wsl_metrics["candidates_upcoming"] = len(upcoming_list)
            LOG.info(f"🔎 /@wsl/streams candidatos: {len(live_candidates)} live(s), {len(upcoming_list)} upcoming(s)")

            if live_candidates:
                async def verificar_candidato(item):
                    vid = item.get("video_id")
                    if not vid:
                        return None
                    info = await _estado_stream_yt(vid)
                    if info and info.get("status") == "is_live":
                        return {
                            "video_id": vid,
                            "titulo": info.get("title") or item.get("titulo") or f"WSL Live ({vid})",
                            "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                            "start_timestamp": info.get("start_timestamp")
                        }
                    if info and info.get("status") == "is_upcoming":
                        return {
                            "_upcoming": True,
                            "video_id": vid,
                            "titulo": info.get("title") or item.get("titulo") or f"WSL Programado ({vid})",
                            "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                            "scheduled_start": info.get("start_timestamp")
                        }
                    return None

                resultados = await asyncio.gather(*[verificar_candidato(it) for it in live_candidates], return_exceptions=True)
                for res in resultados:
                    if isinstance(res, dict) and res.get("video_id"):
                        if res.get("_upcoming"):
                            upcoming_list.append(res)
                        else:
                            live_by_id[res["video_id"]] = res
                            verified_from_candidates += 1

            if not live_by_id:
                LOG.info(f"Verificando respaldo {WSL_LIVE_URL}")
                try:
                    await page.goto(WSL_LIVE_URL, wait_until="domcontentloaded", timeout=TIMEOUT_MS)
                    await page.wait_for_timeout(4000)
                    await _aceptar_cookies_yt(page)
                    await page.wait_for_timeout(1500)

                    fb = await page.evaluate(r"""
                        () => {
                            try {
                                const pr = window.ytInitialPlayerResponse || {};
                                const vd = pr.videoDetails || {};
                                const mf = (pr.microformat && pr.microformat.playerMicroformatRenderer) || {};
                                const lbd = mf.liveBroadcastDetails || {};
                                const ps = pr.playabilityStatus || {};
                                const bodyTxt = (document.body.innerText || "").toUpperCase();
                                const isEnded = bodyTxt.includes("TRANSMISIÓN FINALIZADA") || bodyTxt.includes("STREAM ENDED") || bodyTxt.includes("TRANSMISION FINALIZADA");
                                const isWaiting = bodyTxt.includes("COMENZARÁ") || bodyTxt.includes("COMENZARA") || bodyTxt.includes("UPCOMING");
                                if (ps.status === "LIVE_STREAM_OFFLINE" || isWaiting) return null;
                                const isLiveNow = (lbd.isLiveNow === true || (vd.isLive === true && !isEnded && !isWaiting));
                                let videoId = vd.videoId || '';
                                if (!videoId) {
                                    const m = location.href.match(/[?&]v=([a-zA-Z0-9_-]{11})/);
                                    if (m) videoId = m[1];
                                }
                                if (videoId && isLiveNow) {
                                    return {
                                        video_id: videoId,
                                        titulo: vd.title || `WSL Live (${videoId})`,
                                        url: `https://www.youtube.com/watch?v=${videoId}`
                                    };
                                }
                            } catch (e) {}
                            return null;
                        }
                    """)
                    if fb and fb.get("video_id"):
                        live_by_id[fb["video_id"]] = fb
                        LOG.info(f"🏄 Respaldo /@wsl/live detectó en vivo: {fb.get('titulo')} ({fb['video_id']})")
                except Exception as e:
                    LOG.warning(f"Respaldo /@wsl/live no disponible: {e}")

            ahora_dt = datetime.now(timezone.utc)
            for item in upcoming_list:
                vid = item.get("video_id")
                if not vid or vid in live_by_id:
                    continue
                sched_dt = _parse_timestamp(item.get("scheduled_start"))
                if not sched_dt:
                    info = await _estado_stream_yt(vid)
                    if info and info.get("status") == "is_upcoming":
                        sched_dt = _parse_timestamp(info.get("start_timestamp"))
                        if sched_dt:
                            item["scheduled_start"] = sched_dt.isoformat()
                    elif info and info.get("status") == "is_live":
                        live_by_id[vid] = {
                            "video_id": vid,
                            "titulo": info.get("title") or item.get("titulo"),
                            "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                            "start_timestamp": info.get("start_timestamp")
                        }
                        continue
                if sched_dt and (sched_dt - SURF_VENTANA_ANTES) <= ahora_dt <= (sched_dt + SURF_VENTANA_DESPUES):
                    upcoming_by_id[vid] = item

            hora_utc = ahora_dt.strftime("%H:%M")
            fecha_iso = ahora_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

            for vid, item in live_by_id.items():
                titulo = item.get("titulo") or f"WSL Live ({vid})"
                start_dt = _parse_timestamp(item.get("start_timestamp"))
                scheduled_for_json = (start_dt or ahora_dt).strftime("%Y-%m-%dT%H:%M:%SZ")
                surf_json_items.append({
                    "videoId": vid,
                    "title": titulo,
                    "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                    "scheduledStart": scheduled_for_json,
                    "live_status": "is_live",
                })
                idioma = "PT" if ("AO VIVO" in normalizar(titulo) or "DIA" in normalizar(titulo)) else "EN"
                eventos_wsl.append({
                    "id": f"wsl_live_{vid}",
                    "titulo": titulo,
                    "hora": hora_utc,
                    "fecha_completa": fecha_iso,
                    "status": "EN VIVO",
                    "servidores": [{
                        "nombre": f"YOUTUBE WSL LIVE ({idioma})",
                        "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                        "tipo": "youtube"
                    }],
                    "torneo": "WSL · World Surf League",
                    "sport_hint": "SURF",
                    "source": "youtube_wsl",
                    "card_id": f"youtube_{vid}",
                    "wsl_event_key": wsl_event_key(titulo),
                })

            for vid, item in upcoming_by_id.items():
                sched_dt = _parse_timestamp(item.get("scheduled_start"))
                if not sched_dt:
                    continue
                titulo = item.get("titulo") or f"WSL Programado ({vid})"
                surf_json_items.append({
                    "videoId": vid,
                    "title": titulo,
                    "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                    "scheduledStart": sched_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "live_status": "is_upcoming",
                })
                idioma = "PT" if ("AO VIVO" in normalizar(titulo) or "DIA" in normalizar(titulo)) else "EN"
                eventos_wsl.append({
                    "id": f"wsl_upcoming_{vid}",
                    "titulo": titulo,
                    "hora": sched_dt.strftime("%H:%M"),
                    "fecha_completa": sched_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "status": "PRONTO",
                    "servidores": [{
                        "nombre": f"YOUTUBE WSL LIVE ({idioma})",
                        "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                        "tipo": "youtube"
                    }],
                    "torneo": "WSL · World Surf League",
                    "sport_hint": "SURF",
                    "source": "youtube_wsl",
                    "card_id": f"youtube_{vid}",
                    "wsl_event_key": wsl_event_key(titulo),
                })
                LOG.info(f"🏄 WSL programado en ventana: {titulo} ({vid}) -> {sched_dt.isoformat()}")

            if surf_json_items:
                guardar_agenda_surf(surf_json_items)

            wsl_metrics["verified_live"] = len(live_by_id)
            wsl_metrics["verified_upcoming"] = len(upcoming_by_id)
            wsl_metrics["rejected_false_positive"] = max(0, len(live_candidates) - verified_from_candidates)
            wsl_metrics["duration_ms"] = int((time.time() - _wsl_t0) * 1000)

            LOG.info(f"🏄 WSL detectados: {len(live_by_id)} en vivo, {len(upcoming_by_id)} programados en ventana")
            await context.close()
        except Exception as e:
            LOG.error(f"Error consultando WSL: {e}")
            wsl_metrics["duration_ms"] = int((time.time() - _wsl_t0) * 1000)
        finally:
            await browser.close()

    return eventos_wsl, wsl_metrics

# ============================================================
# SCRAPING STREAMXHD
# ============================================================
async def _scrape_url_logic(url: str, context) -> Tuple[List[Dict], Dict]:
    eventos: List[Dict] = []
    stats = {"total_articles": 0, "sin_titulo": 0, "sin_servidores": 0, "ok": 0}
    _t0 = time.time()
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

            status_elem = art.find(class_="status") or art.find(class_="compact-list-status")
            status_text = status_elem.text.strip().upper() if status_elem else "PRONTO"
            if "VIVO" in status_text: status_text = "EN VIVO"
            elif "FINAL" in status_text: status_text = "FINALIZADO"
            elif "PRONTO" in status_text: status_text = "PRONTO"

            torneo = "DEPORTE"
            if meta_text:
                partes = meta_text.split('|')
                if len(partes) >= 4:
                    torneo = partes[-1]
            if torneo == "DEPORTE":
                league_tag = art.find("span", class_="compact-list-league")
                if league_tag: torneo = league_tag.text.strip()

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

            servidores = []
            seen = set()

            rows = art.find_all("div", class_="compact-server-row")
            for row in rows:
                name_div = row.find(class_="compact-server-name")
                name = ""
                if name_div:
                    name = name_div.get("title") or name_div.text.strip()
                    name = re.sub(r"^\d+\s*", "", name).strip()

                stream_url = ""
                url_elem = row.find(class_="compact-server-url")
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
                    stream_id = extraer_stream_id(full_url)
                    display_name = CANALES_NOMBRES.get(stream_id, name or stream_id.upper())
                    if full_url not in seen:
                        seen.add(full_url)
                        servidores.append({"nombre": display_name, "url": full_url})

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
                "card_id": event_id,
                "card_meta": meta_text,
            })

        if eventos:
            LOG.info(f"✅ {url}: {stats['ok']} eventos válidos (descartados: {stats['sin_titulo']} sin título, {stats['sin_servidores']} sin servidores)")
            stats["ok_flag"] = True
            stats["duration_ms"] = int((time.time() - _t0) * 1000)
            return eventos, stats

        LOG.warning(f"⚠️ {url}: 0 eventos válidos. Stats: {stats}")
        debug_file = DEBUG_DIR / f"debug_{url.replace('https://','').replace('/','_').replace('.','_')}.html"
        try:
            debug_file.write_text(html_content, encoding="utf-8")
            LOG.warning(f"📄 HTML guardado en {debug_file}")
        except Exception as e:
            LOG.error(f"No se pudo guardar HTML de debug: {e}")
        stats["ok_flag"] = True
        stats["duration_ms"] = int((time.time() - _t0) * 1000)
        return eventos, stats
    except Exception as e:
        LOG.error(f"Error en {url}: {e}")
        stats["ok_flag"] = False
        stats["error"] = str(e)
        stats["duration_ms"] = int((time.time() - _t0) * 1000)
        return eventos, stats
    finally:
        try:
            await page.close()
        except Exception:
            pass

async def _scrape_varios(urls: List[str]) -> List[Tuple[str, List[Dict], Dict]]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            async def one(url: str) -> Tuple[List[Dict], Dict]:
                ctx = await browser.new_context(user_agent=UA, locale="es-ES")
                try:
                    return await _scrape_url_logic(url, ctx)
                finally:
                    try:
                        await ctx.close()
                    except Exception:
                        pass
            resultados = await asyncio.gather(*[one(u) for u in urls], return_exceptions=True)
            pares: List[Tuple[str, List[Dict], Dict]] = []
            for url, res in zip(urls, resultados):
                if isinstance(res, Exception):
                    LOG.error(f"Fallo total en {url}: {res}")
                    pares.append((url, [], {"ok_flag": False, "error": str(res), "duration_ms": 0}))
                else:
                    eventos, stats = res
                    pares.append((url, eventos, stats))
            return pares
        finally:
            await browser.close()

async def obtener_eventos() -> Tuple[List[Dict], Dict]:
    from collections import defaultdict
    pares = await _scrape_varios(BASE_URLS)
    todos: List[Dict] = []
    origenes_por_clave: Dict[str, set] = defaultdict(set)
    dominios_con_eventos = 0

    # Fase 1.1: recolectores de métricas
    metrics_dominios: Dict[str, Dict] = {}
    metrics_youtube_wsl: Dict = {}
    metrics_had_errors = False

    for url, eventos, stats in pares:
        if eventos:
            dominios_con_eventos += 1
        for e in eventos:
            todos.append(e)
            origenes_por_clave[_clave_evento(e)].add(url)

        dominio_host = url.replace("https://", "").replace("http://", "").strip("/")
        metrics_dominios[dominio_host] = {
            "ok": bool(stats.get("ok_flag", False)),
            "http_status": None,
            "duration_ms": int(stats.get("duration_ms", 0)),
            "articles_found": int(stats.get("total_articles", 0)),
            "events_valid": int(stats.get("ok", 0)),
            "discarded_no_title": int(stats.get("sin_titulo", 0)),
            "discarded_no_servers": int(stats.get("sin_servidores", 0)),
            "health_check": None,
        }
        if stats.get("error"):
            metrics_had_errors = True

    for e in todos:
        k = _clave_evento(e)
        origenes = sorted(origenes_por_clave[k])
        e["confirmado_en"] = origenes
        if dominios_con_eventos >= 2 and len(origenes) == 1:
            _add_flag(e, "unico_origen")

    LOG.info(f"Dominios con eventos: {dominios_con_eventos}/{len(BASE_URLS)} · eventos crudos: {len(todos)}")

    try:
        wsl_live, wsl_metrics = await obtener_wsl_en_vivo()
        for w in wsl_live:
            w["confirmado_en"] = ["youtube_wsl"]
        todos.extend(wsl_live)
        metrics_youtube_wsl = wsl_metrics
    except Exception as e:
        LOG.error(f"Fallo al obtener WSL: {e}")
        metrics_youtube_wsl = {"error": str(e)}
        metrics_had_errors = True

    try:
        surf_agenda = await obtener_surf_por_agenda()
        for w in surf_agenda:
            w["confirmado_en"] = ["youtube_wsl_agenda"]
        todos.extend(surf_agenda)
    except Exception as e:
        LOG.error(f"Fallo al obtener WSL por agenda: {e}")

    metrics_pack = {
        "dominios": metrics_dominios,
        "youtube_wsl": metrics_youtube_wsl,
        "calendars": {},
        "had_errors": metrics_had_errors,
    }
    return todos, metrics_pack

def deduplicar_eventos(eventos: List[Dict]) -> List[Dict]:
    dedup: Dict[str, Dict] = {}
    for e in eventos:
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

            if e["status"] == "EN VIVO" and existing["status"] != "EN VIVO":
                existing["status"] = "EN VIVO"
                if e.get("fecha_completa"):
                    existing["fecha_completa"] = e["fecha_completa"]
                if e.get("hora"):
                    existing["hora"] = e["hora"]
            elif e["status"] == "EN VIVO":
                existing["status"] = "EN VIVO"
            elif e["status"] == "PRONTO" and existing["status"] == "FINALIZADO":
                existing["status"] = "PRONTO"

            if existing["status"] == "PRONTO" and e["status"] == "PRONTO":
                try:
                    d1 = _parse_timestamp(existing.get("fecha_completa"))
                    d2 = _parse_timestamp(e.get("fecha_completa"))
                    if d1 and d2 and d2 < d1:
                        existing["fecha_completa"] = e["fecha_completa"]
                        existing["hora"] = e["hora"]
                except Exception:
                    pass

            conf = existing.get("confirmado_en", [])
            for c in e.get("confirmado_en", []):
                if c not in conf:
                    conf.append(c)
            if conf:
                existing["confirmado_en"] = conf
            for f in e.get("flags", []):
                _add_flag(existing, f)
    return list(dedup.values())

# ============================================================
# AGRUPAR ON BOARD
# ============================================================
def _extraer_base_onboard(titulo: str) -> str:
    partes = ONBOARD_RE.split(titulo, maxsplit=1)
    return partes[0].strip(" -|·:→").strip()

def agrupar_onboard(eventos: List[Dict]) -> List[Dict]:
    bases: List[Dict] = []
    bases_match: List[Dict] = []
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
                    candidatos.append((base, 2 + int(match_tiempo) + int(match_torneo)))
            else:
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
                srv_copia["nombre"] = (f"OnBoard {sufijo} - {srv['nombre']}" if sufijo else f"OnBoard - {srv['nombre']}")
                ganador["servidores"].append(srv_copia)
        else:
            ob["grupo"] = "onboard_suelto"
            _add_flag(ob, "onboard_sin_base" if not candidatos else "onboard_multiple_candidatos")
            if ob.get("torneo") and not normalizar(ob["torneo"]).startswith("ONBOARD"):
                ob["torneo"] = f"OnBoard · {ob['torneo']}"
            elif not ob.get("torneo"):
                ob["torneo"] = "OnBoard"
            bases.append(ob)
    return bases

# ============================================================
# CLASIFICACIÓN
# ============================================================
def clasificar_evento(titulo: str, torneo: str, sport_hint: str) -> Tuple[str, str, str]:
    t = normalizar(titulo)
    tor_up = normalizar(torneo)
    hint = normalizar(sport_hint)

    if hint == "SURF":
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "SURF", "SURF"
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

    dep_eq, ambiguo = _clasificar_por_equipo(t, tor_up, hint)
    if ambiguo:
        return "otros", torneo if tor_up and tor_up != "DEPORTE" else "OTROS", "OTROS"
    if dep_eq == "NBA": return "nba",   torneo, "NBA"
    if dep_eq == "NFL": return "otros", torneo if tor_up and tor_up != "DEPORTE" else "NFL", "NFL"
    if dep_eq == "MLB": return "otros", torneo if tor_up and tor_up != "DEPORTE" else "MLB", "MLB"
    if dep_eq == "NHL": return "otros", torneo if tor_up and tor_up != "DEPORTE" else "NHL", "NHL"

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
        if subdeporte == "F1" and hint_up != "F1":
            fuerte = _match_kw(t_up, F1_STRONG_KEYWORDS) or _match_kw(tor_up, F1_STRONG_KEYWORDS)
            if not fuerte:
                _add_flag(e, "posible_f1_sesion_sin_contexto")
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
    t_start = time.time()
    eventos_crudos, metrics_pack = await obtener_eventos()
    if not eventos_crudos:
        LOG.error("❌ No se extrajeron eventos válidos.")
        return 1

    eventos = deduplicar_eventos(eventos_crudos)
    LOG.info(f"Después de dedup: {len(eventos)} eventos")

    eventos = agrupar_onboard(eventos)
    LOG.info(f"Después de agrupar OnBoard: {len(eventos)} eventos")

    clasificados = clasificar_eventos(eventos)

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

    # ============================================================
    # Fase 1.1: escribir health.json
    # ============================================================
    try:
        from health_writer import (
            build_health as _build_health,
            validate_health as _validate_health,
            write_health as _write_health,
            get_github_context as _get_gh_ctx,
            is_manual_dispatch as _is_manual_dispatch,
        )

        health_enabled_by_flag = False
        try:
            cfg_path = Path(__file__).parent / "monitor_config.json"
            if cfg_path.exists():
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                health_enabled_by_flag = bool(cfg.get("features", {}).get("health_file_enabled", False))
        except Exception as e:
            LOG.warning(f"No se pudo leer monitor_config.json: {e}")

        should_write_health = health_enabled_by_flag or _is_manual_dispatch()

        if should_write_health:
            ctx = _get_gh_ctx()
            duration_ms = int((time.time() - t_start) * 1000)

            total_by_sport = {dep: len(lista) for dep, lista in clasificados.items()}
            total_events = sum(total_by_sport.values())
            by_subdeporte: Dict[str, int] = {}
            for lista in clasificados.values():
                for e in lista:
                    sub = e.get("subdeporte", "OTROS")
                    by_subdeporte[sub] = by_subdeporte.get(sub, 0) + 1

            run_data = {
                "run_id": ctx.get("run_id", "local"),
                "commit_sha": ctx.get("commit_sha", ""),
                "duration_ms": duration_ms,
                "had_errors": metrics_pack.get("had_errors", False),
                "dominios": metrics_pack.get("dominios", {}),
                "youtube_wsl": metrics_pack.get("youtube_wsl", {}),
                "calendars": {},
                "classification": {
                    "total_events": total_events,
                    "by_sport": total_by_sport,
                    "by_subdeporte": by_subdeporte,
                },
                "flags": flags_count,
                "alerts": [],
                "warnings": [],
            }

            health = _build_health(run_data)
            errors_validacion = _validate_health(health)
            if errors_validacion:
                LOG.error("❌ health.json NO escrito por errores de validación:")
                for err in errors_validacion:
                    LOG.error(f"   - {err}")
            else:
                _write_health(health, output_dir=str(LOCAL_OUT))
                LOG.info(f"✅ Guardado output/health.json (status={health['status']})")
        else:
            LOG.info("ℹ️ health.json no escrito en esta corrida (flag off, no manual)")
    except ImportError as e:
        LOG.warning(f"health_writer no disponible, saltando health.json: {e}")
    except Exception as e:
        LOG.error(f"❌ Error escribiendo health.json (no crítico, la corrida sigue): {e}")

    return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
