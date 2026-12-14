# Diseño Técnico — Mejora Futura V1: Motor Predictivo Six-Week con Machine Learning

**Fecha:** 2026-12-14  
**Estado:** Borrador de Mejora Futura (V1) — Pendiente de aprobación para pasar a plan de implementación  
**Repositorios involucrados:** `ProYEcto-DWH-Tes` (ETL / ML / Backend FastAPI / SQL Server) y `acp-control-web` (Portal `/proyecciones` y `/analytics`)  
**Estándar aplicado:** `ml-best-practices` (splits cronológicos estrictos, prevención de fuga temporal, comparación multi-modelo con intervalos de confianza bootstrap, análisis por segmentos e interpretabilidad)

---

## 1. Propósito y Contexto

El motor **Six-Week** actual (`backend/dominio/proyecciones.py`) calcula la cosecha proyectada a 6 semanas (`W1..W6`, en kg) mediante una **matriz de transición biológica estática** (`MATRIZ_INPUTS_DEFAULT`), un factor de plantas por punto (`PLANTAS_POR_PUNTO`) y tasas fijas de merma y productividad. Las pruebas empíricas de validación demostraron que:

- El volumen acumulado de 6 semanas converge bien cuando se calibra la escala de plantas (`+5.43%` de sesgo en campaña aislada `25/26`), pero el error semana a semana (`WAPE 54%–61%`) persiste porque **la velocidad real de maduración varía según el clima (`GDD`, `VPD`, radiación), la variedad, la época del año y el historial reciente de cada módulo**.
- El Data Warehouse `ACP_DataWarehose_Proyecciones` ya consolidó una base histórica limpia (`0` duplicados, `100%` integridad geográfica) suficiente para entrenar y validar modelos supervisados reales.

El objetivo de esta **Mejora Futura V1** es integrar un **motor predictivo basado en Machine Learning** que aprenda la dinámica histórica de cosecha (`W1..W6`), comparando de manera justa y reproducible **Regresión Lineal, Random Forest, Gradient Boosting y Red Neuronal**, y desplegando el modelo ganador como un motor seleccionable dentro del portal sin romper el Six-Week biológico actual.

---

## 2. Objetivos, No-Objetivos y Anti-Objetivos

### Objetivos (V1)
1. **Mejorar la exactitud semanal (`W1..W6`):** superar de forma verificable tanto a la línea base de persistencia como al motor Six-Week biológico en el conjunto de prueba ciego (`2026`), apuntando hacia la meta institucional (`WAPE` / `MAPE` semanal decreciente rumbo al `12%`).
2. **Benchmark reproducible de 4 familias de algoritmos:** evaluar bajo exactamente los mismos splits cronológicos:
   - **Regresión Lineal regularizada (`Ridge` / `ElasticNet`)** — baseline ML interpretable.
   - **Random Forest (`RandomForestRegressor`)** — ensamble de árboles robusto a outliers.
   - **Gradient Boosting (`HistGradientBoostingRegressor`)** — manejo nativo de nulos e interacciones no lineales.
   - **Red Neuronal (`MLPRegressor`)** — perceptrón multicapa con `early_stopping` y regularización L2.
3. **Coexistencia y comparabilidad:** persistir las salidas ML en `Silver.Fact_Proyecciones` bajo un escenario propio (p. ej. `ML Six-Week V1`), permitiendo comparar **Biológico vs. ML V1 vs. Cosecha Real** en `/proyecciones` y `/analytics`.
4. **Cero degradación del backend en reposo:** mantener el arranque del backend FastAPI en `~77 MB` de RAM y `~1 s` de boot mediante entrenamiento 100% offline y carga *lazy* del artefacto `.joblib` solo cuando se invoque el motor ML.

### No-Objetivos (fuera del alcance de V1)
- No reemplazar ni eliminar el motor Six-Week biológico actual (seguirá siendo el respaldo explicable y el comparador agronómico).
- No incorporar frameworks pesados de Deep Learning (`PyTorch` / `TensorFlow`, `>1.5 GB`) en V1.
- No reentrenar modelos de forma síncrona dentro de una petición HTTP del backend.
- No modelar aún el módulo externo de visión computacional sobre mapas de cosecha (OE5).

### Anti-Objetivos (condiciones de fracaso incluso si el código funciona)
- **Fuga de datos (*data leakage*):** usar registros de cosecha, clima o censo posteriores a `Fecha_Cutoff`, o ajustar imputadores/escaladores/codificadores antes de dividir entrenamiento y prueba.
- **Sobreajuste por fuga de grupo o muestreo aleatorio:** dividir filas por `train_test_split` aleatorio en lugar de cortes cronológicos estrictos.
- **Picos de CPU/RAM en el servidor API:** importar `scikit-learn` al arranque de `main.py` o dejar hilos BLAS sin acotar (`OPENBLAS_NUM_THREADS=2`).
- **Predicciones físicamente inválidas:** emitir kilogramos negativos o sin trazabilidad de versión de modelo y fecha de entrenamiento.

---

## 3. Inventario Real de Datos Disponibles para Entrenamiento (`Silver` / `Gold`)

Auditoría verificada sobre la instancia recargada `CUBOX\MSSQLSERVER01 / ACP_DataWarehose_Proyecciones`:

| Tabla / Vista fuente | Registros reales | Cobertura temporal | Rol en el Feature Store V1 |
| --- | ---: | :---: | --- |
| `Silver.Fact_Cosecha_SAP` | `157,806` | `2016–2026` (`11` años) | Variable objetivo (`kg_real` en `t+1..t+6`) y rezagos históricos (`7,518` módulo-semanas) |
| `Silver.Fact_Conteo_Fenologico` | `2,837,778` | `2021–2026` (`6` campañas) | Señal fenológica por órgano (`3,252` módulo-semanas emparejadas con cosecha real) |
| `Silver.Fact_Telemetria_Clima` / `Gold.Mart_Clima` | `87,056` | `2017–2026` (`10` años) | Variables climáticas semanales (`GDD`, `VPD`, temperatura prom/máx/mín, humedad, radiación) |
| `Silver.Fact_Censo_Plantas` | `19,413` | `2016–2026` (`10` años) | Población productiva vigente (`<= Fecha_Cutoff`, corrigiendo `ALTO-15`) |
| `Silver.Fact_Evaluacion_Pesos` | `9,834` | `2025–2026` | Peso promedio de baya reciente + indicador de disponibilidad |
| `Silver.Fact_Peladas` | `2,170` | `2025–2026` | Porcentaje de plantas productivas reciente + indicador de disponibilidad |
| `Silver.Fact_Floracion` / `Tasa_Crecimiento_Brotes` | `33,289` / `242,947` | `2024–2026` | Features auxiliares opcionales para horizonte lejano (`W4..W6`) |

**Dependencias de entorno actuales:** `.venv` cuenta con `statsmodels 0.15.0` y `scipy 1.17.1`. Para V1 se añadirá únicamente **`scikit-learn` (+ `joblib`)** en un grupo de dependencias opcional/ML (~`30 MB` en disco).

---

## 4. Enfoques Evaluados y Decisión Arquitectónica

| Enfoque | Descripción | Ventajas | Trade-offs | Decisión |
| --- | --- | --- | --- | :---: |
| **Enfoque 1: Benchmark Multi-Modelo Tabular (`W1..W6`) con `scikit-learn`** | Feature Store punto-en-el-tiempo (histórico + fenología + clima + censo) entrenando y comparando `Ridge`, `RandomForest`, `HistGradientBoosting` y `MLPRegressor` sobre los mismos splits cronológicos. | Liviano (~30 MB), incluye las 4 familias solicitadas (incluida red neuronal), entrena en segundos en CPU local, fácil de auditar y desplegar en lazy-load. | Con `~3.2k–7.5k` filas, los ensambles de árboles suelen superar a `MLPRegressor`; el benchmark cuantifica exactamente la diferencia. | **SELECCIONADO (V1)** |
| **Enfoque 2: Híbrido (Six-Week Biológico + ML sobre residual)** | Corregir Six-Week biológico para emitir `kg_biologico(t+h)` y entrenar ML solo para predecir el residual `(kg_real - kg_biologico)`. | Respeta restricciones físicas del cultivo y ayuda en variedades nuevas. | Exige reconstruir la base biológica sobre `2021–2024`, donde faltan `Peladas` y `Evaluacion_Pesos` históricos. | *Incorporamos la señal `organos × censo` como feature dentro del Enfoque 1* |
| **Enfoque 3: Deep Learning Secuencial (`PyTorch` LSTM / GRU / TFT)** | Secuencias temporales por `(módulo, variedad)` prediciendo `[W1..W6]` con redes recurrentes o Transformers. | Modela secuencias nativamente a gran escala (decenas de fundos / sensores diarios). | Instala `1.5–2 GB` (`torch`), lento en CPU local, alto riesgo de sobreajuste con `3k–7k` registros con huecos inter-campaña y baja explicabilidad agronómica. | Descartado para V1 (evaluar solo en V2+) |

---

## 5. Diseño Técnico Detallado (Enfoque 1 — V1)

### 5.1 Prerrequisito P0 previo al entrenamiento
Antes de extraer features o comparar contra el motor biológico:
1. **Cerrar hallazgo `ALTO-15`:** filtrar `Silver.Fact_Censo_Plantas` al **último censo vigente `<= Fecha_Cutoff`** por unidad geográfica/variedad (evitando sumar múltiples campañas históricas).
2. **Alinear baseline biológico:** registrar las métricas de referencia con `PLANTAS_POR_PUNTO = 1` y filtro de censo vigente sobre el mismo split de validación/test (`2025` / `2026`) para una comparación 100% justa.

### 5.2 Feature Store punto-en-el-tiempo (`ml/feature_store.py`)
- **Grano de entrenamiento:** `(Anio_Cutoff, Semana_ISO_Cutoff, Modulo, Variedad, Horizonte h ∈ {1, 2, 3, 4, 5, 6})`.
- **Variable objetivo (`y`):** `kg_cosecha_real` en la semana objetivo `t + h` (`Silver.Fact_Cosecha_SAP`, agrupado a nivel módulo × variedad × semana ISO).
- **Transformación opcional del target:** evaluar entrenamiento en escala directa (`kg`) vs. `log1p(kg)` (con `expm1` y piso `max(0, y_hat)` en inferencia) para estabilizar varianza entre módulos grandes y pequeños.
- **Grupos de features (todas estrictamente `<= Fecha_Cutoff`):**
  1. **Histórico de cosecha (autorregresivas):** `kg_lag_1`, `kg_lag_2`, `kg_lag_3`, `kg_lag_4`, `kg_ma_4` (media móvil 4 semanas), `kg_tendencia_2s` (`lag_1 - lag_2`), `kg_misma_semana_anio_ant` (rezago estacional 52 semanas).
  2. **Señal fenológica (`Fact_Conteo_Fenologico`, 2021–2026):** conteo promedio por planta de cada estado fenológico (`cosechable`, `madura`, `crema`, `fase_2`, `fase_1`, `verde/pequeña`, `flor`, `botón`), ratio de madurez (`(cosechable + madura) / total_organos`) y **feature agronómica compuesta** `indice_fruta_potencial = organos_maduros_h × plantas_censo_vigentes`.
  3. **Clima (`Gold.Mart_Clima`, 2017–2026):** `GDD_sem_actual`, `GDD_acum_4sem`, `VPD_prom_sem`, `temp_prom_sem`, `temp_max_sem`, `temp_min_sem`, `radiacion_prom_sem`.
  4. **Censo y evaluaciones recientes:** `plantas_censo_vigentes`, `peso_baya_ultimo_g` (con fallback jerárquico por variedad), `pct_plantas_productivas`.
  5. **Calendario y contexto:** `horizonte_h` (`1..6`), `sin_semana_iso`, `cos_semana_iso`, `Modulo`, `Variedad` (agrupando variedades de baja frecuencia en `"OTRAS"` para controlar cardinalidad).
  6. **Indicadores explícitos de faltantes (*missingness flags*):** `tiene_conteo`, `tiene_pesos`, `tiene_peladas`, `tiene_clima` (siguiendo `ml-best-practices`: conservar filas en lugar de descartarlas e informar explícitamente al modelo la ausencia del dato).

### 5.3 Protocolo de Preprocesamiento, Splits y Comparación de Modelos (`ml/entrenar_sixweek.py`)
1. **Splits cronológicos fijos (cero fuga temporal):**
   - **Train:** campañas `2021–2024` (más experimentación con `2017–2024` en el track solo cosecha+clima para validar ganancia marginal de fenología).
   - **Validación (selección de hiperparámetros y modelo):** campaña `2025`.
   - **Test ciego final (evaluación sin tocar hiperparámetros):** campaña `2026`.
   - **Validación cruzada temporal:** *expanding-window* (`TimeSeriesSplit` por campaña/trimestre) dentro de Train para tuning.
2. **Orden estricto de featurización (*Strict Featurization Ordering*):**
   - Cada modelo se encapsula en un `sklearn.pipeline.Pipeline` con `ColumnTransformer`:
     - Numéricas: `SimpleImputer(strategy="median")` + `StandardScaler()` (requerido para `Ridge` y `MLPRegressor`).
     - Nominales (`Modulo`, `Variedad`): `OneHotEncoder(handle_unknown="ignore", min_frequency=20)`.
   - El `fit()` de los transformadores ocurre **exclusivamente sobre el split de entrenamiento**, nunca sobre validación ni test.
3. **Modelos comparados sobre los mismos splits:**
   - **Baseline 0a:** Persistencia semanal (`kg(t+h) = kg(t)`).
   - **Baseline 0b:** Motor Six-Week biológico actual (con `ALTO-15` cerrado y `PPP = 1`).
   - **Modelo 1:** `Ridge` (grid de `alpha ∈ [0.1, 1, 10, 100]`).
   - **Modelo 2:** `RandomForestRegressor` (`n_estimators`, `max_depth`, `min_samples_leaf`, `n_jobs=2`).
   - **Modelo 3:** `HistGradientBoostingRegressor` (`learning_rate`, `max_depth`, `min_samples_leaf`, `l2_regularization`, pérdida `squared_error` vs `absolute_error`).
   - **Modelo 4:** `MLPRegressor` (arquitecturas compactas `(64, 32)` / `(128, 64)`, `alpha` L2, `early_stopping=True`, `max_iter=300`).
4. **Evaluación rigurosa (`ml-best-practices`):**
   - **Métricas globales y por horizonte (`W1..W6`):** `WAPE` (métrica primaria), `MAPE` (sobre `kg_real > 0`), `MAE (kg)`, `RMSE (kg)` y `Sesgo (%)`.
   - **Significancia estadística:** intervalos de confianza al **95% por bootstrap** (`1,000` remuestreos por semana/bloque) para verificar si el ganador supera de forma estadísticamente significativa a los baselines.
   - **Análisis de error por subpoblaciones (*slice-based*):** desglose de `WAPE` y `Sesgo` por **variedad principal** (`Biloxi`, `Ventura`, `Rocio`, `Sekoya Pop`, `Sekoya Beauty`), por **módulo** y por **horizonte (`W1` vs `W6`)**.
   - **Diagnóstico e interpretabilidad:** gráficos de real vs. predicho, análisis de residuales (detección de sobreajuste/subajuste) e importancia de variables (*Permutation Importance* y/o *SHAP* para árboles).
   - **Métricas operacionales:** tiempo de entrenamiento, tamaño del artefacto `.joblib` (MB) y latencia de inferencia (ms por corte).

### 5.4 Integración Limpia en Backend y Frontend
1. **Artefactos entrenados (offline):**
   - `backend/modelos/sixweek_ml_v1.joblib` (Pipeline completo ganador + metadatos de versión).
   - `backend/modelos/sixweek_ml_v1_reporte.json` (tabla comparativa de los 4 modelos + baselines, IC 95% bootstrap, importancia de variables y fecha de entrenamiento).
   - Script CLI reproducible: `python ETL/ml/entrenar_sixweek.py` (ejecutable manualmente o programable en `Control.Programacion_ETL` fuera del proceso web).
2. **Inferencia lazy en Backend (`backend/dominio/proyecciones_ml.py`):**
   - Carga `joblib` y el modelo únicamente en la primera llamada con `motor="ml_v1"`, manteniéndolo en caché de módulo (`@lru_cache`) y respetando `OPENBLAS_NUM_THREADS=2`.
   - Garantiza salida no negativa (`max(0.0, kg_pred)`), calcula escenarios pesimista/optimista (por márgenes configurables o intervalos empíricos de residuales del conjunto de validación) y devuelve el mismo contrato `RespuestaProyeccion`.
3. **Contrato API retrocompatible (`backend/api/rutas_proyecciones.py`):**
   - Extender `PeticionEjecutarProyeccion` con `motor: Literal["biologico", "ml_v1"] = "biologico"` (valor por defecto conserva 100% compatibilidad).
   - Persistir corridas ML en `Silver.Fact_Proyecciones` con un escenario dedicado en `Silver.Dim_Escenario_Proyeccion` (ej. `ML Six-Week V1`) y `Version_Modelo = "sixweek-ml-v1-<algoritmo>-<YYYYMMDD>"`.
   - Exponer `GET /api/v1/proyecciones/ml/metadata` (lectura directa del JSON de reporte para mostrar métricas del benchmark e importancia de variables en la UI sin cargar `sklearn`).
4. **Portal Web (`acp-control-web`):**
   - En `/proyecciones`: selector de motor (**Biológico** / **ML V1** / **Comparar ambos**) y tarjeta de transparencia del modelo activo (algoritmo ganador, WAPE de test, fecha de entrenamiento y top variables influyentes).
   - En `/analytics`: permitir alternar o superponer la curva `ML V1` junto a `Biológico` y `Cosecha Real` en el bloque de precisión Six-Week.

---

## 6. Fases de Implementación Sugeridas (cuando se apruebe V1)

1. **Fase V1.1 — Corrección de base y Feature Store:** cerrar `ALTO-15` en `repo_proyecciones.py`, construir `ETL/ml/feature_store.py` y validar cobertura, nulos y cero fuga temporal en un notebook/reporte exploratorio.
2. **Fase V1.2 — Benchmark de los 4 modelos y selección científica:** entrenar y evaluar `Baseline Persistencia`, `Baseline Biológico`, `Ridge`, `RandomForest`, `HistGradientBoosting` y `MLPRegressor` en splits `2021–2024 / 2025 / 2026`, generar reporte con IC 95% bootstrap, análisis por segmento e importancia de variables, y exportar el ganador a `.joblib`.
3. **Fase V1.3 — Integración Backend (lazy) + Escenario en SQL Server:** añadir escenario en `Silver.Dim_Escenario_Proyeccion`, implementar `backend/dominio/proyecciones_ml.py`, extender `/simular`, `/ejecutar` y `/ml/metadata`, verificando que el boot siga en `~77 MB` RAM.
4. **Fase V1.4 — Integración Frontend (`/proyecciones` y `/analytics`):** selector de motor, comparativa visual Biológico vs. ML vs. Real y pruebas automatizadas (`pytest`, `vitest`, `vite build`).

---

## 7. Criterios de Promoción a Producción (Gate de Calidad V1)

El modelo ML V1 solo se promueve como opción recomendada en el portal si cumple **todas** estas condiciones sobre el test ciego `2026`:
- [ ] **Mejora verificada:** `WAPE` semanal menor que el baseline de persistencia y que el Six-Week biológico calibrado (con intervalo de confianza bootstrap al 95% favorable).
- [ ] **Sesgo controlado:** sesgo global acumulado dentro de `±10%` en el conjunto de prueba.
- [ ] **Integridad física:** `0` predicciones negativas o `NaN` en todos los cortes y variedades.
- [ ] **Rendimiento operacional:** latencia de inferencia `< 500 ms` por corte, arranque del backend sin `sklearn` cargado (`<= 85 MB` RAM) y `0` picos sostenidos de CPU (`OPENBLAS_NUM_THREADS=2`).
- [ ] **Trazabilidad:** cada proyección persistida en `Silver.Fact_Proyecciones` registra `Version_Modelo`, `ID_Escenario` y fecha de entrenamiento del artefacto.
