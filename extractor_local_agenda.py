#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Genera output/agenda_surf.json a partir de https://www.youtube.com/@wsl/streams
usando Playwright (sin yt-dlp) y parseando el texto del DOM para las fechas.
"""
import asyncio
import json
import logging
import re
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

def _parsear_fecha_texto(texto: str) -> str | None:
    """
    Intenta extraer la fecha de un texto tipo:
    - 'Programado para el 3/12/26, 16:30'
    - 'Scheduled for Dec 3, 2026, 16:30'
    Devuelve ISO 8601 UTC: YYYY-MM-DDTHH:MM:SSZ o None.
    """
    if not texto:
        return None
    
    # Patrón para formato español: "3/12/26, 16:30" (D/M/YY o D/M/YYYY)
    m_es = re.search(r'(\d{1,2})/(\d{1,2})/(\d{2,4})[^\d]*(\d{1,2}):(\d{2})', texto)
    if m_es:
        dia, mes, anio, hora, minuto = m_es.groups()
        anio = int(anio)
        if anio < 100:
            anio += 2000
        try:
            # Asumimos que la hora que muestra YouTube es la hora local del usuario
            # Como el bot corre en UTC, la convertimos directamente a UTC.
            # OJO: YouTube en GitHub Actions suele mostrar UTC (ya que el runner está en UTC).
            dt = datetime(int(anio), int(mes), int(dia), int(hora), int(minuto), tzinfo=timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass

    # Patrón para formato inglés: "Dec 3, 2026, 16:30" o "3 Dec 2026, 16:30"
    m_en = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4}).*?(\d{1,2}):(\d{2})', texto)
    if m_en:
        mes_str, dia, anio, hora, minuto = m_en.groups()
        meses = {
            'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
            'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12
        }
        mes = meses.get(mes_str.lower()[:3])
        if mes:
            try:
                dt = datetime(int(anio), mes, int(dia), int(hora), int(minuto), tzinfo=timezone.utc)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                pass

    return None

async def construir_agenda() -> list:
    agenda = []
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            user_agent=UA, 
            locale="es-ES", # Forzamos español para que las fechas salgan como "3/12/26"
            timezone_id="UTC" # Forzamos UTC para no tener problemas de zona horaria
        )
        page = await context.new_page()
        
        LOG.info(f"Abriendo {WSL_STREAMS_URL}")
        await page.goto(WSL_STREAMS_URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(5000)
        await _aceptar_cookies_yt(page)
        await page.evaluate("window.scrollBy(0, 1500)")
        await page.wait_for_timeout(2000)
        
        # Extraer toda la información parseando el DOM de las tarjetas
        raw_items = await page.evaluate("""
            () => {
                const items = [];
                const seen = new Set();
                const cards = Array.from(document.querySelectorAll('ytd-rich-item-renderer, yt-lockup-view-model, ytd-grid-video-renderer, ytd-video-renderer'));

                for (const card of cards) {
                    const a = card.querySelector('a[href*="/watch?v="]');
                    if (!a) continue;
                    
                    const match = a.href.match(/[?&]v=([a-zA-Z0-9_-]{11})/);
                    if (!match) continue;
                    const vid = match[1];
                    if (seen.has(vid)) continue;

                    const txt = (card.textContent || '').toUpperCase();
                    
                    // Detectar si es Live o Upcoming
                    const isLive = (txt.includes('EN VIVO') || txt.includes('LIVE NOW') || txt.includes('WATCHING')) && !txt.includes('PRÓXIMAMENTE') && !txt.includes('UPCOMING');
                    const isUpcoming = txt.includes('PRÓXIMAMENTE') || txt.includes('UPCOMING') || txt.includes('PROGRAMADO PARA') || txt.includes('SCHEDULED FOR');
                    
                    if (!isLive && !isUpcoming) continue;

                    const titleEl = card.querySelector('#video-title, a#video-title-link, h3 a, span[role="text"]');
                    let title = titleEl && titleEl.innerText ? titleEl.innerText.split('\\n')[0].trim() : '';
                    if (!title) title = (a.getAttribute('aria-label') || '').split('\\n')[0].trim();

                    // Extraer el texto completo de la tarjeta para buscar la fecha
                    const fullText = card.innerText || '';

                    seen.add(vid);
                    items.push({
                        video_id: vid,
                        titulo: title || `WSL Stream (${vid})`,
                        is_live: isLive,
                        is_upcoming: isUpcoming,
                        full_text: fullText,
                        url: `https://www.youtube.com/watch?v=${vid}`
                    });
                }
                return items;
            }
        """)

        LOG.info(f"Playwright encontró {len(raw_items)} transmisiones (Live/Upcoming).")
        
        ahora = datetime.now(timezone.utc)
        for item in raw_items:
            live_status = "is_live" if item.get("is_live") else "is_upcoming"
            scheduled = None
            
            if live_status == "is_live":
                scheduled = ahora.strftime("%Y-%m-%dT%H:%M:%SZ")
            else:
                # Intentar parsear la fecha del texto de la tarjeta
                scheduled = _parsear_fecha_texto(item.get("full_text", ""))
            
            if not scheduled:
                LOG.warning(f"Upcoming sin fecha exacta (omitido): {item['titulo']} | Texto: {item.get('full_text','').replace(chr(10), ' ')}")
                continue
                
            agenda.append({
                "videoId": item["video_id"],
                "title": item["titulo"],
                "live_status": live_status,
                "scheduledStart": scheduled,
                "actualStart": scheduled if live_status == "is_live" else None,
                "url": item["url"]
            })
            LOG.info(f"✅ Agregado: {item['titulo']} ({live_status}) - {scheduled}")
            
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
