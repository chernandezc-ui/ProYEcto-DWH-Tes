-- =============================================================================
-- FASE 73: Simplificar la base - quitar lo que nada usa o solo se rellena
--
-- Decisiones (auditoria de uso, 2026-11-24):
--  1. Capa Gold y esquema PowerBI: Power BI ya no consume de ellas. Se eliminan
--     TODAS las vistas de los esquemas Gold y PowerBI (los marts eran vistas).
--     Se conservan los esquemas vacios para poder recrearlas despues.
--  2. Bridges que solo se escriben (nadie los lee): Silver.Bridge_Geografia_Campana y
--     Silver.Bridge_Geografia_Campana_Condicion, junto con los 10 procedimientos que
--     los rellenan. Se CONSERVA Silver.Bridge_Modulo_Campana (la usa el ETL).
--  3. Tablas heredadas, duplicadas o vacias sin ninguna referencia en codigo ni en la base.
--  4. dbo.CurvasProduccion_Distribucion (sin referencias; eliminada por decision del usuario).
--  5. Estado de planta: dos tablas hacian lo mismo (Silver.Dim_Estado_Planta y
--     Silver.dim_Estado_Plantas). Se conserva la que tiene la clave foranea de
--     Fact_Censo_Plantas y se renombra a Silver.Dim_Estado_Planta.
--
-- Idempotente: cada paso comprueba que el objeto exista.
-- =============================================================================

-- 1. Vistas de Gold y PowerBI -------------------------------------------------
DECLARE @sql NVARCHAR(MAX) = N'';
SELECT @sql += N'DROP VIEW ' + QUOTENAME(s.name) + N'.' + QUOTENAME(v.name) + N';' + CHAR(10)
FROM sys.views v
JOIN sys.schemas s ON s.schema_id = v.schema_id
WHERE s.name IN (N'PowerBI', N'Gold');
IF LEN(@sql) > 0 EXEC sp_executesql @sql;
GO

-- 2. Procedimientos que rellenan los bridges ------------------------------------
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geografia_Campana_Vegetativa;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geografia_Campana_Conteo_Fenologico;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geografia_Campana_Evaluacion_Pesos;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geografia_Campana_Censo_Plantas;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geografia_Campana_Floracion;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geografia_Campana_Fisiologia;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geografia_Campana_Tasa_Crecimiento;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geo_Campana_Condicion;
DROP PROCEDURE IF EXISTS MDM.usp_Popular_Bridge_Geo_Campana_Condicion_Cosecha;
DROP PROCEDURE IF EXISTS MDM.usp_Backfill_FK_Fact_Tasa_Crecimiento;
GO

-- 3. Tablas sin uso --------------------------------------------------------------
DROP TABLE IF EXISTS Silver.Bridge_Geografia_Campana;
DROP TABLE IF EXISTS Silver.Bridge_Geografia_Campana_Condicion;
DROP TABLE IF EXISTS Silver.Fact_Peladas_Old;
DROP TABLE IF EXISTS Silver.Fact_Conteo_Frutas;
DROP TABLE IF EXISTS Bronce.Dashboard;
DROP TABLE IF EXISTS Config.Analogos_Variedades;
DROP TABLE IF EXISTS Config.Calendario_Entregables;
DROP TABLE IF EXISTS MDM.Catalogo_Personal;
DROP TABLE IF EXISTS Auditoria.Cambios_Portal;
DROP TABLE IF EXISTS Auditoria.Log_Versiones_Modelo;
DROP TABLE IF EXISTS dbo.CurvasProduccion_Distribucion;
GO

-- 4. Estado de planta: una sola dimension -------------------------------------
DROP TABLE IF EXISTS Silver.Dim_Estado_Planta;      -- la copia de 2 columnas, sin claves foraneas
GO
IF OBJECT_ID('Silver.dim_Estado_Plantas', 'U') IS NOT NULL
   AND OBJECT_ID('Silver.Dim_Estado_Planta', 'U') IS NULL
    EXEC sp_rename 'Silver.dim_Estado_Plantas', 'Dim_Estado_Planta';
GO
