#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Genera output/agenda_surf.json a partir de https://www.youtube.com/@wsl/streams
usando yt-dlp. Solo guarda streams upcoming o ya en vivo (con su scheduledStartTime).
"""
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

WSL_STREAMS_URL = "https://www.youtube.com/@wsl/streams"
LOCAL_OUT = Path(__file__).parent / "output"
LOCAL_OUT.mkdir(exist_ok=True)
AGENDA_PATH = LOCAL_OUT / "agenda_surf.json"

LOG = logging.getLogger("agenda_surf")
LOG.setLevel(logging.INFO)
sh = logging.StreamHandler()
sh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
LOG.addHandler(sh)


def _ytdlp_json(url: str) -> list:
    try:
        out = subprocess.check_output(
            ["yt-dlp", "--flat-playlist", "--dump-json", "--no-warnings", url],
            stderr=subprocess.STDOUT,
            timeout=180,
        )
    except subprocess.CalledProcessError as e:
        LOG.error(f"yt-dlp falló: {e.output.decode(errors='ignore')[:500]}")
        return []
    except Exception as e:
        LOG.error(f"yt-dlp error: {e}")
        return []

    entries = []
    for line in out.decode("utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def _iso_utc(ts) -> str | None:
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def construir_agenda() -> list:
    entries = _ytdlp_json(WSL_STREAMS_URL)
    LOG.info(f"yt-dlp devolvió {len(entries)} entradas de {WSL_STREAMS_URL}")

    agenda = []
    seen = set()
    for e in entries:
        vid = e.get("id")
        if not vid or vid in seen:
            continue
        live_status = e.get("live_status")
        if live_status not in ("is_live", "is_upcoming"):
            continue

        scheduled = _iso_utc(e.get("release_timestamp") or e.get("timestamp"))
        actual = _iso_utc(e.get("timestamp")) if live_status == "is_live" else None

        if live_status == "is_upcoming" and not scheduled:
            LOG.warning(f"Upcoming sin scheduledStartTime: {vid} — {e.get('title')}")
            continue

        seen.add(vid)
        agenda.append({
            "videoId": vid,
            "title": e.get("title") or f"WSL ({vid})",
            "live_status": live_status,
            "scheduledStart": scheduled,
            "actualStart": actual,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "thumbnail": e.get("thumbnail"),
        })

    def _key(x):
        return (0 if x["live_status"] == "is_live" else 1, x.get("scheduledStart") or "")
    agenda.sort(key=_key)
    return agenda


def main() -> int:
    agenda = construir_agenda()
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
    sys.exit(main())
