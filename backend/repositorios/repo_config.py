"""
repositorios/repo_config.py
============================
Consultas de solo lectura sobre Config.Reglas_Validacion y Config.Parametros_Pipeline.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from nucleo.conexion import obtener_engine
from nucleo.excepciones import ErrorBaseDatos
from nucleo.logging import obtener_logger

log = obtener_logger(__name__)


def listar_reglas(pagina: int = 1, tamano: int = 20) -> dict:
    offset = (pagina - 1) * tamano
    try:
        with obtener_engine().connect() as con:
            total = con.execute(text("SELECT COUNT(*) FROM Config.Reglas_Validacion")).scalar() or 0
            filas = con.execute(text("""
                SELECT
                    ID_Regla        AS id_regla,
                    Tabla_Destino   AS tabla_destino,
                    Columna         AS columna,
                    Tipo_Validacion AS tipo_validacion,
                    Valor_Min       AS valor_min,
                    Valor_Max       AS valor_max,
                    Accion          AS accion,
                    Activo          AS activo
                FROM Config.Reglas_Validacion
                ORDER BY Tabla_Destino, Columna
                OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
            """), {"offset": offset, "tamano": tamano}).fetchall()
            # KPIs rápidos
            kpis_raw = con.execute(text("""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN Activo = 1 THEN 1 ELSE 0 END) AS activas
                FROM Config.Reglas_Validacion
            """)).fetchone()

            total_kpis = kpis_raw.total or 0
            activas = kpis_raw.activas or 0

        return {
            "total": total,
            "pagina": pagina,
            "tamano": tamano,
            "kpis": {
                "total": total_kpis,
                "activas": activas,
                "inactivas": total_kpis - activas
            },
            "datos": [dict(f._mapping) for f in filas],
        }
    except SQLAlchemyError:
        log.exception("Error al listar reglas de validación")
        raise ErrorBaseDatos()


def listar_parametros(pagina: int = 1, tamano: int = 20) -> dict:
    offset = (pagina - 1) * tamano
    try:
        with obtener_engine().connect() as con:
            total = con.execute(text("SELECT COUNT(*) FROM Config.Parametros_Pipeline")).scalar() or 0
            filas = con.execute(text("""
                SELECT
                    Nombre_Parametro AS nombre_parametro,
                    Valor            AS valor,
                    Descripcion      AS descripcion,
                    CONVERT(varchar, Fecha_Modificacion, 120) AS fecha_modificacion
                FROM Config.Parametros_Pipeline
                ORDER BY Nombre_Parametro
                OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
            """), {"offset": offset, "tamano": tamano}).fetchall()
        return {
            "total": total, "pagina": pagina, "tamano": tamano,
            "datos": [dict(f._mapping) for f in filas],
        }
    except SQLAlchemyError:
        log.exception("Error al listar parámetros del pipeline")
        raise ErrorBaseDatos()
def actualizar_parametro(nombre: str, valor: str, modificado_por: str) -> bool:
    try:
        with obtener_engine().begin() as con:
            rows = con.execute(text("""
                UPDATE Config.Parametros_Pipeline
                SET Valor = :valor,
                    Fecha_Modificacion = GETDATE(),
                    Modificado_Por = :usuario
                WHERE Nombre_Parametro = :nombre
            """), {
                "valor": valor,
                "usuario": modificado_por,
                "nombre": nombre
            }).rowcount
            return rows > 0
    except SQLAlchemyError:
        log.exception("Error al actualizar parámetro", extra={"nombre": nombre})
        raise ErrorBaseDatos()


def insertar_regla(payload: dict) -> dict:
    try:
        with obtener_engine().begin() as con:
            row = con.execute(
                text("""
                    INSERT INTO Config.Reglas_Validacion (
                        Tabla_Destino, Columna, Valor_Min, Valor_Max,
                        Tipo_Validacion, Accion, Activo, Fecha_Creacion
                    )
                    OUTPUT
                        INSERTED.ID_Regla        AS id_regla,
                        INSERTED.Tabla_Destino   AS tabla_destino,
                        INSERTED.Columna         AS columna,
                        INSERTED.Tipo_Validacion AS tipo_validacion,
                        INSERTED.Valor_Min       AS valor_min,
                        INSERTED.Valor_Max       AS valor_max,
                        INSERTED.Accion          AS accion,
                        INSERTED.Activo          AS activo
                    VALUES (:tabla, :col, :vmin, :vmax, :tipo, :accion, :activo, GETDATE())
                """),
                {
                    "tabla": payload["tabla_destino"].strip(),
                    "col": payload["columna"].strip(),
                    "vmin": payload.get("valor_min"),
                    "vmax": payload.get("valor_max"),
                    "tipo": payload["tipo_validacion"].strip(),
                    "accion": payload["accion"].strip(),
                    "activo": 1 if payload.get("activo", True) else 0,
                },
            ).fetchone()
        return dict(row._mapping)
    except SQLAlchemyError:
        log.exception("Error al insertar regla de validación")
        raise ErrorBaseDatos()


def actualizar_regla(clave: str, patch: dict) -> dict | None:
    try:
        with obtener_engine().begin() as con:
            if clave.isdigit():
                where_sql, where_params = "ID_Regla = :id", {"id": int(clave)}
            else:
                partes = clave.split("::")
                if len(partes) < 2:
                    return None
                where_sql = "Tabla_Destino = :t AND Columna = :c"
                where_params = {"t": partes[0], "c": partes[1]}

            actual = con.execute(
                text(f"""
                    SELECT TOP 1
                        ID_Regla, Tabla_Destino, Columna, Tipo_Validacion,
                        Valor_Min, Valor_Max, Accion, Activo
                    FROM Config.Reglas_Validacion
                    WHERE {where_sql}
                """),
                where_params,
            ).fetchone()
            if actual is None:
                return None

            m = dict(actual._mapping)
            merged = {
                "id": int(m["ID_Regla"]),
                "tabla": (patch.get("tabla_destino") or m["Tabla_Destino"]).strip(),
                "col": (patch.get("columna") or m["Columna"]).strip(),
                "tipo": (patch.get("tipo_validacion") or m["Tipo_Validacion"]).strip(),
                "vmin": patch["valor_min"] if "valor_min" in patch else m["Valor_Min"],
                "vmax": patch["valor_max"] if "valor_max" in patch else m["Valor_Max"],
                "accion": (patch.get("accion") or m["Accion"]).strip(),
                "activo": 1 if (patch["activo"] if "activo" in patch else bool(m["Activo"])) else 0,
            }
            row = con.execute(
                text("""
                    UPDATE Config.Reglas_Validacion
                    SET Tabla_Destino = :tabla,
                        Columna = :col,
                        Tipo_Validacion = :tipo,
                        Valor_Min = :vmin,
                        Valor_Max = :vmax,
                        Accion = :accion,
                        Activo = :activo,
                        Fecha_Modificacion = GETDATE()
                    OUTPUT
                        INSERTED.ID_Regla        AS id_regla,
                        INSERTED.Tabla_Destino   AS tabla_destino,
                        INSERTED.Columna         AS columna,
                        INSERTED.Tipo_Validacion AS tipo_validacion,
                        INSERTED.Valor_Min       AS valor_min,
                        INSERTED.Valor_Max       AS valor_max,
                        INSERTED.Accion          AS accion,
                        INSERTED.Activo          AS activo
                    WHERE ID_Regla = :id
                """),
                merged,
            ).fetchone()
        return dict(row._mapping) if row else None
    except SQLAlchemyError:
        log.exception("Error al actualizar regla de validación", extra={"clave": clave})
        raise ErrorBaseDatos()
