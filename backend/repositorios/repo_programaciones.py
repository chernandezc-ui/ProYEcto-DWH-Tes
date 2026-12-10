"""CRUD de programaciones ETL en Control.Programacion_ETL (migración fase72)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from nucleo.conexion import obtener_engine
from nucleo.excepciones import ErrorBaseDatos, ErrorRecursoNoEncontrado
from nucleo.logging import obtener_logger

log = obtener_logger(__name__)
_ERROR_BD = "Error en Control.Programacion_ETL. Verifique que la migración fase72 esté aplicada."

_DIAS = {"LUN": 0, "MAR": 1, "MIE": 2, "JUE": 3, "VIE": 4, "SAB": 5, "DOM": 6}


def _calcular_proxima_utc(
    activo: bool,
    tipo_frecuencia: str,
    hora_ejecucion: str | None,
    intervalo_horas: int | None,
    zona_horaria: str | None = "America/Lima",
    dias_semana: list[str] | None = None,
    ahora_utc: datetime | None = None,
) -> datetime | None:
    """Próxima ejecución en UTC naive; hora y días se interpretan en `zona_horaria`."""
    if not activo:
        return None
    ahora = ahora_utc or datetime.now(tz=timezone.utc)
    if tipo_frecuencia == "INTERVALO_HORAS":
        return (ahora + timedelta(hours=max(1, int(intervalo_horas or 6)))).replace(tzinfo=None)
    try:
        tz = ZoneInfo(zona_horaria or "America/Lima")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("America/Lima")
    local = ahora.astimezone(tz)
    try:
        hh, mm = (int(p) for p in (hora_ejecucion or "06:00").split(":")[:2])
    except ValueError:
        hh, mm = 6, 0
    permitidos = {_DIAS[d.upper()] for d in (dias_semana or []) if d.upper() in _DIAS}
    if tipo_frecuencia != "SEMANAL" or not permitidos:
        permitidos = set(range(7))
    candidata = local.replace(hour=hh % 24, minute=mm % 60, second=0, microsecond=0)
    for _ in range(8):
        if candidata > local and candidata.weekday() in permitidos:
            break
        candidata += timedelta(days=1)
    return candidata.astimezone(timezone.utc).replace(tzinfo=None)


def _fila_a_dict(row) -> dict:
    m = dict(row._mapping)
    return {
        "id_programacion": int(m["ID_Programacion"]),
        "nombre": m["Nombre"],
        "descripcion": m["Descripcion"],
        "activo": bool(m["Activo"]),
        "tipo_frecuencia": m["Tipo_Frecuencia"],
        "zona_horaria": m["Zona_Horaria"],
        "hora_ejecucion": m["Hora_Ejecucion"],
        "dias_semana": json.loads(m["Dias_Semana_Json"] or "[]"),
        "intervalo_horas": m["Intervalo_Horas"],
        "modo_ejecucion": m["Modo_Ejecucion"],
        "facts": json.loads(m["Facts_Json"] or "[]"),
        "incluir_dependencias": bool(m["Incluir_Dependencias"]),
        "refrescar_gold": bool(m["Refrescar_Gold"]),
        "forzar_relectura": bool(m["Forzar_Relectura"]),
        "max_reintentos": int(m["Max_Reintentos"]),
        "timeout_seg": int(m["Timeout_Seg"]),
        "evitar_solapamiento": bool(m["Evitar_Solapamiento"]),
        "ultima_ejecucion_utc": m["Ultima_Ejecucion_UTC"].isoformat() + "Z" if m["Ultima_Ejecucion_UTC"] else None,
        "proxima_ejecucion_utc": m["Proxima_Ejecucion_UTC"].isoformat() + "Z" if m["Proxima_Ejecucion_UTC"] else None,
        "ultima_corrida_id": m["Ultima_Corrida_ID"],
        "ultimo_estado": m["Ultimo_Estado"],
        "creado_por": m["Creado_Por"],
        "actualizado_por": m["Actualizado_Por"],
    }


def listar_programaciones() -> list[dict]:
    try:
        with obtener_engine().connect() as con:
            filas = con.execute(
                text("SELECT * FROM Control.Programacion_ETL ORDER BY Activo DESC, ID_Programacion DESC")
            ).fetchall()
        return [_fila_a_dict(f) for f in filas]
    except SQLAlchemyError:
        log.exception("Error al listar programaciones ETL")
        raise ErrorBaseDatos(_ERROR_BD)


def obtener_programacion(id_programacion: int) -> dict:
    try:
        with obtener_engine().connect() as con:
            fila = con.execute(
                text("SELECT * FROM Control.Programacion_ETL WHERE ID_Programacion = :id"),
                {"id": id_programacion},
            ).fetchone()
        if fila is None:
            raise ErrorRecursoNoEncontrado(f"Programación ETL #{id_programacion}")
        return _fila_a_dict(fila)
    except ErrorRecursoNoEncontrado:
        raise
    except SQLAlchemyError:
        log.exception("Error al obtener programación ETL", extra={"id": id_programacion})
        raise ErrorBaseDatos(_ERROR_BD)


def crear_programacion(datos: dict, usuario: str) -> dict:
    proxima = _calcular_proxima_utc(
        bool(datos.get("activo", True)),
        str(datos.get("tipo_frecuencia", "DIARIO")),
        datos.get("hora_ejecucion"),
        datos.get("intervalo_horas"),
        datos.get("zona_horaria"),
        datos.get("dias_semana"),
    )
    try:
        with obtener_engine().begin() as con:
            fila = con.execute(
                text("""
                    INSERT INTO Control.Programacion_ETL (
                        Nombre, Descripcion, Activo, Tipo_Frecuencia, Zona_Horaria,
                        Hora_Ejecucion, Dias_Semana_Json, Intervalo_Horas, Modo_Ejecucion,
                        Facts_Json, Incluir_Dependencias, Refrescar_Gold, Forzar_Relectura,
                        Max_Reintentos, Timeout_Seg, Evitar_Solapamiento,
                        Proxima_Ejecucion_UTC, Creado_Por, Actualizado_Por
                    )
                    OUTPUT INSERTED.*
                    VALUES (
                        :nombre, :desc, :activo, :freq, :tz,
                        :hora, :dias, :intervalo, :modo,
                        :facts, :deps, :gold, :forzar,
                        :reintentos, :timeout, :solap,
                        :proxima, :usr, :usr
                    )
                """),
                {
                    "nombre": datos["nombre"],
                    "desc": datos.get("descripcion"),
                    "activo": 1 if datos.get("activo", True) else 0,
                    "freq": datos.get("tipo_frecuencia", "DIARIO"),
                    "tz": datos.get("zona_horaria") or "America/Lima",
                    "hora": datos.get("hora_ejecucion"),
                    "dias": json.dumps(datos.get("dias_semana") or [], ensure_ascii=False),
                    "intervalo": datos.get("intervalo_horas"),
                    "modo": datos.get("modo_ejecucion", "completo"),
                    "facts": json.dumps(datos.get("facts") or [], ensure_ascii=False),
                    "deps": 1 if datos.get("incluir_dependencias", True) else 0,
                    "gold": 1 if datos.get("refrescar_gold", True) else 0,
                    "forzar": 1 if datos.get("forzar_relectura", False) else 0,
                    "reintentos": int(datos.get("max_reintentos", 1)),
                    "timeout": int(datos.get("timeout_seg", 3600)),
                    "solap": 1 if datos.get("evitar_solapamiento", True) else 0,
                    "proxima": proxima,
                    "usr": usuario,
                },
            ).fetchone()
        return _fila_a_dict(fila)
    except SQLAlchemyError:
        log.exception("Error al crear programación ETL")
        raise ErrorBaseDatos(_ERROR_BD)


def actualizar_programacion(id_programacion: int, patch: dict, usuario: str) -> dict:
    actual = obtener_programacion(id_programacion)
    merged = {**actual, **{k: v for k, v in patch.items() if v is not None or k in ("descripcion", "hora_ejecucion", "intervalo_horas")}}
    proxima = _calcular_proxima_utc(
        bool(merged["activo"]),
        str(merged["tipo_frecuencia"]),
        merged.get("hora_ejecucion"),
        merged.get("intervalo_horas"),
        merged.get("zona_horaria"),
        merged.get("dias_semana"),
    )
    try:
        with obtener_engine().begin() as con:
            fila = con.execute(
                text("""
                    UPDATE Control.Programacion_ETL
                    SET Nombre = :nombre, Descripcion = :desc, Activo = :activo,
                        Tipo_Frecuencia = :freq, Zona_Horaria = :tz, Hora_Ejecucion = :hora,
                        Dias_Semana_Json = :dias, Intervalo_Horas = :intervalo,
                        Modo_Ejecucion = :modo, Facts_Json = :facts,
                        Incluir_Dependencias = :deps, Refrescar_Gold = :gold,
                        Forzar_Relectura = :forzar, Max_Reintentos = :reintentos,
                        Timeout_Seg = :timeout, Evitar_Solapamiento = :solap,
                        Proxima_Ejecucion_UTC = :proxima, Actualizado_Por = :usr,
                        Fecha_Actualizacion = SYSUTCDATETIME()
                    OUTPUT INSERTED.*
                    WHERE ID_Programacion = :id
                """),
                {
                    "id": id_programacion,
                    "nombre": merged["nombre"],
                    "desc": merged.get("descripcion"),
                    "activo": 1 if merged["activo"] else 0,
                    "freq": merged["tipo_frecuencia"],
                    "tz": merged.get("zona_horaria") or "America/Lima",
                    "hora": merged.get("hora_ejecucion"),
                    "dias": json.dumps(merged.get("dias_semana") or [], ensure_ascii=False),
                    "intervalo": merged.get("intervalo_horas"),
                    "modo": merged["modo_ejecucion"],
                    "facts": json.dumps(merged.get("facts") or [], ensure_ascii=False),
                    "deps": 1 if merged["incluir_dependencias"] else 0,
                    "gold": 1 if merged["refrescar_gold"] else 0,
                    "forzar": 1 if merged["forzar_relectura"] else 0,
                    "reintentos": int(merged["max_reintentos"]),
                    "timeout": int(merged["timeout_seg"]),
                    "solap": 1 if merged["evitar_solapamiento"] else 0,
                    "proxima": proxima,
                    "usr": usuario,
                },
            ).fetchone()
        if fila is None:
            raise ErrorRecursoNoEncontrado(f"Programación ETL #{id_programacion}")
        return _fila_a_dict(fila)
    except ErrorRecursoNoEncontrado:
        raise
    except SQLAlchemyError:
        log.exception("Error al actualizar programación ETL", extra={"id": id_programacion})
        raise ErrorBaseDatos(_ERROR_BD)


def eliminar_programacion(id_programacion: int) -> None:
    try:
        with obtener_engine().begin() as con:
            rows = con.execute(
                text("DELETE FROM Control.Programacion_ETL WHERE ID_Programacion = :id"),
                {"id": id_programacion},
            ).rowcount
        if rows == 0:
            raise ErrorRecursoNoEncontrado(f"Programación ETL #{id_programacion}")
    except ErrorRecursoNoEncontrado:
        raise
    except SQLAlchemyError:
        log.exception("Error al eliminar programación ETL", extra={"id": id_programacion})
        raise ErrorBaseDatos(_ERROR_BD)


def listar_vencidas() -> list[dict]:
    """Retorna programaciones activas cuya Proxima_Ejecucion_UTC ya venció."""
    try:
        with obtener_engine().connect() as con:
            if con.execute(text("SELECT OBJECT_ID('Control.Programacion_ETL', 'U')")).scalar() is None:
                return []
            filas = con.execute(
                text("""
                    SELECT * FROM Control.Programacion_ETL
                    WHERE Activo = 1
                      AND Proxima_Ejecucion_UTC IS NOT NULL
                      AND Proxima_Ejecucion_UTC <= SYSUTCDATETIME()
                    ORDER BY Proxima_Ejecucion_UTC ASC
                """)
            ).fetchall()
        return [_fila_a_dict(f) for f in filas]
    except SQLAlchemyError:
        log.warning("No se pudo consultar programaciones ETL vencidas")
        return []


def marcar_disparo(
    id_programacion: int,
    id_corrida: str,
    estado: str = "PENDIENTE",
    proxima_utc: datetime | None = None,
) -> None:
    try:
        with obtener_engine().begin() as con:
            if proxima_utc is not None:
                con.execute(
                    text("""
                        UPDATE Control.Programacion_ETL
                        SET Ultima_Ejecucion_UTC = SYSUTCDATETIME(),
                            Ultima_Corrida_ID = :cid,
                            Ultimo_Estado = :est,
                            Proxima_Ejecucion_UTC = :prox
                        WHERE ID_Programacion = :id
                    """),
                    {"id": id_programacion, "cid": id_corrida, "est": estado, "prox": proxima_utc},
                )
            else:
                con.execute(
                    text("""
                        UPDATE Control.Programacion_ETL
                        SET Ultima_Ejecucion_UTC = SYSUTCDATETIME(),
                            Ultima_Corrida_ID = :cid,
                            Ultimo_Estado = :est
                        WHERE ID_Programacion = :id
                    """),
                    {"id": id_programacion, "cid": id_corrida, "est": estado},
                )
    except SQLAlchemyError:
        log.warning("No se pudo actualizar último disparo de programación", extra={"id": id_programacion})
