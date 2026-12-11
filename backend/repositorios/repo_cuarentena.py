"""
repositorios/repo_cuarentena.py
================================
Todas las consultas SQL relacionadas con MDM.Cuarentena.

Contrato:
- Recibe parámetros tipados.
- Retorna dicts o structs simples.
- Propaga ErrorBaseDatos o ErrorRecursoNoEncontrado según corresponda.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from nucleo.conexion import obtener_engine
from nucleo.excepciones import ErrorBaseDatos, ErrorRecursoNoEncontrado
from nucleo.logging import obtener_logger

log = obtener_logger(__name__)
_TABLA_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


def _clasificar_tipo_error(columna: str, motivo: str | None) -> str:
    m = (motivo or "").upper()
    c = (columna or "").upper()
    if "DUPLIC" in m:
        return "DUPLICADO"
    if any(k in c for k in ("FUNDO", "SECTOR", "MODULO", "TURNO", "VALVULA", "CAMA", "GEOGRAF")):
        return "GEOGRAFIA_MAESTRO"
    if any(k in m for k in ("HOMOLOG", "LEVENSHTEIN", "CATALOGO", "VARIEDAD")):
        return "HOMOLOGACION"
    return "REGLA_DQ"


def _parsear_pares_valor(columna: str, valor_raw: str | None) -> list[dict]:
    texto = (valor_raw or "").strip()
    if not texto:
        return []
    if "=" in texto and ("|" in texto or "," in texto or ";" in texto):
        pares = []
        for parte in re.split(r"[|,;]+", texto):
            if "=" in parte:
                k, v = parte.split("=", 1)
                if k.strip():
                    pares.append({"campo": k.strip(), "valor": v.strip()})
        if pares:
            return pares
    return [{"campo": columna or "valor", "valor": texto}]


def _cargar_contexto_bronce(con, fila: dict) -> dict:
    tabla_raw = str(fila.get("tabla_origen") or "").strip()
    columna = str(fila.get("columna_origen") or "").strip()
    motivo = fila.get("motivo")
    id_origen = fila.get("id_registro_origen")

    tabla_bronce = tabla_raw if "." in tabla_raw else (f"Bronce.{tabla_raw}" if tabla_raw else None)
    columna_pk = None
    fila_bronce = None

    if tabla_bronce and _TABLA_IDENT_RE.match(tabla_bronce) and id_origen is not None:
        esquema, nombre = tabla_bronce.split(".", 1)
        # Whitelist estricta: solo se permite consultar contexto en el esquema Bronce.
        if esquema.lower() == "bronce":
            try:
                pk_row = con.execute(
                    text("""
                        SELECT TOP 1 COLUMN_NAME
                        FROM INFORMATION_SCHEMA.COLUMNS
                        WHERE TABLE_SCHEMA = :s AND TABLE_NAME = :t
                        ORDER BY ORDINAL_POSITION
                    """),
                    {"s": esquema, "t": nombre},
                ).fetchone()
                if pk_row:
                    columna_pk = str(pk_row[0])
                    reg = con.execute(
                        text(f"SELECT TOP 1 * FROM [Bronce].[{nombre}] WITH (NOLOCK) WHERE [{columna_pk}] = :id_orig"),
                        {"id_orig": id_origen},
                    ).fetchone()
                    if reg:
                        fila_bronce = {
                            k: (v.isoformat() if hasattr(v, "isoformat") else v)
                            for k, v in dict(reg._mapping).items()
                        }
            except SQLAlchemyError:
                log.debug("Sin contexto Bronce para registro de cuarentena", extra={"tabla": tabla_bronce})

    # Campo_Origen puede traer varias columnas separadas por coma (errores compuestos).
    columnas = [c.strip() for c in columna.split(",") if c.strip()]
    return {
        "tipo_error": _clasificar_tipo_error(columna, motivo),
        "columnas_afectadas": columnas,
        "pares_clave_valor": _parsear_pares_valor(columna, fila.get("valor_raw")),
        "tabla_bronce_resuelta": tabla_bronce,
        "columna_pk_bronce": columna_pk,
        "columnas_resaltadas_bronce": columnas,
        "fila_bronce": fila_bronce,
        "fila_original": None,
    }


def _cargar_contextos_bronce_batch(con, datos: list[dict]) -> None:
    """Carga contexto Bronce en lote por tabla (elimina N+1 queries) con whitelist estricta Bronce.*."""
    grupos: dict[str, list[dict]] = {}
    for item in datos:
        tabla_raw = str(item.get("tabla_origen") or "").strip()
        tabla_bronce = tabla_raw if "." in tabla_raw else (f"Bronce.{tabla_raw}" if tabla_raw else None)
        id_origen = item.get("id_registro_origen")
        if tabla_bronce and _TABLA_IDENT_RE.match(tabla_bronce) and id_origen is not None:
            esquema, nombre = tabla_bronce.split(".", 1)
            if esquema.lower() == "bronce":
                grupos.setdefault(nombre, []).append(item)

    filas_por_tabla: dict[str, tuple[str | None, dict[int, dict]]] = {}
    for nombre, items in grupos.items():
        ids_unicos = sorted({int(i["id_registro_origen"]) for i in items if str(i["id_registro_origen"]).isdigit()})
        if not ids_unicos:
            continue
        try:
            pk_row = con.execute(
                text("""
                    SELECT TOP 1 COLUMN_NAME
                    FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = 'Bronce' AND TABLE_NAME = :t
                    ORDER BY ORDINAL_POSITION
                """),
                {"t": nombre},
            ).fetchone()
            if not pk_row:
                continue
            columna_pk = str(pk_row[0])
            mapa_regs: dict[int, dict] = {}
            for start in range(0, len(ids_unicos), 500):
                lote = ids_unicos[start:start + 500]
                ph = ", ".join(f":id_{k}" for k in range(len(lote)))
                params = {f"id_{k}": v for k, v in enumerate(lote)}
                regs = con.execute(
                    text(f"SELECT * FROM [Bronce].[{nombre}] WITH (NOLOCK) WHERE [{columna_pk}] IN ({ph})"),
                    params,
                ).fetchall()
                for reg in regs:
                    d = {
                        k: (v.isoformat() if hasattr(v, "isoformat") else v)
                        for k, v in dict(reg._mapping).items()
                    }
                    pk_val = d.get(columna_pk)
                    if pk_val is not None:
                        mapa_regs[int(pk_val)] = d
            filas_por_tabla[nombre] = (columna_pk, mapa_regs)
        except SQLAlchemyError:
            log.debug("Sin contexto Bronce batch para tabla", extra={"tabla": f"Bronce.{nombre}"})

    for item in datos:
        tabla_raw = str(item.get("tabla_origen") or "").strip()
        columna = str(item.get("columna_origen") or "").strip()
        motivo = item.get("motivo")
        tabla_bronce = tabla_raw if "." in tabla_raw else (f"Bronce.{tabla_raw}" if tabla_raw else None)
        columna_pk = None
        fila_bronce = None
        if tabla_bronce and "." in tabla_bronce:
            esquema, nombre = tabla_bronce.split(".", 1)
            if esquema.lower() == "bronce" and nombre in filas_por_tabla:
                columna_pk, mapa_regs = filas_por_tabla[nombre]
                id_o = item.get("id_registro_origen")
                if id_o is not None and str(id_o).isdigit():
                    fila_bronce = mapa_regs.get(int(id_o))
        columnas = [c.strip() for c in columna.split(",") if c.strip()]
        item["contexto"] = {
            "tipo_error": _clasificar_tipo_error(columna, motivo),
            "columnas_afectadas": columnas,
            "pares_clave_valor": _parsear_pares_valor(columna, item.get("valor_raw")),
            "tabla_bronce_resuelta": tabla_bronce,
            "columna_pk_bronce": columna_pk,
            "columnas_resaltadas_bronce": columnas,
            "fila_bronce": fila_bronce,
            "fila_original": None,
        }


def listar_pendientes(
    pagina: int = 1,
    tamano: int = 20,
    tabla_filtro: str | None = None,
    estado_filtro: str | None = "PENDIENTE",
    id_registro: str | None = None,
    q: str | None = None,
    columna: str | None = None,
    incluir_contexto: bool = False,
) -> dict:
    """Lista registros de MDM.Cuarentena con paginación y filtros server-side."""
    offset = (pagina - 1) * tamano
    parametros: dict = {"offset": offset, "tamano": tamano}
    condiciones: list[str] = ["1=1"]

    if estado_filtro:
        condiciones.append("Estado = :estado_filtro")
        parametros["estado_filtro"] = estado_filtro
    if tabla_filtro:
        condiciones.append("Tabla_Origen LIKE :tabla_filtro")
        parametros["tabla_filtro"] = f"%{tabla_filtro}%"
    if id_registro and id_registro.strip():
        id_limpio = id_registro.strip()
        if not id_limpio.isdigit():
            return {"total": 0, "pagina": pagina, "tamano": tamano, "datos": []}
        condiciones.append("ID_Cuarentena = :id_registro")
        parametros["id_registro"] = int(id_limpio)
    if columna and columna.strip():
        condiciones.append("Campo_Origen = :columna")
        parametros["columna"] = columna.strip()
    if q and q.strip():
        condiciones.append(
            "(ISNULL(Valor_Recibido, '') LIKE :q OR ISNULL(Motivo, '') LIKE :q "
            "OR Campo_Origen LIKE :q OR Tabla_Origen LIKE :q)"
        )
        parametros["q"] = f"%{q.strip()}%"

    where_sql = "WHERE " + " AND ".join(condiciones)

    try:
        with obtener_engine().connect() as con:
            total_row = con.execute(
                text(f"SELECT COUNT(*) AS total FROM MDM.Cuarentena WITH (NOLOCK) {where_sql}"),
                parametros,
            ).fetchone()
            total = int(total_row._mapping["total"]) if total_row else 0

            if total == 0:
                return {"total": 0, "pagina": pagina, "tamano": tamano, "datos": []}

            filas = con.execute(
                text(f"""
                    SELECT
                        CAST(ID_Cuarentena AS VARCHAR(30)) AS id_registro,
                        Tabla_Origen        AS tabla_origen,
                        Campo_Origen        AS columna_origen,
                        ISNULL(Valor_Recibido, '') AS valor_raw,
                        Valor_Corregido     AS valor_corregido,
                        NULL                AS nombre_archivo,
                        CONVERT(VARCHAR(19), Fecha_Ingreso, 120) AS fecha_ingreso,
                        Estado              AS estado,
                        Motivo              AS motivo,
                        ID_Registro_Origen  AS id_registro_origen
                    FROM MDM.Cuarentena WITH (NOLOCK)
                    {where_sql}
                    ORDER BY Fecha_Ingreso DESC, ID_Cuarentena DESC
                    OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
                """),
                parametros,
            ).fetchall()

            datos = [dict(f._mapping) for f in filas]
            if incluir_contexto and datos:
                _cargar_contextos_bronce_batch(con, datos)

        return {
            "total":  total,
            "pagina": pagina,
            "tamano": tamano,
            "datos":  datos,
        }
    except SQLAlchemyError:
        log.exception("Error al listar cuarentena")
        raise ErrorBaseDatos()


def contar_por_estado() -> dict[str, int]:
    """
    Devuelve el conteo de registros agrupado por Estado.
    Retorna: {"PENDIENTE": N, "RESUELTO": M, "DESCARTADO": K, ...}
    """
    try:
        with obtener_engine().connect() as con:
            filas = con.execute(
                text(
                    "SELECT Estado, COUNT(*) AS total "
                    "FROM MDM.Cuarentena WITH (NOLOCK) "
                    "GROUP BY Estado"
                )
            ).fetchall()
        return {fila.Estado: fila.total for fila in filas}
    except SQLAlchemyError:
        log.exception("Error al contar registros de cuarentena por estado")
        raise ErrorBaseDatos()


def marcar_resuelto(
    tabla_origen: str,
    id_registro: str,
    valor_canonico: str,
    analista: str,
    fecha_resolucion: datetime | None = None,
) -> int:
    """
    Marca un registro como RESUELTO.
    Retorna rowcount (0 si no encontró el registro PENDIENTE).
    """
    fecha = fecha_resolucion or datetime.now(tz=timezone.utc)
    try:
        with obtener_engine().begin() as con:
            resultado = con.execute(
                text("""
                    UPDATE MDM.Cuarentena
                    SET
                        Estado            = 'RESUELTO',
                        Valor_Corregido   = :valor_canonico,
                        Aprobado_Por      = :analista,
                        Fecha_Resolucion  = :fecha_resolucion
                    WHERE ID_Cuarentena = :id_registro
                      AND Tabla_Origen  = :tabla_origen
                      AND Estado        = 'PENDIENTE'
                """),
                {
                    "id_registro":      id_registro,
                    "tabla_origen":     tabla_origen,
                    "valor_canonico":   valor_canonico,
                    "analista":         analista,
                    "fecha_resolucion": fecha,
                },
            )
            return resultado.rowcount
    except SQLAlchemyError:
        log.exception("Error al resolver cuarentena", extra={"id_registro": id_registro})
        raise ErrorBaseDatos()


def marcar_descartado(
    tabla_origen: str,
    id_registro: str,
    analista: str,
    fecha_resolucion: datetime | None = None,
) -> int:
    """
    Marca un registro como DESCARTADO.
    Retorna rowcount (0 si no encontró el registro PENDIENTE).
    """
    fecha = fecha_resolucion or datetime.now(tz=timezone.utc)
    try:
        with obtener_engine().begin() as con:
            resultado = con.execute(
                text("""
                    UPDATE MDM.Cuarentena
                    SET
                        Estado            = 'DESCARTADO',
                        Aprobado_Por      = :analista,
                        Fecha_Resolucion  = :fecha_resolucion
                    WHERE ID_Cuarentena = :id_registro
                      AND Tabla_Origen  = :tabla_origen
                      AND Estado        = 'PENDIENTE'
                """),
                {
                    "id_registro":      id_registro,
                    "tabla_origen":     tabla_origen,
                    "analista":         analista,
                    "fecha_resolucion": fecha,
                },
            )
            return resultado.rowcount
    except SQLAlchemyError:
        log.exception("Error al descartar cuarentena", extra={"id_registro": id_registro})
        raise ErrorBaseDatos()
def obtener_resumen() -> dict:
    """
    Retorna el conteo de registros agrupados por estado.
    Útil para badges en la UI sin descargar toda la data.
    """
    try:
        with obtener_engine().connect() as con:
            filas = con.execute(
                text("""
                    SELECT
                        Estado   AS estado,
                        COUNT(*) AS total
                    FROM MDM.Cuarentena WITH (NOLOCK)
                    GROUP BY Estado
                    OPTION (RECOMPILE)
                """)
            ).fetchall()

        resumen = {"PENDIENTE": 0, "RESUELTO": 0, "DESCARTADO": 0, "TOTAL": 0}
        total_acumulado = 0
        for fila in filas:
            estado = str(fila._mapping["estado"]).upper()
            cantidad = int(fila._mapping["total"])
            resumen[estado] = cantidad
            total_acumulado += cantidad

        resumen["TOTAL"] = total_acumulado
        return resumen
    except SQLAlchemyError:
        log.exception("Error al obtener resumen de cuarentena")
        raise ErrorBaseDatos()
