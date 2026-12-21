#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Construcción y validación de output/health.json.

Este módulo es independiente del extractor. Solo expone dos funciones puras:
  - build_health(run_data) -> dict
  - validate_health(health) -> list[str]

Cualquier cambio en el formato del health se hace acá y en docs/health-schema.md.
"""
import json
import os
import platform
from datetime import datetime, timezone
from typing import Any, Dict, List

SCHEMA_VERSION = "1"

# Campos obligatorios de primer nivel (según docs/health-schema.md)
REQUIRED_ROOT_FIELDS = {
    "schema_version": str,
    "timestamp_utc": str,
    "run_id": str,
    "commit_sha": str,
    "duration_ms": int,
    "status": str,
    "extractor": dict,
    "sources": dict,
    "classification": dict,
    "e2e": dict,
    "flags": dict,
    "alerts": list,
    "warnings": list,
}

VALID_STATUS = {"ok", "warning", "error"}


def _now_iso_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _derive_status(alerts: List[dict], warnings: List[dict], had_errors: bool) -> str:
    """
    Deriva el status global de la corrida en función de alertas, warnings y errores duros.
    """
    if had_errors:
        return "error"
    if any(a.get("severity") == "critical" for a in alerts):
        return "error"
    if alerts or warnings:
        return "warning"
    return "ok"


def build_health(run_data: Dict[str, Any]) -> dict:
    """
    Construye el dict de health a partir de los datos crudos de la corrida.

    Estructura esperada de run_data:
      {
        "run_id": "12345" | "local-1234567890",
        "commit_sha": "abc1234",
        "duration_ms": 42300,
        "had_errors": False,
        "dominios": {                       # uno por dominio scrapeado
          "streamxhd.com": {
              "ok": True,
              "http_status": 200,
              "duration_ms": 6200,
              "articles_found": 20,
              "events_valid": 20,
              "discarded_no_title": 0,
              "discarded_no_servers": 0,
              "health_check": None | {"passed": bool, "duration_ms": int, "reason": str|None}
          },
          ...
        },
        "youtube_wsl": {
          "url_streams": "...",
          "url_live_fallback": "...",
          "candidates_live": 4,
          "candidates_upcoming": 2,
          "verified_live": 1,
          "verified_upcoming": 2,
          "rejected_false_positive": 3,
          "duration_ms": 18500
        },
        "calendars": {},                    # vacío en Fase 1.1
        "classification": {
          "total_events": 28,
          "by_sport": {"futbol": 7, "nba": 15, "f1": 0, "otros": 6},
          "by_subdeporte": {"NBA": 15, "SURF": 4, "MMA": 1, "NFL": 1, "FUTBOL": 7}
        },
        "flags": {
          "unico_origen": 12,
          "onboard_sin_base": 0,
          "onboard_multiple_candidatos": 0,
          "equipo_ambiguo": 1,
          "posible_f1_sesion_sin_contexto": 0
        },
      }
    """
    alerts = run_data.get("alerts", []) or []
    warnings = run_data.get("warnings", []) or []
    had_errors = bool(run_data.get("had_errors", False))

    extractor_meta = {
        "version": "1.0",
        "python_version": platform.python_version(),
    }
    try:
        import playwright
        extractor_meta["playwright_version"] = getattr(playwright, "__version__", "unknown")
    except Exception:
        extractor_meta["playwright_version"] = "unknown"

    health = {
        "schema_version": SCHEMA_VERSION,
        "timestamp_utc": _now_iso_utc(),
        "run_id": str(run_data.get("run_id", "local-" + str(int(datetime.now(timezone.utc).timestamp())))),
        "commit_sha": str(run_data.get("commit_sha", "")),
        "duration_ms": int(run_data.get("duration_ms", 0)),
        "status": _derive_status(alerts, warnings, had_errors),
        "extractor": extractor_meta,
        "sources": {
            "dominios": run_data.get("dominios", {}) or {},
            "youtube_wsl": run_data.get("youtube_wsl", {}) or {},
            "calendars": run_data.get("calendars", {}) or {},
        },
        "classification": run_data.get("classification", {}) or {},
        "e2e": {},  # Fase 1.1: siempre vacío (e2e_enabled: false)
        "flags": run_data.get("flags", {}) or {},
        "alerts": alerts,
        "warnings": warnings,
    }
    return health


def validate_health(health: dict) -> List[str]:
    """
    Valida el health contra los campos obligatorios del schema.
    Devuelve lista de errores (vacía si todo OK).
    """
    errors: List[str] = []

    if not isinstance(health, dict):
        return ["health no es un dict"]

    for field, expected_type in REQUIRED_ROOT_FIELDS.items():
        if field not in health:
            errors.append(f"Falta campo obligatorio: {field}")
            continue
        if not isinstance(health[field], expected_type):
            errors.append(
                f"Campo '{field}' tiene tipo {type(health[field]).__name__}, "
                f"se esperaba {expected_type.__name__}"
            )

    if health.get("status") not in VALID_STATUS:
        errors.append(
            f"status='{health.get('status')}' no es válido. "
            f"Debe ser uno de: {sorted(VALID_STATUS)}"
        )

    if health.get("schema_version") != SCHEMA_VERSION:
        errors.append(
            f"schema_version='{health.get('schema_version')}' != '{SCHEMA_VERSION}'"
        )

    # Validaciones específicas de la estructura
    classification = health.get("classification", {})
    if isinstance(classification, dict):
        if "total_events" not in classification:
            errors.append("classification.total_events falta")
        elif not isinstance(classification["total_events"], int):
            errors.append("classification.total_events debe ser int")

    return errors


def write_health(health: dict, output_dir: str = "output") -> bool:
    """
    Escribe health.json en output_dir. Devuelve True si tuvo éxito.
    """
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "health.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(health, f, ensure_ascii=False, indent=2)
    return True


def get_github_context() -> Dict[str, str]:
    """
    Lee del entorno de GitHub Actions los datos de contexto disponibles.
    Devuelve un dict con run_id, commit_sha y los valores de entorno crudos.
    Si no estamos en Actions, devuelve valores locales.
    """
    return {
        "run_id": os.environ.get("GITHUB_RUN_ID", f"local-{int(datetime.now(timezone.utc).timestamp())}"),
        "commit_sha": os.environ.get("GITHUB_SHA", "")[:8],
        "ref": os.environ.get("GITHUB_REF", ""),
        "event_name": os.environ.get("GITHUB_EVENT_NAME", "local"),
        "actor": os.environ.get("GITHUB_ACTOR", ""),
    }


def is_manual_dispatch() -> bool:
    """
    True si la corrida actual se disparó manualmente (workflow_dispatch).
    Se usa para decidir si escribir health aunque el flag esté en false.
    """
    return os.environ.get("GITHUB_EVENT_NAME", "") == "workflow_dispatch"
