-- ============================================================================
-- fase72_programacion_etl_y_personal_activo.sql
-- ============================================================================
-- Objetivo: versionar el DDL que antes el backend ejecutaba en caliente.
--   1. Control.Programacion_ETL  -> /api/v1/etl/programaciones
--   2. Silver.Dim_Personal.Es_Activo -> alta/baja lógica de operarios
--
-- Idempotente: reejecutable sin efectos secundarios.
-- El ALTER sobre Silver.Dim_Personal toma un lock Sch-M breve: aplicar fuera
-- de una corrida ETL activa.
-- ============================================================================

SET NOCOUNT ON;

IF OBJECT_ID('Control.Programacion_ETL', 'U') IS NULL
BEGIN
    CREATE TABLE Control.Programacion_ETL (
        ID_Programacion       INT IDENTITY(1,1) PRIMARY KEY,
        Nombre                NVARCHAR(150) NOT NULL,
        Descripcion           NVARCHAR(500) NULL,
        Activo                BIT NOT NULL DEFAULT 1,
        Tipo_Frecuencia       VARCHAR(30) NOT NULL,
        Zona_Horaria          VARCHAR(64) NOT NULL DEFAULT 'America/Lima',
        Hora_Ejecucion        VARCHAR(8) NULL,
        Dias_Semana_Json      NVARCHAR(200) NOT NULL DEFAULT '[]',
        Intervalo_Horas       INT NULL,
        Modo_Ejecucion        VARCHAR(20) NOT NULL DEFAULT 'completo',
        Facts_Json            NVARCHAR(MAX) NOT NULL DEFAULT '[]',
        Incluir_Dependencias  BIT NOT NULL DEFAULT 1,
        Refrescar_Gold        BIT NOT NULL DEFAULT 1,
        Forzar_Relectura      BIT NOT NULL DEFAULT 0,
        Max_Reintentos        INT NOT NULL DEFAULT 1,
        Timeout_Seg           INT NOT NULL DEFAULT 3600,
        Evitar_Solapamiento   BIT NOT NULL DEFAULT 1,
        Ultima_Ejecucion_UTC  DATETIME2 NULL,
        Proxima_Ejecucion_UTC DATETIME2 NULL,
        Ultima_Corrida_ID     VARCHAR(36) NULL,
        Ultimo_Estado         VARCHAR(30) NULL,
        Creado_Por            VARCHAR(100) NOT NULL,
        Actualizado_Por       VARCHAR(100) NOT NULL,
        Fecha_Creacion        DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
        Fecha_Actualizacion   DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
END;
GO

IF COL_LENGTH('Silver.Dim_Personal', 'Es_Activo') IS NULL
    ALTER TABLE Silver.Dim_Personal ADD Es_Activo BIT NOT NULL
        CONSTRAINT DF_Dim_Personal_Es_Activo DEFAULT 1;
GO
