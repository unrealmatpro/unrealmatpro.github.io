# Esquema de `output/health.json`

Este documento define el contrato de datos que el extractor escribirá a partir de la Fase 1.
En Fase 0 el archivo todavía **no se genera**. El esquema se fija ahora para que la Fase 1
lo respete sin ambigüedad y para que cualquier panel futuro sepa qué esperar.

## Ubicación

`output/health.json`, junto a los demás JSON del extractor.

## Estructura raíz

```json
{
  "schema_version": "1",
  "timestamp_utc": "2026-12-21T14:30:00Z",
  "run_id": "12345",
  "commit_sha": "abc123...",
  "duration_ms": 42300,
  "status": "ok",
  "extractor": { ... },
  "sources": { ... },
  "classification": { ... },
  "e2e": { ... },
  "flags": { ... },
  "alerts": [ ... ],
  "warnings": [ ... ]
}
