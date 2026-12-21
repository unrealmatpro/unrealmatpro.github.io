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
```

### Campos raíz

- **`schema_version`** (string): versión del esquema. Empieza en `"1"`. Cualquier cambio incompatible sube la versión y avisa.
- **`timestamp_utc`** (string ISO-8601 UTC): momento en que terminó la corrida.
- **`run_id`** (string): identificador de la corrida (de GitHub Actions, o `"local-<epoch>"` si corrió local).
- **`commit_sha`** (string): SHA corto del commit que disparó la corrida.
- **`duration_ms`** (integer): duración total de la corrida en milisegundos.
- **`status`** (enum `ok` | `warning` | `error`): estado global derivado de `alerts` y `warnings`.
- **`extractor`**, **`sources`**, **`classification`**, **`e2e`**, **`flags`**, **`alerts`**, **`warnings`**: ver abajo.

## Bloque `extractor`

Metadatos sobre la corrida del extractor en sí.

```json
"extractor": {
  "version": "1.0",
  "python_version": "3.11.7",
  "playwright_version": "1.48.0"
}
```

## Bloque `sources`

Métricas por cada fuente consultada. Es el bloque más grande y el más útil para diagnóstico.

### `sources.dominios`

Diccionario indexado por dominio.

```json
"sources": {
  "dominios": {
    "streamxhd.com": {
      "ok": true,
      "http_status": 200,
      "duration_ms": 6200,
      "articles_found": 20,
      "events_valid": 20,
      "discarded_no_title": 0,
      "discarded_no_servers": 0,
      "health_check": {
        "passed": true,
        "duration_ms": 800,
        "reason": null
      }
    },
    "streamxhd.sbs": {
      "ok": true,
      "http_status": 200,
      "duration_ms": 6100,
      "articles_found": 20,
      "events_valid": 20,
      "discarded_no_title": 0,
      "discarded_no_servers": 0,
      "health_check": { "passed": true, "duration_ms": 750, "reason": null }
    }
  }
}
```

Campos por dominio:

- `ok`: si el scraping terminó sin excepción no manejada.
- `http_status`: código HTTP de la respuesta inicial (o `null` si no llegó a responder).
- `duration_ms`: tiempo total del scraping del dominio.
- `articles_found`: cantidad de `<article class="event">` encontrados.
- `events_valid`: cantidad que sobrevivieron a todos los filtros (título, servidores).
- `discarded_no_title`: descartes por falta de título.
- `discarded_no_servers`: descartes por falta de servidores.
- `health_check`: resultado del chequeo rápido de Fase 2.1. `passed=false` con `reason` explicando por qué (por ejemplo `"timeout"`, `"no_articles"`, `"http_500"`).

### `sources.youtube_wsl`

```json
"youtube_wsl": {
  "url_streams": "https://www.youtube.com/@wsl/streams",
  "url_live_fallback": "https://www.youtube.com/@wsl/live",
  "candidates_live": 4,
  "candidates_upcoming": 2,
  "verified_live": 1,
  "verified_upcoming": 2,
  "rejected_false_positive": 3,
  "duration_ms": 18500
}
```

- `candidates_live`: lo que el DOM sugirió como vivo antes de verificar.
- `verified_live`: los confirmados después de abrir cada video.
- `rejected_false_positive`: candidatos que el DOM marcó como vivos pero la verificación real descartó (salas de espera o títulos con "AO VIVO" que no lo eran).

### `sources.calendars`

```json
"calendars": {
  "WWE":  { "ok": true, "events": 2, "duration_ms": 420 },
  "AEW":  { "ok": true, "events": 1, "duration_ms": 380 },
  "NJPW": { "ok": false, "error": "HTTP 403", "duration_ms": 400 }
}
```

## Bloque `classification`

Conteos finales por deporte y subdeporte después de dedup y agrupación OnBoard.

```json
"classification": {
  "total_events": 28,
  "by_sport": {
    "futbol": 7,
    "nba":    15,
    "f1":     0,
    "otros":  6
  },
  "by_subdeporte": {
    "NBA": 15,
    "SURF": 4,
    "MMA": 1,
    "NFL": 1,
    "FUTBOL": 7
  }
}
```

## Bloque `e2e`

Solo se llena cuando `monitor_config.json` tenga `features.e2e_enabled: true`.
En Fase 0 y 1.1 estará siempre vacío (`{}`).

```json
"e2e": {
  "enabled": true,
  "samples_tested": 8,
  "samples_ok": 6,
  "samples_failed": 2,
  "success_rate": 0.75,
  "by_domain": {
    "stream04.xyz": { "tested": 5, "ok": 4, "failed": 1 },
    "streamxhd1.com": { "tested": 3, "ok": 2, "failed": 1 }
  },
  "failures": [
    {
      "url": "https://stream04.xyz/libre/live1.php?stream=nba7",
      "event_title": "Utah Jazz vs Boston Celtics",
      "reason": "player_error",
      "screenshot": "output_debug/e2e-2026-12-21-001.png"
    }
  ]
}
```

## Bloque `flags`

Conteo de los flags operativos que el extractor ya asigna hoy.

```json
"flags": {
  "unico_origen": 12,
  "onboard_sin_base": 0,
  "onboard_multiple_candidatos": 0,
  "equipo_ambiguo": 1,
  "posible_f1_sesion_sin_contexto": 0
}
```

## Bloque `alerts`

Lista de alertas emitidas en esta corrida. Ver `monitor_config.json` para los umbrales.

Cada alerta:

```json
{
  "id": "dominio_sbs_sin_eventos",
  "severity": "critical",
  "message": "streamxhd.sbs devolvió 0 eventos (mediana histórica: 22).",
  "context": {
    "dominio": "streamxhd.sbs",
    "events_today": 0,
    "median_historical": 22
  },
  "first_seen": "2026-12-21T14:30:00Z",
  "consecutive_runs": 1
}
```

- `id`: identificador estable que sirve para deduplicar alertas entre corridas.
- `severity`: `info` | `warning` | `critical`.
- `first_seen`: cuándo se disparó por primera vez esta alerta (no cuándo fue la última).
- `consecutive_runs`: cuántas corridas seguidas lleva activa. Cuando vuelve a 0, la alerta está resuelta.

## Bloque `warnings`

Avisos que no llegan a alerta pero conviene mirar (por ejemplo, un dominio con menos de la mitad de la mediana histórica pero todavía con eventos válidos).

## Cómo se renderiza en GitHub Actions

El job summary (la página que se ve al abrir una corrida en la pestaña Actions) renderiza un resumen markdown generado a partir de `health.json`. Formato sugerido:

```markdown
## Corrida — 2026-12-21T14:30:00Z · status: WARNING

| Fuente | Estado | Eventos | Detalles |
|---|---|---|---|
| streamxhd.com | ✅ | 20/20 | 6.2s |
| streamxhd.st  | ✅ | 24/24 | 6.1s |
| streamxhd.click | ✅ | 24/24 | 6.0s |
| streamxhd.sbs | ⚠️ | 0/20 | 0 servidores (posible cambio de markup) |
| YouTube WSL   | ✅ | 1 vivo / 2 próximos | 3 falsos positivos descartados |

### Clasificación

- Fútbol: 7
- NBA: 15
- F1: 0
- Otros: 6 (SURF=4, MMA=1, NFL=1)

### Alertas activas (1)

- ⚠️ `dominio_sbs_sin_eventos` — streamxhd.sbs devolvió 0 eventos (mediana: 22). Corridas consecutivas: 1.
```

Este markdown se genera automáticamente desde el `health.json` en cada corrida, a partir de Fase 1.2.

## Garantías del contrato

- Todos los campos son opcionales. Un consumidor debe tolerar la ausencia de cualquier campo sin fallar.
- Los campos nuevos que se agreguen en versiones futuras no rompen consumidores que ignoren campos desconocidos.
- Nunca se renombra un campo existente ni se cambia su tipo. Un cambio incompatible sube `schema_version`.
- Los timestamps son siempre ISO-8601 UTC.
- Las duraciones son siempre milisegundos enteros.
