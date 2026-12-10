"""
repositorios/repo_log_acceso.py
================================
SQL de escritura hacia Auditoria.Log_Acceso.

Todos los métodos fallan silenciosamente — la auditoría de acceso
nunca debe bloquear el flujo principal de la aplicación.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from nucleo.conexion import obtener_engine
from nucleo.excepciones import ErrorBaseDatos
from nucleo.logging import obtener_logger

log = obtener_logger(__name__)


def registrar_acceso(
    nombre_usuario: str,
    accion: str,
    resultado: str,
    endpoint: str | None = None,
    request_id: str | None = None,
    ip_origen: str | None = None,
    detalle: str | None = None,
) -> None:
    """
    Inserta un registro en Auditoria.Log_Acceso.
    Falla silenciosamente — nunca propaga excepciones.

    resultado: 'OK' | 'DENEGADO' | 'ERROR'
    """
    try:
        with obtener_engine().begin() as con:
            con.execute(
                text("""
                    INSERT INTO Auditoria.Log_Acceso
                        (Nombre_Usuario, Accion, Endpoint, Request_ID,
                         IP_Origen, Resultado, Detalle, Fecha_Accion)
                    VALUES
                        (:usuario, :accion, :endpoint, :request_id,
                         :ip, :resultado, :detalle, :fecha)
                """),
                {
                    "usuario":    nombre_usuario,
                    "accion":     accion[:200],
                    "endpoint":   (endpoint or "")[:300],
                    "request_id": (request_id or "")[:50],
                    "ip":         (ip_origen or "")[:50],
                    "resultado":  resultado[:20],
                    "detalle":    (detalle or "")[:500],
                    "fecha":      datetime.now(),
                },
            )
    except SQLAlchemyError:
        log.warning(
            "No se pudo registrar acceso en auditoría",
            extra={"usuario": nombre_usuario, "accion": accion},
        )


def listar_accesos(
    pagina: int = 1,
    tamano: int = 50,
    usuario: str | None = None,
    accion: str | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
) -> dict:
    offset = (pagina - 1) * tamano
    conds = ["1=1"]
    params: dict = {"offset": offset, "tamano": tamano}
    if usuario and usuario.strip():
        conds.append("Nombre_Usuario LIKE :usuario")
        params["usuario"] = f"%{usuario.strip()}%"
    if accion and accion.strip():
        conds.append("Accion LIKE :accion")
        params["accion"] = f"%{accion.strip()}%"
    if desde is not None:
        conds.append("Fecha_Accion >= :desde")
        params["desde"] = desde
    if hasta is not None:
        conds.append("Fecha_Accion <= :hasta")
        params["hasta"] = hasta
    where_sql = "WHERE " + " AND ".join(conds)

    try:
        with obtener_engine().connect() as con:
            total = int(
                con.execute(text(f"SELECT COUNT(*) FROM Auditoria.Log_Acceso WITH (NOLOCK) {where_sql}"), params).scalar() or 0
            )
            if total == 0:
                return {"items": [], "total": 0, "pagina": pagina, "tamano": tamano}
            filas = con.execute(
                text(f"""
                    SELECT
                        ID_Acceso      AS id_acceso,
                        CONVERT(VARCHAR(19), Fecha_Accion, 126) AS fecha,
                        Nombre_Usuario AS nombre_usuario,
                        Accion         AS accion,
                        Endpoint       AS ruta,
                        Request_ID     AS request_id,
                        IP_Origen      AS ip,
                        Resultado      AS resultado,
                        Detalle        AS detalle
                    FROM Auditoria.Log_Acceso WITH (NOLOCK)
                    {where_sql}
                    ORDER BY Fecha_Accion DESC, ID_Acceso DESC
                    OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
                """),
                params,
            ).fetchall()
        items = []
        for f in filas:
            d = dict(f._mapping)
            res = str(d.pop("resultado", "OK")).upper()
            d["estado_http"] = 200 if res == "OK" else (403 if res == "DENEGADO" else 500)
            d["rol"] = None
            d["modulo"] = None
            d["metodo"] = None
            items.append(d)
        return {"items": items, "total": total, "pagina": pagina, "tamano": tamano}
    except SQLAlchemyError:
        log.exception("Error al listar Auditoria.Log_Acceso")
        raise ErrorBaseDatos()


def obtener_frescura_tablas(ventana_horas: int = 24) -> list[dict]:
    try:
        with obtener_engine().connect() as con:
            filas = con.execute(
                text("""
                    WITH Ultima AS (
                        SELECT
                            Tabla_Destino,
                            COALESCE(Fecha_Fin, Fecha_Inicio) AS ultima_carga,
                            ISNULL(Filas_Insertadas, 0)       AS filas,
                            Estado_Proceso,
                            DATEDIFF(MINUTE, COALESCE(Fecha_Fin, Fecha_Inicio), GETDATE()) / 60.0 AS atraso_horas,
                            ROW_NUMBER() OVER (PARTITION BY Tabla_Destino ORDER BY Fecha_Inicio DESC, ID_Log_Carga DESC) AS rn
                        FROM Auditoria.Log_Carga WITH (NOLOCK)
                    )
                    SELECT
                        Tabla_Destino AS tabla,
                        CONVERT(VARCHAR(19), ultima_carga, 126) AS ultima_carga,
                        filas,
                        Estado_Proceso AS estado_raw,
                        CAST(atraso_horas AS FLOAT) AS atraso_horas
                    FROM Ultima
                    WHERE rn = 1
                    ORDER BY atraso_horas DESC, Tabla_Destino ASC
                """)
            ).fetchall()
        resultado = []
        for f in filas:
            d = dict(f._mapping)
            atraso = round(float(d["atraso_horas"] or 0.0), 2)
            raw = str(d.pop("estado_raw") or "").upper()
            estado = raw if raw in ("ERROR", "TIMEOUT", "EN_PROCESO") else ("OK" if atraso <= ventana_horas else "DEGRADADO")
            d["atraso_horas"] = atraso
            d["estado"] = estado
            resultado.append(d)
        return resultado
    except SQLAlchemyError:
        log.exception("Error al calcular frescura de tablas")
        raise ErrorBaseDatos()
