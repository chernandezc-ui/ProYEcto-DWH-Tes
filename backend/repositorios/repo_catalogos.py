"""
repositorios/repo_catalogos.py
================================
Todas las consultas SQL relacionadas con catálogos MDM y dimensiones Silver.
Todos los métodos son de sólo lectura.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from nucleo.conexion import obtener_engine
from nucleo.excepciones import ErrorBaseDatos, ErrorValidacion
from nucleo.logging import obtener_logger

log = obtener_logger(__name__)

_CATALOGOS = {
    "variedades": {
        "sql_datos": """
            SELECT
                Nombre_Canonico AS nombre_canonico,
                Breeder         AS breeder,
                Es_Activa       AS es_activa,
                COUNT(*) OVER() AS total_rows
            FROM MDM.Catalogo_Variedades WITH (NOLOCK)
            ORDER BY Es_Activa DESC, Nombre_Canonico
            OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
        """,
        "mensaje_error": "Error al listar variedades MDM",
    },
    "dim_variedades": {
        "sql_datos": """
            SELECT
                ID_Variedad        AS id_variedad,
                Nombre_Variedad    AS nombre_variedad,
                Breeder            AS breeder,
                Es_Activa          AS es_activa,
                Fecha_Creacion     AS fecha_creacion,
                Fecha_Modificacion AS fecha_modificacion,
                COUNT(*) OVER()    AS total_rows
            FROM Silver.Dim_Variedad WITH (NOLOCK)
            ORDER BY Es_Activa DESC, Nombre_Variedad
            OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
        """,
        "mensaje_error": "Error al listar Dim_Variedad Silver",
    },
    # Nota: la entrada "geografia" del dict fue migrada a la función
    # `listar_geografia` aparte porque acepta filtros server-side
    # (texto, fundo, sector) y un WHERE dinámico. Las otras 3 tablas
    # siguen aquí porque su volumen (<300 filas) no justifica filtros.
    "personal": {
        "sql_datos": """
            SELECT
                DNI                 AS dni,
                Nombre_Completo     AS nombre_completo,
                Rol                 AS rol,
                Sexo                AS sexo,
                ID_Planilla         AS id_planilla,
                Pct_Asertividad     AS pct_asertividad,
                Dias_Ausentismo     AS dias_ausentismo,
                COUNT(*) OVER()     AS total_rows
            FROM Silver.Dim_Personal WITH (NOLOCK)
            ORDER BY Nombre_Completo
            OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
        """,
        "mensaje_error": "Error al listar personal",
    },
}


_TTL_CATALOGOS = 3600   # 1 hora — datos estáticos
_TTL_CUARENTENA = 120   # 2 minutos — datos operativos


def _paginar(
    con,
    sql_datos: str,
    params: dict,
    pagina: int,
    tamano: int,
) -> dict:
    """
    Helper interno: ejecuta query paginada y retorna el envelope estándar.
    Extrae el total del campo 'total_rows' inyectado vía COUNT(*) OVER().
    """
    filas = con.execute(text(sql_datos), params).fetchall()
    
    total = 0
    datos = []
    if filas:
        total = filas[0]._mapping["total_rows"]
        # Convertimos a dict y removemos la columna técnica total_rows
        for fila in filas:
            d = dict(fila._mapping)
            d.pop("total_rows", None)
            datos.append(d)

    return {
        "total":  total,
        "pagina": pagina,
        "tamano": tamano,
        "datos":  datos,
    }


def _listar_catalogo(nombre_catalogo: str, pagina: int = 1, tamano: int = 20) -> dict:
    configuracion = _CATALOGOS[nombre_catalogo]
    desplazamiento = (pagina - 1) * tamano
    params = {"offset": desplazamiento, "tamano": tamano}
    try:
        with obtener_engine().connect() as con:
            return _paginar(
                con,
                sql_datos=configuracion["sql_datos"],
                params=params,
                pagina=pagina,
                tamano=tamano,
            )
    except SQLAlchemyError:
        log.exception(configuracion["mensaje_error"])
        raise ErrorBaseDatos()


def listar_variedades(pagina: int = 1, tamano: int = 20) -> dict:
    """Lee MDM.Catalogo_Variedades (catálogo maestro MDM)."""
    return _listar_catalogo("variedades", pagina=pagina, tamano=tamano)


def listar_dim_variedades(pagina: int = 1, tamano: int = 20) -> dict:
    """Lee Silver.Dim_Variedad (dimensión DWH ya homologada)."""
    return _listar_catalogo("dim_variedades", pagina=pagina, tamano=tamano)


# ── Escritura sobre Silver.Dim_Variedad (solo admin) ───────────────────────────────

def insertar_dim_variedad(nombre_variedad: str, breeder: str | None) -> dict:
    """
    Inserta una nueva variedad en Silver.Dim_Variedad.
    Retorna el registro creado: {id_variedad, nombre_variedad, breeder}.
    Lanza ErrorBaseDatos si ya existe (UNIQUE constraint en Nombre_Variedad).
    """
    try:
        with obtener_engine().begin() as con:
            fila = con.execute(
                text("""
                    INSERT INTO Silver.Dim_Variedad
                        (Nombre_Variedad, Breeder, Es_Activa, Fecha_Creacion)
                    OUTPUT
                        INSERTED.ID_Variedad,
                        INSERTED.Nombre_Variedad,
                        INSERTED.Breeder,
                        INSERTED.Es_Activa,
                        INSERTED.Fecha_Creacion
                    VALUES (:nombre, :breeder, 1, GETDATE())
                """),
                {"nombre": nombre_variedad, "breeder": breeder},
            ).fetchone()
        return dict(fila._mapping)
    except SQLAlchemyError as exc:
        msg = str(exc.orig) if hasattr(exc, "orig") else str(exc)
        if "UQ_DimVariedad_Nombre" in msg or "UNIQUE" in msg.upper():
            raise ValueError(f"Ya existe una variedad con el nombre '{nombre_variedad}'.")
        log.exception("Error al insertar dim variedad", extra={"nombre": nombre_variedad})
        raise ErrorBaseDatos()


def cambiar_estado_dim_variedad(id_variedad: int, es_activa: bool) -> dict:
    """
    Activa o desactiva una variedad (soft-delete) en Silver.Dim_Variedad.
    Retorna el registro actualizado.
    Lanza ValueError si el ID no existe.
    """
    try:
        with obtener_engine().begin() as con:
            fila = con.execute(
                text("""
                    UPDATE Silver.Dim_Variedad
                    SET Es_Activa          = :activa,
                        Fecha_Modificacion = GETDATE()
                    OUTPUT
                        INSERTED.ID_Variedad,
                        INSERTED.Nombre_Variedad,
                        INSERTED.Breeder,
                        INSERTED.Es_Activa,
                        INSERTED.Fecha_Modificacion
                    WHERE ID_Variedad = :id
                """),
                {"id": id_variedad, "activa": 1 if es_activa else 0},
            ).fetchone()
        if fila is None:
            raise ValueError(f"No existe variedad con ID {id_variedad}.")
        return dict(fila._mapping)
    except ValueError:
        raise
    except SQLAlchemyError:
        log.exception("Error al cambiar estado dim variedad", extra={"id": id_variedad})
        raise ErrorBaseDatos()


def listar_geografia(
    pagina: int = 1,
    tamano: int = 50,
    texto: str | None = None,
    fundo: str | None = None,
    sector: str | None = None,
) -> dict:
    """
    Lee Silver.Dim_Geografia vigente con paginación y filtros server-side.

    Filtros opcionales:
        - texto: substring sobre fundo, sector, válvula, código SAP, cama.
          Usa `COLLATE Modern_Spanish_CI_AI` para que "garcia" matchee
          "García" (la collation default de las columnas es _CI_AS,
          accent-sensitive).
        - fundo: match exacto sobre fn.Fundo.
        - sector: match exacto sobre sc.Sector.

    Tabla con ~36k filas vigentes — la única catalogo del MDM que
    justifica filtros server-side. Las otras (variedades, personal)
    son <300 filas y se filtran client-side.
    """
    desplazamiento = (pagina - 1) * tamano
    # Normalizar strings vacíos a None para que la cláusula `:texto IS NULL`
    # del WHERE simétricamente desactive el filtro.
    texto_norm = texto.strip() if texto and texto.strip() else None
    fundo_norm = fundo.strip() if fundo and fundo.strip() else None
    sector_norm = sector.strip() if sector and sector.strip() else None

    sql = """
        SELECT
            g.ID_Geografia      AS id_geografia,
            fn.Fundo            AS fundo,
            sc.Sector           AS sector,
            md.Modulo           AS modulo,
            tr.Turno            AS turno,
            vl.Valvula          AS valvula,
            cm.Cama_Normalizada AS cama,
            g.Es_Test_Block     AS es_test_block,
            g.Codigo_SAP_Campo  AS codigo_sap_campo,
            g.Es_Vigente        AS es_vigente,
            COUNT(*) OVER()     AS total_rows
        FROM Silver.Dim_Geografia g WITH (NOLOCK)
        JOIN Silver.Dim_Fundo_Catalogo fn WITH (NOLOCK) ON g.ID_Fundo_Catalogo = fn.ID_Fundo_Catalogo
        JOIN Silver.Dim_Sector_Catalogo sc WITH (NOLOCK) ON g.ID_Sector_Catalogo = sc.ID_Sector_Catalogo
        JOIN Silver.Dim_Modulo_Catalogo md WITH (NOLOCK) ON g.ID_Modulo_Catalogo = md.ID_Modulo_Catalogo
        JOIN Silver.Dim_Turno_Catalogo tr WITH (NOLOCK) ON g.ID_Turno_Catalogo = tr.ID_Turno_Catalogo
        JOIN Silver.Dim_Valvula_Catalogo vl WITH (NOLOCK) ON g.ID_Valvula_Catalogo = vl.ID_Valvula_Catalogo
        JOIN Silver.Dim_Cama_Catalogo cm WITH (NOLOCK) ON g.ID_Cama_Catalogo = cm.ID_Cama_Catalogo
        WHERE g.Es_Vigente = 1
          AND (:texto IS NULL OR (
                fn.Fundo            COLLATE Modern_Spanish_CI_AI LIKE '%' + :texto + '%'
             OR sc.Sector           COLLATE Modern_Spanish_CI_AI LIKE '%' + :texto + '%'
             OR ISNULL(vl.Valvula, '')           COLLATE Modern_Spanish_CI_AI LIKE '%' + :texto + '%'
             OR ISNULL(g.Codigo_SAP_Campo, '')   COLLATE Modern_Spanish_CI_AI LIKE '%' + :texto + '%'
             OR ISNULL(cm.Cama_Normalizada, '')  COLLATE Modern_Spanish_CI_AI LIKE '%' + :texto + '%'
          ))
          AND (:fundo  IS NULL OR fn.Fundo  = :fundo)
          AND (:sector IS NULL OR sc.Sector = :sector)
        ORDER BY fn.Fundo, sc.Sector, md.Modulo, tr.Turno, vl.Valvula, cm.Cama_Normalizada
        OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
    """
    params = {
        "offset": desplazamiento,
        "tamano": tamano,
        "texto":  texto_norm,
        "fundo":  fundo_norm,
        "sector": sector_norm,
    }
    try:
        with obtener_engine().connect() as con:
            return _paginar(con, sql_datos=sql, params=params, pagina=pagina, tamano=tamano)
    except SQLAlchemyError:
        log.exception("Error al listar geografía", extra={
            "texto": texto_norm, "fundo": fundo_norm, "sector": sector_norm,
        })
        raise ErrorBaseDatos()


def listar_personal(pagina: int = 1, tamano: int = 20) -> dict:
    """Lee Silver.Dim_Personal con paginación server-side."""
    desplazamiento = (pagina - 1) * tamano
    try:
        with obtener_engine().connect() as con:
            tiene_activo = bool(
                con.execute(text("SELECT CASE WHEN COL_LENGTH('Silver.Dim_Personal', 'Es_Activo') IS NOT NULL THEN 1 ELSE 0 END")).scalar()
            )
            col_activo = "CAST(ISNULL(Es_Activo, 1) AS BIT) AS es_activo," if tiene_activo else "CAST(1 AS BIT) AS es_activo,"
            sql = f"""
                SELECT
                    DNI                 AS dni,
                    Nombre_Completo     AS nombre_completo,
                    Rol                 AS rol,
                    Sexo                AS sexo,
                    ID_Planilla         AS id_planilla,
                    Pct_Asertividad     AS pct_asertividad,
                    Dias_Ausentismo     AS dias_ausentismo,
                    {col_activo}
                    COUNT(*) OVER()     AS total_rows
                FROM Silver.Dim_Personal WITH (NOLOCK)
                WHERE ID_Personal != -1
                ORDER BY Nombre_Completo
                OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
            """
            return _paginar(con, sql_datos=sql, params={"offset": desplazamiento, "tamano": tamano}, pagina=pagina, tamano=tamano)
    except SQLAlchemyError:
        log.exception("Error al listar personal")
        raise ErrorBaseDatos()


# ── Escritura Geografía (Silver.Dim_Geografia + catálogos) ───────────────────

def _asegurar_dim_texto(con, tabla: str, col_pk: str, col_val: str, valor: str) -> int:
    row = con.execute(text(f"SELECT TOP 1 {col_pk} FROM {tabla} WHERE {col_val} = :v"), {"v": valor}).fetchone()
    if row:
        return int(row[0])
    ins = con.execute(
        text(f"INSERT INTO {tabla} ({col_val}, Es_Activa, Fecha_Creacion) OUTPUT INSERTED.{col_pk} VALUES (:v, 1, GETDATE())"),
        {"v": valor},
    ).fetchone()
    return int(ins[0])


def _asegurar_dim_int(con, tabla: str, col_pk: str, col_val: str, valor: int) -> int:
    row = con.execute(text(f"SELECT TOP 1 {col_pk} FROM {tabla} WHERE {col_val} = :v"), {"v": valor}).fetchone()
    if row:
        return int(row[0])
    ins = con.execute(
        text(f"INSERT INTO {tabla} ({col_val}, Es_Activa, Fecha_Creacion) OUTPUT INSERTED.{col_pk} VALUES (:v, 1, GETDATE())"),
        {"v": valor},
    ).fetchone()
    return int(ins[0])


def _resolver_ids_geografia(con, payload: dict) -> dict:
    fundo = str(payload["fundo"]).strip()
    sector = str(payload["sector"]).strip()
    modulo = int(payload["modulo"]) if payload.get("modulo") is not None else 0
    turno = int(payload["turno"]) if payload.get("turno") is not None else 0
    valvula = (payload.get("valvula") or "SIN_VALVULA").strip() or "SIN_VALVULA"
    cama = (payload.get("cama") or "SIN_CAMA").strip() or "SIN_CAMA"
    return {
        "id_fundo": _asegurar_dim_texto(con, "Silver.Dim_Fundo_Catalogo", "ID_Fundo_Catalogo", "Fundo", fundo),
        "id_sector": _asegurar_dim_texto(con, "Silver.Dim_Sector_Catalogo", "ID_Sector_Catalogo", "Sector", sector),
        "id_modulo": _asegurar_dim_int(con, "Silver.Dim_Modulo_Catalogo", "ID_Modulo_Catalogo", "Modulo", modulo),
        "id_turno": _asegurar_dim_int(con, "Silver.Dim_Turno_Catalogo", "ID_Turno_Catalogo", "Turno", turno),
        "id_valvula": _asegurar_dim_texto(con, "Silver.Dim_Valvula_Catalogo", "ID_Valvula_Catalogo", "Valvula", valvula),
        "id_cama": _asegurar_dim_texto(con, "Silver.Dim_Cama_Catalogo", "ID_Cama_Catalogo", "Cama_Normalizada", cama),
        "nivel": "CAMA" if payload.get("cama") else "VALVULA",
    }


def insertar_geografia(payload: dict) -> dict:
    try:
        with obtener_engine().begin() as con:
            ids = _resolver_ids_geografia(con, payload)
            row = con.execute(
                text("""
                    INSERT INTO Silver.Dim_Geografia (
                        ID_Fundo_Catalogo, ID_Sector_Catalogo, ID_Modulo_Catalogo,
                        ID_Turno_Catalogo, ID_Valvula_Catalogo, ID_Cama_Catalogo,
                        Es_Test_Block, Codigo_SAP_Campo, Nivel_Granularidad,
                        Fecha_Inicio_Vigencia, Es_Vigente
                    )
                    OUTPUT INSERTED.ID_Geografia
                    VALUES (
                        :id_fundo, :id_sector, :id_modulo,
                        :id_turno, :id_valvula, :id_cama,
                        :test_block, :sap, :nivel,
                        CAST(GETDATE() AS DATE), :vigente
                    )
                """),
                {
                    **ids,
                    "test_block": 1 if payload.get("es_test_block") else 0,
                    "sap": payload.get("codigo_sap_campo"),
                    "vigente": 1 if payload.get("es_vigente", True) else 0,
                },
            ).fetchone()
        return {"id_geografia": int(row[0]), **payload}
    except SQLAlchemyError:
        log.exception("Error al insertar geografía")
        raise ErrorBaseDatos()


def actualizar_geografia(id_geografia: int, payload: dict) -> dict:
    try:
        with obtener_engine().begin() as con:
            ids = _resolver_ids_geografia(con, payload)
            rows = con.execute(
                text("""
                    UPDATE Silver.Dim_Geografia
                    SET ID_Fundo_Catalogo = :id_fundo,
                        ID_Sector_Catalogo = :id_sector,
                        ID_Modulo_Catalogo = :id_modulo,
                        ID_Turno_Catalogo = :id_turno,
                        ID_Valvula_Catalogo = :id_valvula,
                        ID_Cama_Catalogo = :id_cama,
                        Es_Test_Block = :test_block,
                        Codigo_SAP_Campo = :sap,
                        Nivel_Granularidad = :nivel,
                        Es_Vigente = :vigente,
                        Fecha_Fin_Vigencia = CASE WHEN :vigente = 1 THEN NULL ELSE CAST(GETDATE() AS DATE) END
                    WHERE ID_Geografia = :id
                """),
                {
                    **ids,
                    "id": id_geografia,
                    "test_block": 1 if payload.get("es_test_block") else 0,
                    "sap": payload.get("codigo_sap_campo"),
                    "vigente": 1 if payload.get("es_vigente", True) else 0,
                },
            ).rowcount
        if rows == 0:
            raise ValueError(f"No existe unidad geográfica con ID {id_geografia}.")
        return {"id_geografia": id_geografia, **payload}
    except ValueError:
        raise
    except SQLAlchemyError:
        log.exception("Error al actualizar geografía", extra={"id": id_geografia})
        raise ErrorBaseDatos()


def cambiar_vigencia_geografia(id_geografia: int, es_vigente: bool) -> dict:
    try:
        with obtener_engine().begin() as con:
            rows = con.execute(
                text("""
                    UPDATE Silver.Dim_Geografia
                    SET Es_Vigente = :vig,
                        Fecha_Fin_Vigencia = CASE WHEN :vig = 1 THEN NULL ELSE CAST(GETDATE() AS DATE) END
                    WHERE ID_Geografia = :id
                """),
                {"id": id_geografia, "vig": 1 if es_vigente else 0},
            ).rowcount
        if rows == 0:
            raise ValueError(f"No existe unidad geográfica con ID {id_geografia}.")
        return {"id_geografia": id_geografia, "es_vigente": es_vigente}
    except ValueError:
        raise
    except SQLAlchemyError:
        log.exception("Error al cambiar vigencia de geografía", extra={"id": id_geografia})
        raise ErrorBaseDatos()


# ── Escritura Variedades MDM (MDM.Catalogo_Variedades) ───────────────────────

def insertar_variedad_mdm(nombre_canonico: str, breeder: str | None, es_activa: bool = True) -> dict:
    try:
        with obtener_engine().begin() as con:
            row = con.execute(
                text("""
                    INSERT INTO MDM.Catalogo_Variedades
                        (Nombre_Canonico, Breeder, Es_Activa, Fecha_Creacion)
                    OUTPUT INSERTED.Nombre_Canonico AS nombre_canonico,
                           INSERTED.Breeder AS breeder,
                           INSERTED.Es_Activa AS es_activa
                    VALUES (:nombre, :breeder, :activa, GETDATE())
                """),
                {"nombre": nombre_canonico.strip(), "breeder": breeder, "activa": 1 if es_activa else 0},
            ).fetchone()
        return dict(row._mapping)
    except SQLAlchemyError as exc:
        msg = str(exc.orig) if hasattr(exc, "orig") else str(exc)
        if "UNIQUE" in msg.upper() or "DUPLICATE" in msg.upper():
            raise ValueError(f"Ya existe la variedad MDM '{nombre_canonico}'.")
        log.exception("Error al insertar variedad MDM")
        raise ErrorBaseDatos()


def actualizar_variedad_mdm(nombre_actual: str, nombre_canonico: str, breeder: str | None, es_activa: bool) -> dict:
    try:
        with obtener_engine().begin() as con:
            row = con.execute(
                text("""
                    UPDATE MDM.Catalogo_Variedades
                    SET Nombre_Canonico = :nuevo,
                        Breeder = :breeder,
                        Es_Activa = :activa,
                        Fecha_Modificacion = GETDATE()
                    OUTPUT INSERTED.Nombre_Canonico AS nombre_canonico,
                           INSERTED.Breeder AS breeder,
                           INSERTED.Es_Activa AS es_activa
                    WHERE Nombre_Canonico = :actual
                """),
                {
                    "actual": nombre_actual,
                    "nuevo": nombre_canonico.strip(),
                    "breeder": breeder,
                    "activa": 1 if es_activa else 0,
                },
            ).fetchone()
        if row is None:
            raise ValueError(f"No existe la variedad MDM '{nombre_actual}'.")
        return dict(row._mapping)
    except ValueError:
        raise
    except SQLAlchemyError:
        log.exception("Error al actualizar variedad MDM")
        raise ErrorBaseDatos()


def cambiar_estado_variedad_mdm(nombre_canonico: str, es_activa: bool) -> dict:
    try:
        with obtener_engine().begin() as con:
            row = con.execute(
                text("""
                    UPDATE MDM.Catalogo_Variedades
                    SET Es_Activa = :activa, Fecha_Modificacion = GETDATE()
                    OUTPUT INSERTED.Nombre_Canonico AS nombre_canonico,
                           INSERTED.Breeder AS breeder,
                           INSERTED.Es_Activa AS es_activa
                    WHERE Nombre_Canonico = :nombre
                """),
                {"nombre": nombre_canonico, "activa": 1 if es_activa else 0},
            ).fetchone()
        if row is None:
            raise ValueError(f"No existe la variedad MDM '{nombre_canonico}'.")
        return dict(row._mapping)
    except ValueError:
        raise
    except SQLAlchemyError:
        log.exception("Error al cambiar estado variedad MDM")
        raise ErrorBaseDatos()


# ── Campañas (Silver.Dim_Campana) ────────────────────────────────────────────

def listar_campanas(pagina: int = 1, tamano: int = 50) -> dict:
    offset = (pagina - 1) * tamano
    sql = """
        SELECT
            ID_Campana AS id_campana,
            CAST(Anio_Cosecha AS VARCHAR(20)) AS codigo,
            Nombre_Campana AS nombre_campana,
            COALESCE(
                CONVERT(VARCHAR(10), Fecha_Inicio_Campana, 23),
                CONVERT(VARCHAR(10), Fecha_Inicio_Poda, 23),
                CAST(Anio_Cosecha AS VARCHAR(4)) + '-01-01'
            ) AS fecha_inicio,
            COALESCE(
                CONVERT(VARCHAR(10), Fecha_Fin_Campana, 23),
                CONVERT(VARCHAR(10), Fecha_Fin_Evaluacion, 23),
                CAST(Anio_Cosecha AS VARCHAR(4)) + '-12-31'
            ) AS fecha_fin,
            CAST(Es_Activa AS BIT) AS es_activa,
            CAST(CASE WHEN UPPER(ISNULL(Estado, '')) = 'CERRADA' THEN 1 ELSE 0 END AS BIT) AS cerrada,
            Estado AS descripcion,
            COUNT(*) OVER() AS total_rows
        FROM Silver.Dim_Campana WITH (NOLOCK)
        WHERE ID_Campana != 0
        ORDER BY Es_Activa DESC, Anio_Cosecha DESC, ID_Campana DESC
        OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
    """
    try:
        with obtener_engine().connect() as con:
            return _paginar(con, sql_datos=sql, params={"offset": offset, "tamano": tamano}, pagina=pagina, tamano=tamano)
    except SQLAlchemyError:
        log.exception("Error al listar campañas")
        raise ErrorBaseDatos()


def _extraer_anio(codigo: str | None, fecha_inicio: str) -> int:
    for cand in (codigo or "", fecha_inicio or ""):
        digitos = "".join(ch for ch in cand if ch.isdigit())
        if len(digitos) >= 4:
            return int(digitos[:4])
    return 2026


def insertar_campana(payload: dict) -> dict:
    anio = _extraer_anio(payload.get("codigo"), payload["fecha_inicio"])
    es_activa = bool(payload.get("es_activa", True))
    estado = (payload.get("descripcion") or ("ACTIVA" if es_activa else "INACTIVA"))[:50]
    try:
        with obtener_engine().begin() as con:
            row = con.execute(
                text("""
                    INSERT INTO Silver.Dim_Campana (
                        Anio_Cosecha, Nombre_Campana, Estado, Es_Activa, Fecha_Creacion,
                        Fecha_Inicio_Campana, Fecha_Fin_Campana, Es_Vigente_Operacion
                    )
                    OUTPUT INSERTED.ID_Campana
                    VALUES (:anio, :nombre, :estado, :activa, GETDATE(), :fi, :ff, :activa)
                """),
                {
                    "anio": anio,
                    "nombre": payload["nombre_campana"].strip(),
                    "estado": estado,
                    "activa": 1 if es_activa else 0,
                    "fi": payload["fecha_inicio"],
                    "ff": payload["fecha_fin"],
                },
            ).fetchone()
        return {"id_campana": int(row[0]), **payload}
    except SQLAlchemyError:
        log.exception("Error al crear campaña")
        raise ErrorBaseDatos()


def actualizar_campana(id_campana: int, payload: dict) -> dict:
    anio = _extraer_anio(payload.get("codigo"), payload["fecha_inicio"])
    es_activa = bool(payload.get("es_activa", True))
    estado = (payload.get("descripcion") or ("ACTIVA" if es_activa else "INACTIVA"))[:50]
    try:
        with obtener_engine().begin() as con:
            rows = con.execute(
                text("""
                    UPDATE Silver.Dim_Campana
                    SET Anio_Cosecha = :anio,
                        Nombre_Campana = :nombre,
                        Estado = :estado,
                        Es_Activa = :activa,
                        Fecha_Inicio_Campana = :fi,
                        Fecha_Fin_Campana = :ff,
                        Es_Vigente_Operacion = :activa
                    WHERE ID_Campana = :id
                """),
                {
                    "id": id_campana,
                    "anio": anio,
                    "nombre": payload["nombre_campana"].strip(),
                    "estado": estado,
                    "activa": 1 if es_activa else 0,
                    "fi": payload["fecha_inicio"],
                    "ff": payload["fecha_fin"],
                },
            ).rowcount
        if rows == 0:
            raise ValueError(f"No existe campaña con ID {id_campana}.")
        return {"id_campana": id_campana, **payload}
    except ValueError:
        raise
    except SQLAlchemyError:
        log.exception("Error al actualizar campaña", extra={"id": id_campana})
        raise ErrorBaseDatos()


def cambiar_estado_campana(id_campana: int, activar: bool) -> dict:
    try:
        with obtener_engine().begin() as con:
            rows = con.execute(
                text("""
                    UPDATE Silver.Dim_Campana
                    SET Es_Activa = :activa,
                        Es_Vigente_Operacion = :activa,
                        Estado = :estado
                    WHERE ID_Campana = :id
                """),
                {"id": id_campana, "activa": 1 if activar else 0, "estado": "ACTIVA" if activar else "CERRADA"},
            ).rowcount
        if rows == 0:
            raise ValueError(f"No existe campaña con ID {id_campana}.")
        return {"id_campana": id_campana, "es_activa": activar, "cerrada": not activar}
    except ValueError:
        raise
    except SQLAlchemyError:
        log.exception("Error al cambiar estado de campaña", extra={"id": id_campana})
        raise ErrorBaseDatos()


# ── Escritura Personal e Incidencias (Silver.Dim_Personal + MDM.Cuarentena) ──

_SIN_ES_ACTIVO = "Falta la columna Silver.Dim_Personal.Es_Activo: aplique la migración fase72."


def _tiene_es_activo(con) -> bool:
    return con.execute(text("SELECT COL_LENGTH('Silver.Dim_Personal', 'Es_Activo')")).scalar() is not None


def _set_es_activo(con, dni: str, activo: bool) -> int:
    """Escribe Es_Activo; sin la columna solo tolera activo=True (valor implícito)."""
    if not _tiene_es_activo(con):
        if activo:
            return 1
        raise ErrorValidacion(_SIN_ES_ACTIVO)
    return con.execute(
        text("UPDATE Silver.Dim_Personal SET Es_Activo = :a WHERE DNI = :dni"),
        {"a": 1 if activo else 0, "dni": dni},
    ).rowcount


def insertar_personal(payload: dict) -> dict:
    dni = payload["dni"].strip()
    try:
        with obtener_engine().begin() as con:
            existe = con.execute(
                text("SELECT TOP 1 1 FROM Silver.Dim_Personal WHERE DNI = :dni"),
                {"dni": dni},
            ).fetchone()
            if existe:
                raise ValueError(f"Ya existe un operario con DNI '{dni}'.")
            con.execute(
                text("""
                    INSERT INTO Silver.Dim_Personal (DNI, Nombre_Completo, Rol, Sexo, ID_Planilla)
                    VALUES (:dni, :nombre, :rol, :sexo, :planilla)
                """),
                {
                    "dni": dni,
                    "nombre": payload["nombre_completo"].strip(),
                    "rol": payload.get("rol"),
                    "sexo": payload.get("sexo"),
                    "planilla": payload.get("id_planilla"),
                },
            )
            _set_es_activo(con, dni, bool(payload.get("es_activo", True)))
        return {"dni": dni, "nombre_completo": payload["nombre_completo"].strip()}
    except (ValueError, ErrorValidacion):
        raise
    except SQLAlchemyError:
        log.exception("Error al insertar personal", extra={"dni": dni})
        raise ErrorBaseDatos()


def actualizar_personal(dni: str, payload: dict) -> dict:
    try:
        with obtener_engine().begin() as con:
            rows = con.execute(
                text("""
                    UPDATE Silver.Dim_Personal
                    SET Nombre_Completo = :nombre,
                        Rol = :rol,
                        Sexo = :sexo,
                        ID_Planilla = :planilla
                    WHERE DNI = :dni
                """),
                {
                    "dni": dni.strip(),
                    "nombre": payload["nombre_completo"].strip(),
                    "rol": payload.get("rol"),
                    "sexo": payload.get("sexo"),
                    "planilla": payload.get("id_planilla"),
                },
            ).rowcount
            if rows:
                _set_es_activo(con, dni.strip(), bool(payload.get("es_activo", True)))
        if rows == 0:
            raise ValueError(f"No existe operario con DNI '{dni}'.")
        return {"dni": dni.strip()}
    except (ValueError, ErrorValidacion):
        raise
    except SQLAlchemyError:
        log.exception("Error al actualizar personal", extra={"dni": dni})
        raise ErrorBaseDatos()


def cambiar_estado_personal(dni: str, activo: bool) -> dict:
    try:
        with obtener_engine().begin() as con:
            existe = con.execute(
                text("SELECT TOP 1 1 FROM Silver.Dim_Personal WHERE DNI = :dni"), {"dni": dni.strip()},
            ).fetchone()
            rows = _set_es_activo(con, dni.strip(), activo) if existe else 0
        if rows == 0:
            raise ValueError(f"No existe operario con DNI '{dni}'.")
        return {"dni": dni.strip(), "es_activo": activo}
    except (ValueError, ErrorValidacion):
        raise
    except SQLAlchemyError:
        log.exception("Error al cambiar estado de personal", extra={"dni": dni})
        raise ErrorBaseDatos()


def listar_incidencias_personal(dni: str, pagina: int = 1, tamano: int = 50, estado: str | None = None) -> dict:
    offset = (pagina - 1) * tamano
    dni_limpio = dni.strip()
    cond_estado = "AND Estado = :est" if estado and estado.lower() != "all" else ""
    params: dict = {"dni": f"%{dni_limpio}%", "offset": offset, "tamano": tamano}
    if cond_estado:
        params["est"] = estado.upper()

    sql = f"""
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
            ID_Registro_Origen  AS id_registro_origen,
            COUNT(*) OVER()     AS total_rows
        FROM MDM.Cuarentena WITH (NOLOCK)
        WHERE (ISNULL(Valor_Recibido, '') LIKE :dni OR ISNULL(Motivo, '') LIKE :dni)
          {cond_estado}
        ORDER BY Fecha_Ingreso DESC, ID_Cuarentena DESC
        OFFSET :offset ROWS FETCH NEXT :tamano ROWS ONLY
    """
    try:
        with obtener_engine().connect() as con:
            return _paginar(con, sql_datos=sql, params=params, pagina=pagina, tamano=tamano)
    except SQLAlchemyError:
        log.exception("Error al listar incidencias de personal", extra={"dni": dni_limpio})
        raise ErrorBaseDatos()
