# Guía Operativa de Limpieza, Reorganización de Archivos y Evaluación E2E

**Proyecto:** ACP Data Warehouse Medallion Platform (`ProYEcto-DWH-Tes` + `acp-control-web`)  
**Servidor / BD:** `CUBOX\MSSQLSERVER01` / `ACP_DataWarehose_Proyecciones`  
**Fecha de ejecución y verificación:** 2026-12-11  

---

## 1. Objetivo

Estandarizar el reinicio controlado de la capa de hechos y staging (**Opción A**), la reorganización sin duplicados de archivos Excel en `ETL/data/entrada/`, la ejecución verificada de extremo a extremo (`Excel → Bronce → Silver → API → Dashboard Evaluaciones / Six-Week`) y documentar cada cuello de botella, bug y oportunidad de optimización detectada en vivo.

---

## 2. Procedimiento Reproducible de Limpieza de Base de Datos (Opción A)

### Qué se vacía vs. qué se conserva intacto
| Alcance | Tablas | Acción | Motivo |
| :--- | :--- | :---: | :--- |
| **Hechos Silver** | Todas las `Silver.Fact_*` (11 tablas pobladas) | `TRUNCATE` (fallback `DELETE`) | Reiniciar hechos analíticos desde `0` |
| **Staging Bronce** | Todas las `Bronce.*` (12 tablas pobladas) | `TRUNCATE` (fallback `DELETE`) | Evitar que `Estado_Carga = 'PROCESADO'` bloquee recargas |
| **Cuarentena y Bitácora** | `MDM.Cuarentena`, `Auditoria.Log_Carga` | `DELETE` / `TRUNCATE` | Limpiar rechazos históricos acumulados |
| **Maestros y Reglas** | `Silver.Dim_*`, `MDM.Homologacion_*`, `MDM.Catalogo_*`, `Config.*`, `Seguridad.*`, `Control.Programacion_ETL` | **NO TOCAR** | Preservar catálogos geográficos, diccionario MDM, reglas DQ y usuarios |

### Regla crítica aprendida en vivo (aislamiento de transacción)
> **Importante:** Nunca ejecutar todos los `TRUNCATE` dentro de una sola transacción `with engine.begin()`. Si una tabla con FK (como `MDM.Cuarentena`) falla en `TRUNCATE`, SQL Server puede revertir todos los `TRUNCATE` previos de la misma transacción.  
> **Patrón seguro obligatorio:** ejecutar cada tabla en su propia transacción aislada y verificar inmediatamente `SELECT COUNT(*) = 0`.

**Resultado verificado en ejecución real (2026-12-11):**
- **25 tablas vaciadas** (`4,055,206` filas eliminadas en `4.57 s`, verificación estricta `COUNT(*) = 0` en todas).
- **21 tablas maestras/config/seguridad preservadas intactas** (`54,224` registros).

---

## 3. Manual de Reorganización de Archivos Excel (`ETL/data/entrada/`)

### 3.1 Problemas encontrados en la estructura previa
1. **Timestamps acumulados por reprocesos repetidos** en `procesados/` (ej. `Reporte_Censo_de_Plantas_20260525_..._20260601_100603.xlsx`).
2. **Archivos no canónicos u obsoletos en `entrada/`:**
   - `BI_Cosecha3_...xlsx.bak` suelto en raíz y `entrada/cosecha_sap/BI_Cosecha3.xlsx.bak` (`cosecha_sap` no existe en `ETL/bronce/rutas.py`; la carpeta canónica es `reporte_cosecha` o `data_sap`, y `.bak` no es ingerido).
   - `Ciclos fenológicos_2026.xlsm` (`47.4 MB`) y `_V2.xlsm` (`25.8 MB`) con macros pesadas.
   - `Pesos 2022.xlsx`, `Pesos 2023.xlsx`, `Pesos 2024.xlsx` mezclados con campaña vigente.
3. **Límite de 1 archivo por subcarpeta por corrida:** `ETL/bronce/rutas.py::obtener_archivo_mas_reciente()` selecciona **solo el `.xlsx` más reciente por subcarpeta**. Si se depositan `2025` y `2026` juntos en la misma carpeta, `pipeline.py` solo procesará `2026` y dejará `2025` en espera hasta una segunda corrida.

### 3.2 Regla de oro para futuras cargas (sin duplicados ni omisiones)
1. **Resguardar primero** cualquier archivo viejo o `.bak`/`.xlsm` fuera de `entrada/` (ej. en `ETL/data/_archivo_reorganizado_YYYYMMDD/`).
2. **Eliminar marcas `.procesado.json`** dentro de `entrada/` antes de una recarga desde cero.
3. **Nombrar 1 archivo limpio por campaña/lote** sin timestamps encadenados y ubicarlo en su **subcarpeta canónica exacta de `ETL/bronce/rutas.py`**:

| Subcarpeta canónica en `ETL/data/entrada/` | Tabla Bronce destino | Tabla Silver destino | Convención de nombre recomendada |
| :--- | :--- | :--- | :--- |
| `censo_plantas/` | `Bronce.Censo_Plantas` | `Silver.Fact_Censo_Plantas` | `Censo_Plantas_25_26.xlsx` |
| `conteo_fruta/` | `Bronce.Conteo_Fruta` | `Silver.Fact_Conteo_Fenologico` | `Conteo_de_Fruta_2025.xlsx` / `_2026.xlsx` |
| `evaluacion_pesos/` | `Bronce.Evaluacion_Pesos` | `Silver.Fact_Evaluacion_Pesos` | `Evaluacion_Pesos_2025.xlsx` / `_2026.xlsx` |
| `peladas/` | `Bronce.Peladas` | `Silver.Fact_Peladas` | `Peladas_2025.xlsx` / `_2026.xlsx` |
| `ciclos_fenologicos/` | `Bronce.Ciclos_Fenologicos` | `Silver.Fact_Ciclos_Fenologicos` | `Ciclos_Fenologicos_2025.xlsx` |
| `evaluacion_calidad_poda/` | `Bronce.Evaluacion_Calidad_Poda` | `Silver.Fact_Ciclo_Poda` | `Evaluacion_Calidad_Poda_25_26.xlsx` |
| `tasa_crecimiento_brotes/` | `Bronce.Tasa_Crecimiento_Brotes` | `Silver.Fact_Tasa_Crecimiento_Brotes` | `Tasa_Crecimiento_Brotes_25_26.xlsx` |
| `reporte_cosecha/` | `Bronce.Reporte_Cosecha` | `Silver.Fact_Cosecha_SAP` | `Cosecha_SAP_25_26.xlsx` *(ver mejora P0 #2)* |

4. **Si se cargan dos años de la misma evaluación (ej. 2025 y 2026):** ejecutar en **2 pasadas secuenciales** (Pasada 1: año base `2025` en frío; Pasada 2: año incremental `2026` vía `MERGE`), hasta implementar la mejora P1 de encolado multi-archivo en `rutas.py`.

---

## 4. Resultados de la Evaluación E2E Completa desde Cero

### 4.1 Corrida diagnóstica inicial (con `Tasa_Crecimiento_Brotes` y `Cosecha_SAP`)
Permitió detectar **3 fallos reales** antes de la carga limpia:
1. **Crash en `MERGE` incremental (`_base_processor.py:1031`):** `sqlalchemy.exc.ResourceClosedError: This result object does not return rows` por falta de `SET NOCOUNT ON;` antes de `DECLARE @acciones ... MERGE ... OUTPUT $action ... SELECT`. **Corregido de inmediato en el código.**
2. **Pérdida silenciosa en `Fact_Cosecha_SAP` (`157,921` leídos → `0` insertados):** `BI_Cosecha3.xlsx` trae el peso en `Kg_Total` y `cargador.py` lo guarda en `Valores_Raw` JSON en lugar de mapearlo a `KgNeto_Raw`.
3. **Circuit Breaker Crítico en `Fact_Tasa_Crecimiento_Brotes` (`33.46%` rechazo > `5%`):** `89,841 / 268,474` filas sin `Fundo`/`Sector` chocaron contra vigencias duplicadas en `Silver.Dim_Geografia`.

### 4.2 Ejecución limpia verificada en 2 pasadas (`exit code 0`, 0 errores)

| Pasada | Archivos cargados | Tiempo total | Filas Bronce | Filas Silver insertadas | Resueltos por tiebreaker | Cuarentena MDM | Errores |
| :--- | :---: | :---: | ---: | ---: | ---: | ---: | :---: |
| **Pasada 1 (En frío, `0` → Silver, TABLOCK)** | 6 archivos (2025 / 25-26) | `297.66 s` (`4m 58s`) | `385,611` | `1,297,006` | `359,882` | `1,009` | **0** |
| **Pasada 2 (Incremental 2026, MERGE SARGable)** | 3 archivos (2026) | `105.85 s` (`1m 46s`) | `104,004` | `634,858` | `371,539` | `25` | **0** |
| **Total acumulado E2E desde cero** | **9 archivos canónicos** | **`403.51 s` (`6m 44s`)** | **`489,615`** | **`1,931,864`** | **`731,421`** | **`1,034`** | **0** |

### 4.3 Verificación de integridad, 0 duplicados y visualización final
- **Unicidad garantizada (`0` grupos duplicados)** verificada directamente en SQL Server sobre:
  - `Silver.Fact_Conteo_Fenologico` (`1,684,824` filas): **`0` duplicados**
  - `Silver.Fact_Evaluacion_Pesos` (`9,466` filas): **`0` duplicados**
  - `Silver.Fact_Peladas` (`2,170` filas): **`0` duplicados**
  - `Silver.Fact_Ciclo_Poda` (`5,088` filas): **`0` duplicados**
- **Reducción de ruido en `MDM.Cuarentena`:** de `226,459` registros históricos mezclados a **solo `1,034` registros reales y accionables**:
  - `1,000` en `Bronce.Conteo_Fruta` (`Fecha vacia`, `0.41%`)
  - `30` en `Bronce.Evaluacion_Pesos` (`Registro duplicado dentro del mismo archivo`, `0.32%`)
  - `4` en `Bronce.Censo_Plantas` (`Geografia incompleta F_ID=1 S_ID=0 M_ID=0`, `0.02%`)
- **Validación en vivo de API y Dashboard Evaluaciones (`http://localhost:3000/evaluaciones`):**
  - `POST /auth/login` → `HTTP 200`
  - `POST /api/v1/proyecciones/ejecutar` (corte `20251017`) → `HTTP 200`
  - `GET /api/v1/evaluaciones/resumen?refrescar=true` → `HTTP 200`: **14/14 módulos (`100%`)** en Peso de Baya (`ult: 2026-11-16`, `36` curvas semanales), Conteo de Fruta (`ult: 2026-11-20`) y Peladas (`ult: 2026-07-15`).

---

## 5. Mejoras, Optimizaciones y Cuellos de Botella Detectados

Esta sección resume los hallazgos técnicos observados en vivo durante la corrida completa para guiar las siguientes mejoras del sistema:

### P0 — Críticos (Bugs funcionales o pérdida silenciosa)
1. **[CORREGIDO EN ESTA SESIÓN] `SET NOCOUNT ON;` faltante en `MERGE` de `ETL/silver/facts/_base_processor.py` (línea 1018):**
   - *Síntoma:* `ResourceClosedError: This result object does not return rows` en cargas incrementales de `Fact_Conteo_Fenologico` y `Fact_Ciclos_Fenologicos`.
   - *Solución aplicada:* agregado `SET NOCOUNT ON;` al inicio del bloque `sql_merge`. Validado en vivo insertando `630,710` filas incrementales sin error.
2. **[CORREGIDO Y VALIDADO EN VIVO] Mapeo de columna `Kg_Total → KgNeto_Raw` para `Bronce.Reporte_Cosecha` en `ETL/bronce/cargador.py` y grano de válvula en `ETL/silver/facts/fact_cosecha_sap.py`:**
   - *Síntoma previo:* `BI_Cosecha3.xlsx` (`157,921` filas) entraba a `Bronce.Reporte_Cosecha`, pero `Kg_Total` se serializaba en `Valores_Raw` dejando `KgNeto_Raw = NULL` (`0` insertados en Silver).
   - *Solución aplicada:* agregado mapeo `Kg_Total_Raw` (y fallback `Peso_Neto_Raw`) → `KgNeto_Raw` en `cargador.py`, e incorporación de `Turno_Raw` y `Valvula_Raw` en `fact_cosecha_sap.py`.
   - *Resultado validado en vivo:* **`157,806` filas insertadas** en `Silver.Fact_Cosecha_SAP` (`0.07%` rechazo por `115` duplicados intra-archivo, **`0` duplicados** en Silver).
3. **[CORREGIDO Y VALIDADO EN VIVO] Resolución determinística de `Silver.Dim_Geografia` cuando falta `Sector` (`id_sector == 0`) en `ETL/mdm/lookup.py`:**
   - *Síntoma previo:* existían `2,449` grupos `(Fundo, Modulo, Turno, Valvula, Cama)` con una fila genérica `ID_Sector_Catalogo = 0` (`SIN_SECTOR`, `AUTO_ETL`) y una única fila con sector real/mapa (`ID_Sector_Catalogo > 0`, `AUTO_SP_CAMA`), bloqueando `Fact_Tasa_Crecimiento_Brotes` (`33.46%` rechazo → Circuit Breaker Crítico).
   - *Solución aplicada:* en `_resolver_id_geografia_desde_catalogos`, cuando `id_sector == 0`, se descarta la sombra genérica `SIN_SECTOR` si existe exactamente una geografía vigente con sector real/mapa (`ID_Sector_Catalogo > 0`), preservando `GEOGRAFIA_AMBIGUA` cuando compiten 2+ sectores reales.
   - *Resultado validado en vivo:* **`242,947` filas insertadas** en `Silver.Fact_Tasa_Crecimiento_Brotes` (**`0` rechazados / `0.0%`**, `25,527` duplicados intra-archivo filtrados automáticamente, **`0` duplicados** en Silver). Total DWH reconstruido desde cero: **`2,332,617` filas en 8 tablas Silver (`0` duplicados)**.

### P1 — Cuellos de Botella Operativos (Flujo de archivos y calidad)
4. **Carga de solo 1 archivo por subcarpeta en `ETL/bronce/rutas.py::obtener_archivo_mas_reciente()`:**
   - *Impacto:* obliga a hacer múltiples corridas si se suben archivos de 2025 y 2026 juntos en la misma carpeta.
   - *Mejora:* retornar lista ordenada cronológicamente de todos los `.xlsx` pendientes por subcarpeta y procesarlos secuencialmente en una sola corrida.
5. **Lectura completa de hoja para auto-detectar encabezados en `ETL/bronce/rutas.py::_leer_encabezados_excel()` (línea 245):**
   - *Impacto:* `wb.get_sheet_by_name(...).to_python()` deserializa hasta 100k–1M filas en RAM solo para tomar `filas[:10]`.
   - *Mejora:* usar `openpyxl` `read_only=True` con `iter_rows(max_row=10)` como primera opción para detección de cabeceras (tiempo `<50 ms` y consumo de RAM constante).
6. **Validación preventiva de encabezados antes de Bronce:**
   - *Mejora:* rechazar temprano archivos `.xlsm` pesados o Excels cuya fila 1 no contenga encabezados reconocibles antes de gastar 20–60 s insertando filas nulas en Bronce.

### P2 — Rendimiento y Escalabilidad (Cuellos de Botella Medidos)
7. **Cuello de botella #1 — Parsing secuencial de Excel a Bronce (`159 s` para 8 archivos / `~4,800 filas/s`):**
   - `Tasa_Crecimiento_Brotes` (`268k` filas): `61 s`; `Ciclos_Fenologicos` (`212k` filas): `53 s`; `Conteo_de_Fruta` (`143k` filas): `29 s`.
   - *Optimización:* usar `python-calamine` (motor Rust ya disponible en el entorno) como lector primario en `cargador.py` + paralelizar la lectura de hojas independientes con `ProcessPoolExecutor` (puede reducir la etapa `[04/13]` de ~2.6 min a **~35–45 s**, mejora de `3x–4x`).
8. **Cuello de botella #2 — Transformación/Unpivot en Python de `Fact_Conteo_Fenologico` (`~160 s` en frío):**
   - *Optimización:* reemplazar bucles de limpieza/homologación por operaciones vectorizadas NumPy/Polars o un módulo nativo `PyO3` (`calamine` + distancia Levenshtein paralela con `rayon`, ya alineado con `AVANCES_ETAPA2_Y_RUNNER.md`).
9. **Cuello de botella #3 — Presión de RAM en SQL Server Express (`RESOURCE_SEMAPHORE` en PC de 8 GB):**
   - *Hallazgo real:* cuando el sistema operativo cae por debajo de `500 MB` de RAM libre, SQL Server Express reduce el semáforo de consultas a `~10.4 MB`, dejando en cola cualquier `GROUP BY`/`ORDER BY` grande.
   - *Optimización:* usar índices cubrientes (`INDEX(UX_Fact_ConteoFen_Grain)` + `OPTION (ORDER GROUP, MAXDOP 1)`), consultas sin memory-grant en dashboards (ya implementado en `repo_evaluaciones.py` con caché TTL de 90 s) y habilitar `READ_COMMITTED_SNAPSHOT ON` en SQL Server para evitar bloqueos entre lecturas del dashboard y escrituras del ETL.
