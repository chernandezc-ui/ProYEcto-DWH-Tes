# Avances Etapa 2, Hardening del Runner y Diagnóstico ETL

**Rama:** `feat/seguimiento-proyecciones` (`ProYEcto-DWH-Tes` y `Fronentde`)  
**Fecha:** 2026-12-10

---

## 1. Correcciones de revisión técnica (Backend Etapa 2)

Se aplicaron y probaron los 6 hallazgos críticos detectados sobre el commit `a7b4588`:

1. **Zona horaria y días en programaciones ETL** (`backend/repositorios/repo_programaciones.py`):
   - `_calcular_proxima_utc` ahora evalúa `hora_ejecucion` y `dias_semana` en `ZoneInfo(zona_horaria)` (por defecto `America/Lima`) antes de convertir a UTC.
2. **Reutilización de enrutamiento y marcas del ETL para Excel** (`backend/nucleo/etl_catalogo.py`, `backend/api/rutas_ingesta.py`):
   - `rutas_ingesta.py` ahora reutiliza `RUTAS`, `_inferir_carpeta_por_archivo` (tildes y alias) y `_archivo_tiene_marca_vigente` (`.procesado.json`) directamente desde `ETL/bronce/rutas.py`.
3. **Límites y auditoría en disparo manual de programaciones** (`backend/api/rutas_etl.py`):
   - `POST /api/v1/etl/programaciones/{id}/ejecutar` pasa `max_reintentos` y `timeout_segundos` a `iniciar_corrida` y registra `LANZAR_ETL` en `Auditoria.Log_Acceso`.
4. **Persistencia de `es_activo` en operarios** (`backend/repositorios/repo_catalogos.py`):
   - `insertar_personal` y `actualizar_personal` persisten `Silver.Dim_Personal.Es_Activo`; si falta la migración `fase72` y se solicita `es_activo=False`, responden HTTP 422 en lugar de fingir éxito.
5. **Columnas compuestas en contexto de cuarentena** (`backend/repositorios/repo_cuarentena.py`):
   - `_cargar_contexto_bronce` separa `Campo_Origen` por comas para poblar `columnas_afectadas` y `columnas_resaltadas_bronce`.
6. **DDL retirado de ejecución en caliente → Migración versionada**:
   - Creada migración idempotente `ETL/sql_migrations/fase72_programacion_etl_y_personal_activo.sql` y registrada en `ETL/sql_migrations/manifest.json`.
   - Eliminados `CREATE TABLE` y `ALTER TABLE` de los repositorios en tiempo de ejecución.

---

## 2. Mejoras al Runner ETL y Siembra de Reglas

- **Siembra ejecutada en SQL Server local:** `ETL/tools/sembrar_reglas.py` insertó las **46 reglas** faltantes en `Config.Parametros_Pipeline` (*Reglas completas y coherentes*).
- **Auto-siembra al arrancar el runner** (`backend/runner/runner.py`): `_asegurar_reglas_semilla()` inserta reglas faltantes al inicio sin sobrescribir nada existente.
- **Corrección de crash en reintentos** (`backend/runner/runner.py`):
  - Reemplazado `f"{id_corrida}-r{n}"` (39 chars, truncaba `Control.Corrida.ID_Corrida VARCHAR(36)`) por `str(uuid.uuid4())`.
  - Decrementa `max_reintentos` al insertar la corrida y usa `_dormir_interrumpible` durante el backoff para detener en ≤1 s.
- **Ejecución automática de programaciones** (`backend/runner/runner.py`, `backend/repositorios/repo_programaciones.py`):
  - Revisa `Control.Programacion_ETL` cada 30 s, respeta `evitar_solapamiento`, avanza `Proxima_Ejecucion_UTC` y tolera caídas transitorias de BD sin detener el ciclo principal.
- **Suite de pruebas backend:** `163 passed, 8 skipped` (`pytest backend/tests -q`).

---

## 3. Panel de Control Nativo en Rust (`D:\DAtaware\acp-launcher`, v0.2.0)

Proyecto independiente en Rust (`eframe/egui`, binario único `target/release/acp-launcher.exe`, `4.53 MB`, `6/6` tests):

1. **Windows Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) + Watchdog** con backoff (`2s → 5s → 15s`, máx. 3 intentos) para 0 procesos huérfanos y auto-recuperación.
2. **Inspector y liberador seguro de puertos** (`:8810` / `:3000`, restringido a `python.exe`/`node.exe`/`uvicorn.exe`).
3. **Monitor nativo de recursos:** RAM/CPU del árbol completo de cada servicio, espacio libre en `D:` y peso de `backend/logs/`.
4. **File Watcher OS sobre `ETL/data/entrada/`** con debounce de 3 s, lista de `.xlsx` pendientes y auto-disparo ETL opcional.
5. **Diagnóstico fuera de banda y paquete de soporte `.zip`:** servicio Windows de SQL Server, `.venv`, `sembrar_reglas.py --verificar`, `migration_runner.py --dry-run` y botones 1-clic para sembrar reglas y aplicar migraciones.
6. **Instancia única (Named Mutex) + Bandeja del sistema + Toast nativos + Arranque con Windows (`HKCU\...\Run`).**

---

## 4. Diagnóstico pendiente de la última corrida ETL (Circuit Breaker Crítico)

La corrida procesó `493,105` filas de 3 archivos Bronce y se detuvo por Circuit Breaker (>5% rechazo) por 3 causas de datos/mapeo identificadas en BD:

| Fact | Rechazo | Causa raíz verificada en Bronce | Próximo paso recomendado |
|---|---|---|---|
| `Fact_Conteo_Fenologico` | `52,208 / 52,208` (100%) | `Fenologia de Produccion 2024.xlsx` entró sin fila de encabezados (fila 1 usada como nombres de columna; `Fecha_Raw` quedó `NULL`). | Agregar encabezados al Excel o retirarlo de `entrada/`; rechazar archivos sin cabecera en `ETL/bronce/cargador.py`. |
| `Fact_Ciclos_Fenologicos` | `212,735 / 212,735` (100%) | `Ciclos fenológicos 2025.xlsx` trae el estado en `DESCRIPCIONESTADOCICLO` (`VERDE`), que no está mapeado a `Etapa_Fenologica_Raw` y cayó a `Valores_Raw`. | Mapear `DESCRIPCIONESTADOCICLO → Etapa_Fenologica_Raw` en `ETL/bronce/cargador.py`. |
| `Fact_Tasa_Crecimiento_Brotes` | `39,098 / 228,162` (17.14%) | `Tasa de Crecimiento 2026 - 2027.xlsx` no incluye `Fundo`/`Sector` y hay combinaciones vigentes duplicadas en `Silver.Dim_Geografia` (ej. módulo `9.1`). | Depurar duplicados vigentes en `Silver.Dim_Geografia` o agregar `Fundo`/`Sector` al Excel. |

### Siguientes pasos técnicos propuestos
- Aplicar `fase72_programacion_etl_y_personal_activo.sql` vía `migration_runner.py`.
- Corregir los mapeos/validaciones de los 3 archivos anteriores en `ETL/bronce/cargador.py`.
- Evaluar aceleración del ETL en Rust: módulo nativo `PyO3` (`calamine` + Levenshtein paralelo con `rayon`) para bajar el tiempo de procesamiento de `pipeline.py`, y/o runner nativo en Rust.
