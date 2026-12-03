#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Genera output/agenda_surf.json a partir de https://www.youtube.com/@wsl/streams
usando únicamente Playwright (sin yt-dlp) para evitar bloqueos de IP.
"""
import asyncio
import json
import logging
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

async def construir_agenda() -> list:
    agenda = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            user_agent=UA,
            locale="en-US",
            extra_http_headers={"Accept-Language": "en-US,en;q=0.9,es;q=0.8"},
        )
        page = await context.new_page()
        
        LOG.info(f"Abriendo {WSL_STREAMS_URL}")
        await page.goto(WSL_STREAMS_URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(5000)
        await _aceptar_cookies_yt(page)
        await page.evaluate("window.scrollBy(0, 1000)")
        await page.wait_for_timeout(2000)
        
        # Extraer toda la información desde ytInitialData y el DOM
        raw_items = await page.evaluate("""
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
                        
                        let scheduledStr = null;
                        // Intentar buscar upcomingEventData
                        if (node.upcomingEventData) {
                            const tsStr = node.upcomingEventData.startTime || node.upcomingEventData.startTimestamp;
                            if (tsStr) {
                                // Convertir a ISO UTC
                                const d = new Date(parseInt(tsStr) * 1000);
                                scheduledStr = d.toISOString().replace('.000', '');
                            }
                        } else if (node.publishedTimeText && node.publishedTimeText.simpleText) {
                            // "Scheduled for X" a veces está aquí, pero es más frágil
                        }

                        if ((isLiveBadge || isLiveOverlay || node.upcomingEventData) && !seen.has(vid)) {
                            const title = extractText(node.title).trim();
                            seen.add(vid);
                            items.push({
                                video_id: vid,
                                titulo: title || `WSL Stream (${vid})`,
                                is_live: isLiveBadge || isLiveOverlay,
                                is_upcoming: Boolean(node.upcomingEventData),
                                scheduled_start: scheduledStr,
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

                // Capa 2: Parsear el DOM visual (por si ytInitialData falla)
                const cards = Array.from(document.querySelectorAll('ytd-rich-item-renderer, yt-lockup-view-model, ytd-grid-video-renderer, ytd-video-renderer'));
                for (const card of cards) {
                    const a = card.querySelector('a[href*="/watch?v="]');
                    if (!a) continue;
                    
                    const match = a.href.match(/[?&]v=([a-zA-Z0-9_-]{11})/);
                    if (!match) continue;
                    const vid = match[1];
                    if (seen.has(vid)) continue;

                    const txt = (card.textContent || '').toUpperCase();
                    const isLive = txt.includes('EN VIVO') || txt.includes('LIVE NOW') || txt.includes('WATCHING');
                    const isUpcoming = txt.includes('PRÓXIMAMENTE') || txt.includes('UPCOMING') || txt.includes('SCHEDULED FOR');
                    
                    if (isLive || isUpcoming) {
                        const titleEl = card.querySelector('#video-title, a#video-title-link, h3 a, span[role="text"]');
                        let title = titleEl && titleEl.innerText ? titleEl.innerText.split('\\n')[0].trim() : '';
                        if (!title) title = (a.getAttribute('aria-label') || '').split('\\n')[0].trim();
                        
                        // Buscar texto de "Programado para..."
                        let schedStr = null;
                        const schedMatch = txt.match(/PROGRAMADO PARA EL ([^\\n]+)/);
                        if (schedMatch) {
                            // No parseamos la fecha aquí porque es muy frágil, pero marcamos como upcoming
                        }

                        seen.add(vid);
                        items.push({
                            video_id: vid,
                            titulo: title || `WSL Stream (${vid})`,
                            is_live: isLive && !isUpcoming,
                            is_upcoming: isUpcoming,
                            scheduled_start: schedStr,
                            url: `https://www.youtube.com/watch?v=${vid}`
                        });
                    }
                }

                return items;
            }
        """)

        LOG.info(f"Playwright encontró {len(raw_items)} transmisiones (Live/Upcoming).")
        
        ahora = datetime.now(timezone.utc)
        for item in raw_items:
            # Si no tenemos la fecha exacta desde ytInitialData, no podemos agendarlo con precisión.
            # Pero si ya está EN VIVO, lo agendamos con la fecha actual.
            scheduled = item.get("scheduled_start")
            live_status = "is_upcoming"
            
            if item.get("is_live"):
                live_status = "is_live"
                scheduled = ahora.strftime("%Y-%m-%dT%H:%M:%SZ")
            elif not scheduled:
                # Si es upcoming pero no tenemos la hora exacta, lo omitimos (no se puede agendar)
                LOG.warning(f"Upcoming sin fecha exacta (omitido): {item['titulo']}")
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
