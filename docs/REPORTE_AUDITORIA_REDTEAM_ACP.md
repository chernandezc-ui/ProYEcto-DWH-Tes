# REPORTE FORENSE DE AUDITORÍA RED-TEAM Y CHAOS ENGINEERING — DWH MEDALLION ACP

**Fecha de auditoría:** 2026-12-11  
**Rol:** Staff Data Architect / Principal Data Auditor & Chaos Engineer (Sin contexto previo)  
**Alcance auditado (SOLO LECTURA):**
- Backend / ETL: `D:\DAtaware\ProYEcto-DWH-Tes`
- Frontend: `D:\DAtaware\acp-control-web`
- Base de datos SQL Server: `CUBOX\MSSQLSERVER01` / `ACP_DataWarehose_Proyecciones` (inspección estrictamente `SELECT`-only)
- Suite de caos aislada ejecutada: `C:\Users\CUBITOX\.gemini\antigravity\brain\d7a5c9cd-7a44-4d8b-be7c-ae2a8d05666d\scratch\redteam\ataque_caos.py` (100% en memoria con mocks y Excels sintéticos en `_tmp/`)
- Benchmarks de contraste: Google Cloud Data Agent Kit (`gcp-dataflow` v6, `gcp-data-pipelines` v3, `data-autocleaning` v2)

---

## 1. RESUMEN EJECUTIVO BRUTAL

El sistema funciona hoy en producción local **por inercia y a fuerza de desactivar sus propios controles de calidad**, pero presenta **corrupción silenciosa de datos ya materializada en producción**, fallos críticos de lógica en el motor de hechos y geografía, riesgos de seguridad/DoS en la API y cuellos de botella fatales que lo harían colapsar al escalar 10x.

### Conteo Global de Hallazgos (33 pruebas de caos en memoria + auditoría estática + evidencia live DB)

| Severidad | Confirmados por `ataque_caos.py` | Confirmados por Auditoría Estática / Live DB | Total Consolidado |
|---|---:|---:|---:|
| **CRÍTICO** | 10 | 5 | **15** |
| **ALTO** | 12 | 7 | **19** |
| **MEDIO** | 8 | 6 | **14** |
| **BAJO** | 1 | 3 | **4** |
| **TOTAL** | **31 / 33 pruebas rompieron el sistema** | **21 hallazgos adicionales** | **52 hallazgos únicos** |

### Evidencia Forense Incontrovertible en Producción Real (`ACP_DataWarehose_Proyecciones`, SOLO LECTURA)

1. **100.00% de pérdida de identidad del evaluador en el fact más grande del DWH:** `Silver.Fact_Conteo_Fenologico` tiene **2,837,778 filas**, y **2,837,778 (100%)** tienen `ID_Personal = -1` ("Sin Evaluador"). Causa raíz doble: `fact_conteo_fenologico.py:227` pasa `col_dni='Evaluador_Raw'` (nombres con espacios) por `utils/dni.py:procesar_dni()` que **elimina todos los espacios** (`"Juan Carlos Perez"` → `"JuanCarlosPerez"`), rompiendo el match contra `Silver.Dim_Personal.Nombre_Completo`; además `cargador.py:905` sobrescribe `Evaluador_Raw` con `Nombres_Raw` descartando `EVALUADOR` si no viene `Nombres`.
2. **RCSI DESACTIVADO en producción (`is_read_committed_snapshot_on = False`)** pese a existir la migración `ETL/sql_migrations/fase71_habilitar_rcsi.sql`. Resultado: la API recurre masivamente a `WITH (NOLOCK)` (lecturas sucias/fantasma/doble conteo durante `TABLOCK`/`MERGE` concurrentes).
3. **Capa Gold 100% muerta:** `GOLD_HABILITADO = false` en `Config.Parametros_Pipeline` y **0 vistas / 0 tablas** en el esquema `Gold`. La API (`repo_evaluaciones.py`) salta Gold y hace **full-scans `WITH (NOLOCK)` sobre 8 tablas Silver** (incluyendo 2.83M filas de conteo) agregando todo en RAM de Python.
4. **Circuit Breakers saboteados en producción + bypass en código:**
   - En `Config.Parametros_Pipeline`: `BREAKER_ERROR_PCT` y `BREAKER_CRITICO_PCT` fueron fijados en **`101`** para `Fact_Areas_Plantas`, `Fact_Censo_Plantas`, `Fact_Evaluacion_Pesos` y `Fact_Telemetria_Clima` (deshabilitándolos completamente; en `Evaluacion_Pesos` el rechazo real es 11.1%: 1,232/11,066).
   - En código: `fact_cosecha_sap.py:226,231,234-240` **descarta el valor de retorno de `finalizar_proceso()`**, desactivando el Circuit Breaker al 100% para `Fact_Cosecha_SAP`.
5. **138,342 registros acumulados en `MDM.Cuarentena` (`PENDIENTE = 138,342`, `RESUELTO = 0`, `DESCARTADO = 0`):**
   - `111,809` filas en `Bronce.Conteo_Fruta` (`Fecha vacia`, 13.5% de la tabla).
   - `25,512` filas en `Bronce.Tasa_Crecimiento_Brotes` (`Registro duplicado idéntico descartado tempranamente`).
   - `465` filas en `Bronce.Floracion` + `4` en `Bronce.Censo_Plantas` por geografía incompleta (`F_ID=1 S_ID=0 M_ID=0`).
   - `352` filas en `Bronce.Telemetria_Clima` con `Humedad fuera de rango 0-100 (recibido: nan)` — insertadas en Silver como `NULL` y marcadas `PROCESADO` en Bronce mientras quedan `PENDIENTE` en `MDM.Cuarentena`.
6. **Filas zombi en Bronce:** `Bronce.Telemetria_Clima` tiene **14 filas** atascadas perpetuamente en `Estado_Carga = 'CARGADO'` (verificado: `FechaHora_Raw = NULL`, `Sector_Raw = 'SIN_SECTOR'`). `fact_telemetria_clima.py:106` hace `dropna()` sin rechazarlas, por lo que se re-leen en cada corrida ETL eternamente.
7. **Explosión de `Silver.Dim_Geografia` con sentinels `0`:** De **48,323** filas en `Dim_Geografia`, **46,222 (95.6%)** son auto-generadas (`AUTO_ETL: 21,851`, `AUTO_SP_CAMA: 24,371`). El **100% (21,851/21,851)** de las filas `AUTO_ETL` tienen `ID_Sector_Catalogo = 0`, **51** tienen `ID_Turno_Catalogo = 0`, **412** `ID_Valvula_Catalogo = 0`, y **1,742** `ID_Cama_Catalogo = 0` debido a que `lookup.py:816` auto-crea geografías degradadas con `0` cuando Turno/Válvula/Cama no existen en catálogo.

---

## 2. TRAZADO FORENSE EXACTO PUNTA A PUNTA (ARQUITECTURA REAL)

### Fase A — Ingesta y Autodetección (`ETL/bronce/`)

1. **Despacho / Descubrimiento (`ETL/bronce/rutas.py`):**
   - `obtener_carpeta_entrada()` (`rutas.py:41-49`): lee `ACP_CARPETA_ENTRADA` (env o `.env` raíz) o default `ETL/data/entrada`.
   - `listar_carpetas_con_archivos()` (`rutas.py:426-480`):
     - **Rama 1 (Subcarpetas, L441-453):** itera subdirectorios, normaliza vía `_resolver_carpeta_canonica()` (`RUTAS` de 23 carpetas + `ALIAS_CARPETAS` de 4 alias). Ignora `~$*` y archivos con marca `.procesado.json` vigente (`tamano_bytes` + `mtime_ns` + estado `PROCESADO|RECHAZADO`, L408-423).
     - **Rama 2 (Bandeja única raíz `*.xlsx`, L456-467):**
       1. `_inferir_carpeta_por_archivo()` (`L138-158`): normaliza stem → busca primero en `ALIAS_ARCHIVOS` (sin ordenar por longitud!) → luego en `RUTAS` (ordenado por longitud desc).
       2. Si falla → `_inferir_carpeta_por_encabezados()` (`L367-376`) → llama `detectar_hojas_bd_en_excel(solo_hojas_bd=True)` (`L301-337`) que lee primeras 15 filas × 40 cols con `openpyxl` (fallback `calamine`) solo de la primera hoja y hojas que matchean `_PATRON_HOJA_BD` (`bd|base|bases|data|raw|general|registro`) → `clasificar_encabezados()` (`L340-364`) contra `FIRMAS_ENCABEZADOS` (17 tablas) usando substring matching (`any(clave in enc)`). Si hay empate exacto (`mejor_score == segundo_score`) devuelve `None` y **el archivo queda varado silenciosamente**.
   - **Utilidad externa (`ETL/bronce/extraer_hojas_bd.py`):** CLI standalone (`extraer_hojas_bd()`, L89-159) que escanea `ETL/data/referencia`, toma por carpeta/hoja la versión con más `max_row`, detecta header (`_encontrar_fila_encabezado`, primera fila con >=6 textos o mayor conteo en primeras 10 filas, L39-57), limpia abreviaturas de `evaluacion_pesos` (`M`, `T`, `Var.`) y exporta `.xlsx` de 1 hoja `'BD'` a `ETL/data/entrada/<carpeta>/`.

2. **Lectura, Normalización, Validación de Layout y Carga a Bronce (`ETL/bronce/cargador.py`):**
   - `ejecutar_carga_bronce()` (`L1807-1839`): recorre pendientes secuencialmente; por cada archivo registra inicio/fin en `Auditoria.Log_Carga` y llama `cargar_archivo()` (`L1687-1804`).
   - **Copia temporal:** `_crear_copia_temporal_excel()` (`L648-653`) copia el `.xlsx` a `tempfile` para evitar bloqueos de Excel abierto.
   - **Proyección / Lectura (`L1707-1728`):**
     - 7 carpetas tienen proyectores hardcodeados: `reporte_clima`, `conteo_fruta`, `peladas`, `induccion_floral`, `tasa_crecimiento_brotes`, `censo_plantas` (incluye `pd.melt` ancho→largo L1295-1302), `telemetria_clima` (sintetiza `FechaHora_Raw` y extrae `Sector` por regex `\b([A-Z]\d{2})\b` del nombre de archivo o `SECTOR_CLIMATICO_DEFECTO`).
     - El resto usa `_detectar_hoja_y_header()` (`L1391-1421`): evalúa todas las hojas en `header_idx ∈ {0, 1}` puntuando `(match_cols_bronce, -unnamed, -desconocidas)` usando `engine='calamine'`.
   - **Normalización de encabezados (`L514-572`):** `_normalizar_nombre_columna_base()` quita tildes, reemplaza `°/º/#`, colapsa a `_`, y ejecuta **`re.sub(r'_(\d+)$', r'\1', texto)`** (BUG CRÍTICO: rompe `_ALIAS_COLUMNAS` para columnas terminadas en `_1`, `_2`, etc.) → aplica `_ALIAS_COLUMNAS` (`L261-498`, case-insensitive) → agrega sufijo `_Raw` → `_consolidar_columnas_duplicadas()` (`bfill(axis=1)`).
   - **Validación de Layout (`L1735-1762`):**
     - `_validar_layout_critico()` (`L1591-1651`): solo aplica a `Bronce.Floracion` y `Bronce.Fisiologia`.
     - `_validar_enrutamiento_global()` (`L1654-1684`): si la carpeta actual tiene score < 0.5 y otra ruta en `_FIRMAS_RUTA_SUGERIDA` tiene score >= 0.8 y >= 6 cols → `RUTA_CONTENIDO_INCOMPATIBLE`.
     - Si cualquiera falla → `archivar_archivo_rechazado()` (mueve a `data/rechazados/` o marca `.procesado.json`), marca `resultado['critico'] = True` → **aborta el pipeline completo en `pipeline.py:939-948`**.
   - **Casteo, Alineación y `Valores_Raw` (`L1764-1776`):**
     - `castear_todo_a_texto()` (`L575-589`) → `agregar_columnas_sistema()` (`Fecha_Sistema`, `Nombre_Archivo`, `Estado_Carga='CARGADO'`).
     - `_alinear_dataframe_a_tabla()` (`L1468-1548`): consulta `INFORMATION_SCHEMA.COLUMNS` (cacheado en `_CACHE_COLUMNAS_BRONCE`), aplica renames case-insensitive y ~15 fallbacks hardcodeados; columnas no físicas se serializan en `Valores_Raw` vía `_serializar_valores_extra()` (`"col=val | col2=val2"`, sin escape de `|` ni `=`).
     - `insertar_en_bronce()` (`L607-645`): `INSERT INTO [esquema].[tabla]` vía `cursor.fast_executemany = True` (sin chunking! fallback a `False`) → `archivar_archivo()` mueve a `data/procesados/<carpeta>/<stem>_<ts>.xlsx`.

---

### Fase B — Orquestación del Pipeline (`ETL/pipeline.py`)

`ejecutar()` (`pipeline.py:893-1088`) ejecuta **13 pasos numerados** (`TOTAL_PASOS_COMPLETO = 13`):

| Paso | Línea | Operación Exacta | Transacción / Concurrencia / Fallo |
|---:|---|---|---|
| **01/13** | L908-915 | `verificar_conexion()` + `limpiar_sesiones_huerfanas()` (`KILL` a sesiones sleeping `ACP_ETL_Pipeline` >= 5 min con tx abierta) | Si falla conexión → `sys.exit(1)` |
| **02/13** | L917-923 | `verificar_objetos_criticos(engine)` (`verificacion_esquema.py`) + `reglas.verificar_completitud(engine)` | Falla rápido con `ErrorEjecucionPipeline` |
| **03/13** | L925-928 | `limpiar_lookup()` + `limpiar_params()` + `_cargar_configuracion_operativa()` | Limpia cachés en memoria |
| **04/13** | L930-948 | `ejecutar_carga_bronce()` (Excel → `Bronce.*`) | Commit por archivo; si `critico=True` aborta todo el pipeline |
| **05/13** | L950-953 | `cargar_dim_personal(engine)` (SCD1) | Secuencial |
| **06/13** | L955-959 | `cargar_dim_geografia_v2(engine)` | **NO-OP** si no existe `Silver.Dim_Geografia_Obsoleta` (`dim_geografia_v2.py:222`) |
| **07/13** | L961-995 | Condicional: si ingresaron tablas Bronce con cama → `EXEC Silver.sp_Upsert_Cama_Desde_Bronce` (`@Modo_Aplicar=1`, `@Cama_Min=0`, `@Cama_Max=100`) | Verifica `Silver.Dim_Geografia WHERE ID_Cama_Catalogo <> 0`; error aborta pipeline |
| **08/13** | L997-1020 | `EXEC Silver.sp_Validar_Calidad_Camas` (`@Cama_Max=100`, `@Max_Camas_Por_Geo=100`) | Si `Estado_Calidad_Cama IN ('RIESGO_CONTAMINACION')` aborta pipeline |
| **09/13** | L1027-1039 | **Secuencial obligatorio:** `Fact_Ciclo_Poda` (`_ejecutar_fact`) | Si `CB_CRITICO` → `_abortar_por_breaker_critico()` |
| **10/13** | L1042-1051 | Si `Fact_Ciclo_Poda` OK → `EXEC Silver.sp_Sincronizar_Periodos_Campana` + `limpiar_lookup()` | Actualiza `Silver.Bridge_Modulo_Campana` antes de los demás facts |
| **11/13** | L1054-1060 | **Paralelo:** 14 facts restantes vía `ThreadPoolExecutor(max_workers=4)` (`_ejecutar_facts_en_paralelo`, L705-764) | Cada fact abre su propio `ContextoTransaccionalETL`. Ante `CB_CRITICO` cancela pendientes pero las en curso terminan y commitean! |
| **12/13** | L1063-1081 | `refrescar_todos_los_marts()` (`gold/marts.py`) evaluando `marts_bloqueados_por_fallas()` | **DESHABILITADO en prod (`GOLD_HABILITADO=false`)**; además `marts.py` ahora solo hace `SELECT TOP 1` + `COUNT(*)` sobre vistas inexistentes |
| **13/13** | L1083-1088 | Resumen final en consola/JSON log (`logs/etl_<ts>.json`). Si `errores_pipeline` → `raise ErrorEjecucionPipeline` | — |

> **Modo alternativo (`--modo-ejecucion facts`, L780-890):** Serializa el reproceso de facts seleccionadas dentro de `reconstruir_fact_atomica()` (`reproceso_atomico.py:30-43`), envolviendo `UPDATE Bronce SET Estado_Carga='CARGADO'` + `TRUNCATE/DELETE Silver.Fact` + recarga + verificación de breaker en **una sola transacción** vía `EngineTransaccional`.

---

### Fase C — Decodificación de Geografía y MDM (`ETL/mdm/`)

#### C.1 Flujo Exacto de `resolver_geografia()` (`ETL/mdm/lookup.py:759-838`)
Entrada: `(fundo, sector, modulo, engine, turno, valvula, cama)`
1. **Tokenización (`L770-775`):**
   - `fundo_token = _geo_nombre_token(fundo) or fundo_defecto()` (`ARANDANO ACP`). Conserva letras y números (`casefold()`).
   - `sector_token = _geo_nombre_token(sector)`.
   - `modulo_token`, `turno_token`, `valvula_token`, `cama_token` → `_geo_token()` (`L129-145`) → llama `utils/texto.py:normalizar_componente_geografico()` (`L169-204`: extrae único número por regex `[+-]?\d+(?:\.\d+)?` — **BUG guión negativo!**; si `es_test_block()` conserva texto) → colapsa decimales `.0` con `_RE_GEO_LIMPIEZA`.
2. **Bloqueo global y caché (`L783-786`):** `with _cache_lock:` (`threading.RLock()`). Busca tupla de 6 tokens en `_cache_mapas['geo_resolucion_catalogos']`.
3. **Resolución de Módulo Canónico (`_resolver_id_modulo_catalogo_con_reglas`, L658-693):**
   - **Nivel 1 — Regla simple exacta:** busca `MDM.Regla_Modulo_Raw` (`WHERE Es_Activa=1`, 14 filas en prod) por `Modulo_Raw.upper() == modulo_token.upper()` → obtiene `(Modulo_Int, SubModulo_Int, Es_Test_Block)` → busca en `Silver.Dim_Modulo_Catalogo`.
   - **Nivel 2 — Regla por rango de turno:** si `turno_token.isdigit()`, busca `MDM.Regla_Modulo_Turno_SubModulo` (4 filas en prod) donde `Modulo_Raw_Base.upper() == modulo_token.upper()` y `Turno_Desde <= t <= Turno_Hasta` → busca en `Dim_Modulo_Catalogo`.
   - **Nivel 3 — Fallback directo / Submódulo:** `_descomponer_modulo_submodulo_token()` separa `9.1` → `('9', '1')` → busca en `Silver.Dim_Modulo_Catalogo` (`_resolver_id_modulo_catalogo`, L695-734).
4. **Lookup en Catálogos Independientes (`_obtener_id_catalogo`, L530-561):**
   - Resuelve `id_fundo` (`Dim_Fundo_Catalogo`), `id_sector` (`Dim_Sector_Catalogo`), `id_turno` (`Dim_Turno_Catalogo`), `id_valvula` (`Dim_Valvula_Catalogo`), `id_cama` (`Dim_Cama_Catalogo`). Si no existe o hay alias ambiguo normalizado → retorna `0` (Sentinel).
5. **Gate Fundo/Sector (`L798-806`):**
   - Si `id_fundo <= 0` o (`sector_token is not None` y `id_sector <= 0`) → retorna `PENDIENTE_GEOGRAFIA_NO_EXISTE` (sin registrar en `MDM.Catalogo_Geografia`!).
   - **FALTA GATE** para `turno_token`, `valvula_token`, `cama_token`!
6. **Lookup en `Silver.Dim_Geografia` (`_resolver_id_geografia_desde_catalogos`, L563-622):**
   - Búsqueda O(1) en `_cache_mapas['geo_indice_mtv']` por clave `(id_modulo, id_turno, id_valvula, id_cama)`.
   - Filtra por `id_fundo > 0` y `id_sector > 0`.
   - **Desempate `id_sector == 0` (`L594-605`):** si quedan >1 candidatos y `id_sector == 0`:
     - Si existe **exactamente 1** candidato con `ID_Sector_Catalogo > 0` → lo selecciona (descarta `SIN_SECTOR=0`).
     - Si hay 0 con sector real y 1 con `ID_Sector_Catalogo == 0` → selecciona ese.
     - Si compiten ≥2 sectores reales → retorna `GEOGRAFIA_AMBIGUA` (`id_geografia: None`).
   - Si queda exactamente 1 → retorna `RESUELTA_CATALOGOS`.
7. **AUTO_CREATE (`L816-826`):**
   - Si `id_modulo > 0 and id_fundo >= 0 and id_sector >= 0` → `_crear_combinacion_geografia()` (`L624-654`) hace `INSERT INTO Silver.Dim_Geografia (... Nivel_Granularidad='AUTO_ETL', Es_Vigente=1)` en **transacción autónoma (`engine.begin()`)**, actualiza `_cache_mapas['geo_indice_mtv']` (pero NO `_cache['Silver.Dim_Geografia']` ni `geo_indice_id_modulo`!) y retorna `RESUELTA_AUTO_CREATE`.
8. **Fallback Aprendizaje (`L828-838`):**
   - Si `id_modulo == 0` → `registrar_aprendizaje_geografia()` inserta en `MDM.Catalogo_Geografia (Es_Activa=0)` si no existe → retorna `PENDIENTE_GEOGRAFIA_NO_EXISTE`.

#### C.2 Homologación de Variedades (`ETL/mdm/homologador.py`)
- `homologar_columna()` (`L395-464`) → por cada valor único (memoizado por `_clave_variedad()`):
  1. `buscar_match_exacto()` contra `MDM.Diccionario_Homologacion` (aprobados: `Aprobado_Por IS NOT NULL AND != 'PENDIENTE'`), prueba clave normalizada y clave compacta (`ALFANUM`).
  2. `buscar_match_catalogo()` contra `UNION(MDM.Catalogo_Variedades activos, Silver.Dim_Variedad)`.
  3. `buscar_match_levenshtein()` con `rapidfuzz.fuzz.token_sort_ratio` contra catálogo; acepta si `score/100 >= LEVENSHTEIN_UMBRAL` (`0.99` en prod).
  4. Si `< umbral` → `buscar_sugerencia_levenshtein()`, retorna `(None, 'CUARENTENA', sugerencia, score)` y agrega a `cuarentenas` (`tipo_regla='CATALOGO'`, `severidad='ALTO'`).
  5. Al final, `registrar_homologaciones_batch()` (`L335-392`) hace un bucle `IF EXISTS UPDATE ELSE INSERT` en `MDM.Diccionario_Homologacion` fila por fila única.

#### C.3 Campañas (`ETL/mdm/lookup.py:851-930`) y Bridges (`bridges_tasa_crecimiento.py`)
- `obtener_id_campana()` (`L851-901`): obtiene `id_modulo_catalogo` (parámetro o `_cargar_indice_id_geografia_modulo`), busca en `_cache_mapas['campanas_indice_mv']` (`Silver.Bridge_Modulo_Campana WHERE Es_Activa=1`, 25 filas) el rango `Fecha_Inicio <= fecha_dt <= Fecha_Fin` más reciente; fallback a `obtener_id_campana_anual()` (`Dim_Campana WHERE Anio_Cosecha = year ORDER BY ID_Campana DESC`).
- `bridges_tasa_crecimiento.py`: `resolver_id_cama()` (consulta `Dim_Cama_Catalogo`), `resolver_id_condicion()` (regex `ORGANIC[OA]?|CONVENCIONAL|CONV` y `COCO|TIERRA|SUELO`; si falta sustrato asume `'COCO'`, caché global `_CACHE_DIM_CONDICION` sin lock ni limpieza); `garantizar_bridge_geografia_cama()` es **no-op obsoleto** (Fase 45).

---

### Fase D — Motor de Hechos Silver (`ETL/silver/facts/_base_processor.py` + 6 Facts Críticos)

1. **`BaseFactProcessor` (`_base_processor.py`, 1,449 líneas):**
   - `leer_bronce()` → `leer_bronce_dinamico()` (`_helpers_fact_comunes.py:137-166`): genera `SELECT` defensivo sustituyendo columnas faltantes por `CAST(NULL AS NVARCHAR(MAX))`, agrega `WHERE Estado_Carga = 'CARGADO'` y espejo `ID_Registro_Origen`.
   - `resolver_dimensiones_batch()` (`L1173-1362`): resuelve en lote valores únicos de Fecha (`procesar_fecha`), Variedad (`obtener_id_variedad`), Personal (`procesar_dni` + `obtener_id_personal`, fallback `-1`), y Geografía (`resolver_geografia`). Rechaza nulos/inválidos vía `registrar_rechazo()`.
   - `_ejecutar_insercion_masiva_segura()` (`L808-1080`):
     - Paso 0: Inyecta `ID_Campana` (si no viene ya poblado).
     - Paso 1: Deduplicación intra-batch (`_limpiar_duplicados_internos_df` o `_limpiar_duplicados_internos`):
       - **Con `columna_tiebreaker_timestamp`** (usado en `Fact_Conteo_Fenologico='Fecha_Registro'` y `Fact_Ciclo_Poda='Fecha_Registro_App'`): conserva mayor `(timestamp, id_origen_rastreo)`, descarta anteriores sin enviar a cuarentena.
       - **Sin tiebreaker:** conserva `keep='first'` y manda duplicados a `MDM.Cuarentena` (`DUPLICADO_INTERNO`).
     - Paso 2: Consulta `INFORMATION_SCHEMA.COLUMNS` de destino → construye `ON` SARGable (`=` para `NOT NULL`, `IS NOT DISTINCT FROM` para `NULL`).
     - Paso 3: Crea `#Temp` una vez fuera del loop de chunks (`chunk_size = 100,000`) y reutiliza con `TRUNCATE TABLE` + `insertar_en_temp_existente()` (`fast_executemany` en lotes de 5,000; `False` si hay `NVARCHAR(MAX)`).
     - Paso 4 (3 rutas excluyentes):
       1. **`destino_vacio == True` (`SELECT TOP (1) 1`):** `INSERT INTO dest WITH (TABLOCK) SELECT ... FROM #Temp`.
       2. **`tiebreaker` presente:** `MERGE dest USING #Temp ON (...) WHEN MATCHED AND ISNULL(src.[{tiebreaker}], '19000101') > ISNULL(dest.[Fecha_Sistema], '19000101') THEN UPDATE ...` (**BUG CRÍTICO: compara contra `dest.[Fecha_Sistema]`!**).
       3. **Default:** `SELECT id_origen_rastreo FROM #Temp INNER JOIN dest` (marca duplicados externos) + `INSERT INTO dest ... WHERE NOT EXISTS (...) OPTION (RECOMPILE)`.
   - `finalizar_proceso()` (`L1366-1449`):
     - Marca `Bronce.*` (`PROCESADO` / `RECHAZADO`) vía `#Temp_Update_*`.
     - Inserta `MDM.Cuarentena` vía `#Temp_Quarantine_Load` con `WHERE NOT EXISTS` contra pendientes (`dq/cuarentena.py:56-141`).
     - Calcula tasa de rechazo real excluyendo duplicados internos y externos → `circuit_breaker.evaluar()` (`1% WARNING / 2% ERROR / 5% CRITICO`, `min_muestra=50`, overrides por fact en BD).
     - Detecta `posible_perdida_silenciosa` (`leidos >= min_muestra` y `insertados==0` y `actualizados==0` y `rechazados==0`).
     - **NO lanza excepción aquí**; retorna `breaker_nivel` para que `pipeline.py:615-629` lance después del commit (o `reconstruir_fact_atomica` haga rollback antes del commit).

2. **Particularidades de los 6 Facts Críticos:**
   - `fact_conteo_fenologico.py`: Soporta layout largo y ancho (`pd.melt` de 10 estados fenológicos); usa tiebreaker `Fecha_Registro`; pasa `col_dni='Evaluador_Raw'` (causa del 100% `ID_Personal = -1`).
   - `fact_evaluacion_pesos.py`: Deriva fecha desde `Ano_Raw`+`Semana_Raw` si `Fecha_Raw` falta; calcula peso ponderado (omite `PesoBayasGrandes_Raw` pero suma `BayasGrandes_Raw` al denominador!); valida con `validar_peso_baya()`; hardcodea `obtener_id_campana_anual()`.
   - `fact_cosecha_sap.py`: Dos procesadores (`Bronce.Reporte_Cosecha` + `Bronce.Data_SAP`); incluye `Kg_Neto_MP` en `columnas_clave_unica`; salta silenciosamente filas con Kg nulo; **descarta retorno de `finalizar_proceso()`** (bypass de Circuit Breaker).
   - `fact_telemetria_clima.py`: Grano `(Sector_Climatico, Fecha_Hora)`; hace "Intelligent Fusion" de duplicados sin conflicto y rechaza conflictos de métricas; **ignora filas con `FechaHora_Raw IS NULL`** (quedan `CARGADO` para siempre); manda `Humedad=nan` a cuarentena mientras inserta la fila en Silver.
   - `fact_tasa_crecimiento_brotes.py`: Valida layout migrado (`fail-loud`); pre-deduplica en Bronce (`pre_limpiar_duplicados_batch`); **`fecha_evento` solo se asigna dentro de `if id_geo is not None and id_cama is not None:`** (`UnboundLocalError` / contaminación entre filas!).
   - `fact_floracion.py`: Deriva fecha por ISO-week / Campaña / `FECHA_SIN_DATO ('2015-01-01')`; agrega (suma) duplicados por clave en memoria antes de insertar; usa `obtener_id_campana_anual()`.

---

### Fase E — Capa API, Seguridad, Proyecciones y Frontend (`backend/` + `acp-control-web/`)

- **Arranque y Middlewares (`backend/main.py`):** FastAPI en `0.0.0.0:8810`, `RequestIdMiddleware`, `CORSMiddleware(allow_credentials=True, allow_origins=settings.cors_origenes)`, `/docs`, `/redoc`, `/scalar` siempre activos sin desactivar en `prod`. 13 routers (`/health`, `/auth`, `/api/v1/*`).
- **Auth & RBAC (`backend/nucleo/auth.py`, `api/rutas_auth.py`):** bcrypt (12 rounds) + JWT `HS256` (`ACP_JWT_SECRETO` min 32 chars, TTL 480 min = 8h). Jerarquía `viewer(10) < analista_mdm(20) < operador_etl(30) < admin(40)`. Valida existencia/activo en BD por request (`repo_usuarios.buscar_por_nombre`), pero **sin revocación tras cambio de contraseña** ni refresh token. Rate limit en `/auth/login`: 5 intentos/60s.
- **Cachés:**
  - `nucleo/cache.py` (`CacheAlpha`): SQLite en `backend/cache_portal.db` modo WAL con `threading.Lock` y `threading.local()` — sin `busy_timeout` (rompe con `ACP_WORKERS > 1`) y `LIKE` sin `ESCAPE` en `limpiar_por_prefijo`.
  - `repositorios/repo_evaluaciones.py`: caché en RAM global `_CACHE_SNAPSHOT` (TTL 90s) con `_LOCK` **liberado durante `_construir_snapshot()`** → Cache Stampede + `?refrescar=true` abierto a cualquier `viewer`.
- **Evaluaciones (`rutas_evaluaciones.py` → `repo_evaluaciones.py` → `acp-control-web/src/features/evaluaciones/`):**
  - `_construir_snapshot()` lee 5 dimensiones + 8 tablas Silver Fact completas con `WITH (NOLOCK)` y `.fetchall()`, agrega en diccionarios Python, y lee `ETL/data/Pronostico_Peso_Baya_ACP.xlsx` directo de disco (cacheado eternamente sin lock).
  - En Frontend (`EvaluacionesPage.tsx:62-86`): React Query (`staleTime: 60s`), JWT en `localStorage` (`authStore.ts`), y el botón **"Actualizar"** dispara **DOS llamadas secuenciales con `refrescar=true`** (`resumen` + `detalle`), ejecutando el full-scan de 8 tablas **dos veces seguidas** por clic.
- **Proyecciones Six-Week (`rutas_proyecciones.py` → `repo_proyecciones.py` → `dominio/proyecciones.py`):**
  - Extrae `Fact_Conteo_Fenologico` (con `OUTER APPLY` sobre `Fact_Cosecha_SAP`), `Fact_Censo_Plantas` (sin filtro de fecha/campaña!), y `Fact_Evaluacion_Pesos` (`YEAR(Fecha)` mezclado con `DATEPART(ISO_WEEK)`!).
  - Motor biológico (`calcular_proyeccion`): cierra matriz residual W1–W6, aplica `PLANTAS_POR_PUNTO=10`, `DECAY_FACTOR`, `DELTA_PRODUCTIVAS`, `PESO_FALLBACK_KG=0.00289`, fallback de 1,500 plantas si falta censo, y persiste con `MERGE` **fila por fila** en `Silver.Fact_Proyecciones`.
- **Cuarentena y Reinyección (`rutas_cuarentena.py`, `repo_cuarentena.py`, `repo_reinyeccion.py`, `rutas_ingesta.py`):**
  - `GET /api/v1/cuarentena?tamano=10000&incluir_contexto=true` dispara **20,000 queries SQL (N+1)** en una sola petición.
  - `reinyectar_en_bronce()` construye `IN (:id_0, ...)` sin chunking → explota con >2,100 registros (límite de parámetros SQL Server).
  - `GET /api/v1/ingesta/descargar/{tabla}` carga `SELECT * FROM {tabla}` entero en RAM (`Polars` + `BytesIO`); `POST /api/v1/ingesta/excel/subir` lee el archivo completo en RAM antes de validar el límite de 100 MB.

---

## 3. CATÁLOGO DETALLADO DE BUGS Y VULNERABILIDADES (CON EVIDENCIA REAL)

### A. SEVERIDAD CRÍTICA (15 hallazgos)

| ID | Módulo / Línea | Hallazgo y Evidencia Exacta | Impacto Real |
|---|---|---|---|
| **CRIT-01** | `ETL/silver/facts/_base_processor.py:1024` | **MERGE tiebreaker compara columnas distintas:** `ISNULL(src.[{tiebreaker}], '19000101') > ISNULL(dest.[Fecha_Sistema], '19000101')`. Compara timestamp de evento en campo (`Fecha_Registro` / `Fecha_Registro_App`) contra timestamp de inserción ETL (`Fecha_Sistema`). Confirmado en `ataque_caos.py` y contradice el comentario en `fact_ciclo_poda.py:48`. | Cualquier re-medición histórica o del mismo día que llegue tarde **jamás actualiza** Silver; el mecanismo "último timestamp gana" inter-batch está 100% roto. |
| **CRIT-02** | `ETL/utils/dni.py:35`, `_base_processor.py:1288`, `fact_conteo_fenologico.py:227` | **`procesar_dni()` destruye nombres de evaluadores:** `limpiar_dni("Juan Carlos Perez")` → `"JuanCarlosPerez"`. `Fact_Conteo_Fenologico` pasa `col_dni='Evaluador_Raw'` (nombres) y `obtener_id_personal()` nunca encuentra match en `Dim_Personal.Nombre_Completo`. **Verificado en BD real: 2,837,778 / 2,837,778 (100%) de filas en `Silver.Fact_Conteo_Fenologico` tienen `ID_Personal = -1`.** | Anula completamente auditoría de evaluadores, asertividad y trazabilidad de campo en el fact más grande del DWH. |
| **CRIT-03** | `ETL/utils/texto.py:193` | **Separador guión convertido en número negativo:** `re.findall(r'[+-]?\d+(?:\.\d+)?', texto)` en `normalizar_componente_geografico()`. Confirmado en `ataque_caos.py`: `"MODULO-2"→"-2"`, `"T-04"→"-4"`, `"V-15"→"-15"`, `"CAMA-01"→"-1"`, `"MOD-9.1"→"-9.1"`. | Todo Excel con nomenclatura con guiones falla lookup geográfico o crea geografías corruptas/rechazos masivos. |
| **CRIT-04** | `ETL/utils/fechas.py:235` | **Corrupción silenciosa de 12 días por mes en `DD/MM/YY`:** `if primero >= 20 and tercero <= 31: bases = [base_anio_primero, base_dia_primero]`. Confirmado en `ataque_caos.py`: `"25/04/26"` → **`2025-04-26`**; `"31/03/26"` → **`2031-03-26`**. | Silenciosamente desplaza eventos del día 20–31 de cada mes a años/días falsos (corrompiendo series semanales y proyecciones). |
| **CRIT-05** | `ETL/bronce/cargador.py:528` | **Regex `_(\d+)$` rompe `_ALIAS_COLUMNAS` y `_FIRMAS_LAYOUT_CRITICO`:** `_normalizar_nombre_columna_base()` quita el `_` antes de dígitos finales antes de buscar alias. Confirmado en `ataque_caos.py` (7/7 fallos): `"Bayas fase 1"` → `'Bayas_fase1_Raw'` (pierde alias `'Bayas_fase_1' → 'BayasFase1'`), `"Inicio Crema Fase 1"` → `'Inicio_Crema_Fase1_Raw'` (pierde `'Fase1'`), `"Brotes Generales 1"` → `'Brotes_Generales1_Raw'` (evade `_FIRMAS_LAYOUT_CRITICO`). | Pérdida de columnas clave a `Valores_Raw` y bypass del validador de layouts incompatibles. |
| **CRIT-06** | `ETL/mdm/lookup.py:264-283` vs `:409-429` | **Colisión de clave de caché + Race Condition en `ThreadPoolExecutor`:** `_obtener_id_geografia_dim_basica` (sin lock al escribir!) y `_cargar_geografia` escriben DataFrames con esquemas incompatibles bajo la misma clave `_cache['Silver.Dim_Geografia']`. Confirmado en `ataque_caos.py`: lanza `KeyError: 'ID_Modulo_Catalogo'`. | Crash no determinístico al ejecutarse facts en paralelo si algún consumidor invoca `_obtener_id_geografia_dim_basica`. |
| **CRIT-07** | `ETL/mdm/lookup.py:816-826` | **`AUTO_CREATE` degrada geografía a sentinels `(0,0,0)`:** `resolver_geografia()` no valida si `turno_token`/`valvula_token`/`cama_token` no existen en catálogo (`id=0`). Confirmado en `ataque_caos.py`: `turno='999', valvula='999', cama='999'` inserta `(f=1,s=1,m=1,t=0,v=0,c=0)` en `Dim_Geografia`. **Verificado en BD real:** 21,851 filas `AUTO_ETL` con `s=0`, 51 con `t=0`, 412 con `v=0`, 1,742 con `c=0`. | Envenena `Silver.Dim_Geografia` y colapsa mediciones de válvulas/turnos con typo bajo el sentinel genérico `0`. |
| **CRIT-08** | `ETL/silver/facts/fact_evaluacion_pesos.py:52,124` | **Fórmula sesgada de peso promedio de baya:** `('BayasGrandes_Raw', None)` suma el conteo de bayas grandes al denominador (`total_bayas`) pero suma `0.0` al numerador (`total_peso`) omitiendo `PesoBayasGrandes_Raw`. Confirmado en `ataque_caos.py`: peso real `2.625g` calculado como **`1.125g`** (**-57.1% de error!**). | Cualquier Excel con `BayasGrandes_Raw > 0` subestima drásticamente el peso de baya, contaminando directamente la proyección de toneladas Six-Week. |
| **CRIT-09** | `ETL/silver/facts/fact_tasa_crecimiento_brotes.py:194-216` | **`UnboundLocalError` y contaminación cruzada de `Fecha_Evento`:** `fecha_evento = r['Fecha_Evento_dt']` solo se asigna dentro de `if id_geo is not None and id_cama is not None:`. Confirmado en `ataque_caos.py`: fila 1 sin cama → `UnboundLocalError` (crash total); fila 2 sin cama → **hereda silenciosamente la `Fecha_Evento` de la fila 1**. | Crash de corrida o asignación silenciosa de fechas equivocadas en `Fact_Tasa_Crecimiento_Brotes`. |
| **CRIT-10** | `ETL/silver/facts/fact_cosecha_sap.py:226,231,234-240` | **Bypass total del Circuit Breaker en `Fact_Cosecha_SAP`:** Se descarta el retorno de `proc_cosecha.finalizar_proceso()` y `proc_sap.finalizar_proceso()`, retornando `_finalizar_resumen_fact()` sin `breaker_nivel`. Confirmado en `ataque_caos.py`. Además `Kg_Neto_MP` está en `columnas_clave_unica` (correcciones de peso duplican cosecha) y Kg nulo se salta sin marcar rechazo. | Un archivo SAP 100% corrupto pasa sin disparar Circuit Breaker ni bloquear Gold; correcciones de peso duplican kg cosechados. |
| **CRIT-11** | Live DB (`Config.Parametros_Pipeline`) | **Circuit Breakers neutralizados en producción (`= 101`):** `BREAKER_ERROR_PCT` y `BREAKER_CRITICO_PCT` puestos en `101%` para 4 facts (`Areas_Plantas`, `Censo_Plantas`, `Evaluacion_Pesos`, `Telemetria_Clima`). | Sin red de seguridad ante archivos rotos; enmascara 11.1% de rechazo en `Evaluacion_Pesos`. |
| **CRIT-12** | Live DB (`sys.databases`) | **RCSI deshabilitado en SQL Server (`is_read_committed_snapshot_on = False`):** Migración `fase71_habilitar_rcsi.sql` no aplicada efectivamente. | Contención de locks durante `ThreadPoolExecutor(max_workers=4)` + dependencia forzada de `WITH (NOLOCK)` (lecturas sucias/fantasma en el portal web). |
| **CRIT-13** | `backend/api/rutas_cuarentena.py:80` + `repo_cuarentena.py:178-180` | **Bomba N+1 de 20,000 queries por request HTTP:** `GET /api/v1/cuarentena?tamano=10000&incluir_contexto=true` (accesible a rol `viewer`) ejecuta 2 SQL round-trips por fila en un loop Python (`INFORMATION_SCHEMA` + `SELECT TOP 1 *`). Además `_cargar_contexto_bronce` no restringe el esquema a `Bronce` (solo valida regex identificador). | DoS trivial sobre SQL Server Express desde cualquier usuario `viewer`; exposición potencial de otros esquemas si `Tabla_Origen` contiene otra tabla. |
| **CRIT-14** | `backend/api/rutas_ingesta.py:78-84, 190-194` | **OOM DoS en carga y descarga:** `descargar_tabla` ejecuta `SELECT * FROM {tabla}` completo en RAM (`Polars` + `BytesIO` sin streaming ni límite: 2.83M filas de `Fact_Conteo_Fenologico` agotan RAM). `subir_archivo_excel` hace `await archivo.read()` completo antes de verificar `_MAX_EXCEL_BYTES (100MB)`. | Caída completa del proceso FastAPI (OOM Kill) con un solo request. |
| **CRIT-15** | `ETL/silver/facts/fact_telemetria_clima.py:106-141` + Live DB | **Pérdida / loop perpetuo de filas con `FechaHora_Raw IS NULL` + cuarentena inconsistente en `Humedad=nan`:** Confirmado en BD real: **14 filas** eternamente en `Estado_Carga='CARGADO'` y **352 casos `PENDIENTE`** en `MDM.Cuarentena` cuyas filas ya fueron marcadas `PROCESADO` en Bronce. | Reproceso infinito de filas fantasma y deuda irreversible en `MDM.Cuarentena`. |

---

### B. SEVERIDAD ALTA (19 hallazgos — Top verificados)

| ID | Módulo / Línea | Hallazgo y Evidencia |
|---|---|---|
| **ALTO-01** | `bronce/rutas.py:346-360` | `clasificar_encabezados` usa substring matching; `bayas_cosechables` + `bayas_pequenas` clasifican un Conteo parcial como `evaluacion_pesos` (confirmado en `ataque_caos.py`). |
| **ALTO-02** | `bronce/rutas.py:146-158` | `_inferir_carpeta_por_archivo` evalúa `ALIAS_ARCHIVOS` antes que `RUTAS` sin ordenar por longitud: `'Induccion_Floral_Floracion_2026.xlsx'` enruta a `'floracion'` (confirmado). |
| **ALTO-03** | `bronce/cargador.py:311,357` | Clave duplicada `'Tipo_de_Evaluacion'` en `_ALIAS_COLUMNAS`: L357 (`'Evaluacion'`) pisa silenciosamente L311 (`'Tipo_Evaluacion'`). |
| **ALTO-04** | `bronce/cargador.py:1424-1449` | `_serializar_valores_extra` no escapa `|` ni `=` y usa `.str.strip(" | ")` (mutila `|` final): un valor `"valor | inyectado=123"` inyecta clave fantasma al parsear `Valores_Raw` (confirmado). |
| **ALTO-05** | `bronce/cargador.py:905,913,953` | `_proyectar_dataframe_conteo_bronce` y `_proyectar_dataframe_peladas_bronce` sobrescriben `Evaluador_Raw` con `Nombres_Raw` y `Tipo_Evaluacion_Raw` con `Evaluacion_Raw`, descartando los valores reales sin guardarlos en `Valores_Raw` (confirmado). |
| **ALTO-06** | `bronce/cargador.py:1105-1109` | `_proyectar_dataframe_induccion_floral_bronce` ignora columnas ya aliaseadas (`PlantasPorCama_Raw`, `PlantasConInduccion_Raw`, `BrotesTotales_Raw`, `BrotesConFlor_Raw`), dejándolas `NULL` y arrojándolas a `Valores_Raw` (confirmado). |
| **ALTO-07** | `utils/fechas.py:183-189` | `parsear_fecha()` convierte cualquier string numérico sin cota (`"1"` → `1899-12-31`) y **crashea con `OverflowError` no capturado** en `"999999999999"`, `"inf"`, `"-inf"`, `"1e20"` (confirmado). |
| **ALTO-08** | `utils/fechas.py:131-152` | `parsear_serie_fechas()` en pandas 2.x sin `format='mixed'` convierte formatos mixtos en `NaT` silencioso (2/4 perdidos), crashea con `TypeError` ante ISO UTC `'Z'`, y trunca la hora decimal de seriales Excel (`45721.5`) (confirmado). |
| **ALTO-09** | `silver/facts/_base_processor.py:568,582` | `_limpiar_duplicados_internos_df` es case-sensitive (`'Verde'` vs `'verde'` sobreviven), provocando `IntegrityError` en `INSERT WITH (TABLOCK)` contra SQL Server `CI_AS` (confirmado). |
| **ALTO-10** | `silver/facts/_base_processor.py:372-440` | `_inferir_tipo_columna` y `_inferir_tipo_columna_serie` infieren `BIGINT` sobre columnas mixtas (`[1, 2.75]` o `[1, 'texto']`), truncando floats o rompiendo `pyodbc` (confirmado). |
| **ALTO-11** | `silver/facts/_base_processor.py:736,1062` | Complejidad cuadrática $O(N \times M)$ con `if id_dup in self.ids_procesados: self.ids_procesados.remove(id_dup)`. Confirmado: 15k duplicados = **2.87s** → 150k duplicados = **~287s** solo borrando de una lista Python! |
| **ALTO-12** | `backend/repositorios/repo_evaluaciones.py:591-601` | **Cache Stampede (Thundering Herd) + DoS `?refrescar=true`:** `_construir_snapshot()` corre fuera de `_LOCK`. Confirmado: 6 hilos concurrentes dispararon **6 full-scans simultáneos** de 8 tablas Silver. Además `EvaluacionesPage.tsx:65-73` envía **2 `refrescar=true` seguidos** por cada clic en Actualizar! |
| **ALTO-13** | `backend/repositorios/repo_reinyeccion.py:160-173,222` | **Explosión por límite de 2,100 parámetros en SQL Server:** `IN (:id_0, ..., :id_N)` sin batching falla en cuanto existan >2,100 registros `RESUELTO` en cuarentena (hoy hay 138,342 `PENDIENTE`). |
| **ALTO-14** | `backend/repositorios/repo_evaluaciones.py:60,82,93,398,464,482` | **Fechas de corte hardcodeadas en código de producción** (`20250501`, `20250801`, `20250901`, `20251201`, `20260101`, `20260601`) + UI hardcodea `"Campaña 25/26"`. Se romperán silenciosamente al cambiar de campaña. |
| **ALTO-15** | `backend/repositorios/repo_proyecciones.py:234-241` | **Bug ISO-Week vs Calendar Year:** mezcla `DATEPART(ISO_WEEK, t.Fecha)` con `YEAR(t.Fecha)` (las últimas fechas de diciembre pertenecen a ISO Week 1 del año siguiente). Además `Fact_Censo_Plantas` (L210) suma TODAS las campañas históricas sin filtro temporal! |
| **ALTO-16** | `backend/nucleo/auth.py:105-199` + `rutas_auth.py:110-125` + `authStore.ts:36-50` | JWT de 8h sin revocación tras `/auth/cambiar-clave` o `/reset-clave` (sin `token_version`/`password_changed_at` check), almacenado en `localStorage` (vulnerable ante XSS), y `/docs`, `/redoc`, `/scalar` expuestos incluso en `ACP_ENTORNO=prod`. |
| **ALTO-17** | `ETL/mdm/lookup.py:628-654` | `_crear_combinacion_geografia()` abre `engine.begin()` autónomo: incluso si `reconstruir_fact_atomica` revierte un fact, deja geografías huérfanas commiteadas y **no actualiza `_cache['Silver.Dim_Geografia']` ni `geo_indice_id_modulo`**, provocando misses inmediatos en `obtener_id_campana()`. |
| **ALTO-18** | `ETL/bronce/cargador.py:630-642` | `insertar_en_bronce()` envía el DataFrame completo en una sola llamada `executemany` sin chunking (a diferencia de `sql_lotes.py`), exponiendo a `MemoryError` de `pyodbc` con Excels grandes. |
| **ALTO-19** | `ETL/silver/dims/dim_geografia_v2.py:222-224` | Paso 6 del pipeline (`cargar_dim_geografia_v2`) es código muerto / no-op en producción porque solo lee `Silver.Dim_Geografia_Obsoleta` y **ignora `MDM.Catalogo_Geografia`** (8,463 filas). |

---

### C. SEVERIDAD MEDIA (14 hallazgos) y BAJA (4 hallazgos)

- **MED-01 (`bronce/rutas.py:212`):** `peladas` tiene `min_hits=1` → cualquier Excel con una columna que contenga la subcadena `"peladas"` es secuestrado hacia `Bronce.Peladas` (confirmado).
- **MED-02 (`bronce/rutas.py:362`):** Empate en `clasificar_encabezados` devuelve `None` sin loggear alerta ni mover el archivo a `rechazados` (archivo varado silenciosamente; confirmado).
- **MED-03 (`bronce/rutas.py:320,373`):** `detectar_hojas_bd_en_excel(solo_hojas_bd=True)` omite hojas de datos válidas cuyo nombre no contenga `bd|base|data|raw|general|registro` cuando la hoja 0 es una portada (confirmado).
- **MED-04 (`bronce/cargador.py:1525`):** `tabla_destino.endswith('Cosecha_SAP')` nunca coincide con `'Bronce.Data_SAP'` (mapeo muerto; confirmado). Además L1511 `N_de_cama_Raw -> Semanas_Poda_Raw` es código muerto (ya aliaseado a `Cama`).
- **MED-05 (`bronce/cargador.py:625`):** `insertar_en_bronce()` construye `[col]` sin escapar `]` → `]]` (confirmado en mock).
- **MED-06 (`dq/validador.py:125,149`):** `validar_muestras('inf')` y `validar_total_plantas('inf')` lanzan `OverflowError` no capturado por `except ValueError` (confirmado).
- **MED-07 (`mdm/lookup.py:132`):** `_geo_token(pd.NA)` retorna `'<na>'` y `_geo_token(pd.NaT)` retorna `'nat'` porque solo verifica `isinstance(valor, float)` (confirmado).
- **MED-08 (`backend/nucleo/cache.py:35,93`):** SQLite sin `busy_timeout` (se bloquea con `ACP_WORKERS > 1`) y `limpiar_por_prefijo()` usa `LIKE` sin `ESCAPE`, interpretando `_` como comodín (confirmado: `'a_b%'` borró `'aXb:1'`).
- **MED-09 (`mdm/bridges_tasa_crecimiento.py:27,79`):** `_CACHE_DIM_CONDICION` sin lock ni invalidación por `limpiar_cache()`; `_parsear_condicion("ORGANICO")` asume silenciosamente sustrato `'COCO'`.
- **MED-10 (`backend/repositorios/repo_evaluaciones.py:363-375,619`):** Promedio no ponderado de promedios (`Peso_Promedio_Baya_g`) ignorando `Cantidad_Bayas_Muestra`.
- **MED-11 (`backend/repositorios/repo_evaluaciones.py:136-196`):** Lee `ETL/data/Pronostico_Peso_Baya_ACP.xlsx` directo de disco dentro del repo API y lo cachea eternamente en `_CACHE_REF_EXCEL` sin lock ni invalidación.
- **MED-12 (`backend/repositorios/repo_proyecciones.py:96-97,297,440,505`):** `verificar_integridad_datos()["peladas"]` consulta `Fact_Censo_Plantas` en vez de `Fact_Peladas`; `strptime` no valida `id_tiempo` (500 error); `guardar_proyeccion` hace `MERGE` 1 a 1 en loop Python.
- **MED-13 (`ETL/bronce/cargador.py:179,65`):** `_FIRMAS_RUTA_SUGERIDA['evaluacion_vegetativa']` apunta a `'Bronce.Floracion'` y el mensaje de error de `Bronce.Floracion` dice `"Evaluacion Vegetativa"` (confusión de contratos).
- **MED-14 (`ETL/mdm/lookup.py:307,351`):** Definición duplicada de `obtener_id_estado_fenologico` (L351 sobreescribe L307) y `homologador.py:359` hace `IF EXISTS UPDATE ELSE INSERT` en bucle en vez de `MERGE` masivo.
- **BAJO-01 (`backend/repositorios/repo_evaluaciones.py:700`):** `obtener_detalle_evaluacion(..., dias=0)` hace `fechas_todas[-0:]` devolviendo los 21 días (mitigado en FastAPI por `ge=7, le=21`, pero roto si se llama directo; confirmado).
- **BAJO-02 (`dq/validador.py:80-84`):** Código muerto inalcanzable tras `return` con fechas hardcodeadas `2025-06-01 -> 2026-06-30`.
- **BAJO-03 (`ETL/pipeline.py:105-168`):** `activar_log_archivo()` usa ruta relativa `Path("logs")` dependiente del CWD.
- **BAJO-04 (`ETL/config/conexion.py:63`):** `limpiar_sesiones_huerfanas()` ejecuta `KILL {spid}` requiriendo privilegios elevados (`ALTER ANY CONNECTION` / `sysadmin`), incompatible con principio de mínimo privilegio en nube.

---

## 4. EVALUACIÓN BRUTAL CONTRA ESTÁNDAR GCP DATA AGENT KIT

Contrastado contra los 3 skills oficiales leídos: **`gcp-dataflow` (Apache Beam)**, **`gcp-data-pipelines`** y **`data-autocleaning` (Dataplex + BigQuery/GCS)**.

### 4.1 Matriz Comparativa: Estado Actual vs Estándar GCP Enterprise

| Dimensión | Estado Actual (ACP Local) | Estándar GCP Data Agent Kit | Brecha / Qué Explota al Escalar 10x–100x |
|---|---|---|---|
| **Motor de Ingesta y Transformación** | Monolito Python + `pandas` en 1 máquina; `ThreadPoolExecutor(max_workers=4)` compartiendo memoria y cachés globales mutables (`_cache`, `_cache_mapas`). | **Dataflow (Apache Beam)** empaquetado como **Flex Template** con Single Docker Image (`sdk_container_image`), Cloud Build (`cloudbuild.yaml`), workers privados efímeros y autoscaling horizontal. | A 10x (~30M filas): `pandas.read_excel` + `pd.melt` + `fetchall()` saturan RAM y causan OOM; el GIL de Python + `_cache_lock` global serializan el paralelismo; `list.remove` $O(N^2)$ congela corridas durante horas. |
| **Almacenamiento & Capa Analítica** | SQL Server Express local (tope duro **10 GB** por BD, 1.4 GB buffer pool, 4 cores), RCSI deshabilitado, Gold deshabilitado (0 vistas), API hace full-scan en Silver + agregación en Python. | **GCS (Raw/Bronze)** → **BigQuery (Silver/Gold)** particionado por fecha y clusterizado por `(ID_Geografia, ID_Variedad)` con vistas materializadas / modelos **dbt** o **Dataform** SQL-first. | SQL Server Express colapsa físicamente al alcanzar 10 GB (~3–4x el volumen actual de ~4M filas + índices + `MDM.Cuarentena`). Las consultas `WITH (NOLOCK)` en Python ya tardan segundos y harán timeout con 10x volumen o >5 usuarios concurrentes. |
| **Perfilado y Autocleaning (`data-autocleaning`)** | Sin perfilado previo ni post-transformación; reglas ad-hoc en Python con silencios (`dropna`, `errors='coerce'`, `str.strip(" | ")`, `DD/MM/YY` corrupto); `Valores_Raw` concatenado con pipes sin escape. | **Dataplex Data Profiling** obligatorio pre y post transformación (`scripts/dataplex_scanner.py`), umbral de alerta **>1% incremento de NULLs**, `SAFE.PARSE_JSON` + `JSON_VALUE` (nunca pipes ad-hoc), `COALESCE(SAFE.PARSE_DATE(...))` multi-formato explícito, preservación de case. | Sin perfilado comparativo nadie detectó que `ID_Personal = -1` afectaba al **100%** de 2.83M filas ni que 111,809 fechas llegaron vacías. En BigQuery el JSON nativo (`SAFE.PARSE_JSON`) eliminaría el 100% de los bugs de `Valores_Raw`. |
| **Manejo de Registros Erróneos (Deadletter)** | `MDM.Cuarentena` monolítica (138K pendientes sin partición ni TTL), sin esquema de deadletter pre-creado por fuente, y mezclado con commits parciales (ej. `Telemetria_Clima`). | **Deadletter Table pre-creada** por sink (`badRecordsOutputTable` / `outputDeadletterTable` con esquema explícito `RawContent/ErrorMsg`), segregada de los registros limpios con conteos observables. | A 10x, `WHERE NOT EXISTS` sobre `MDM.Cuarentena` sin índice compuesto se degrada a full-scan; además reinyectar >2,100 casos ya rompe `repo_reinyeccion.py`. |
| **Orquestación (`gcp-data-pipelines`)** | Script `pipeline.py` monolítico invocado por subprocess desde FastAPI/runner; sin DAG declarativo, sin retries por tarea, sin idempotencia en `AUTO_CREATE`, sin backfills particionados. | **Cloud Composer (Apache Airflow)** con DAGs desacoplados por dominio/tabla, reintentos exponenciales, sensors de archivos en GCS y provisioning declarativo (`deployment.yaml`). | Si falla el paso 4 (layout crítico) tras cargar 5 archivos previos, el estado queda a medias. Si dispara `CB_CRITICO` en el paso 11, los 3 hilos paralelos ya en curso igual hacen `COMMIT` mientras se aborta el pipeline. |
| **Observabilidad, Secretos y Seguridad** | Logs locales `logs/etl_*.json`, `.env` en texto plano en disco, `KILL` a sesiones SQL (requiere privilegios altos), SQLite local `cache_portal.db`, JWT en `localStorage`. | **Secret Manager** cargado dinámicamente en `DoFn.setup()` (nunca en imágenes ni `.env`), Cloud Logging + Cloud Monitoring (`job/elements_produced_count`, `job/is_bottleneck`, `job/data_watermark_age`), IAM least-privilege, Redis/Memorystore para caché compartida. | Imposible escalar horizontalmente FastAPI (`ACP_WORKERS > 1`) por caché en RAM (`_CACHE_SNAPSHOT`) y SQLite (`cache_portal.db`). Sin trazabilidad de throughput ni latencia por etapa. |

---

## 5. PLAN DE REMEDIACIÓN PRIORIZADO (QUIRÚRGICO)

### P0 — Detener corrupción de datos y blindar producción (Inmediato, 1–2 días)
1. **Corregir `ETL/silver/facts/_base_processor.py:1024`:** cambiar `dest.[Fecha_Sistema]` → `dest.[{tiebreaker}]` en la cláusula `WHEN MATCHED` del `MERGE`.
2. **Corregir identidad de personal (`Fact_Conteo_Fenologico`):** pasar `DNI_Raw` cuando exista y no ejecutar `limpiar_dni()` (que quita espacios) sobre nombres de evaluador en `_base_processor.py:1288`; corregir `cargador.py:905,913` para hacer fallback `Nombres_Raw` / `Evaluador_Raw` sin perder `Evaluador_Raw`.
3. **Corregir `ETL/utils/texto.py:193`:** cambiar regex de `[+-]?\d+(?:\.\d+)?` a `(?<![A-Za-z0-9-])\d+(?:\.\d+)?` (o ignorar `-` precedente a dígito tras letra) para que `MODULO-2`, `T-04`, `V-15` no se vuelvan negativos.
4. **Corregir `ETL/utils/fechas.py:235`:** en fechas cortas `DD/MM/YY` de campo latinoamericano, priorizar siempre `%d/%m/%y` (salvo que `primero > 31`) y agregar rango válido `[30000, 60000]` + capturar `OverflowError` en `parsear_fecha()`, además de `format='mixed'` y `utc=False`/strip tz en `parsear_serie_fechas()`.
5. **Corregir `ETL/silver/facts/fact_tasa_crecimiento_brotes.py:196`:** mover `fecha_evento = r['Fecha_Evento_dt']` fuera del `if id_geo is not None and id_cama is not None:`.
6. **Corregir `ETL/silver/facts/fact_evaluacion_pesos.py:52,124,194`:** mapear `('BayasGrandes_Raw', 'PesoBayasGrandes_Raw')` o excluir `BayasGrandes_Raw` del denominador cuando no tenga peso asociado.
7. **Corregir `ETL/silver/facts/fact_cosecha_sap.py:226-240`:** capturar y consolidar `breaker_nivel` / `breaker_mensaje` de ambos procesadores y rechazar filas con `Kg_Neto` nulo en vez de saltarlas.
8. **Corregir `ETL/mdm/lookup.py`:**
   - Separar clave de caché de `_obtener_id_geografia_dim_basica` (`'Silver.vDim_Geografia::basica'`) y envolver lectura/escritura bajo `_cache_lock`.
   - En `resolver_geografia()`: bloquear `AUTO_CREATE` si `turno_token`, `valvula_token` o `cama_token` no son nulos pero resolvieron a `0`.
9. **Corregir `ETL/bronce/cargador.py:528`:** eliminar o acotar `re.sub(r'_(\d+)$', r'\1', texto)` solo a sufijos pandas `.1`/`.2` (detectados antes de reemplazar `.` por `_`) y eliminar la clave duplicada `'Tipo_de_Evaluacion'` (L357).
10. **Habilitar RCSI real en SQL Server** (aplicar `fase71_habilitar_rcsi.sql`) y eliminar los overrides `101` en `Config.Parametros_Pipeline`.

### P1 — Rendimiento, Concurrencia y Seguridad API (1 semana)
1. **Singleflight lock + rate limit en `repo_evaluaciones.py`:** evitar Cache Stampede manteniendo la construcción bajo un lock por llave (o `asyncio.Lock` / singleflight), restringir `?refrescar=true` a `operador_etl+` y quitar el doble `refrescar=true` en `EvaluacionesPage.tsx`.
2. **Eliminar N+1 en `repo_cuarentena.py`:** limitar `tamano <= 200` cuando `incluir_contexto=true`, agrupar queries por tabla (`WHERE pk IN (...)`), y exigir whitelist `Bronce.*`.
3. **Chunking en `repo_reinyeccion.py`:** dividir `ids` y `a_marcar` en lotes de 1,000 (< límite 2,100 de SQL Server).
4. **Reemplazar `list.remove` en `_base_processor.py:736,1062`:** usar diferencia de conjuntos (`set`) en $O(N)$ y normalizar `casefold()` en `_limpiar_duplicados_internos_df`.
5. **Streaming en `rutas_ingesta.py`:** leer uploads en chunks verificando 100 MB al vuelo y limitar/stream exports CSV.
6. **Hardening Auth/API:** desactivar `/docs`, `/redoc`, `/scalar` en `prod`, validar `password_changed_at` / `token_version` en `obtener_usuario_actual()`, y migrar JWT a cookies `HttpOnly; SameSite=Lax`.

### P2 — Evolución hacia Arquitectura Cloud-Native (GCP Data Agent Kit)
1. Sustituir `Valores_Raw` pipe-delimited por JSON estándar (`NVARCHAR(MAX)` con `ISJSON` en SQL Server → tipo `JSON` + `SAFE.PARSE_JSON` en BigQuery).
2. Reactivar capa Gold con vistas materializadas / tablas agregadas (eliminando los full-scans en `repo_evaluaciones.py` y las fechas hardcodeadas).
3. Migrar ingestión/transformación a **GCS → Dataflow Flex Templates (Beam) / BigQuery + dbt/Dataform**, orquestado con **Cloud Composer** y perfilado continuo con **Dataplex (`data-autocleaning`)**.
