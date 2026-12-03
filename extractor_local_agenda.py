#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Genera output/agenda_surf.json a partir de https://www.youtube.com/@wsl/streams
usando Playwright para leer el DOM y yt-dlp para validar fechas.
"""
import asyncio
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from playwright.async_api import async_playwright

WSL_STREAMS_URL = "https://www.youtube.com/@wsl/streams"
LOCAL_OUT = Path(__file__).parent / "output"
LOCAL_OUT.mkdir(exist_ok=True)
AGENDA_PATH = LOCAL_OUT / "agenda_surf.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

LOG = logging.getLogger("agenda_surf")
LOG.setLevel(logging.INFO)
sh = logging.StreamHandler()
sh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
LOG.addHandler(sh)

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

def _obtener_detalles_ytdlp(video_id: str) -> dict:
    """Usa yt-dlp para obtener la fecha exacta y el estado del video."""
    try:
        out = subprocess.check_output(
            ["yt-dlp", "--dump-json", "--no-warnings", f"https://www.youtube.com/watch?v={video_id}"],
            stderr=subprocess.DEVNULL, timeout=60,
        )
        return json.loads(out)
    except Exception as e:
        LOG.warning(f"yt-dlp falló para {video_id}: {e}")
        return {}

def _iso_utc(ts) -> str | None:
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None

async def construir_agenda() -> list:
    agenda = []
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(user_agent=UA, locale="en-US")
        page = await context.new_page()
        
        LOG.info(f"Abriendo {WSL_STREAMS_URL}")
        await page.goto(WSL_STREAMS_URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(5000)
        await _aceptar_cookies_yt(page)
        
        # Extraer todos los videoIds de la página (ignorando shorts o tabs)
        video_ids = await page.evaluate("""
            () => {
                const ids = new Set();
                document.querySelectorAll('a[href*="/watch?v="]').forEach(a => {
                    const match = a.href.match(/[?&]v=([a-zA-Z0-9_-]{11})/);
                    if (match) ids.add(match[1]);
                });
                return Array.from(ids);
            }
        """)
        
        LOG.info(f"Playwright encontró {len(video_ids)} videos en la página.")
        
        # Validar cada video con yt-dlp (que sí es confiable para metadatos)
        for vid in video_ids:
            # Filtro rápido: si es un short o no es de surf, se descarta (opcional)
            data = _obtener_detalles_ytdlp(vid)
            if not data:
                continue
                
            live_status = data.get("live_status")
            if live_status not in ("is_live", "is_upcoming"):
                continue
                
            scheduled = _iso_utc(data.get("release_timestamp") or data.get("timestamp"))
            actual = _iso_utc(data.get("timestamp")) if live_status == "is_live" else None
            
            # Si no tiene fecha de programación, no lo podemos agendar
            if live_status == "is_upcoming" and not scheduled:
                continue
                
            agenda.append({
                "videoId": vid,
                "title": data.get("title") or f"WSL ({vid})",
                "live_status": live_status,
                "scheduledStart": scheduled,
                "actualStart": actual,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "thumbnail": data.get("thumbnail"),
            })
            LOG.info(f"✅ Agregado: {data.get('title')} ({live_status})")
            
        await browser.close()

    # Ordenar: primero los que están en vivo, luego los próximos por fecha
    def _key(x):
        return (0 if x["live_status"] == "is_live" else 1, x.get("scheduledStart") or "")
    agenda.sort(key=_key)
    return agenda

async def main() -> int:
    agenda = await construir_agenda()
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "fecha_actualizacion": ahora,
        "total": len(agenda),
        "eventos": agenda,
    }
    AGENDA_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    LOG.info(f"✅ Guardado {AGENDA_PATH} ({len(agenda)} streams)")
    return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
