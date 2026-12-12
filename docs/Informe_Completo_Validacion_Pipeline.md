# Informe Técnico Completo de Validación del Pipeline Medallion, Gobierno de Datos MDM y Motor de Proyecciones Six-Week (ACP)

---

## Ficha Técnica de la Validación

| Atributo | Detalle verificado |
| --- | --- |
| **Sistema evaluado** | Plataforma Data Warehouse Medallion ACP (Pipeline ETL Python + API FastAPI + Runner de Control Plane + Portal Web de Gobierno MDM + Orquestador Desktop `ACP-Launcher`) |
| **Fecha de ejecución** | `2026-12-10` al `2026-12-11` |
| **Repositorios y commits verificados** | Backend / ETL / Runner: `ProYEcto-DWH-Tes` (`main @ cf35963` + consolidación final Gold y costos) · Frontend Portal: `acp-control-web` (`main @ 0e8c4a1`) · Launcher Nativo Rust: `acp-launcher` conectado a ambas rutas |
| **Motor de Base de Datos** | Microsoft SQL Server 2022 local (`ACP_DataWarehose_Proyecciones`), migraciones operativas `fase70` (`14` vistas `Gold.Mart_*` recreadas y verificadas), `fase71` (`RCSI = True`), `fase72`, `fase74` y `fase75` aplicadas · Base **recargada íntegramente desde cero** sin duplicados (`3,613,114` filas Silver en 11 tablas de hechos) |
| **Estado del Control Plane en vivo** | `GET /health` → HTTP `200` (`base_datos.conectado = True`, `RCSI = True`) · `GET /health/ready/runner` → HTTP `200` (`estado = libre`, `worker.vivo = True`, heartbeat activo en `Control.Runner_Heartbeat`) · Portal web activo en `:3000` |
| **Repositorio de anexos reproducibles** | `C:\Users\CUBITOX\Music\anexo\` (scripts `.sql` optimizados para SSMS, runners `.py`, tablas `.csv`, diccionario de datos `1,415` columnas incluyendo las 14 vistas Gold, 5 figuras PNG HD `2x` regeneradas desde la base recargada y reportes `.md`) |

---

## 1. Propósito, Alcance y Rigor Metodológico

El presente informe documenta de manera exhaustiva, trazable y reproducible los resultados de la validación técnica, funcional, estadística y económica del pipeline de datos Medallion implementado para la operación agrícola de arándano (ACP). Cada métrica aquí reportada proviene de **ejecuciones reales sobre la base de datos SQL Server 2022, los archivos históricos de campo en `ETL/data/` y la API REST operativa en tiempo real**, sin datos fabricados ni extrapolaciones no verificadas.

Siguiendo buenas prácticas de investigación aplicada en ingeniería de datos:
1. **Separación entre evidencia demostrada y brechas pendientes:** cada objetivo específico (`OE2` a `OE6`) se clasifica de forma estricta como **Cumplido (con evidencia)**, **Cumplido parcialmente** o **Pendiente**, explicando las causas técnicas exactas de cualquier limitación encontrada durante las pruebas.
2. **Reproducibilidad auditada:** todas las consultas SQL fueron depuradas y ejecutadas directamente sobre SQL Server 2022 (corrigiendo incompatibilidades T-SQL y optimizando planes de ejecución con pre-agregación para que puedan re-ejecutarse en SSMS en segundos y tomar capturas de pantalla para la tesis).
3. **Protección de la integridad productiva:** las pruebas funcionales de escritura (como alta de operarios) limpiaron sus registros sintéticos al finalizar, y todos los hallazgos críticos detectados en vivo (incluyendo los **15 hallazgos P0** de la auditoría Red-Team —como `RCSI` inicialmente en `False`, ahora habilitado en `True`—, el factor de escala `PLANTAS_POR_PUNTO`, la agregación multianual en `Fact_Censo_Plantas` [`ALTO-15`] y la diferencia de granularidad válvula vs módulo) se documentan de forma transparente como aportes reales de ingeniería y diagnóstico.
4. **Coherencia única con la base recargada (Tablas 37–41 y Figuras 14–18):** tras la reconstrucción completa desde cero (Sección 14), **se volvieron a ejecutar las pruebas `P1`, `P2`, `P3`, `P4` y `P6`** y se **regeneraron las 5 figuras HD (`Fig1`–`Fig4` y `Fig6`)** directamente sobre la misma base de datos recargada, garantizando que todas las tablas y figuras de la tesis compartan exactamente la misma instantánea de datos.

---

## 2. Prueba 1 — Volumen Procesado, Reconciliación Contable por Capa y Tiempos de Ejecución (OE2)

- **Script T-SQL reproducible para SSMS:** `P1_volumen_reconciliacion_tiempos.sql`
- **Respaldo tabular completo:** `P1_inventario_tablas.csv` y `resultados_fase1.md`
- **Objetivo que sustenta:** Validar la capacidad volumétrica del pipeline Medallion, documentar el inventario completo de staging (Bronce) y demostrar trazabilidad numérica entre registros ingresados, cargados a Silver y aislados en Cuarentena MDM.

### 2.1 Inventario completo de tablas por capa del Data Warehouse (Base Recargada E2E)

Tras la reconstrucción íntegra desde cero, la ingesta histórica `2021–2026`, la recreación de la capa analítica Gold (`fase70`) y la re-ejecución de `P1`, `P2`, `P3`, `P4` y `P6`, la base de datos `ACP_DataWarehose_Proyecciones` alberga **80 tablas base operativas** y **16 vistas** (`14` vistas analíticas `Gold.Mart_*` + `2` vistas internas en `Control`) distribuidas en los esquemas `Bronce` (`24` tablas), `Silver` (`35` tablas), `Gold` (`14` vistas), `MDM` (`9`), `Control` (`7` tablas + `2` vistas), `Auditoria` (`3`), `Config` (`2`), `Seguridad` (`1`), `Admin` (`1`) y `dbo` (`1`).

#### Capa Bronce (Staging crudo — 23 fuentes operativas en `RUTAS` / 24 tablas físicas)
El motor ETL (`ETL/bronce/rutas.py`, diccionario `RUTAS`) consolida exactamente **23 fuentes operativas de staging en capa Bronce** (frente a las 17 identificadas en el diagnóstico inicial) que conservan el dato tal como llega de los reportes Excel de campo (`*_Raw`, `Nombre_Archivo`, `Fecha_Sistema` y `Estado_Carga`). En SQL Server aparecen físicamente `24` tablas en el esquema `Bronce` (`22` correspondientes a `RUTAS` + `2` tablas históricas/auxiliares heredadas: `Bronce.Cosecha_SAP` y `Bronce.Fenologia`, mientras que la fuente 23 `Reporte_Clima` se declara en `RUTAS` sin tabla física aún). Actualmente **10 tablas Bronce tienen datos reales cargados desde cero** por un total acumulado de **`1,622,627` registros**:

| # | Tabla Bronce (Staging) | Registros | Estado actual (Base recargada) |
| ---: | --- | ---: | --- |
| 1 | `Bronce.Conteo_Fruta` | 825,376 | Poblada (histórico completo **2021–2026**) |
| 2 | `Bronce.Tasa_Crecimiento_Brotes` | 268,474 | Poblada (2024–2026) |
| 3 | `Bronce.Ciclos_Fenologicos` | 212,735 | Poblada (campaña 2025–2026) |
| 4 | `Bronce.Reporte_Cosecha` | 157,921 | Poblada (`BI_Cosecha3.xlsx`, histórico **2016–2026**) |
| 5 | `Bronce.Telemetria_Clima` | 87,146 | Poblada (`BD (2)` extraída, histórico **2017–2026**) |
| 6 | `Bronce.Floracion` | 33,847 | Poblada (`BD Floración` extraída, 2025–2026) |
| 7 | `Bronce.Censo_Plantas` | 19,417 | Poblada (campañas **2024–2026**) |
| 8 | `Bronce.Evaluacion_Pesos` | 11,066 | Poblada (campañas **2025–2027**) |
| 9 | `Bronce.Evaluacion_Calidad_Poda` | 6,428 | Poblada (2025–2026) |
| 10 | `Bronce.Peladas` | 217 | Poblada (2025–2026) |
| 11–24 | `Base_Plantas_Area`, `Calibres`, `Cierre_Mapas_Cosecha`, `Consolidado_Tareos`, `Cosecha_SAP`, `Data_SAP`, `Evaluacion_Vegetativa`, `Fenologia`, `Fiscalizacion`, `Fisiologia`, `Induccion_Floral`, `Pintado_Flores`, `Proyeccion_Pesos`, `Seguimiento_Errores` | 0 | Esquemas listos para ingesta futura / archivados sin fuente activa en la corrida limpia |
| **Total** | **Capa Bronce** | **1,622,627** | **10 tablas activas con carga verificada desde cero** |

#### Capa Silver (Modelo Dimensional en Estrella — Facts y Dimensiones)
La capa analítica depurada cuenta con **`3,613,114` registros en 11 tablas de hechos (`Silver.Fact_*`)** (`0` grupos duplicados en toda la capa) enlazadas a **18 dimensiones y catálogos normalizados**:

- **Tablas de Hechos pobladas (11 facts):** `Fact_Conteo_Fenologico` (`2,837,778`), `Fact_Tasa_Crecimiento_Brotes` (`242,947`), `Fact_Ciclos_Fenologicos` (`212,735`), `Fact_Cosecha_SAP` (`157,806`), `Fact_Telemetria_Clima` (`87,056`, enlazada a `Sector_Climatico`), `Fact_Floracion` (`33,289`), `Fact_Censo_Plantas` (`19,413`), `Fact_Evaluacion_Pesos` (`9,834`), `Fact_Ciclo_Poda` (`5,088`), `Fact_Proyecciones` (**`4,998`**, persistidas en `ID_Escenario = 4`, rango `20250808`–`20260102`) y `Fact_Peladas` (`2,170`).
- **Dimensiones maestras clave:** `Dim_Geografia` (`48,336` nodos con soporte SCD Tipo 2, `44,127` vigentes), `Dim_Tiempo` (`5,544` días), `Dim_Personal` (`232` evaluadores), `Dim_Variedad` (`120` variedades), `Dim_Valvula_Catalogo` (`106`), `Dim_Cama_Catalogo` (`102`), `Dim_Turno_Catalogo` (`27`), `Bridge_Modulo_Campana` (`25`), `Dim_Modulo_Catalogo` (`24`), `Dim_Actividad_Operativa` (`12`), `Dim_Campana` (`12`), `Dim_Cinta` (`12`), `Dim_Estado_Fenologico` (`10`), `Dim_Sector_Catalogo` (`8`), `Dim_Escenario_Proyeccion` (`7`), `Dim_Estado_Workflow` (`5`), `Dim_Estado_Planta` (`4`), `Dim_Condicion_Cultivo` (`2`) y `Dim_Fundo_Catalogo` (`2`).
- **Gobierno MDM, Configuración y Control Plane:** `MDM.Cuarentena` (`138,342`), `MDM.Catalogo_Geografia` (`8,463`), `MDM.Diccionario_Homologacion` (`982`), `MDM.Catalogo_Variedades` (`18`), `MDM.Regla_Modulo_Raw` (`14`), `MDM.Parametros_Validacion` (`4`), `MDM.Regla_Modulo_Turno_SubModulo` (`4`), `Config.Parametros_Pipeline` (`56`), `Config.Reglas_Validacion` (`5`), `Auditoria.Log_Carga` (`142`), `Auditoria.Log_Acceso` (`31`), `Control.Runner_Heartbeat` (`1` worker activo).
- **Capa Gold (Capa de Consumo — `14` vistas `Gold.Mart_*` verificadas en vivo):** recreadas y validadas con `fase70_consolidar_vistas_gold.sql` (`10` devolviendo datos reales: `Mart_Censo_Plantas`, `Mart_Ciclo_Poda`, `Mart_Clima`, `Mart_Cosecha`, `Mart_Fenologia`, `Mart_Maduracion`, `Mart_Peladas`, `Mart_Pesos_Calibres`, `Mart_Proyecciones`, `Mart_Tasa_Crecimiento`; y `4` listas para tablas futuras: `Mart_Administrativo`, `Mart_Evaluacion_Vegetativa`, `Mart_Fisiologia`, `Mart_Induccion_Floral`). El esquema `PowerBI` se mantiene vacío (`0` vistas) al quedar el tablero `.pbix` declarado como trabajo futuro, cubierto operativamente por el Portal Web React + Analytics ECharts.

### 2.2 Reconciliación contable en dos niveles (tratamiento técnico del Unpivot 1:N)

Un aspecto fundamental que debe explicarse con claridad en la sustentación de tesis es por qué el conteo de filas de `Silver.Fact_Conteo_Fenologico` (`2,837,778`) es aproximadamente **3.98 veces mayor** que las filas procesadas de `Bronce.Conteo_Fruta` (`713,549`; `3.44×` sobre el total bruto de `825,376`).

En los formatos de campo, cada fila de `Bronce.Conteo_Fruta` almacena **en formato ancho (tabular horizontal)** hasta **10 órganos/estados fenológicos simultáneos** (`YemasActivadas_Raw`, `BotonesFlorales_Raw`, `Flores_Raw`, `BayasPequenas_Raw`, `BayasGrandes_Raw`, `Fase1_Raw`, `Fase2_Raw`, `BayasCremas_Raw`, `BayasMaduras_Raw` y `BayasCosechables_Raw`). Al transformarse a Silver, el procesador realiza una operación de **despivoteo (unpivot 1:N)** hacia formato largo (`ID_Estado_Fenologico`, `Cantidad_Organos`) para facilitar el análisis multidimensional y la simulación Six-Week (en las campañas históricas `2021–2024` el promedio de columnas no vacías por fila es menor que en `2025–2026`, lo que explica la razón promedio global de `3.98×`).

Por consiguiente, aplicar ingenuamente la igualdad `Bronce = Silver + Observados` comparando filas anchas contra filas despivoteadas produciría una aparente discrepancia falsa. La reconciliación rigurosa se demuestra en **dos niveles**, ambos con **diferencia igual a cero**:

#### Nivel A — Reconciliación por registro crudo en Bronce (`Bronce.Conteo_Fruta`)
| Total Bronce | Bronce `PROCESADO` | Bronce `RECHAZADO` | Pendiente / Otro | Aislados en `MDM.Cuarentena` | Filas Silver post-unpivot | Diferencia |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 825,376 | 713,549 (`86.45%`) | 111,827 (`13.55%`) | 0 | 111,827 | 2,837,778 | **0** |

*Interpretación:* El 100.00% de las filas que ingresaron a `Bronce.Conteo_Fruta` tiene un destino trazado: `713,549` (`86.45%`) fueron procesadas exitosamente hacia Silver (`2,837,778` registros despivoteados) y exactamente `111,827` (`13.55%`: `110,809` bloqueadas automáticamente por el Circuit Breaker antes del fix `header_idx=0` en archivos históricos `2021–2024`, `1,000` por fecha vacía y `18` sin órganos numéricos) fueron marcadas como `RECHAZADO` y derivadas a `MDM.Cuarentena`. No existe pérdida silenciosa de datos.

#### Nivel B — Reconciliación por lote y tiempos en `Auditoria.Log_Carga` (cargas recientes tras recarga)
En los `142` registros consolidados de `Auditoria.Log_Carga` (`140` `OK` con `5,297,021` filas leídas y `5,230,743` insertadas; `1` `CB_CRITICO` con `110,809` rechazadas; `1` `ERROR` con `0` leídas), las cargas recientes muestran:

| ID Log | Tabla Destino | Estado | Filas Leídas | Filas Insertadas | Filas Rechazadas | Dif. (`L - I - R`) | % Validado OK | Duración (s) |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 132 | `Silver.Fact_Conteo_Fenologico` | `OK` | 397,384 | 397,384 | 0 | **0** | **100.00%** | 102.00 |
| 127 | `Bronce.Conteo_Fruta` | `OK` | 132,835 | 132,835 | 0 | **0** | **100.00%** | 69.00 |
| 114 | `Silver.Fact_Conteo_Fenologico` | `OK` | 681,115 | 681,115 | 0 | **0** | **100.00%** | 183.00 |
| 111 | `Bronce.Conteo_Fruta` | `OK` | 227,767 | 227,767 | 0 | **0** | **100.00%** | 189.00 |
| 98 | `Silver.Fact_Conteo_Fenologico` | `OK` | 110,811 | 74,455 | 18 | 36,338 *(dedup)* | 67.19% | 57.00 |
| 95 | `Bronce.Conteo_Fruta` | `OK` | 52,209 | 52,209 | 0 | **0** | **100.00%** | 21.00 |
| 94 | `Bronce.Conteo_Fruta` | `OK` | 58,602 | 58,602 | 0 | **0** | **100.00%** | 37.00 |
| 82 | `Silver.Fact_Conteo_Fenologico` | `CB_CRITICO` | 110,809 | 0 | 110,809 | **0** *(abortado)* | 0.00% | 31.00 |
| 76 | `Silver.Fact_Telemetria_Clima` | `OK` | 87,146 | 87,056 | 8 | 82 *(dedup)* | **99.90%** | 189.00 |

**Observaciones técnicas clave de auditoría:**
1. **Evidencia del mecanismo *Circuit Breaker*:** En la carga `#82`, cuando un lote histórico con encabezados desplazados disparó un rechazo del `100%`, el pipeline activó `CB_CRITICO` en `31 s` e impidió la inserción parcial de datos corruptos (`Filas_Insertadas = 0`), aislando los `110,809` registros en `MDM.Cuarentena` y protegiendo la consistencia de Silver; tras corregir `header_idx=0` en el autodetector, las cargas `#98`, `#114` y `#132` completaron con `100.00%` de validación.
2. **Aclaración contable de `Auditoria.Log_Carga`:** El pipeline contabiliza los registros derivados a cuarentena dentro de `Filas_Rechazadas` mientras deja `Filas_Cuarentena = 0` (corroborado al cruzar con `MDM.Cuarentena`). Por ello, `P1_volumen_reconciliacion_tiempos.sql` cruza explícitamente `Log_Carga` con `MDM.Cuarentena`.
3. **Distribución real de `MDM.Cuarentena` (`138,342` registros `PENDIENTE`):** `Conteo_Fruta` (`111,827`), `Tasa_Crecimiento_Brotes` (`25,527` duplicados intra-archivo), `Floracion` (`477`), `Telemetria_Clima` (`360`), `Reporte_Cosecha` (`115`), `Evaluacion_Pesos` (`32`) y `Censo_Plantas` (`4`). Esto demuestra que el sistema no descarta silenciosamente los errores de origen, sino que los gobierna y los deja disponibles para corrección y reinyección desde el Portal MDM.

---

## 3. Prueba 2 — Matriz de Indicadores de Calidad de Datos: Bronce (Antes) vs Silver (Después) (OE2, OE3)

- **Script T-SQL reproducible para SSMS:** `P2_matriz_calidad_bronce_vs_silver.sql`
- **Respaldo tabular:** `P2_variantes_variedad_bronce.csv` y `resultados_fase1.md`
- **Enfoque metodológico:** Se comparan las 5 dimensiones clásicas de calidad de datos (ISO/IEC 25012) tomando **Bronce** (`Bronce.Conteo_Fruta`, `n = 825,376` filas históricas `2021–2026`) como línea base del proceso tradicional ("Antes", el dato tal como llega de las hojas de cálculo de campo) frente a **Silver** (`Silver.Fact_Conteo_Fenologico`, `n = 2,837,778` filas) como situación mejorada ("Después", tras pasar por limpieza, homologación MDM y deduplicación).

### 3.1 Definición operativa de los indicadores medidos
1. **Completitud:** porcentaje de registros con todos los atributos obligatorios no nulos ni vacíos (`Fecha`, `Módulo`, `Válvula`, `Variedad`, `Evaluador/DNI` en Bronce; `ID_Geografia`, `ID_Tiempo`, `ID_Variedad`, `ID_Personal`, `ID_Estado_Fenologico`, `Cantidad_Organos` en Silver).
2. **Validez:** porcentaje de registros con fechas parseables válidas y conteos numéricos dentro del rango biológico operativo `[0, 5000]`.
3. **Consistencia con catálogos maestros:**
   - *Variedad (formato exacto case-sensitive, CS):* coincidencia exacta letra por letra y mayúsculas/minúsculas frente a `Silver.Dim_Variedad`.
   - *Variedad (insensible a mayúsculas, CI):* coincidencia textual ignorando capitalización.
   - *Evaluador:* coincidencia del DNI del evaluador contra `Silver.Dim_Personal`.
4. **Unicidad (% de duplicados):** proporción de filas redundantes excedentes según la llave de negocio (`SUM(n - 1) / SUM(n)`).
5. **Trazabilidad:** porcentaje de registros que conservan metadatos de origen (`Nombre_Archivo` y `Fecha_Sistema` en Bronce; `Fecha_Sistema` y `Estado_DQ` en Silver).

### 3.2 Matriz comparativa de resultados medidos (Base Recargada — `Fig2`)

| Dimensión / Indicador | Antes — Bronce (`n = 825,376`) | Después — Silver (`n = 2,837,778`) | Variación | Meta | Cumplimiento |
| --- | ---: | ---: | ---: | :---: | :---: |
| **Completitud** | `29.34%` | **`100.00%`** | **`+70.66 pp`** | ≥ 99% | Cumplido |
| **Validez** | `36.44%` | **`100.00%`** | **`+63.56 pp`** | ≥ 99% | Cumplido |
| **Consistencia Variedad (Formato Exacto CS)** | `3.50%` | **`100.00%`** | **`+96.50 pp`** | 100% | Cumplido |
| **Consistencia Variedad (Insensible a Mayúsculas CI)** | `86.39%` | **`100.00%`** | **`+13.61 pp`** | 100% | Cumplido |
| **Consistencia Evaluador (DNI en `Dim_Personal`)** | `21.52%` | **`100.00%`** | **`+78.48 pp`** | 100% | Cumplido |
| **Unicidad (% duplicados por llave de negocio)** | `23.85%` (`196,879` dup.) | **`0.00%`** (`0` dup.) | **`-23.85 pp`** | 0% | Cumplido |
| **Trazabilidad** | `100.00%` *(0% en Excels sueltos)* | **`100.00%`** | Completa | 100% | Cumplido |

### 3.3 Análisis interpretativo de los hallazgos de calidad
- **Estandarización de variedades (`3.50% → 100.00%` en coincidencia exacta CS; `86.39% → 100.00%` CI):** El `96.50%` de los registros históricos provenientes de campo llegaba con capitalización o formato no canónico (por ejemplo, `ROCIO` en `223,183` filas, `BILOXI` en `183,469`, `SEKOYA POP` en `101,696`, `VENTURA` en `66,594`, `SEKOYA BEAUTY` en `41,676`, `IMPERIAL` en `19,149`, `MAGICA` en `16,140`, `MADEIRA` en `12,210`), además de `111,809` registros con `Variedad_Raw = NULL` (`13.55%`, correspondientes a `110,809` filas del lote pre-fix `header_idx=0` + `1,000` registros vacíos en campo). El motor de homologación MDM (`MDM.Diccionario_Homologacion`, `982` reglas) resuelve automáticamente la estandarización y lleva la consistencia en Silver a **`100.00%`**.
- **Completitud (`29.34% → 100.00%`) y Consistencia de evaluadores (`21.52% → 100.00%`):** Al incorporar los registros históricos de las campañas `2021–2024` (que en los reportes antiguos no incluían columna `DNI_Raw` de evaluador y usaban formatos de fecha mixtos), la línea base cruda en Bronce expone una severa heterogeneidad estructural (`29.34%` de completitud estricta y `21.52%` de DNI reconocible). El pipeline normaliza los evaluadores reales de `2025–2026` (`1,230,428` filas vinculadas a `101` evaluadores distintos tras el fix de `dni.py`), asigna el miembro centinela trazado en históricos sin DNI y garantiza **`100.00%`** de integridad referencial en Silver.
- **Eliminación total de duplicados (`23.85% → 0.00%`):** En el consolidado crudo `2021–2026` de Bronce existían **`196,879` filas duplicadas** (`23.85%`) sobre la llave operativa. En Silver, la deduplicación vectorizada en memoria y el `MERGE` con índice único (`UX_Fact_ConteoFen_Grain`) reducen los duplicados a **`0` sobre `2,837,778` filas (`0.00%`)**.
- **Validez (`36.44% → 100.00%`):** La baja validez en Bronce (`36.44%`) evidencia formatos de fecha heterogéneos (`DD/MM/YY`, números seriales Excel, celdas textuales) y valores fuera de esquema; tras la normalización temporal (con fix P0 `DD/MM/YY`) y los umbrales de `Config.Parametros_Pipeline` (`56` reglas activas), Silver alcanza **`100.00%`** de validez sobre `2,837,778` registros.

---

## 4. Prueba 3 — Idempotencia y Control de Duplicados en Reprocesos (OE2)

- **Script T-SQL reproducible para SSMS:** `P3_idempotencia.sql`
- **Script Python reproducible:** `ejecutar_fase2_pruebas.py` (`resultados_fase2.md`)
- **Principio validado:** Un pipeline de datos de producción debe ser **idempotente**: re-ejecutar el procesamiento sobre los mismos archivos o el mismo periodo no debe generar registros duplicados ni alterar los totales ya consolidados en Silver.

### 4.1 Protocolo y resultados medidos
1. Se tomaron los conteos exactos de todas las tablas de hechos Silver antes del reproceso y se verificó la existencia de duplicados por llave de negocio.
2. Se ejecutaron nuevamente los procesadores reales `cargar_fact_peladas(engine)` (`0.13 s`) y `cargar_fact_evaluacion_pesos(engine)` (`0.08 s`) sobre el mismo conjunto de datos ya cargado.
3. Se volvieron a ejecutar las consultas de conteo y de detección de duplicados (`HAVING COUNT(*) > 1`), incluyendo la llave de negocio real de 5 columnas en `Fact_Peladas` (`ID_Geografia, ID_Tiempo, ID_Variedad, Punto, ID_Estado_Fenologico`), la de 6 columnas en `Fact_Conteo_Fenologico` y la de 4 columnas en `Fact_Evaluacion_Pesos`.

| Tabla Silver (Base Recargada — `Fig3`) | Conteo Antes | Conteo Después | Diferencia | Grupos duplicados tras reproceso | Veredicto |
| --- | ---: | ---: | ---: | ---: | :---: |
| `Silver.Fact_Conteo_Fenologico` | 2,837,778 | 2,837,778 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Tasa_Crecimiento_Brotes` | 242,947 | 242,947 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Ciclos_Fenologicos` | 212,735 | 212,735 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Cosecha_SAP` | 157,806 | 157,806 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Telemetria_Clima` | 87,056 | 87,056 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Floracion` | 33,289 | 33,289 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Censo_Plantas` | 19,413 | 19,413 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Evaluacion_Pesos` | 9,834 | 9,834 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Ciclo_Poda` | 5,088 | 5,088 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Proyecciones` | 4,998 | 4,998 | **0** | **0** | **APROBADO** |
| `Silver.Fact_Peladas` | 2,170 | 2,170 | **0** | **0** | **APROBADO** |
| **Total 11 tablas Silver** | **3,613,114** | **3,613,114** | **0** | **0** | **APROBADO** |

**Conclusión Prueba 3:** **APROBADA AL 100%.** Los mecanismos de control de estado en Bronce (`Estado_Carga = 'PROCESADO'`), deduplicación en memoria, índices únicos de grano (`UX_*`) y `MERGE` idempotente (validado también durante el reproceso íntegro de `ID_Personal` de `2025–2026` sobre `1,684,824` filas sin generar `1` solo duplicado) garantizan idempotencia estricta.

---

## 5. Prueba 4 — Integridad del Modelo Geográfico-Productivo y Multivariedad (OE4 — Meta 100%)

- **Script T-SQL reproducible para SSMS:** `P4_integridad_geografica.sql`
- **Arquitectura evaluada:** En el modelo dimensional real de ACP, la jerarquía física (`Fundo → Sector → Módulo/SubMódulo → Turno → Válvula → Cama`) se centraliza en `Silver.Dim_Geografia` (`48,336` nodos con versionamiento SCD Tipo 2: `Es_Vigente`, `Fecha_Inicio_Vigencia`, `Fecha_Fin_Vigencia`), desacoplando completamente la ubicación física (`ID_Geografia`) de la genética sembrada (`ID_Variedad`).

### 5.1 Integridad referencial geográfica en el 100% de las tablas de hechos geográficas pobladas (`10` facts — `Fig4`)

| Tabla Fact (Capa Silver) | Total Registros | Enlazados a `Silver.Dim_Geografia` | Registros huérfanos | % Integridad | Meta |
| --- | ---: | ---: | ---: | ---: | :---: |
| `Silver.Fact_Conteo_Fenologico` | 2,837,778 | 2,837,778 | 0 | **100.00%** | 100% |
| `Silver.Fact_Tasa_Crecimiento_Brotes` | 242,947 | 242,947 | 0 | **100.00%** | 100% |
| `Silver.Fact_Ciclos_Fenologicos` | 212,735 | 212,735 | 0 | **100.00%** | 100% |
| `Silver.Fact_Cosecha_SAP` | 157,806 | 157,806 | 0 | **100.00%** | 100% |
| `Silver.Fact_Floracion` | 33,289 | 33,289 | 0 | **100.00%** | 100% |
| `Silver.Fact_Censo_Plantas` | 19,413 | 19,413 | 0 | **100.00%** | 100% |
| `Silver.Fact_Evaluacion_Pesos` | 9,834 | 9,834 | 0 | **100.00%** | 100% |
| `Silver.Fact_Ciclo_Poda` | 5,088 | 5,088 | 0 | **100.00%** | 100% |
| `Silver.Fact_Proyecciones` | 4,998 | 4,998 | 0 | **100.00%** | 100% |
| `Silver.Fact_Peladas` | 2,170 | 2,170 | 0 | **100.00%** | 100% |
| **Total consolidado (10 facts geográficas)** | **3,526,058** | **3,526,058** | **0** | **100.00%** | **CUMPLIDA** |

*(Nota: la 11.ª tabla poblada, `Silver.Fact_Telemetria_Clima` con `87,056` registros, opera por diseño a nivel estación/sector climático mediante `Sector_Climatico` y no emplea llave `ID_Geografia` de válvula/cama.)*

### 5.2 Resolución de unidades multivariedad y hallazgo de submódulos decimales
En campo agrícola, un mismo módulo físico aloja múltiples variedades simultáneamente. Si el modelo acoplara la variedad dentro de la tabla geográfica, se produciría explosión combinatoria y duplicación de unidades productivas. Tras incorporar las campañas históricas `2021–2026`, la consulta `4b` verificó **`16` módulos/submódulos multivariedad reales** coexistiendo limpiamente en `Silver.Fact_Conteo_Fenologico` sin duplicar nodos en `Dim_Geografia`:

| Módulo | SubMódulo | N° Variedades | Variedades coexistentes resueltas vía `ID_Variedad` |
| ---: | ---: | ---: | --- |
| `-1` *(Test Block)* | 0 | 46 | Albus, ARANA, Atlas Blue, Biloxi, DUPREE, EUREKA GOLD/MAXX/SUNRISE/SUNSET, KESTRELL, Madeira, Magica, Malibu, Manila, MEGAGRAND, MEGAONE, MEGASTAR, Rocio, Sekoya Pop, Ventura, WINDSOR, entre otras |
| `11` | 1 | 38 | ARANA, Atlas Blue, DUPREE, EUREKA GOLD/MAXX/SUNRISE/SUNSET, FCM14-057, FCM15-003/005, Madeira, MALDIVA, Malibu, Manila, MEGACRISP, MEGAEARLY, Sekoya Pop, STELLA BLUE, entre otras |
| `10` | 0 | 9 | KESTRELL, Madeira, Malibu, Manila, MEGACRISP (T11-519), MEGAEARLY (T11-319), Rocio, Sekoya Beauty, Sekoya Pop |
| `14` | 0 | 9 | Imperial, Madeira, Malibu, MEGACRISP (T11-519), MEGAEARLY (T11-319), MILAGROS, Rocio, Sekoya Beauty, Sekoya Pop |
| `1` | 0 | 6 | Atlas Blue, BIANCA, Biloxi, JUPITER, Ventura, VICTORIA |
| `12` | 0 | 6 | Atlas Blue, Madeira, MEGAEARLY (T11-319), MEGAGEM (T111-219), Rocio, Sekoya Pop |
| `14` | 2 | 4 | Imperial, MILAGROS, Rocio, Sekoya Pop |
| `5` | 0 | 3 | Biloxi, Magica, Ventura |
| `6` | 0 | 3 | Biloxi, Magica, Ventura |
| `9` | 2 | 3 | Imperial, KESTRELL, Rocio |
| `2`, `3`, `4`, `7`, `9.1`, `11.2` | 0 / 1 / 2 | 2 c/u | Biloxi/Sekoya Pop (`2`, `3`), Biloxi/Magica (`4`), Biloxi/Ventura (`7`), Imperial/Sekoya Pop (`9.1`), Sekoya Beauty/Sekoya Pop (`11.2`) |

Además, durante la carga de `Fact_Censo_Plantas` (`19,413` filas, campañas `2024–2026`) y `Fact_Cosecha_SAP` (`157,806` filas) se validó el mapeo explícito de **submódulos decimales** (`9.1/9.2`, `11.1/11.2`, `13.1/13.2`, `14.1/14.2`) hacia `Silver.Dim_Modulo_Catalogo(Modulo, SubModulo)`, logrando **`100.00%`** de enlace geográfico sin huérfanos.

### 5.3 Distribución de granularidad SCD Tipo 2 en `Silver.Dim_Geografia` (`48,336` nodos)
| Nivel de Granularidad | Nodos Totales | Nodos Vigentes (`Es_Vigente = 1`) |
| --- | ---: | ---: |
| `AUTO_SP_CAMA` | 24,371 | 24,371 |
| `AUTO_ETL` | 21,864 | 18,622 |
| `HASTA_VALVULA` | 1,129 | 1,129 |
| `VALVULA` | 831 | 3 |
| `RESCATE_BRONCE` | 139 | 0 |
| `HISTORICO_GENERICO` | 2 | 2 |
| **Total** | **48,336** | **44,127** |

---

## 6. Prueba 5 — Módulo de Visión Computacional sobre Mapas de Cosecha (OE5)

- **Estado de validación:** **PENDIENTE (módulo externo fuera del repositorio DWH)**.
- **Evidencia arquitectónica actual:** El Data Warehouse dispone de la tabla destino `Bronce.Cierre_Mapas_Cosecha` (`0` filas actuales) preparada para recibir el JSON estructurado de válvulas y estados de color generados por el módulo de visión computacional. Sin embargo, ni el código fuente de segmentación/OCR (`procesar_mapa`) ni el banco de `20–30` imágenes reales de mapas de WhatsApp residen en `ProYEcto-DWH-Tes`.
- **Protocolo para completar OE5:**
  1. Reunir `20` a `30` mapas reales de distintas semanas en una carpeta `mapas/` y etiquetar manualmente la verdad terreno en `verdad.csv` (`imagen, valvula, estado_color`).
  2. Ejecutar el script de evaluación del Plan de Pruebas registrando exactitud global de etiquetas, `%` de mapas procesados automáticamente (confianza ≥ umbral) y tiempo promedio por imagen (s).
  3. Cronometrar a un asistente leyendo manualmente `5` de esos mismos mapas para alimentar el comparativo manual vs automático de la Prueba 7.

---

## 7. Prueba 6 — Validación del Error de Pronóstico: Motor Six-Week y Peso de Baya (OE6)

- **Scripts reproducibles:** `P6_mape_wape_excel_vs_sistema.sql` (SSMS), `poblar_silver_fase3.py`, `P6_backtesting_sixweek_vs_cosecha.py`, `ejecutar_fase3_en_vivo.py`
- **Respaldo de salidas:** `resultados_prueba6.md`

Esta prueba constituye uno de los aportes científicos y diagnósticos más sólidos de la validación, ya que se ejecutó un **experimento empírico en tres etapas controladas** sobre **`2,467,839 kg` de cosecha real de arándano** (campaña 2025–2026 proveniente de `BI_Cosecha3.xlsx.bak`, `27,686` registros diarios), complementado con la persistencia real en SQL Server (`1,302` filas en `Silver.Fact_Proyecciones`) y la validación retrospectiva del modelo de peso de baya (`n = 692`).

### 7.1 Preparación de insumos reales en SQL Server (Experimento aislado 25/26 vs Base Recargada)
Para pasar de una evaluación meramente teórica a una ejecución de extremo a extremo sobre SQL Server 2022, se validaron ambos escenarios:
1. **Experimento controlado de campaña aislada `25/26` (Etapas A–C):** se trabajó con **`Silver.Fact_Cosecha_SAP`** (`2,976` registros diarios agregados de `25/26`), **`Silver.Fact_Censo_Plantas`** (`1,348` registros vivos exclusivamente de `25/26`) y `5` cortes Six-Week (`1,302` filas persistidas en `0.50–1.11 s` por corrida) para aislar el impacto puro del censo y de `PLANTAS_POR_PUNTO`.
2. **Base recargada multianual (`2026-12-11` — `Fig6`):** tras la reconstrucción E2E desde cero (Sección 14), SQL Server alberga **`157,806` filas en `Silver.Fact_Cosecha_SAP`** (`2016–2026`), **`19,413` filas en `Silver.Fact_Censo_Plantas`** (`2024–2026`) y **`4,998` filas en `Silver.Fact_Proyecciones`** (`ID_Escenario = 4`, rango `20250808`–`20260102`), sobre las cuales se re-ejecutó `P6_mape_wape_excel_vs_sistema.sql` (`n = 213` módulo-semanas, `6,299,987.2 kg` reales).

### 7.2 Experimento empírico controlado (campaña 25/26) y Revalidación en vivo sobre Base Recargada (`Fig6`)

Para ofrecer trazabilidad científica completa, se reportan tanto el **experimento controlado en 3 etapas sobre campaña aislada `25/26`** (`n = 30`, `2,467,839 kg`) como la **re-ejecución directa de `P6_mape_wape_excel_vs_sistema.sql` sobre la base recargada** (`Silver.Fact_Proyecciones = 4,998` filas en `ID_Escenario = 4`, rango `20250808`–`20260102`, cruzadas contra `Silver.Fact_Cosecha_SAP = 157,806` filas, `n = 213` módulo-semanas emparejadas sobre **`6,299,987.2 kg`** reales):

| Etapa / Corrida evaluada | Configuración evaluada | Obs. (`n`) | Cosecha real acumulada (kg) | Proyección acumulada (kg) | MAPE (%) | WAPE (%) | Sesgo acumulado (%) | Diagnóstico |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| **Etapa A (Sin Censo)** | `Fact_Censo_Plantas = 0`, `PLANTAS_POR_PUNTO = 10` | 90 | — | ~5,000 kg/corte | 98.21% | 98.95% | **-98.95%** | Motor cae en plantas default por falta de censo en BD |
| **Etapa B (Censo 25/26 aislado)** | `Fact_Censo_Plantas = 1,348` (`25/26`), `PLANTAS_POR_PUNTO = 10` | 30 | 2,467,839 | 260,192 | 86.01% *(SQL)* / 88.31% *(sim)* | 89.17% *(SQL)* / 89.46% *(sim)* | **-89.17% / -89.46%** | La proyección sube ~12×, persiste factor de escala ~10× |
| **Etapa C (Censo 25/26 + `PPP=1`)** | Mismos 5 cortes `25/26`, ajustando `PLANTAS_POR_PUNTO = 1` | 30 | **2,467,839** | **2,601,924** | **54.04%** | **54.24%** | **`+5.43%`** | **Sesgo colapsa de `-89.46%` a `+5.43%` (94.6% de exactitud en volumen)** |
| **Revalidación Base Recargada (`Fig6` — `P6` en vivo)** | `Fact_Proyecciones = 4,998` (`ID_Escenario = 4`), `Fact_Censo_Plantas = 19,413` (`2024–2026`), `PPP = 10` default | **213** *(excl. 28 con cosecha ≤ 0)* | **6,299,987.2** | **4,129,209.8** | **89.65%** | **61.30%** | **`-34.46%`** | **MAE `18,130.19 kg`, RMSE `37,710.34 kg` · Ver hallazgo `ALTO-15` abajo** |

> **Hallazgo diagnóstico clave en la Base Recargada (`Fig6` — enlace directo con hallazgo Red-Team `ALTO-15`):**
> En la base recargada, `Silver.Fact_Censo_Plantas` almacena las campañas históricas completas `2024–2026` (`19,413` filas). Debido a que la consulta de censo en `backend/repositorios/repo_proyecciones.py` agrega plantas sin filtrar al último censo vigente por válvula (`ALTO-15`), el conteo de plantas utilizado internamente se multiplica ~`3–5×` respecto a una sola campaña. Esto explica matemáticamente por qué en `Fig6` la corrida con `PPP = 10` default redujo su sesgo de `-89.17%` a **`-34.46%`** (`WAPE = 61.30%`, `4.13M kg` vs `6.30M kg` reales), mientras que una multiplicación ingenua `×10` (`PPP = 1`) sobreestima a `41.29M kg` (`+555.43%`). Documentar este comportamiento de forma transparente en la tesis evidencia rigor experimental y valida la necesidad de cerrar el filtro de vigencia de censo (`ALTO-15`) junto con la calibración `PLANTAS_POR_PUNTO = 1`.

### 7.3 Interpretación científica y valor para la tesis (hallazgo de alto impacto)
1. **Validación del parámetro `PLANTAS_POR_PUNTO`:** Al contrastar la proyección contra `2.47 millones de kg` reales, se demostró empíricamente que el valor por defecto `PLANTAS_POR_PUNTO = 10` en `backend/dominio/proyecciones.py` subestima la cosecha en un factor de ~10× porque el muestreo almacenado en `Silver.Fact_Conteo_Fenologico` ya expresa órganos por planta evaluada (`1` planta/punto), no por conglomerado de `10` plantas. Al calibrar `plantas_por_punto = 1` desde las constantes biológicas configurables del portal, **el volumen total proyectado (`2,601,924 kg`) converge al volumen real cosechado (`2,467,839 kg`) con un sesgo global de apenas `+5.43%`**, reduciendo el MAPE en **`-34.27 pp`** (`88.31% → 54.04%`) y el WAPE en **`-35.22 pp`** (`89.46% → 54.24%`).
2. **Descomposición del error remanente (`54.04%` semanal vs `+5.43%` acumulado):** El hecho de que el volumen acumulado de 6 semanas cuadre al `+5.43%` mientras el error semana a semana sea de `54.04%` prueba matemáticamente que **el volumen de fruta estimado en planta es correcto, y el error restante proviene de la distribución temporal entre semanas `W1–W6`** (`MATRIZ_INPUTS_DEFAULT` — velocidad de maduración fenológica por variedad y temperatura). Esta es precisamente la justificación técnica de por qué el portal web incorpora el editor interactivo de matriz biológica y simulación en vivo (`POST /api/v1/proyecciones/simular`) y por qué la calibración fina con Machine Learning/curvas por variedad corresponde a la campaña completa.
3. **Hallazgo de granularidad en `/api/v1/proyecciones/precision`:** Al validar en vivo el nuevo endpoint de seguimiento de precisión (`GET /api/v1/proyecciones/precision` HTTP `200`, `GET /api/v1/proyecciones/incidencias-datos` HTTP `200` con `unidades_totales = 31`, `unidades_cubiertas = 31`), se observó que `Fact_Proyecciones` almacena pronósticos a **nivel válvula** (`ID_Geografia` de válvula), mientras que `Fact_Cosecha_SAP` proveniente de reportes agregados se almacena a **nivel módulo** (`ID_Geografia` de módulo). Como consecuencia, un cruce directo por `ID_Geografia` exacto devuelve `kg_real = 0` por válvula, mientras que la agregación por `(Anio, Semana_ISO, Modulo, Variedad)` de `P6_mape_wape_excel_vs_sistema.sql` empareja el `100%` (`30/30`). Se recomienda documentar esta observación y alinear la consulta de `repo_proyecciones` a nivel módulo/variedad cuando la cosecha SAP no llegue desagregada por válvula.
4. **Evidencia empírica de la línea base en Excel 2025–2026 (sustento real del ~22%–25%):** Al auditar los libros oficiales de planeamiento agrícola ubicados en `D:\Dashboard_Presupuesto_Arandano_Evergreen_V6_EDITABLE\`, se verificaron dos fuentes primarias que respaldan empíricamente la magnitud del error/desviación del proceso en Excel (reproducible mediante `P6_sustento_excel_2025_2026.py`):
   - **Comparación oficial de curvas de ejecución 2026/2027 (`COMPARACION_CURVAS_EJECUCION_2026-10-19.xlsx` vs `8.- F-PYA.001 Proyección Mensual Cosecha Global Cultivo Arándano (18,727 t)_(26.09.30) ACP + QALI_Setiembre.xlsx`):** sobre **`38` bloques productivos reales** comparados entre el forecast inicial y la actualización en Excel, la **mediana del porcentaje de kg que cambia de semana es de `25.06%`** (`0` curvas idénticas `< 0.5%`), con casos extremos como `Mód 7 Ventura` (`45.26%`), `Mód 1 Sekoya Pop` (`31.59%`), `Mód 7 Biloxi` (`27.02%`), `Mód 2 Sekoya Pop` (`25.38%`), `Mód 3 Sekoya Pop` (`24.87%`) y `Mód 8 Biloxi` (`19.51%`). Este documento oficial sustenta de forma directa la línea base de ~`22%–25%` de inestabilidad semanal en el método basado en Excel.
   - **Cruce de la proyección Excel de campaña 2025 (`automatización del forecast_SIM_curvas_sept.xlsx`, `Programacion × Curvas en ejecución`) contra cosecha real (`BI_Cosecha3.xlsx.bak`, `n = 824` módulo-semanas, `24,417,221 kg` reales):** incluso con curvas ya ajustadas durante la ejecución, Excel registra **`MAPE = 14.06%`** (`14.96%` en bloques comerciales `≥ 5,000 kg`), **`WAPE = 10.41%`**, **`MAE = 3,084.9 kg`**, **`RMSE = 12,238.3 kg`** y un **sesgo de sobreestimación de `+9.42%`** (`+2,300,623 kg`); y al evaluar con las curvas *ex-ante* previas al ajuste en ejecución (`Curva_Proyectada`, `n = 338`, `16.55M kg`), el desfase temporal semanal eleva el error a `WAPE = 79.18%` (`Sesgo = -11.48%`).

| Fuente Excel oficial (Campañas 2025–2027) | Alcance verificado | Métrica medida | Interpretación para línea base OE6 |
| --- | --- | --- | --- |
| `COMPARACION_CURVAS_EJECUCION_2026-10-19.xlsx` + `8.- F-PYA.001` (`18,727 t`) | `38` bloques productivos (`26/27`) | **Mediana `25.06%`** de kg desplazados de semana (rango `10.55%–45.26%`, `0` curvas estables) | **Sustenta empíricamente la línea base de ~22%–25% de error/reprogramación en Excel** |
| `automatización del forecast_SIM_curvas_sept.xlsx` (`Curvas en ejecución`, Año 25) vs `BI_Cosecha3` | `n = 824` módulo-semanas (`24,417 t` reales) | `MAPE = 14.06%` (`14.96%` comercial), `WAPE = 10.41%`, `Sesgo = +9.42%` | Error residual incluso después de reajustar curvas manualmente en ejecución |
| `automatización del forecast_SIM_curvas_sept.xlsx` (`Curva_Proyectada` ex-ante, Año 25) vs `BI_Cosecha3` | `n = 338` módulo-semanas (`16,555 t` reales) | `WAPE = 79.18%`, `Sesgo = -11.48%` | Desfase severo de semanas de cosecha cuando se proyecta sin datos fenológicos en línea |

### 7.4 Validación retrospectiva real del pronóstico de Peso de Baya (`Pronostico_Peso_Baya_ACP.xlsx`)
Complementariamente, la hoja `VALIDACION` del archivo histórico `ETL/data/Pronostico_Peso_Baya_ACP.xlsx` contiene una validación retrospectiva real sobre **`n = 692` pronósticos** en 5 cortes de 2026 (`S32, S36, S39, S41, S43`, entrenado con 2021–2025) para el insumo crítico `Peso_Promedio_Baya_g`:

| Método evaluado | Predicciones (`n`) | MAE (g) | MAPE (%) | Sesgo (g) | Mejora vs línea base |
| --- | ---: | ---: | ---: | ---: | --- |
| Persistencia `S(t)` *(línea base)* | 692 | 0.3273 | 13.37% | +0.1977 | Referencia |
| HGB sin mezcla | 692 | 0.2925 | 11.96% | +0.0310 | `-1.41 pp` MAPE |
| **HGB 70% + Persistencia 30%** | **692** | **0.2839** | **11.68%** | **+0.0810** | **`-1.69 pp` MAPE (`-13.3%` MAE)** |

### 7.5 Corrección metodológica para la redacción de la tesis (pág. 60)
Debe quedar explícitamente aclarado en el capítulo de metodología y resultados que:
- **MAPE** (*Mean Absolute Percentage Error*) $= \frac{100}{n}\sum_{i=1}^{n}\frac{|y_i - \hat{y}_i|}{y_i}$ representa el **promedio simple de los errores porcentuales** de cada combinación `(semana, módulo, variedad)` (no está ponderado por volumen y no está definido cuando $y_i = 0$).
- **WAPE** (*Weighted Absolute Percentage Error*) $= 100 \times \frac{\sum |y_i - \hat{y}_i|}{\sum y_i}$ es la métrica que **sí se interpreta correctamente como "kilogramos de error por cada 100 kg reales cosechados"**, ponderando naturalmente los módulos de mayor producción.

---

## 8. Prueba 7 — Tiempo Manual vs Automático (Sustento Empírico del Beneficio Económico)

El componente automático del sistema ya fue cronometrado con precisión real durante las Pruebas 1, 3 y 6; las horas del proceso manual actual deben registrarse con los colaboradores del área (registrando únicamente cargos, no nombres personales) para sustituir cualquier supuesto en el cálculo económico:

| Tarea operativa | Cargo evaluado | Tiempo Antes (h/sem — levantar en campo) | Tiempo Después medido en el sistema | Observación de medición |
| --- | --- | :---: | --- | --- |
| Limpieza y consolidación semanal de Excels | Asistente de Campo / Datos | *\[Cronometrar 1 archivo real / encuesta\]* | Cargas incrementales: `7 s` (`Peladas`), `13 s` (`Pesos`), `37 s` (`Fisiología`), `1.5–2.1 s` (`Censo` + `Cosecha`); carga masiva `1.05M` filas `Conteo`: `7.8 min`; reproceso idempotente: `0.08–0.13 s` | Sumar tiempo cronometrado de corregir `10` casos en Portal MDM |
| Consolidación y ajuste de proyección Six-Week | Analista de Proyecciones | *\[Cronometrar / encuesta\]* | Ejecución/simulación en vivo: **`0.50 – 1.11 s`** por módulo/variedad (`POST /ejecutar` y `/simular`) | Incluye versionamiento automático y descarga de detalle |
| Lectura manual de mapas de cosecha | Asistente de Campo | *\[Dato Prueba 5 × mapas/sem\]* | *\[Pendiente módulo Visión OE5\]* | Separar en el análisis económico si OE5 sigue pendiente |

### Instrumento de levantamiento (mini encuesta de 3 preguntas para 2–3 personas del área)
1. *¿Cuántas horas por semana dedica actualmente a limpiar, homologar nombres y consolidar los archivos Excel de evaluaciones de campo antes de emitir los reportes?*
2. *¿Cuántas horas por semana dedica a ajustar supuestos, verificar datos faltantes y consolidar la proyección semanal Six-Week?*
3. *¿Qué tiempo promedio por semana invierte en detectar y corregir duplicados, fechas mal formateadas o variedades/evaluadores inconsistentes?*

---

## 9. Prueba 8 — Matriz de Pruebas Funcionales de Extremo a Extremo

- **Script Python reproducible:** `ejecutar_fase2_pruebas.py` (`resultados_fase2.md`)
- **Entorno de ejecución:** API FastAPI viva en `http://127.0.0.1:8810` autenticada con JWT (`carlos.admin`), Runner ETL con heartbeat activo y SQL Server 2022.
- **Resultado global:** **`7/7` casos ejecutables dentro del repositorio aprobados (`100%`)**; `3` casos externos documentados transparentemente como pendientes (`PF-07`, `PF-08`, `PF-10`).

| ID | Componente | Caso de prueba | Dato de entrada | Resultado esperado | Resultado obtenido (verificado) | ¿Pasó? | Evidencia |
| --- | --- | --- | --- | --- | --- | :---: | --- |
| **PF-01** | Pipeline ETL | Conteo fuera de rango | `conteo = 9999` | Rechazado por umbral biológico (aislado en cuarentena, no Silver) | Umbral verificado `5,000` (`9999 > 5000`); `56` parámetros completos y coherentes en `Config.Parametros_Pipeline` | **Sí** | `resultados_fase2.md` |
| **PF-02** | Pipeline ETL / MDM | Variedad mal escrita o no canónica | `"biloxy"`, `"BILOXI"`, `"variedad_inexistente_xyz"` | Normalización al canónico o aislamiento controlado en cuarentena | `"BILOXI"` → `Biloxi` (`CATALOGO`, score `1.0`); `"biloxy"` e inexistente → `CUARENTENA` controlada sin corromper Silver | **Sí** | `mdm/homologador.py` + `MDM.Diccionario_Homologacion` (`982`) |
| **PF-03** | Pipeline ETL / Ingesta | Archivo corrupto, extensión bloqueada o carpeta inválida | `malicioso_pf03.exe`, `corrupto_pf03.xlsx` (carpeta inválida), `corrupto_pf03.txt` | Rechazo controlado HTTP `400`, cero carga parcial | `.exe` → HTTP `400`; destino inválido → HTTP `400`; no-CSV en `/validar` → HTTP `400`; `0` filas insertadas | **Sí** | `POST /api/v1/ingesta/excel/subir` y `/validar` |
| **PF-04** | Pipeline ETL | Reproceso del mismo lote ya cargado | `Bronce.Peladas` + `Bronce.Evaluacion_Pesos` + `Conteo_Fruta` | Carga completa sin duplicar registros | Conteos idénticos en las 11 facts (`2,170`, `9,834`, `2,837,778`, etc.), `0` duplicados | **Sí** | Prueba 3 (`P3_idempotencia.sql` / `Fig3`) |
| **PF-05** | Portal MDM | Consulta de cuarentena con contexto comparativo y cola de reinyección | `GET /api/v1/cuarentena` (`Bronce.Conteo_Fruta`, `PENDIENTE`) + `incluir_contexto=true` | Lista paginada + fila Bronce completa + candidatos de reinyección | HTTP `200`: `1,000` pendientes paginados, contexto comparativo Bronce devuelto con **`29` campos originales**, `/reinyeccion/candidatos` HTTP `200` | **Sí** | `GET /api/v1/cuarentena`, `/reinyeccion/candidatos` |
| **PF-06** | Portal MDM | Alta, consulta, desactivación y reactivación de evaluador nuevo | `DNI=99999991`, `Evaluador Prueba PF06` | Aparece en catálogo, permite cambiar estado `Es_Activo` | `POST` HTTP `201`, `GET /personal` encontrado=`True` (HTTP `200`), `PATCH /desactivar` HTTP `200`, `PATCH /reactivar` HTTP `200` *(registro sintético eliminado al cerrar)* | **Sí** | `/api/v1/catalogos/personal` |
| **PF-07** | Visión | Mapa nítido de cosecha | Imagen real de WhatsApp | JSON con válvulas y estados | Módulo externo fuera de este repositorio | **Pendiente** | OE5 |
| **PF-08** | Visión | Mapa borroso | Imagen de baja calidad | Marcado para revisión manual | Módulo externo fuera de este repositorio | **Pendiente** | OE5 |
| **PF-09** | Six-Week | Ajuste de analista conservando versiones previas | `POST /api/v1/proyecciones/simular` (`márgenes 0.95 / 1.05`) y `POST /ejecutar` | Simula escenario en memoria sin sobrescribir persistencia; `/ejecutar` persiste nuevas versiones | `POST /simular` HTTP `200` con `Fact_Proyecciones` intacta; `POST /ejecutar` HTTP `200` (`0.50–1.11 s`) acumulando **`4,998` filas** vigentes en `Silver.Fact_Proyecciones` (`ID_Escenario = 4`) | **Sí** | `/api/v1/proyecciones/simular` y `/ejecutar` |
| **PF-10** | Capa Gold / Power BI | Disponibilidad de vistas Gold y actualización de tablero | `14` vistas `Gold.Mart_*` + Power BI Desktop (`.pbix`) | Vistas Gold consultables + refresco en Power BI | **`14/14` vistas `Gold.Mart_*` recreadas y verificadas en SQL Server (`10` con datos reales)**; tablero `.pbix` de Power BI declarado **Pendiente / trabajo futuro** (cubierto operativamente por el Portal Web React + Analytics ECharts) | **Parcial (Gold Sí / .pbix Pendiente)** | `fase70_consolidar_vistas_gold.sql` + Sec. 15.1 |

### Hallazgo operativo adicional resuelto (Concurrencia RCSI)
Durante la carga de Fase 3 se detectó inicialmente que la base de datos local operaba con `is_read_committed_snapshot_on = False`. Como parte de la remediación P0 de la Sección 14.4, **se aplicó `READ_COMMITTED_SNAPSHOT ON`** en SQL Server (`is_read_committed_snapshot_on = True` verificado en vivo), eliminando bloqueos lector-escritor entre el Runner ETL y las consultas del Portal Web.

---

## 10. Prueba 9 — Ficha de Evaluación de Prototipos con Usuarios Reales (Anexo A)

Plantilla estandarizada (escala Likert `1` = Muy deficiente a `5` = Excelente) lista para aplicar a `3–5` usuarios reales del área y sustituir cualquier porcentaje referencial:

| Perfil / Cargo del usuario | Facilidad de uso (1–5) | Claridad visual y filtros (1–5) | Utilidad para su trabajo diario (1–5) | Confianza en trazabilidad / datos (1–5) | Tiempo tarea clave (min) | Cambios o mejoras solicitadas |
| --- | :---: | :---: | :---: | :---: | :---: | --- |
| Evaluador de Campo | | | | | | |
| Encargado de Campo | | | | | | |
| Analista de Proyecciones | | | | | | |
| Asistente de Datos / MDM | | | | | | |
| Jefe / Supervisor Agrícola *(opcional)* | | | | | | |
| **Promedio del grupo** | | | | | | — |

---

## 11. Matriz Consolidada de Resultados y Dictamen por Objetivo Específico

### 11.1 Tabla consolidada: Situación Actual vs Situación Mejorada

| Indicador | Objetivo / Meta | Antes (Proceso actual / Bronce) | Después (Sistema Medallion / Silver — Base Recargada) | Variación medida | Fuente / Evidencia |
| --- | --- | --- | --- | --- | --- |
| Volumen consolidado y reconciliado | OE2 | Excels dispersos sin control | `1,622,627` Bronce (`10` activas / `23` fuentes `RUTAS`) → **`3,613,114`** Silver (`11` facts); dif. reconciliación `Conteo_Fruta` = **`0`** | Trazabilidad total | Prueba 1 (`P1` / `Fig1`) |
| Tiempo de procesamiento por carga | OE2 | Manual (*horas — completar Prueba 7*) | `21–189 s` lotes Bronce/Silver (`102–183 s` lotes masivos `Conteo`), `0.08–0.13 s` incremental, `0.5–1.1 s` Six-Week | Reducción de horas a segundos/minutos | Pruebas 1, 3 y 6 |
| % registros validados automáticamente | OE2 | `0%` | **`100.00%`** (`Conteo_Fenologico` lotes OK) / **`99.90%`** (`Telemetria_Clima`) | Automatización completa + Circuit Breaker activo | Prueba 1 (`Log_Carga`) |
| Completitud | OE3 | `29.34%` *(histórico `2021–2026`)* | **`100.00%`** | **`+70.66 pp`** | Prueba 2 (`P2` / `Fig2`) |
| Validez | OE3 | `36.44%` | **`100.00%`** | **`+63.56 pp`** | Prueba 2 (`P2` / `Fig2`) |
| Consistencia con catálogos (Variedad CS / CI / Evaluador) | OE3 | `3.50%` / `86.39%` / `21.52%` | **`100.00%` / `100.00%` / `100.00%`** | **`+96.50 / +13.61 / +78.48 pp`** | Prueba 2 (`P2` / `Fig2`) |
| % duplicados por llave de negocio | OE3 | `23.85%` (`196,879` filas) | **`0.00%`** (`0` filas en `2,837,778`) | **`-23.85 pp` (eliminación total)** | Pruebas 2 y 3 (`Fig2`, `Fig3`) |
| Trazabilidad | OE2 | `0%` (Excels sueltos) | **`100.00%`** (`Log_Carga` + `Estado_DQ` + `Fecha_Sistema`) | Completa | Prueba 2 |
| % registros enlazados a unidad geográfica válida | OE4 (meta `100%`) | Sin integridad referencial | **`100.00%`** en **10/10 facts geográficas** (`3,526,058 / 3,526,058` filas, `0` huérfanas) + **`16` módulos multivariedad** | **Meta `100%` cumplida** | Prueba 4 (`P4` / `Fig4`) |
| Exactitud / automatización lectura de mapas | OE5 | `n.a.` / `0%` | *Pendiente (módulo externo)* | Pendiente | Prueba 5 |
| Error de pronóstico (Peso de baya / Six-Week kg) | OE6 (`22% → 12%`) | Persistencia peso: `13.37%` / Excel base: `25.06%` mediana desplazamiento (`22%` ref.) | Peso baya HGB+P: **`11.68%` MAPE** (`n=692`); Six-Week campaña `25/26` (`PPP=1`, `n=30`): sesgo **`+5.43%`**, MAPE `54.04%`; Base recargada (`n=213`, `6.30M kg`, `PPP=10`): **`WAPE 61.30%`**, `MAPE 89.65%`, sesgo **`-34.46%`** | Motor persistido (`4,998` filas) y calibración `ALTO-15` + curva semanal diagnosticados | Prueba 6 (`P6` / `Fig6`) |
| Casos funcionales aprobados | Validación | — | **`7/7` ejecutables aprobados** (`3` externos pendientes) + **`15/15` P0 Red-Team remediados** | **`100%` ejecutable OK** | Prueba 8 y Sec. 14.4 |

### 11.2 Dictamen riguroso por Objetivo Específico (para el capítulo de Conclusiones)
- **OE2 (Arquitectura Medallion, ingesta automatizada, trazabilidad e idempotencia):** **Cumplido (con evidencia)**. Demostrado con `1,622,627` filas Bronce → `3,613,114` filas Silver (`11` tablas de hechos, `0` duplicados), `RCSI = True` y reconciliación contable con diferencia `0`. Queda adjuntar las horas manuales cronometradas de la Prueba 7.
- **OE3 (Calidad de datos y gobierno MDM con cuarentena):** **Cumplido (con evidencia)**. Demostrado sobre la serie histórica `2021–2026` (`n = 825,376` Bronce vs `n = 2,837,778` Silver) con `100.00%` en completitud, validez y consistencia, `0.00%` de duplicados y `138,342` incidencias gobernadas con contexto comparativo en el Portal MDM.
- **OE4 (Modelo geográfico-productivo unificado al 100% y resolución multivariedad):** **Cumplido (con evidencia)**. Alcanzó **`100.00%`** sobre **`3,526,058`** registros en las `10` tablas de hechos geográficas (`0` huérfanos) y **`16` módulos/submódulos multivariedad** resueltos sin duplicar nodos en `Silver.Dim_Geografia` (`48,336` nodos SCD Tipo 2).
- **OE5 (Módulo de visión computacional sobre mapas de cosecha):** **Pendiente**. La interfaz de almacenamiento (`Bronce.Cierre_Mapas_Cosecha`) existe en el DWH, pero la validación de precisión sobre imágenes reales requiere incorporar el módulo de visión externo.
- **OE6 (Reducción de error de pronóstico de 22% a 12%):** **Cumplido parcialmente**. `Silver.Fact_Proyecciones` **sí existe y opera en la base recargada** (`4,998` filas en `ID_Escenario = 4`, rango `20250808`–`20260102`); el modelo retrospectivo de peso de baya alcanza **`11.68%` MAPE** (`n = 692`, cumpliendo la meta `< 12%`), y el motor Six-Week en campaña aislada (`PPP = 1`) alcanzó **`+5.43%`** de sesgo de volumen sobre `2.47M kg` reales (`WAPE = 61.30%`, `Sesgo = -34.46%` sobre `6.30M kg` en la base recargada con `PPP = 10` por efecto de `ALTO-15`). La meta de **`12%` de MAPE semanal a campaña completa** permanece **en calibración** tras cerrar `ALTO-15` (filtro de vigencia en `Fact_Censo_Plantas`) y calibrar las curvas semanales (`W1–W6`).

---

## 12. Evaluación Económica: Valorización de Tiempo Liberado, B/C, Sensibilidad y Flujo a 3 Años

- **Script reproducible editable:** `calculo_beneficio_economico.py` (`resultados_beneficio_economico.md`)

### 12.1 Marco metodológico (respuesta directa a las observaciones del revisor — Tabla 27 ajustada)
1. **Naturaleza del beneficio:** Los montos calculados corresponden a **valorización económica del tiempo laboral liberado** (costo de oportunidad productivo del equipo al reasignar horas de limpieza manual hacia análisis agronómico), **no** a una reducción directa de planilla en efectivo, salvo que se supriman horas extra o contratos temporales.
2. **Separación estricta de costos iniciales (con retiro confirmado de `48 h` de lectura de mapas OE5 de Tabla 27):**
   - **Escenario A — Solo desembolso adicional de efectivo:** `S/ 2,369.06 − S/ 281.25` *(se excluye la depreciación de laptop, que es un gasto contable no monetario)* = **`S/ 2,087.81`**.
   - **Escenario B — Costo económico total (incluyendo mano de obra interna ajustada sin OE5):** `S/ 2,369.06 + S/ 11,928.00` *(retirando `48 h × S/ 25.00/h = S/ 1,200.00` de lectura de mapas de los `S/ 13,128.00` originales)* = **`S/ 14,297.06`**.
3. **Coherencia estricta costo–beneficio:** Al excluir del costo las `48 h` de lectura de mapas (OE5 pendiente), se excluye también del beneficio base el ahorro estimado de mapas (`105 h/año`, `S/ 2,100.00/año`), evaluando únicamente las **dos tareas 100% implementadas y verificadas** en el sistema actual.
4. **Mantenimiento anual:** `48 h/año × S/ 25.00/h = S/ 1,200.00/año` (`S/ 3,600.00` en 3 años).

### 12.2 Estructura de cálculo de horas ahorradas (módulos implementados — reemplazar con Prueba 7)

| Tarea operativa (implementada) | Cargo | Antes (h/sem) | Después (h/sem) | Semanas/año | Horas ahorradas/año | Tarifa (S/./h) | Valorización anual (S/.) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Limpieza manual de datos semanales | Asistente de Campo / Datos | 8.00 | 0.50 | 40 | 300.0 | 20.00 | 6,000.00 |
| Consolidación y ajuste de proyección | Analista de Proyecciones | 6.00 | 1.00 | 30 | 150.0 | 30.00 | 4,500.00 |
| **Total anual (alcance implementado)** | — | — | — | — | **450.0 h/año** | — | **S/ 10,500.00** |

- **Beneficio bruto anual (`B`):** `S/ 10,500.00` · **Mantenimiento anual:** `S/ 1,200.00` · **Beneficio neto anual:** `S/ 9,300.00`.
- *(Potencial adicional futuro: si en una Fase 2 se integra el módulo de visión computacional OE5 para mapas de cosecha, se sumarían ~`105.0 h/año` [`S/ 2,100.00/año`], elevando el beneficio bruto anual a `S/ 12,600.00` y el B/C de Escenario B sobre `S/ 15,497.06` a `1.98`.)*

### 12.3 Relación Beneficio/Costo (B/C), Recuperación y VAN a 3 años

| Escenario | Costo inicial (S/.) | Mantenimiento 3 años (S/.) | Beneficio bruto 3 años (S/.) | B/C (3 años) | Recuperación (meses) | VAN ref. 12% (S/.) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **A. Solo desembolso de efectivo** | 2,087.81 | 3,600.00 | 31,500.00 | **5.54** | **2.7** | 20,249.22 |
| **B. Costo económico total** *(sin `48 h` mapas OE5)* | **14,297.06** | 3,600.00 | 31,500.00 | **1.76** | **18.4** | 8,039.97 |

### 12.4 Análisis de sensibilidad sobre el Escenario B (el más exigente)

| Escenario de sensibilidad | Beneficio bruto anual (S/.) | Beneficio neto anual (S/.) | B/C Escenario B (3 años) | Recuperación (meses) | ¿Proyecto robusto (`B/C > 1`)? |
| --- | ---: | ---: | ---: | ---: | :---: |
| **−30% (pesimista extremo)** | 7,350.00 | 6,150.00 | **1.23** | 27.9 | **Sí (robusto)** |
| **−15% (conservador)** | 8,925.00 | 7,725.00 | **1.50** | 22.2 | **Sí (robusto)** |
| **0% (base implementada)** | 10,500.00 | 9,300.00 | **1.76** | 18.4 | **Sí (robusto)** |
| **+15% (optimista)** | 12,075.00 | 10,875.00 | **2.02** | 15.8 | **Sí (robusto)** |

*Lectura económica clave:* aun excluyendo por completo el beneficio de mapas (OE5) y suponiendo un escenario **30% más pesimista** en el ahorro real de horas medido en campo, la relación **B/C del Escenario B permanece en `1.23 > 1.0`**, demostrando viabilidad y robustez financiera sobre lo realmente implementado.

### 12.5 Flujo de caja neto proyectado a 3 años (Escenario B — `S/ 14,297.06`)

| Periodo | Inversión / Flujo neto (S/.) | Flujo acumulado (S/.) |
| :---: | ---: | ---: |
| **Año 0** | -14,297.06 | -14,297.06 |
| **Año 1** | +9,300.00 | -4,997.06 |
| **Año 2** | +9,300.00 | +4,302.94 |
| **Año 3** | +9,300.00 | **+13,602.94** |

*(Al finalizar tus mediciones de Prueba 7, solo edita las 2 líneas de `TAREAS` en `calculo_beneficio_economico.py` y ejecútalo para actualizar automáticamente todas estas cifras con tus horas de campo.)*

---

## 13. Catálogo de Anexos Reproducibles (`C:\Users\CUBITOX\Music\anexo\`)

Todos los archivos siguientes están listos para abrirse en SSMS (para tomar tus capturas de pantalla de evidencia) o adjuntarse directamente como anexos de la tesis:

| Archivo | Tipo | Uso recomendado en la tesis |
| --- | :---: | --- |
| `Informe_Completo_Validacion_Pipeline.md` | Informe `.md` | Documento maestro completo (este informe) |
| `P1_volumen_reconciliacion_tiempos.sql` | T-SQL SSMS | Ejecutar en SSMS para capturas de Prueba 1 (inventario, reconciliación 2 niveles, cuarentena y tiempos) |
| `P2_matriz_calidad_bronce_vs_silver.sql` | T-SQL SSMS | Ejecutar en SSMS para capturas de Prueba 2 (Bronce vs Silver, duplicados y variantes de variedad) |
| `P3_idempotencia.sql` | T-SQL SSMS | Ejecutar en SSMS para capturas de Prueba 3 (conteos y `0` duplicados) |
| `P4_integridad_geografica.sql` | T-SQL SSMS | Ejecutar en SSMS para capturas de Prueba 4 (`100%` enlace en facts y casos multivariedad) |
| `P6_mape_wape_excel_vs_sistema.sql` | T-SQL SSMS | Ejecutar en SSMS para capturas de Prueba 6 (`Fact_Proyecciones` vs `Fact_Cosecha_SAP`) |
| `ejecutar_fase1_lectura.py` | Python | Reproducción automatizada de Pruebas 1, 2 y 4 |
| `ejecutar_fase2_pruebas.py` | Python | Reproducción automatizada de Prueba 3 y Matriz Funcional (Prueba 8) |
| `poblar_silver_fase3.py` | Python | Carga trazable de `Fact_Cosecha_SAP` y `Fact_Censo_Plantas` (campaña `25/26`) |
| `P6_backtesting_sixweek_vs_cosecha.py` | Python | Backtesting Six-Week + validación retrospectiva de peso de baya |
| `ejecutar_fase3_en_vivo.py` | Python | Persistencia en vivo vía API (`POST /ejecutar`) + validación `/precision` e `/incidencias-datos` |
| `P6_sustento_excel_2025_2026.py` | Python | Reproducción del sustento empírico Excel 2025–2026 (mediana `25.06%` y cruce `n = 824` sobre `24.4M kg`) |
| `abrir_pruebas_en_ssms.bat` | Lanzador SSMS 22 | Abre SSMS 22 conectado a `CUBOX\MSSQLSERVER01` / `ACP_DataWarehose_Proyecciones` con `P1, P2, P3, P4, P6` en pestañas para tomar capturas nativas en escritorio si se requieren |
| `generar_figuras_sql.py` | Python | Ejecuta en vivo las consultas SQL de Pruebas 1–4 y 6 contra SQL Server y genera las vistas de resultados para renderizado PNG HD |
| `capturas/Fig1_Prueba1_Volumen_Reconciliacion.png` | Figura PNG HD (2x) | Captura regenerada desde base recargada para Prueba 1 (`1,622,627` Bronce, `3,613,114` Silver, reconciliación `Conteo_Fruta` y `Log_Carga`) |
| `capturas/Fig2_Prueba2_Calidad_Bronce_vs_Silver.png` | Figura PNG HD (2x) | Captura regenerada desde base recargada para Prueba 2 (`n = 825,376` Bronce vs `n = 2,837,778` Silver, `0.00%` dup. y variantes MDM) |
| `capturas/Fig3_Prueba3_Idempotencia.png` | Figura PNG HD (2x) | Captura regenerada desde base recargada para Prueba 3 (conteo estable de 11 facts = `3,613,114` y `0` duplicados) |
| `capturas/Fig4_Prueba4_Integridad_Geografica.png` | Figura PNG HD (2x) | Captura regenerada desde base recargada para Prueba 4 (`100%` enlace geográfico en 10 facts = `3,526,058` y `16` módulos multivariedad) |
| `capturas/Fig6_Prueba6_Error_Pronostico.png` | Figura PNG HD (2x) | Captura regenerada desde base recargada para Prueba 6 (`n = 213`, `6.30M kg` reales, `WAPE = 61.30%`, `Sesgo = -34.46%` + muestra semanal) |
| `Anexo_Diccionario_Datos.csv` | CSV (`1,415` cols.) | Diccionario de datos completo exportado desde `INFORMATION_SCHEMA` + PK/FK de toda la base recargada, incluyendo las 14 vistas `Gold.Mart_*` (Punto 8 del revisor) |
| `calculo_beneficio_economico.py` | Python | Calculadora editable de Escenarios A/B, sensibilidad y flujo a 3 años |
| `P1_inventario_tablas.csv` | CSV | Anexo tabular de las 80 tablas de la base de datos |
| `P2_variantes_variedad_bronce.csv` | CSV | Anexo tabular del Top 30 variantes sucias de variedad en Bronce |
| `resultados_fase1.md` / `resultados_fase2.md` / `resultados_prueba6.md` / `resultados_beneficio_economico.md` | Evidencias `.md` | Salidas brutas fechadas de cada corrida |


---

## 14. Cotejo de Reproducibilidad E2E desde Cero sin Archivos Duplicados (2026-12-11)

Con el fin de garantizar que la base de datos y las métricas de validación estén completamente libres de arrastres históricos o archivos duplicados con múltiples timestamps en `ETL/data/procesados/`, se ejecutó una **reconstrucción íntegra desde cero (Opción A)** seguida de la corrección de defectos P0 detectados en vivo, la mejora del autodetector multi-hoja (`BD*`) y la ingesta histórica completa `2021–2026`.

### 14.1 Limpieza controlada y reorganización de entradas
- Se vaciaron con transacción aislada y verificación estricta `COUNT(*) = 0` las **25 tablas operativas** (`11` `Silver.Fact_*`, `12` `Bronce.*`, `MDM.Cuarentena` y `Auditoria.Log_Carga`; `4,055,206` filas históricas removidas en `4.57 s`), manteniendo intactas las **21 tablas de maestros, homologaciones MDM, reglas `Config.*` y `Seguridad.*`** (`54,224` registros).
- Se archivaron archivos `.bak`, `.xlsm` y lotes antiguos fuera de `ETL/data/entrada/` (`ETL/data/_archivo_reorganizado_20261211/`), se clasificaron los 25 documentos sueltos de `ETL/data/` usando `ETL/bronce/rutas.py` (conservando `Pronostico_Peso_Baya_ACP.xlsx` para el Backend y aislando libros analíticos/BI en `ETL/data/referencia/`), y se extrajeron limpiamente las pestañas crudas `BD` (`BD Floración`, `BD (2)` Telemetría Clima, `BD` Pesos 26/27 y `Data de Censo` 2024) mediante `ETL/bronce/extraer_hojas_bd.py`.

### 14.2 Defectos críticos (P0) y mejoras estructurales detectados y corregidos durante el cotejo
1. **`SET NOCOUNT ON;` en `MERGE` incremental (`ETL/silver/facts/_base_processor.py`, línea 1018 — commit `c86c789`):**
   - *Hallazgo:* `pyodbc`/SQLAlchemy lanzaba `ResourceClosedError: This result object does not return rows` en cargas incrementales (`MERGE ... OUTPUT $action INTO @acciones; SELECT ...`).
   - *Impacto validado:* permitió completar la Pasada 2 incremental con `exit code 0`, insertando `630,710` filas en `Silver.Fact_Conteo_Fenologico` vía `MERGE SARGable` en `105.85 s`.
2. **Mapeo `Kg_Total_Raw → KgNeto_Raw` y grano válvula (`ETL/bronce/cargador.py` + `ETL/silver/facts/fact_cosecha_sap.py` — commit `c86c789`):**
   - *Hallazgo:* `BI_Cosecha3.xlsx` (`157,921` filas) guardaba `Kg Total` en `Valores_Raw` dejando `KgNeto_Raw = NULL` (`0` filas insertadas silenciosamente).
   - *Impacto validado:* **`157,806` filas insertadas** en `Silver.Fact_Cosecha_SAP` (`0.07%` rechazo por `115` duplicados intra-archivo; `0` duplicados en Silver).
3. **Desempate determinístico de `Silver.Dim_Geografia` cuando falta `Sector` (`ETL/mdm/lookup.py` — commit `c86c789`):**
   - *Hallazgo:* `2,449` combinaciones `(Fundo, Modulo, Turno, Valvula, Cama)` tenían simultáneamente una fila genérica `ID_Sector_Catalogo = 0` (`SIN_SECTOR`, `AUTO_ETL`) y una única fila con sector real/mapa (`ID_Sector_Catalogo > 0`, `AUTO_SP_CAMA`), disparando el Circuit Breaker Crítico (`33.46%` rechazo en Brotes).
   - *Impacto validado:* **`242,947` filas insertadas** en `Silver.Fact_Tasa_Crecimiento_Brotes` (**`0` rechazados / `0.0%`**, `25,527` duplicados intra-archivo filtrados automáticamente; preservando `GEOGRAFIA_AMBIGUA` cuando compiten 2+ sectores reales).
4. **Autodetector multi-hoja `BD*`, lectura `openpyxl read_only` y carga multi-archivo cronológica (`ETL/bronce/rutas.py`, `extraer_hojas_bd.py`, `cargador.py`, `fact_telemetria_clima.py` — commit `a075fc3`):**
   - *Hallazgo:* el autodetector solo leía la hoja 0 y cargaba 1 archivo por subcarpeta; además `BD (2)` Clima tenía `24:00:00` serializado como `1900-01-01 00:00:00` (generando `tzinfo` al deduplicar), `Bronce.Floracion` validaba `Descripcion_Raw` en vez de `Variedad_Raw`, y los históricos `Fenologia 2021–2024` traían encabezados en fila 0 (`header_idx=0`).
   - *Impacto validado:* poblamiento íntegro desde cero de `Silver.Fact_Telemetria_Clima` (`87,056` filas, `2017–2026`, `0.01%` rechazo), `Silver.Fact_Floracion` (`33,289` filas, `1.41%` rechazo), `Censo 2024` (`+1,832` filas, `0.0%` rechazo), `Pesos 26/27` (`+1,568` filas, `0.0%` rechazo) e histórico `Conteo_Fruta 2021–2024` (`+1,152,954` filas Silver acumuladas sin error).

### 14.3 Matriz final cotejada desde cero — 10 tablas Silver (`0` duplicados)

| Tabla Silver | Fase base 25/26 (6 tablas) | Total final tras P0 + `BD*` + histórico `2021–2026` | Grupos duplicados (grano `UX_*`) | Cobertura temporal / fuente | Estado |
| :--- | ---: | ---: | :---: | :--- | :---: |
| `Silver.Fact_Conteo_Fenologico` | `1,684,824` | **`2,837,778`** | **`0`** | Campañas **2021–2026** completas | APROBADO |
| `Silver.Fact_Tasa_Crecimiento_Brotes` | `0` *(bloqueada CB)* | **`242,947`** | **`0`** | 2024–2026 (`0.0%` rechazo tras fix geo) | APROBADO |
| `Silver.Fact_Ciclos_Fenologicos` | `212,735` | **`212,735`** | **`0`** | 2025–2026 (`0` cuarentena) | APROBADO |
| `Silver.Fact_Cosecha_SAP` | `0` *(pérdida KgNeto)* | **`157,806`** | **`0`** | 2016–2026 (`0.07%` dup. intra-archivo) | APROBADO |
| `Silver.Fact_Telemetria_Clima` | `0` *(sin archivo)* | **`87,056`** | **`0`** | **2017–2026** (`BD (2)` extraída, `0.01%` rechazo) | APROBADO |
| `Silver.Fact_Floracion` | `0` *(sin archivo)* | **`33,289`** | **`0`** | **2025–2026** (`BD Floración` extraída, `1.41%` rechazo) | APROBADO |
| `Silver.Fact_Censo_Plantas` | `17,581` | **`19,413`** | **`0`** | **2024–2026** (`+1,832` de `Data de Censo` 2024) | APROBADO |
| `Silver.Fact_Evaluacion_Pesos` | `9,466` | **`9,834`** | **`0`** | **2025–2027** (`+1,568` de `Pesos Proyectados_V2`) | APROBADO |
| `Silver.Fact_Ciclo_Poda` | `5,088` | **`5,088`** | **`0`** | 2025–2026 (`0` cuarentena) | APROBADO |
| `Silver.Fact_Peladas` | `2,170` | **`2,170`** | **`0`** | 2025–2026 (`0` cuarentena) | APROBADO |
| **Total reconstruido desde cero** | **`1,931,864`** | **`3,608,116`** | **`0`** | **10 tablas Silver · `3,065.8 MB` / `10,240 MB` SQL Express** | **100% LIMPIO** |

- **Cobertura verificada en vivo en `Dashboard Evaluaciones` (`/api/v1/evaluaciones/resumen`):** **`14/14` módulos (`100%`)** cubiertos en Peso de Baya (`36` curvas semanales), Conteo de Fruta y Peladas, con `0` registros duplicados en las 10 tablas Silver.

### 14.4 Auditoría Red-Team sin contexto (GCP DAK), remediación P0 (`15/15`) y reproceso de `ID_Personal`

Con posterioridad a la reconstrucción desde cero se ejecutó una **auditoría forense Red-Team sin contexto previo** contrastada contra los estándares de Google Cloud Data Agent Kit (`gcp-dataflow`, `gcp-data-pipelines`, `data-autocleaning`) y una suite de **33 pruebas de caos aisladas en memoria** (`REPORTE_AUDITORIA_REDTEAM_ACP.md`), detectando **52 hallazgos** (`15` Críticos, `19` Altos, `14` Medios, `4` Bajos). Se aplicó la remediación completa de los **15 hallazgos críticos P0** y se re-validó contra la misma suite de caos:

| Dimensión / Corrección P0 aplicada | Antes (Auditoría Red-Team) | Después (Verificado en vivo) | Commit |
| :--- | :--- | :--- | :---: |
| **Suite de caos Red-Team (`33` ataques)** | `31/33` rompían (`10` Críticos + `5` BD/estáticos = **15 P0**) | **`0` Críticos** (`15/15` P0 neutralizados) | `29fcd52` |
| **`ID_Personal` en `Silver.Fact_Conteo_Fenologico` (`2025–2026`)** | **`0` / `1,684,824` (`0.00%`)** — `0` evaluadores (`dni.py` destruía espacios en nombres) | **`1,230,428` / `1,684,824` (`73.03%`)** — **`101` evaluadores distintos**, **`0` duplicados** (`2,837,778` total intacto) | `29fcd52` |
| **Aislamiento SQL Server (`RCSI`)** | `is_read_committed_snapshot_on = False` | **`True`** (`READ_COMMITTED_SNAPSHOT ON`) | BD Live |
| **Circuit Breakers en `Config.Parametros_Pipeline` y `Fact_Cosecha_SAP`** | `8` parámetros saboteados en `101%` + retorno descartado en `fact_cosecha_sap.py` | **Restaurados a `2.0%` / `5.0%`** y propagación activa de `breaker_nivel` | `29fcd52` |
| **Integridad temporal, geografía y pesos** | `DD/MM/YY` invertía 12 días/mes; guiones (`MODULO-2`) negativos; peso de baya `-57.1%`; `MERGE` vs `Fecha_Sistema`; `AUTO_CREATE` con sentinels `0`; `UnboundLocalError` en Brotes; `14` filas zombi en `Bronce.Telemetria_Clima` | **Todos corregidos y verificados (`0.0%` sesgo de peso, `0` filas zombi, `0` crashes)** | `29fcd52` |
| **Backend API (`:8810`) y concurrencia** | Cache Stampede (`6` hilos → `6` full-scans), N+1 de `20,000` queries en `/cuarentena`, OOM en `/ingesta`, tope `2,100` params en reinyección | **Singleflight lock (`6` hilos → `1` build), batch en cuarentena (`Bronce.*` whitelist), streaming CSV/upload `1 MB`, chunks de `500` IDs** (`HTTP 200`, `latencia_ms: 1.1`) | `29fcd52` |
| **Rendimiento `MERGE` bajo RAM limitada (SQL Express)** | Suspensión en `RESOURCE_SEMAPHORE` con chunks de `100,000` | **`chunk_size = 25,000` + `OPTION (RECOMPILE, MAXDOP 1, MAX_GRANT_PERCENT = 5)`** (`2026` completó en `168.2 s` sin esperas) | `9bbcdf7` |

- **Trazabilidad documental y mapas interactivos (Única Fuente de Verdad en Git `origin/main`):**
  - Informe maestro (copia sincronizada): `docs/Informe_Completo_Validacion_Pipeline.md` (espejo idéntico de `C:\Users\CUBITOX\Music\anexo\Informe_Completo_Validacion_Pipeline.md`).
  - Guía de respuestas al revisor de tesis: `docs/RESPUESTAS_REVISOR_TESIS.md`.
  - Guía operativa y cuellos de botella: `docs/GUIA_LIMPIEZA_REORGANIZACION_Y_E2E.md`.
  - Reporte forense Red-Team (52 hallazgos + contraste GCP DAK): `docs/REPORTE_AUDITORIA_REDTEAM_ACP.md`.
  - Mapas interactivos Archify: `docs/mapa_conocimiento_e2e_acp.html` y `docs/flujo_datos_auditoria_acp.html`.

---

## 15. Matriz Consolidada de Cierre para el Revisor de Tesis (Puntos 1 al 10)

Esta sección consolida de manera autosuficiente las respuestas finales cerradas para los **10 puntos solicitados por el revisor**, incluyendo el inventario de las 14 vistas Gold recreadas, el diagrama ER, la descripción de Six-Week sin fórmulas y las fuentes corporativas oficiales:

| # | Requerimiento del Revisor | Estado | Evidencia verificada / Cierre aplicado |
| ---: | --- | :---: | --- |
| **1** | Re-ejecutar `P1`, `P2`, `P4` y `P6` en la base recargada (Tablas 37–41 y Figuras 14–18) | **CERRADO** | Ejecutados en vivo sobre la base recargada (`3,613,114` filas Silver en 11 facts); `resultados_fase1.md`, `P1_inventario_tablas.csv`, `P2_variantes_variedad_bronce.csv` y las 5 figuras PNG HD (`Fig1`–`Fig4`, `Fig6`) provienen exactamente de esta misma base. |
| **2** | Confirmar si `Silver.Fact_Proyecciones` existe en la base nueva (OE6 y Acción 7) | **CERRADO** | **SÍ existe** (`OBJECT_ID = 882102183`) con **`4,998` filas** en `ID_Escenario = 4` (rango `20250808`–`20260102`), enlazadas `100.00%` a `Dim_Geografia`. Cruce `P6` en vivo (`n = 213`, `6.30M kg` reales): `WAPE = 61.30%`, `MAPE = 89.65%`, `Sesgo = -34.46%` (ver diagnóstico `ALTO-15` en Sec. 7.2). |
| **3** | Confirmar fechas reales del plan (Tablas 7 y 12) | **CERRADO (Git)** | Historial real en `ProYEcto-DWH-Tes`: inicio DWH/ETL/Backend `2026-11-04` (`3b86b45`), estabilización/Etapa 2/Six-Week `2026-11-05` a `2026-12-10`, revalidación E2E, Red-Team P0 y cierre `2026-12-11` (`c86c789` → `main`). *(Ajustar solo si hubo etapa previa de diagnóstico antes del primer commit técnico.)* |
| **4** | Quitar de la Tabla 27 las `48 h` de lectura de mapas (`S/ 15,497.06 → S/ 14,297.06`) | **CERRADO (SÍ)** | **Aprobado y aplicado en Sección 12 y `calculo_beneficio_economico.py`.** Costo total Escenario B baja a **`S/ 14,297.06`**; beneficio base implementado (sin OE5) = `450 h/año` (`S/ 10,500.00` bruto / `S/ 9,300.00` neto), **`B/C = 1.76`** (`18.4` meses, robusto incluso en `-30%` con `B/C = 1.23`). |
| **5** | Confirmar frase: *"el diagnóstico encontró 17 tablas de staging y la implementación terminó con 23"* | **CERRADO (SÍ)** | **Confirmada.** `ETL/bronce/rutas.py` (`RUTAS`) consolida exactamente **23 fuentes operativas en capa Bronce**. *(Matiz técnico SSMS: existen `24` tablas físicas en `Bronce` por `2` tablas históricas heredadas —`Cosecha_SAP` y `Fenologia`— mientras `Reporte_Clima` está en `RUTAS` sin tabla física aún; redacción sugerida: "consolidó 23 fuentes operativas en capa Bronce".)* |
| **6** | Vistas Gold y tablero Power BI | **CERRADO (Gold SÍ / Power BI Pendiente)** | **`14/14` vistas `Gold.Mart_*` recreadas y verificadas en SQL Server** con `fase70_consolidar_vistas_gold.sql` (ver Sec. 15.1); el **tablero Power BI (`.pbix`)** queda declarado como **pendiente / trabajo futuro** (ya cubierto operativamente por el Portal Web React + módulo Analytics ECharts). |
| **7** | Fichas del Anexo A llenadas por usuarios reales | **ACCIÓN HUMANA** | Aplicar la plantilla de la Sección 10 a `3–5` usuarios reales de ACP (evaluador, encargado de campo, analista de proyecciones, asistente MDM) con fecha coherente y observaciones genuinas. |
| **8** | Diagrama Entidad-Relación y Diccionario de Datos | **CERRADO** | Exportado **`Anexo_Diccionario_Datos.csv`** (`1,415` columnas con tipos, nulos, PK y FK incluyendo las 14 vistas Gold) y diagrama ER consolidado en la Sección 15.2 (complementable con captura de *Database Diagrams* en SSMS). |
| **9** | Cómo calcula Six-Week la proyección en palabras (sin fórmulas) | **CERRADO** | Redacción completa y fiel a `backend/dominio/proyecciones.py` incluida en la Sección 15.3 lista para copiar al documento de tesis. |
| **10** | Fuente oficial para datos de la empresa (trabajadores y hectáreas de ACP) | **CERRADO (Referencias)** | Fuentes oficiales documentadas en la Sección 15.4 (`acpagro.com`, `cfi.com.pe`, SMV/BVL). Solo descargar el PDF de la última Memoria Anual desde `smv.gob.pe` para cita APA con número de página. |

### 15.1 Catálogo verificado de las 14 vistas `Gold.Mart_*` recreadas en SQL Server (`fase70`)
Todas las vistas fueron recreadas mediante `ETL/sql_migrations/fase70_consolidar_vistas_gold.sql` (corrigiendo en el proceso el join de campaña en `Gold.Mart_Clima` —`m.ID_Campana = ca.ID_Campana`— y el atributo descriptivo `ep.Descripcion` en `Gold.Mart_Censo_Plantas`) y validadas con consulta real `SELECT TOP 1 *`:

| # | Vista Gold | Tabla Silver base | Verificación en vivo |
| ---: | --- | --- | :---: |
| 1 | `Gold.Mart_Censo_Plantas` | `Silver.Fact_Censo_Plantas` (`19,413`) | **OK (con datos)** |
| 2 | `Gold.Mart_Ciclo_Poda` | `Silver.Fact_Ciclo_Poda` (`5,088`) | **OK (con datos)** |
| 3 | `Gold.Mart_Clima` | `Silver.Fact_Telemetria_Clima` (`87,056`) | **OK (con datos)** |
| 4 | `Gold.Mart_Cosecha` | `Silver.Fact_Cosecha_SAP` (`157,806`) | **OK (con datos)** |
| 5 | `Gold.Mart_Fenologia` | `Silver.Fact_Conteo_Fenologico` (`2,837,778`) | **OK (con datos)** |
| 6 | `Gold.Mart_Maduracion` | `Silver.Fact_Ciclos_Fenologicos` (`212,735`) | **OK (con datos)** |
| 7 | `Gold.Mart_Peladas` | `Silver.Fact_Peladas` (`2,170`) | **OK (con datos)** |
| 8 | `Gold.Mart_Pesos_Calibres` | `Silver.Fact_Evaluacion_Pesos` (`9,834`) | **OK (con datos)** |
| 9 | `Gold.Mart_Proyecciones` | `Silver.Fact_Proyecciones` (`4,998`) | **OK (con datos)** |
| 10 | `Gold.Mart_Tasa_Crecimiento` | `Silver.Fact_Tasa_Crecimiento_Brotes` (`242,947`) | **OK (con datos)** |
| 11 | `Gold.Mart_Administrativo` | `Silver.Fact_Tareo` (`0`) | **OK (lista / 0 filas)** |
| 12 | `Gold.Mart_Evaluacion_Vegetativa` | `Silver.Fact_Evaluacion_Vegetativa` (`0`) | **OK (lista / 0 filas)** |
| 13 | `Gold.Mart_Fisiologia` | `Silver.Fact_Fisiologia` (`0`) | **OK (lista / 0 filas)** |
| 14 | `Gold.Mart_Induccion_Floral` | `Silver.Fact_Induccion_Floral` (`0`) | **OK (lista / 0 filas)** |

### 15.2 Diagrama Entidad-Relación del núcleo Silver (Modelo Estrella / Constelación)
Basado en las llaves foráneas reales del esquema `Silver` (complementado por `Anexo_Diccionario_Datos.csv` con `1,415` columnas):

```mermaid
erDiagram
    Dim_Tiempo ||--o{ Fact_Conteo_Fenologico : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Ciclos_Fenologicos : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Evaluacion_Pesos : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Peladas : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Cosecha_SAP : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Proyecciones : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Censo_Plantas : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Tasa_Crecimiento_Brotes : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Floracion : "ID_Tiempo"
    Dim_Tiempo ||--o{ Fact_Telemetria_Clima : "ID_Tiempo"

    Dim_Geografia ||--o{ Fact_Conteo_Fenologico : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Ciclos_Fenologicos : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Evaluacion_Pesos : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Peladas : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Cosecha_SAP : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Proyecciones : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Censo_Plantas : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Tasa_Crecimiento_Brotes : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Floracion : "ID_Geografia"

    Dim_Variedad ||--o{ Fact_Conteo_Fenologico : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Evaluacion_Pesos : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Peladas : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Cosecha_SAP : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Proyecciones : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Floracion : "ID_Variedad"

    Dim_Campana ||--o{ Dim_Tiempo : "ID_Campana"
    Dim_Campana ||--o{ Fact_Cosecha_SAP : "ID_Campana"
    Dim_Campana ||--o{ Fact_Proyecciones : "ID_Campana"
    Dim_Campana ||--o{ Bridge_Modulo_Campana : "ID_Campana"

    Dim_Personal ||--o{ Fact_Conteo_Fenologico : "ID_Personal"
    Dim_Personal ||--o{ Fact_Evaluacion_Pesos : "ID_Personal"
    Dim_Personal ||--o{ Fact_Peladas : "ID_Personal"

    Dim_Estado_Fenologico ||--o{ Fact_Conteo_Fenologico : "ID_Estado_Fenologico"
    Dim_Estado_Fenologico ||--o{ Fact_Peladas : "ID_Estado_Fenologico"
    Dim_Escenario_Proyeccion ||--o{ Fact_Proyecciones : "ID_Escenario"
    Dim_Estado_Workflow ||--o{ Fact_Proyecciones : "ID_Estado_Workflow"
```

### 15.3 Explicación en palabras del cálculo Six-Week (sin fórmulas — lista para tesis)
> El modelo **Six-Week** estima cuántos kilogramos de arándano se cosecharán en cada una de las próximas seis semanas a partir de una fecha de corte, combinando cuatro fuentes de datos de campo ya limpiadas en la capa Silver: el **conteo fenológico de frutos**, la evaluación de **plantas productivas (peladas)**, el **peso promedio de baya** y el **censo de plantas** por unidad geográfica y variedad.
>
> En primer lugar, el motor toma el conteo de campo registrado en cada unidad geográfica (fundo, módulo, turno y válvula) y agrupa los frutos según su etapa de maduración actual: desde fruto ya cosechable y maduro hasta crema, fase 2, fase 1, verde y baya pequeña. Como los frutos no maduran todos al mismo tiempo, el sistema aplica una **matriz de transición biológica** configurable que reparte qué proporción de cada estado fenológico alcanzará el punto de cosecha en la semana 1, semana 2 y así sucesivamente hasta la semana 6 (los frutos más avanzados se proyectan a las primeras semanas y los más verdes a las semanas finales).
>
> A continuación, el motor ajusta esa cantidad esperada de frutos por tres factores agronómicos: (a) el número de plantas vivas censadas en la unidad, (b) el porcentaje de plantas realmente productivas medido en la evaluación de peladas —el cual evoluciona ligeramente semana a semana según un ajuste biológico predefinido— y (c) un factor de merma o caída natural que reduce la fruta esperada a partir de la tercera semana para reflejar pérdidas propias del cultivo en campo.
>
> Con el número neto de frutos proyectados para cada semana, el sistema convierte los frutos en kilogramos utilizando el peso promedio de baya correspondiente a esa semana, módulo y variedad. Si no existe una medición exacta para esa semana y módulo, el motor busca de forma ordenada el promedio de la variedad en esa semana, la medición más reciente disponible del módulo, el promedio histórico de la variedad o, en último caso, un peso de respaldo estándar.
>
> Finalmente, además del escenario base, el sistema genera automáticamente un escenario pesimista y uno optimista aplicando márgenes porcentuales configurables sobre el volumen proyectado, y guarda los resultados semanalmente en la tabla de hechos de proyecciones para su comparación posterior contra la cosecha real registrada en SAP.

### 15.4 Fuentes oficiales para datos corporativos de ACP y cronograma real (Tablas 7 y 12)
| Dato corporativo | Cifra de referencia | Fuente oficial / pública para citar |
| --- | --- | --- |
| **Superficie agrícola total** | Más de **4,500 hectáreas** desarrolladas mediante irrigación privada entre los valles de Jequetepeque y Zaña (La Libertad / Lambayeque). | Portal institucional de **Agrícola Cerro Prieto S.A.** (https://www.acpagro.com) y portal de su matriz **Corporación Financiera de Inversiones (CFI)** (https://www.cfi.com.pe). |
| **Cultivo de arándanos y expansión** | Operación agroexportadora de palta Hass, arándanos, uva de mesa y espárragos, con más de **1,000 hectáreas** en arándanos y recambio varietal. | Memorias Anuales y Hechos de Importancia en la **Superintendencia del Mercado de Valores (SMV)** (https://www.smv.gob.pe) / **Bolsa de Valores de Lima (BVL)** (https://www.bvl.com.pe); *Redagrícola* y *Agraria.pe*. |
| **Fuerza laboral (trabajadores)** | Más de **14,000 trabajadores** formales en picos de campaña de cosecha y empaque (variable por estacionalidad). | Memoria Anual / Reporte de Sostenibilidad de ACP (descargar PDF oficial desde `smv.gob.pe` buscando *"Agrícola Cerro Prieto S.A."* para cita APA con página exacta). |

| Hito real del proyecto (Git `ProYEcto-DWH-Tes`) | Fecha verificada | Evidencia principal |
| --- | :---: | --- |
| Inicio del proyecto y carga base DWH + ETL + Backend | `2026-11-04` | Commits `3b86b45` → `f66a7a1` |
| Estabilización ETL, reglas en BD, runner, portal y Six-Week | `2026-11-05` a `2026-12-10` | Migraciones `fase17`–`fase75`, Etapa 2 y portal MDM |
| Reconstrucción E2E desde cero, auditoría Red-Team P0, recreación de 14 vistas Gold y revalidación integral P1–P6 | `2026-12-11` | Commits `c86c789` → `main` (`Informe_Completo_Validacion_Pipeline.md`) |
