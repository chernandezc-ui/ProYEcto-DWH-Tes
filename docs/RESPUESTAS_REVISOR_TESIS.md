# Respuestas y Guía Técnica para el Revisor de Tesis

> **Nota importante sobre la base de datos:** Los resultados numéricos de pruebas (`P1`, `P2`, `P4`, `P6`) deben ejecutarse **en tu base de datos recargada** (la instancia donde realizaste la recarga para la revalidación). En este documento se entregan:
> 1. Los **scripts T-SQL listos para SSMS** (copiar y ejecutar con `F5`) para sacar los números exactos de tu base recargada.
> 2. Las **respuestas técnicas cerradas** basadas en el código fuente, historial Git y fuentes oficiales para los puntos que no dependen de esa base.

---

## I. Imprescindible

### 1. Volver a correr las pruebas P1, P2, P4 y P6 en la base recargada
Para que las **Tablas 37 a 41** y **Figuras 14 a 18** salgan exactamente de la misma base que la revalidación, ejecuta este bloque T-SQL en SSMS conectado a tu base recargada y exporta cada resultado (clic derecho → *Save Results As CSV*):

```sql
-- =========================================================================
-- P1: INVENTARIO Y VOLUMEN POR CAPA (Bronce, Silver, Gold, MDM, Auditoria)
-- =========================================================================
SELECT s.name AS Esquema, t.name AS Tabla, SUM(p.rows) AS Filas
FROM sys.tables t
JOIN sys.schemas s ON t.schema_id = s.schema_id
JOIN sys.partitions p ON t.object_id = p.object_id AND p.index_id IN (0, 1)
WHERE s.name IN ('Bronce', 'Silver', 'MDM', 'Auditoria', 'Control', 'Config', 'Seguridad')
GROUP BY s.name, t.name
ORDER BY s.name, t.name;

-- Resumen por capa (Tablas 37-38)
SELECT s.name AS Esquema,
       COUNT(DISTINCT t.object_id) AS Total_Tablas,
       SUM(CASE WHEN sub.Filas > 0 THEN 1 ELSE 0 END) AS Tablas_Con_Datos,
       SUM(sub.Filas) AS Total_Filas
FROM sys.tables t
JOIN sys.schemas s ON t.schema_id = s.schema_id
JOIN (
    SELECT object_id, SUM(rows) AS Filas
    FROM sys.partitions
    WHERE index_id IN (0, 1)
    GROUP BY object_id
) sub ON sub.object_id = t.object_id
WHERE s.name IN ('Bronce', 'Silver', 'MDM', 'Auditoria', 'Control', 'Config')
GROUP BY s.name
ORDER BY s.name;

-- =========================================================================
-- P2: CALIDAD DE DATOS (Log_Carga + Cuarentena MDM)
-- =========================================================================
SELECT Estado_Proceso,
       COUNT(*) AS Total_Ejecuciones,
       SUM(ISNULL(Filas_Leidas, 0)) AS Filas_Leidas,
       SUM(ISNULL(Filas_Insertadas, 0)) AS Filas_Insertadas,
       SUM(ISNULL(Filas_Cuarentena, 0)) AS Filas_Cuarentena,
       SUM(ISNULL(Filas_Rechazadas, 0)) AS Filas_Rechazadas
FROM Auditoria.Log_Carga
GROUP BY Estado_Proceso
ORDER BY Total_Ejecuciones DESC;

SELECT Estado, COUNT(*) AS Registros
FROM MDM.Cuarentena
GROUP BY Estado
ORDER BY Registros DESC;

-- =========================================================================
-- P4: INTEGRIDAD GEOGRAFICA (SCD Tipo 2 y 0 huerfanos en Silver.Fact_*)
-- =========================================================================
SELECT Es_Vigente, COUNT(*) AS Nodos_Geografia
FROM Silver.Dim_Geografia
GROUP BY Es_Vigente;

-- Verificar huerfanos de ID_Geografia en todas las tablas Fact de Silver
DECLARE @sql NVARCHAR(MAX) = N'';
SELECT @sql = @sql +
    N'SELECT ''' + TABLE_NAME + N''' AS Tabla_Fact, ' +
    N'COUNT(*) AS Total_Filas, ' +
    N'SUM(CASE WHEN g.ID_Geografia IS NULL THEN 1 ELSE 0 END) AS Huerfanos ' +
    N'FROM Silver.' + QUOTENAME(TABLE_NAME) + N' f ' +
    N'LEFT JOIN Silver.Dim_Geografia g ON f.ID_Geografia = g.ID_Geografia UNION ALL '
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = 'Silver' AND TABLE_NAME LIKE 'Fact_%' AND COLUMN_NAME = 'ID_Geografia';

SET @sql = LEFT(@sql, LEN(@sql) - 10) + N' ORDER BY Tabla_Fact;';
EXEC sp_executesql @sql;

-- =========================================================================
-- P6: PRECISION DE PRONOSTICO SIX-WEEK VS COSECHA REAL (OE6)
-- =========================================================================
WITH Proy AS (
    SELECT t.Anio, t.Semana_ISO, SUM(CAST(p.Kg_Proyectados AS FLOAT)) AS Kg_Proyectado
    FROM Silver.Fact_Proyecciones p
    JOIN Silver.Dim_Tiempo t ON t.ID_Tiempo = p.ID_Tiempo
    WHERE p.ID_Escenario = 4
    GROUP BY t.Anio, t.Semana_ISO
),
RealC AS (
    SELECT t.Anio, t.Semana_ISO, SUM(CAST(c.Kg_Neto_MP AS FLOAT)) AS Kg_Real
    FROM Silver.Fact_Cosecha_SAP c
    JOIN Silver.Dim_Tiempo t ON t.ID_Tiempo = c.ID_Tiempo
    GROUP BY t.Anio, t.Semana_ISO
)
SELECT p.Anio, p.Semana_ISO,
       ROUND(p.Kg_Proyectado, 2) AS Kg_Proyectado,
       ROUND(r.Kg_Real, 2) AS Kg_Real,
       ROUND(ABS(p.Kg_Proyectado - r.Kg_Real), 2) AS Error_Absoluto_Kg,
       CASE WHEN r.Kg_Real > 0
            THEN ROUND(ABS(p.Kg_Proyectado - r.Kg_Real) / r.Kg_Real * 100.0, 2)
       END AS Error_Pct_Semanal
FROM Proy p
JOIN RealC r ON p.Anio = r.Anio AND p.Semana_ISO = r.Semana_ISO
ORDER BY p.Anio, p.Semana_ISO;
```

---

### 2. ¿Existe `Silver.Fact_Proyecciones` en la base nueva? (OE6 y Acción 7)
Ejecuta estas 4 líneas en tu base recargada para confirmarlo al revisor:

```sql
SELECT OBJECT_ID('Silver.Fact_Proyecciones', 'U') AS Existe_Tabla;
SELECT ID_Escenario, COUNT(*) AS Filas, MIN(ID_Tiempo) AS Desde, MAX(ID_Tiempo) AS Hasta
FROM Silver.Fact_Proyecciones
GROUP BY ID_Escenario;
```

**Cómo responder al revisor según el resultado:**
- **Si devuelve filas en `ID_Escenario = 4` (Base Six-Week):** Confirmas que `Silver.Fact_Proyecciones` **sí existe y tiene proyecciones persistidas**, y reportas el cruce semanal real de `P6` (WAPE y sesgo) aclarando la granularidad (cruce semanal agregado cuando la geografía de proyección y la de SAP operan en distintos niveles de detalle).
- **Si la tabla existe pero está con `0` filas:** Puedes ejecutar el motor Six-Week una vez desde el portal (`/proyecciones` → paso 4) o reportar honestamente en OE6 que el motor está validado en código/pruebas, quedando pendiente la carga operativa de proyecciones sobre la nueva base (cumplimiento parcial de OE6).
- *(Solo referencia del equipo local: en la base de desarrollo de esta máquina `Silver.Fact_Proyecciones` sí existe con `5,378` filas en `ID_Escenario = 4`, rango `20260306`–`20260630`, pero debes usar el dato de tu base recargada).*

---

### 3. Fechas reales del plan (Tablas 7 y 12)
Según el historial real de commits del repositorio `ProYEcto-DWH-Tes` (puedes contrastarlo con tu cronograma académico de prácticas/tesis):

| Hito real en el repositorio | Fecha (Git) | Evidencia principal |
|---|---|---|
| Inicio del proyecto y carga base DWH + ETL + Backend | `2026-11-04` | Commits `3b86b45` → `f66a7a1` |
| Estabilización ETL, reglas en BD, runner y portal | `2026-11-05` a `2026-12-10` | Migraciones `fase17`–`fase75`, Etapa 2 y Six-Week |
| Revalidación integral, fixes Red-Team P0 e Informe Final | `2026-12-11` | Commits `c86c789` → `ceed383` (`Informe_Completo_Validacion_Pipeline.md`) |

> **Acción tuya:** Verifica que las fechas de inicio/fin de tus Tablas 7 y 12 coincidan con tu calendario real de ejecución (y si el proyecto comenzó antes en fase de levantamiento/diagnóstico previo al primer commit, indícalo como *Fase 1: Diagnóstico y modelado* antes del primer commit técnico).

---

## II. Decisiones rápidas (Sí / No)

### 4. ¿Quitar de la Tabla 27 las 48 h de lectura de mapas? (Costo bajaría a S/ 14,297.06)
- **Recomendación: SÍ, quitarlas** (salvo que tengas evidencia de uso efectivo de `Cierre_Mapas_Cosecha` en tu base recargada).
- **Sustento técnico:** Aunque la ruta `cierre_mapas_cosecha` figura declarada en `ETL/bronce/rutas.py`, en la práctica no tiene procesador activo ni carga operativa en Silver. Retirar esas 48 h hace el presupuesto (`S/ 14,297.06`) 100% defendible ante un jurado que cruce costos contra entregables realmente ejecutados.

### 5. Confirmar frase: *"el diagnóstico encontró 17 tablas de staging y la implementación terminó con 23"*
- **Recomendación: SÍ, confirmar la frase con una nota aclaratoria breve si alguien revisa SSMS.**
- **Sustento técnico exacto:**
  - El motor ETL (`ETL/bronce/rutas.py`, diccionario `RUTAS`) define exactamente **23 tablas/fuentes activas de staging en capa Bronce**.
  - *(Nota por si el revisor cuenta objetos físicos en SSMS:* en el esquema `Bronce` pueden aparecer 2 tablas históricas/auxiliares adicionales —`Dashboard` y `Fenologia`— fuera del diccionario operativo de 23 fuentes. Conviene redactarlo como: **"el diagnóstico encontró 17 tablas de staging y la implementación consolidó 23 fuentes operativas en capa Bronce"**).*

### 6. Vistas Gold y tablero de Power BI: ¿volver a crearlas o dejarlas como pendientes?
- **Recomendación:**
  - **Vistas Gold (`Gold.Mart_*`):** **Verificar primero en tu base recargada** con la consulta de abajo — en el proyecto ya están versionadas en `ETL/sql_migrations/fase68_gold_marts_a_vistas.sql` y `fase70_consolidar_vistas_gold.sql` (**14 vistas `Gold.Mart_*`**). Si faltaran, se recrean en segundos ejecutando `fase68` y `fase70`, así que **NO conviene dejarlas como pendientes**; déjalas **implementadas**.
  - **Tablero de Power BI (`.pbix` / vistas `PowerBI.vw_*`):** **Dejarlo como pendiente / trabajo futuro** (o validar solo si vas a abrir y actualizar el `.pbix` contra tu base recargada). En la inspección local, varias vistas legacy `PowerBI.vw_*` referencian columnas renombradas en fases posteriores; si no vas a reconstruir el `.pbix`, es mucho más sólido y honesto declarar la capa **Gold** lista y el **tablero Power BI** como integración pendiente (ya cubierta operativamente por el portal web).

```sql
-- Verificar vistas Gold existentes en tu base recargada
SELECT TABLE_SCHEMA, TABLE_NAME
FROM INFORMATION_SCHEMA.VIEWS
WHERE TABLE_SCHEMA IN ('Gold', 'PowerBI')
ORDER BY TABLE_SCHEMA, TABLE_NAME;
```

---

## III. Para completar anexos

### 7. Fichas del Anexo A llenadas por usuarios reales
- **Requiere acción humana directa (no se puede generar automáticamente):** deben ser completadas y firmadas/validadas por usuarios reales de ACP (ej. analista MDM, evaluador/supervisor de campo o jefe de proyecciones).
- Sugerencia práctica: reúne entre **3 y 5 fichas** reales con fecha coherente con la etapa de validación, rol real del participante y observaciones genuinas (no todas con puntaje perfecto 5/5 para mayor credibilidad ante el jurado).

---

### 8. Diagrama Entidad-Relación y Diccionario de Datos

#### A. Diagrama Entidad-Relación simplificado del núcleo Silver (Modelo Estrella / Constelación)
Basado en las **78 llaves foráneas reales** de `Silver` (puedes renderizarlo o complementarlo con las capturas de SSMS *Database Diagrams*):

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

    Dim_Geografia ||--o{ Fact_Conteo_Fenologico : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Ciclos_Fenologicos : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Evaluacion_Pesos : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Peladas : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Cosecha_SAP : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Proyecciones : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Censo_Plantas : "ID_Geografia"
    Dim_Geografia ||--o{ Fact_Tasa_Crecimiento_Brotes : "ID_Geografia"

    Dim_Variedad ||--o{ Fact_Conteo_Fenologico : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Evaluacion_Pesos : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Peladas : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Cosecha_SAP : "ID_Variedad"
    Dim_Variedad ||--o{ Fact_Proyecciones : "ID_Variedad"

    Dim_Campana ||--o{ Dim_Tiempo : "ID_Campana"
    Dim_Campana ||--o{ Fact_Cosecha_SAP : "ID_Campana"
    Dim_Campana ||--o{ Fact_Proyecciones : "ID_Campana"
    Dim_Campana ||--o{ Bridge_Geografia_Campana : "ID_Campana"
    Dim_Geografia ||--o{ Bridge_Geografia_Campana : "ID_Geografia"

    Dim_Personal ||--o{ Fact_Conteo_Fenologico : "ID_Personal"
    Dim_Personal ||--o{ Fact_Evaluacion_Pesos : "ID_Personal"
    Dim_Personal ||--o{ Fact_Peladas : "ID_Personal"

    Dim_Estado_Fenologico ||--o{ Fact_Conteo_Fenologico : "ID_Estado_Fenologico"
    Dim_Estado_Fenologico ||--o{ Fact_Peladas : "ID_Estado_Fenologico"
    Dim_Escenario_Proyeccion ||--o{ Fact_Proyecciones : "ID_Escenario"
    Dim_Estado_Workflow ||--o{ Fact_Proyecciones : "ID_Workflow"
```

#### B. Script T-SQL para exportar el Diccionario de Datos completo desde SSMS (Anexo)
Ejecuta esto en tu base recargada y guarda el resultado como CSV/Excel para el anexo:

```sql
SELECT
    c.TABLE_SCHEMA AS Esquema,
    c.TABLE_NAME   AS Tabla,
    c.ORDINAL_POSITION AS Orden,
    c.COLUMN_NAME  AS Columna,
    c.DATA_TYPE +
        CASE
            WHEN c.CHARACTER_MAXIMUM_LENGTH = -1 THEN '(MAX)'
            WHEN c.CHARACTER_MAXIMUM_LENGTH IS NOT NULL THEN '(' + CAST(c.CHARACTER_MAXIMUM_LENGTH AS VARCHAR(10)) + ')'
            WHEN c.NUMERIC_PRECISION IS NOT NULL AND c.DATA_TYPE IN ('decimal','numeric')
                 THEN '(' + CAST(c.NUMERIC_PRECISION AS VARCHAR(10)) + ',' + CAST(c.NUMERIC_SCALE AS VARCHAR(10)) + ')'
            ELSE ''
        END AS Tipo_Dato,
    c.IS_NULLABLE  AS Permite_Null,
    CASE WHEN pk.COLUMN_NAME IS NOT NULL THEN 'PK' ELSE '' END AS Clave_Primaria,
    ISNULL(fk.Tabla_Referenciada, '') AS Clave_Foranea
FROM INFORMATION_SCHEMA.COLUMNS c
LEFT JOIN (
    SELECT ku.TABLE_SCHEMA, ku.TABLE_NAME, ku.COLUMN_NAME
    FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
    JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE ku ON tc.CONSTRAINT_NAME = ku.CONSTRAINT_NAME
    WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
) pk ON pk.TABLE_SCHEMA = c.TABLE_SCHEMA AND pk.TABLE_NAME = c.TABLE_NAME AND pk.COLUMN_NAME = c.COLUMN_NAME
LEFT JOIN (
    SELECT sp.name AS Esquema, tp.name AS Tabla, cp.name AS Columna,
           sr.name + '.' + tr.name + '(' + cr.name + ')' AS Tabla_Referenciada
    FROM sys.foreign_key_columns fkc
    JOIN sys.tables tp ON fkc.parent_object_id = tp.object_id
    JOIN sys.schemas sp ON tp.schema_id = sp.schema_id
    JOIN sys.columns cp ON fkc.parent_object_id = cp.object_id AND fkc.parent_column_id = cp.column_id
    JOIN sys.tables tr ON fkc.referenced_object_id = tr.object_id
    JOIN sys.schemas sr ON tr.schema_id = sr.schema_id
    JOIN sys.columns cr ON fkc.referenced_object_id = cr.object_id AND fkc.referenced_column_id = cr.column_id
) fk ON fk.Esquema = c.TABLE_SCHEMA AND fk.Tabla = c.TABLE_NAME AND fk.Columna = c.COLUMN_NAME
WHERE c.TABLE_SCHEMA IN ('Bronce', 'Silver', 'Gold', 'MDM', 'Auditoria', 'Control', 'Config')
ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION;
```

---

### 9. Cómo calcula Six-Week la proyección, explicado en palabras (sin fórmulas)
*(Texto listo para adaptar directo en la sección de metodología o marco técnico de la tesis, fiel a `backend/dominio/proyecciones.py`):*

> El modelo **Six-Week** estima cuántos kilogramos de arándano se cosecharán en cada una de las próximas seis semanas a partir de una fecha de corte, combinando cuatro fuentes de datos de campo ya limpiadas en la capa Silver: el **conteo fenológico de frutos**, la evaluación de **plantas productivas (peladas)**, el **peso promedio de baya** y el **censo de plantas** por unidad geográfica y variedad.
>
> En primer lugar, el motor toma el conteo de campo registrado en cada unidad geográfica (fundo, módulo, turno y válvula) y agrupa los frutos según su etapa de maduración actual: desde fruto ya cosechable y maduro hasta crema, fase 2, fase 1, verde y baya pequeña. Como los frutos no maduran todos al mismo tiempo, el sistema aplica una **matriz de transición biológica** configurable que reparte qué proporción de cada estado fenológico alcanzará el punto de cosecha en la semana 1, semana 2 y así sucesivamente hasta la semana 6 (los frutos más avanzados se proyectan a las primeras semanas y los más verdes a las semanas finales).
>
> A continuación, el motor ajusta esa cantidad esperada de frutos por tres factores agronómicos: (a) el número de plantas vivas censadas en la unidad, (b) el porcentaje de plantas realmente productivas medido en la evaluación de peladas —el cual evoluciona ligeramente semana a semana según un ajuste biológico predefinido— y (c) un factor de merma o caída natural que reduce la fruta esperada a partir de la tercera semana para reflejar pérdidas propias del cultivo en campo.
>
> Con el número neto de frutos proyectados para cada semana, el sistema convierte los frutos en kilogramos utilizando el peso promedio de baya correspondiente a esa semana, módulo y variedad. Si no existe una medición exacta para esa semana y módulo, el motor busca de forma ordenada el promedio de la variedad en esa semana, la medición más reciente disponible del módulo, el promedio histórico de la variedad o, en último caso, un peso de respaldo estándar.
>
> Finalmente, además del escenario base, el sistema genera automáticamente un escenario pesimista y uno optimista aplicando márgenes porcentuales configurables sobre el volumen proyectado, y guarda los resultados semanalmente en la tabla de hechos de proyecciones para su comparación posterior contra la cosecha real registrada en SAP.

---

### 10. Fuentes oficiales para datos de la empresa (Agrícola Cerro Prieto S.A. — ACP)
Para sustentar en el Capítulo I / Realidad Problemática los datos corporativos de **Agrícola Cerro Prieto S.A. (ACP)** (superficie cultivada y trabajadores), usa estas fuentes oficiales y públicas verificables:

| Dato corporativo | Cifra de referencia | Fuente oficial / pública para citar |
|---|---|---|
| **Superficie agrícola total** | Más de **4,500 hectáreas** desarrolladas mediante irrigación privada entre los valles de Jequetepeque y Zaña (La Libertad / Lambayeque). | Portal institucional de **Agrícola Cerro Prieto S.A.** ([https://www.acpagro.com](https://www.acpagro.com)) y portal de su matriz **Corporación Financiera de Inversiones (CFI)** ([https://www.cfi.com.pe](https://www.cfi.com.pe)). |
| **Cultivo de arándanos y expansión** | Operación agroexportadora de palta Hass, arándanos, uva de mesa y espárragos, con planes de expansión y recambio varietal de más de **1,000 hectáreas** en arándanos. | Memorias Anuales y Hechos de Importancia en la **Superintendencia del Mercado de Valores (SMV)** ([https://www.smv.gob.pe](https://www.smv.gob.pe)) / **Bolsa de Valores de Lima (BVL)** ([https://www.bvl.com.pe](https://www.bvl.com.pe)); notas sectoriales en *Redagrícola* y *Agraria.pe*. |
| **Fuerza laboral (trabajadores)** | Más de **14,000 trabajadores** formales en picos de campaña de cosecha y empaque (variable según estacionalidad). | Memoria Anual / Reporte de Sostenibilidad de ACP y notas institucionales publicadas en *Redagrícola* y *Gestión*. |

> **Recomendación para cita APA en tesis:** Descarga el PDF de la **última Memoria Anual de Agrícola Cerro Prieto S.A.** (o el reporte de clasificación de riesgo / estados financieros auditados) desde `smv.gob.pe` buscando por razón social *"Agrícola Cerro Prieto S.A."*, y cita directamente la página exacta de ese PDF oficial para el dato de hectáreas y trabajadores del último año cerrado.
