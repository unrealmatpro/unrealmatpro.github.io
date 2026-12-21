# unrealmatpro.github.io

Sitio estático de agendas deportivas y reproducción de streams en vivo. Agrega eventos de múltiples fuentes (scraping de dominios espejo + YouTube + calendarios de Google) y los presenta en un hub central con acceso directo a un blog reproductor por deporte.

El sitio está pensado para publicarse como GitHub Pages y actualizarse automáticamente mediante GitHub Actions.

---

## Estructura del repositorio

```
.
├── index.html                       Hub central (portada)
├── futbol/                          Blog de fútbol
│   └── index.html
├── nba/                             Blog de NBA
│   └── index.html
├── F1/                              Blog de F1
│   └── index.html
├── otros/                           Blog de otros deportes (NHL, MLB, NFL, UFC, WWE, surf, etc.)
│   └── index.html
│
├── extractor_local.py               Extractor principal (scraping + clasificación + dedup)
├── monitor_config.json              Configuración de monitoreo y alertas (Fase 0+)
│
├── output/                          JSON que consume el frontend
│   ├── agenda_futbol.json
│   ├── agenda_nba.json
│   ├── agenda_f1.json
│   ├── agenda_otros.json
│   ├── agenda_all.json              Unificado
│   ├── agenda_surf.json             Candidatos WSL (fuente de la agenda de surf)
│   └── health.json                  (Fase 1+) Métricas de salud por corrida
│
├── docs/
│   └── health-schema.md             Contrato del archivo health.json
│
├── .github/
│   └── workflows/
│       └── baseline-snapshot.yml    Workflow manual para capturar fotos del estado
│
├── banners.json                     Banners promocionales del hub
└── README.md                        Este archivo
```

---

## Cómo funciona el sistema, en una página

**Fuentes de datos:**

- **Cuatro dominios espejo de streamxhd** (`.com`, `.st`, `.click`, `.sbs`). Publican la agenda HTML con artículos de eventos y sus servidores de streaming.
- **Canal de YouTube de WSL** (`@wsl/streams`). Fuente de los eventos de surf. Cada evento suele tener dos transmisiones paralelas (inglés y portugués) que se agrupan en un solo evento con dos servidores.
- **Calendarios de Google** configurados en el hub. Aportan programación de WWE, AEW, TNA, NJPW y F1 antes de que los dominios de streamxhd las publiquen.

**Piezas del sistema:**

- **El extractor** (`extractor_local.py`) corre periódicamente en GitHub Actions. Scrapea las cuatro fuentes, clasifica, deduplica, agrupa transmisiones paralelas de WSL, y escribe los JSON por deporte más el unificado.
- **El hub central** (`index.html`) es la portada. Carga los cuatro JSON y los calendarios en paralelo, deduplica, y muestra tres bloques: ticker superior con próximos eventos, tarjetas por deporte con su estado, y sección "EN VIVO AHORA" con los eventos activos. Cada tarjeta enlaza al blog correspondiente con deep link.
- **Los cuatro blogs** (`futbol/`, `nba/`, `F1/`, `otros/`) son reproductores especializados. Cada uno carga solo su JSON, muestra agenda en sidebar con filtros y búsqueda, tiene reproductor multi-pantalla (hasta cuatro pantallas simultáneas) y modo cine, y acepta deep links para abrir un evento específico.

**Cómo se maneja el estado de un evento:**

- El estado real viene en el JSON del extractor (`EN VIVO`, `PRONTO`, `FINALIZADO`). El frontend lo respeta tal cual.
- Solo los eventos sin estado explícito (los que vienen de calendarios) se pueden convertir a vivo por paso de tiempo, con duración esperada por deporte.
- Excepción importante: los eventos de surf y cualquier evento cuyo servidor sea de YouTube nunca pasan de `PRONTO` a `EN VIVO` por el solo paso del tiempo. Si el extractor dice programado, sigue programado hasta que el propio YouTube confirme que arrancó. Esto evita falsos positivos cuando un evento WSL está retrasado por olas.

**Cómo se manejan las zonas horarias:**

- El extractor normaliza toda fecha a ISO-8601 con offset o UTC antes de escribir los JSON.
- El frontend parsea con `new Date()` y deja que el navegador convierta a hora local del usuario.
- Toda la lógica de ordenamiento y estado se hace sobre timestamps UTC, nunca sobre strings de hora visible.

---

## Operación y monitoreo

### Baseline snapshots

El estado del sistema puede capturarse como una foto inmutable en cualquier momento, sin tocar el código.

**Desde Codespaces (o cualquier terminal con `gh` autenticado):**

```bash
gh workflow run baseline-snapshot.yml
# opcional, para distinguir el tag:
gh workflow run baseline-snapshot.yml -f tag_suffix=pre-fase1
```

**Desde la UI de GitHub:**

Ir a la pestaña Actions → Baseline Snapshot → *Run workflow*.

El resultado aparece como un Release con tag `baseline-YYYY-MM-DD` en la página de Releases del repo. El release incluye un zip con todos los JSON que el extractor produjo en esa corrida, un archivo `_meta.txt` con metadatos del commit y del runner, y el resumen legible en la descripción.

### Archivos operativos

- **`docs/health-schema.md`**: contrato del archivo `output/health.json` que el extractor escribirá a partir de la Fase 1.
- **`monitor_config.json`**: configuración de umbrales de alerta y flags de features. Todos los flags arrancan en `false`; cada fase los activa secuencialmente.

### Dónde ver el estado del sistema

- **Pestaña Actions** del repo: cada corrida del extractor tiene un resumen en su job summary.
- **Issues** del repo: las alertas activas se crean como issues con etiqueta `alert:critical`, `alert:warning` o `alert:info` (a partir de Fase 1.2).
- **Releases**: los baseline snapshots quedan permanentemente descargables.
- **README** (esta página): punto de entrada para todo lo anterior.

El "panel de administración" del sistema es GitHub mismo: solo el propietario del repo y colaboradores tienen acceso a Actions, Issues y Releases. No hay un panel web separado en Fase 0 ni en Fase 1.

### Cadencia recomendada del extractor

- **Extractor principal**: cada 15 minutos. Menos frecuente retrasa la detección del arranque de un vivo. Más frecuente introduce presión innecesaria sobre los dominios de streamxhd y sobre YouTube.
- **Baseline snapshots**: manuales, cuando haga falta congelar una foto de referencia (antes de iniciar una fase nueva, después de un cambio grande, o para diagnóstico puntual).
- **Hub central**: refresca datos cada 5 minutos y re-renderiza cada minuto (para actualizar los "hace X minutos"). Los blogs no refrescan automáticamente; se actualizan al recargar.

### Señales de alerta para revisar el log

Cuando una corrida del extractor muestra alguna de estas, algo cambió en el mundo externo y conviene investigar:

- Un dominio que históricamente devolvía 20–30 eventos devuelve 0. Probable cambio de markup o bloqueo.
- El porcentaje de descartes por "sin servidores" sube bruscamente. Probable cambio del dominio del CDN o del formato de URLs.
- La cantidad total de eventos crudos cae a menos de la mitad de la mediana de los últimos días. Alguna fuente está caída.
- Los eventos con flag `unico_origen` se disparan (muchos eventos aparecen solo en un dominio). Probable que alguno de los otros tres dominios esté caído.
- El canal de YouTube WSL no devuelve ningún vivo cuando históricamente hay eventos activos en la franja horaria. Puede ser cambio de estructura del DOM de YouTube o bloqueo del runner.
- La agenda de surf (`agenda_surf.json`) queda vacía después de una corrida donde había candidatos. Falla del detector de estado o de la escritura del archivo.

---

## Flujo de trabajo con este repositorio

### Correr el extractor localmente (para pruebas)

```bash
# En Codespaces o entorno local
pip install playwright beautifulsoup4 lxml
playwright install chromium --with-deps
python extractor_local.py
```

Esto escribe los JSON en `output/`. No hace commit ni push.

### Correr el extractor por GitHub Actions (producción)

El extractor corre por un workflow programado (cadencia típica: cada 15 minutos) y commitea los JSON actualizados de vuelta a la rama `main`. Los cambios quedan visibles en el hub y los blogs inmediatamente después del push.

### Capturar un baseline del estado actual

Ver "Operación y monitoreo" arriba.

### Publicar un cambio de código

1. Trabajar en una rama (no en `main` directo, si es posible).
2. Commitear con mensaje descriptivo.
3. Push a la rama y abrir un pull request, o mergear directo si es un cambio pequeño y confiable.
4. Verificar en Actions que la próxima corrida del extractor no se rompió.
5. Opcionalmente, capturar un baseline antes y después del cambio para comparar.

### Agregar un nuevo deporte o un nuevo blog

1. Actualizar el extractor para clasificar los eventos de ese deporte al nuevo blog. La clasificación está en `clasificar_evento()`.
2. Añadir la entrada correspondiente en `APP_CONFIG.jsonSources` del `index.html` del hub.
3. Crear la carpeta del nuevo blog con su `index.html`. Se puede clonar la estructura de `otros/index.html` y adaptar colores y `DEPORTE_ACTUAL`.
4. Añadir el blog a `APP_CONFIG.jsonSources`.
5. Añadir el campo `deporte_upper` al `agenda_all.json` para que el hub lo pueda consumir si quiere mostrar todos los eventos.

---

## Convenciones del proyecto

- **Idioma del código y los comentarios**: español. Los nombres de funciones y variables en español son intencionales para mantener consistencia.
- **Commits**: prefijo `chore`, `feat`, `fix`, o `docs` según el tipo de cambio, con descripción corta en español. Ejemplo: `fix(scraper): detectar correctamente streams RE-AIR de WSL`.
- **Nunca renombrar campos existentes de JSON sin subir `schema_version`**. Los cambios compatibles (agregar campos nuevos) no requieren subir versión, pero sí conviene documentarlos.
- **Cada feature de observabilidad o monitoreo tiene su flag en `monitor_config.json`**. Todos arrancan en `false`; se activan uno a uno a medida que cada fase avanza.
- **Nada de credenciales hardcodeadas en el frontend**. La única clave presente es la API key de Google Calendar, que es una restricción de referer y está pensada para ser pública en el frontend (Google exige que esté en el cliente en este flujo).

---

## Estado del proyecto

El proyecto está en fase de implementación incremental del plan de mejora. Fases completadas o en curso:

- **Fase 0** (completada): baseline snapshot workflow, esquema de health.json, plantilla de monitor_config.json, documentación en README.
- **Fase 1** (próximamente): observabilidad completa con health.json, alertas por issue de GitHub, y verificación end-to-end de reproducción de streams.
- **Fase 2** (posterior): enrutador inteligente de dominios con fallback y alertas específicas.
- **Fase 3** (posterior): SEO y analytics.
- **Fase 4** (posterior): monetización, cuando haya tráfico estable.

Cada fase tiene criterios de cierre objetivos documentados en el plan de implementación.

---

## Licencia y contacto

Este repositorio es de uso personal. Para consultas o colaboración, contactar al propietario del repositorio en GitHub: [@unrealmatpro](https://github.com/unrealmatpro).

---

## Referencias rápidas

- **Documentación del esquema de health.json**: [`docs/health-schema.md`](docs/health-schema.md)
- **Configuración de monitoreo**: [`monitor_config.json`](monitor_config.json)
- **Workflow de baseline**: [`.github/workflows/baseline-snapshot.yml`](.github/workflows/baseline-snapshot.yml)
- **Extractor principal**: [`extractor_local.py`](extractor_local.py)
