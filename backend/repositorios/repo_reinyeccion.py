"""
repositorios/repo_reinyeccion.py
=================================
Capa de datos para la Herramienta de Reinyección MDM.

Lógica:
  Para cada registro RESUELTO en MDM.Cuarentena que tenga un
  ID_Registro_Origen válido, localiza la fila correspondiente en la
  tabla Bronce y restablece su Estado_Carga → 'CARGADO'.

  Esto permite que el pipeline ETL procese de nuevo esos registros
  con las reglas MDM ya actualizadas, sin que el usuario tenga que
  re-subir archivos.

Contrato:
  - Retorna dicts simples o lanza ErrorBaseDatos.
  - Nunca expone SQLAlchemy al exterior.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from nucleo.conexion import obtener_engine
from nucleo.excepciones import ErrorBaseDatos
from nucleo.logging import obtener_logger

log = obtener_logger(__name__)

# Mapa canónico: nombre normalizado del origen lógico que aparece en
# MDM.Cuarentena.Tabla_Origen → lista de tablas Bronce físicas con su PK real.
# Cada origen puede mapear a una o varias tablas físicas (caso clima, cosecha y poda).
# Verificado contra INFORMATION_SCHEMA en LCP-PAG-PRACTIC el 2026-04-27.
_TABLAS_BRONCE: dict[str, list[dict[str, str]]] = {
    "bronce.peladas":                  [{"tabla": "Bronce.Peladas",                  "pk": "ID_Peladas"}],
    "bronce.tasa_crecimiento_brotes":  [{"tabla": "Bronce.Tasa_Crecimiento_Brotes",  "pk": "ID_Tasa_Crecimiento"}],
    "bronce.evaluacion_pesos":         [{"tabla": "Bronce.Evaluacion_Pesos",         "pk": "ID_Evaluacion_Pesos"}],
    "bronce.evaluacion_vegetativa":    [{"tabla": "Bronce.Evaluacion_Vegetativa",    "pk": "ID_Evaluacion_Vegetativa"}],
    "bronce.conteo_fruta":             [{"tabla": "Bronce.Conteo_Fruta",             "pk": "ID_Conteo_Fruta"}],
    "bronce.induccion_floral":         [{"tabla": "Bronce.Induccion_Floral",         "pk": "ID_Induccion_Floral"}],
    "bronce.fisiologia":               [{"tabla": "Bronce.Fisiologia",               "pk": "ID_Fisiologia"}],
    "bronce.tareo":                    [{"tabla": "Bronce.Consolidado_Tareos",       "pk": "ID_Tareo"}],
    "bronce.consolidado_tareos":       [{"tabla": "Bronce.Consolidado_Tareos",       "pk": "ID_Tareo"}],
    # Origen lógico clima → 2 tablas físicas (manifiesto Fact_Telemetria_Clima)
    "bronce.clima":                    [{"tabla": "Bronce.Reporte_Clima",            "pk": "ID_Reporte_Clima"}],
    "bronce.reporte_clima":            [{"tabla": "Bronce.Reporte_Clima",            "pk": "ID_Reporte_Clima"}],
    # Origen lógico cosecha SAP → 2 tablas físicas (manifiesto Fact_Cosecha_SAP)
    "bronce.cosecha_sap": [
        {"tabla": "Bronce.Reporte_Cosecha", "pk": "ID_Reporte_Cosecha"},
        {"tabla": "Bronce.Data_SAP",        "pk": "ID_Data_SAP"},
    ],
    "bronce.reporte_cosecha":          [{"tabla": "Bronce.Reporte_Cosecha",          "pk": "ID_Reporte_Cosecha"}],
    "bronce.data_sap":                 [{"tabla": "Bronce.Data_SAP",                 "pk": "ID_Data_SAP"}],
    # Origen lógico ciclo poda → 2 tablas físicas (manifiesto Fact_Ciclo_Poda)
    "bronce.ciclo_poda": [
        {"tabla": "Bronce.Evaluacion_Calidad_Poda", "pk": "ID_Evaluacion_Poda"},
        {"tabla": "Bronce.Ciclos_Fenologicos",      "pk": "ID_Ciclo_Fenologico"},
    ],
    "bronce.evaluacion_calidad_poda":  [{"tabla": "Bronce.Evaluacion_Calidad_Poda",  "pk": "ID_Evaluacion_Poda"}],
    "bronce.ciclos_fenologicos":       [{"tabla": "Bronce.Ciclos_Fenologicos",       "pk": "ID_Ciclo_Fenologico"}],
    # Sanidad — el manifiesto usa Bronce.Seguimiento_Errores como fuente
    "bronce.sanidad_activo":           [{"tabla": "Bronce.Seguimiento_Errores",      "pk": "ID_Seguimiento_Errores"}],
    "bronce.seguimiento_errores":      [{"tabla": "Bronce.Seguimiento_Errores",      "pk": "ID_Seguimiento_Errores"}],
    # Tablas que generaban casos en cuarentena y no estaban en el mapa (siempre salían «omitidas»).
    # PK y columna Estado_Carga verificadas contra INFORMATION_SCHEMA el 2026-11-12.
    "bronce.base_plantas_area":        [{"tabla": "Bronce.Base_Plantas_Area",        "pk": "ID_Base_Plantas_Area"}],
    "bronce.censo_plantas":            [{"tabla": "Bronce.Censo_Plantas",            "pk": "ID_Censo_Plantas"}],
    "bronce.floracion":                [{"tabla": "Bronce.Floracion",                "pk": "ID_Floracion"}],
    "bronce.telemetria_clima":         [{"tabla": "Bronce.Telemetria_Clima",         "pk": "ID_Telemetria_Clima"}],
}

# Estados de Estado_Carga en Bronce que significan «ya no hay nada que reinyectar».
_YA_REINYECTADOS = {"CARGADO", "PROCESADO"}


def obtener_resueltos_pendientes(tabla_filtro: str | None = None) -> list[dict]:
    """
    Obtiene todos los registros RESUELTOS en MDM.Cuarentena que aún no han
    sido reinyectados al pipeline (es decir, ID_Registro_Origen IS NOT NULL).

    Opcional: filtrar por tabla_origen (parcial, case-insensitive).
    """
    clausula_filtro = ""
    params: dict = {}
    if tabla_filtro:
        clausula_filtro = "AND LOWER(Tabla_Origen) LIKE :filtro"
        params["filtro"] = f"%{tabla_filtro.lower()}%"

    try:
        with obtener_engine().connect() as con:
            filas = con.execute(
                text(f"""
                    SELECT
                        CAST(ID_Cuarentena AS VARCHAR(30)) AS id_cuarentena,
                        Tabla_Origen                       AS tabla_origen,
                        Campo_Origen                       AS campo_origen,
                        Valor_Recibido                     AS valor_raw,
                        Valor_Corregido                    AS valor_corregido,
                        ID_Registro_Origen                 AS id_registro_origen
                    FROM MDM.Cuarentena
                    WHERE Estado = 'RESUELTO'
                      AND ID_Registro_Origen IS NOT NULL
                    {clausula_filtro}
                    ORDER BY Tabla_Origen, ID_Cuarentena
                """),
                params,
            ).fetchall()

        return [dict(f._mapping) for f in filas]

    except SQLAlchemyError:
        log.exception("Error al obtener resueltos para reinyección")
        raise ErrorBaseDatos()


def reinyectar_en_bronce(registros: list[dict]) -> dict:
    """
    Reinyecta en Bronce los registros resueltos de cuarentena y los CONSUME.

    Por cada registro RESUELTO con ID_Registro_Origen:
      - fila en Bronce con Estado_Carga = 'RECHAZADO'   -> pasa a 'CARGADO' (el pipeline la reprocesa).
      - fila ya 'CARGADO' o 'PROCESADO'                 -> no hay nada que hacer (ya estaba en cola o procesada).
      - fila inexistente, tabla sin mapa o estado raro   -> se omite y el caso sigue RESUELTO (se explica en `detalle`).
    Los dos primeros casos pasan a Estado = 'REINYECTADO' en MDM.Cuarentena: así dejan de contar como «listos para
    reinyectar» y no se vuelven a procesar en cada ejecución. Todo ocurre en una sola transacción.

    Retorna: {reinyectados, ya_en_cola, omitidos, marcados, detalle}
    """
    reinyectados = 0
    ya_en_cola = 0
    omitidos = 0
    marcados = 0
    detalle: list[str] = []

    por_tabla: dict[str, list[dict]] = {}
    for reg in registros:
        tabla_key = reg["tabla_origen"].lower()
        id_origen = reg.get("id_registro_origen")

        if tabla_key not in _TABLAS_BRONCE:
            omitidos += 1
            detalle.append(f"⚠️ Tabla '{reg['tabla_origen']}' no mapeada — omitida (caso #{reg['id_cuarentena']}).")
            continue

        if not id_origen:
            omitidos += 1
            detalle.append(f"⚠️ Registro #{reg['id_cuarentena']} sin ID_Registro_Origen — omitido.")
            continue

        por_tabla.setdefault(tabla_key, []).append(reg)

    if not por_tabla:
        return {"reinyectados": 0, "ya_en_cola": 0, "omitidos": omitidos, "marcados": 0, "detalle": detalle}

    try:
        with obtener_engine().begin() as con:
            for tabla_key, regs in por_tabla.items():
                destinos = _TABLAS_BRONCE[tabla_key]
                ids = sorted({int(r["id_registro_origen"]) for r in regs})
                nombres = ", ".join(d["tabla"] for d in destinos)
                # 1) Estado actual de cada ID en lotes de 500 (< tope 2,100 parámetros de SQL Server).
                estados: dict[int, set[str]] = {}
                for start in range(0, len(ids), 500):
                    lote_ids = ids[start:start + 500]
                    placeholders = ", ".join(f":id_{i}" for i in range(len(lote_ids)))
                    params_ids = {f"id_{i}": v for i, v in enumerate(lote_ids)}
                    for destino in destinos:
                        filas = con.execute(
                            text(f"SELECT {destino['pk']} AS id_bronce, Estado_Carga AS estado "
                                 f"FROM {destino['tabla']} WHERE {destino['pk']} IN ({placeholders})"),
                            params_ids,
                        ).fetchall()
                        for f in filas:
                            estados.setdefault(int(f._mapping["id_bronce"]), set()).add(str(f._mapping["estado"] or "").upper())

                    # 2) Devolver a CARGADO las filas RECHAZADAS.
                    for destino in destinos:
                        resultado = con.execute(
                            text(f"""
                                UPDATE {destino['tabla']}
                                SET Estado_Carga = 'CARGADO'
                                WHERE {destino['pk']} IN ({placeholders})
                                  AND Estado_Carga = 'RECHAZADO'
                            """),
                            params_ids,
                        )
                        log.info(
                            "Reinyección completada para tabla",
                            extra={"tabla": destino["tabla"], "actualizados": resultado.rowcount, "candidatos": len(lote_ids)},
                        )

                # 3) Clasificar cada caso y decidir cuáles se consumen.
                a_marcar: list[int] = []
                n_reinyectados = n_ya = 0
                for reg in regs:
                    id_o = int(reg["id_registro_origen"])
                    est = estados.get(id_o)
                    if not est:
                        omitidos += 1
                        detalle.append(f"⚠️ Caso #{reg['id_cuarentena']}: el ID {id_o} no existe en {nombres} — omitido.")
                    elif "RECHAZADO" in est:
                        n_reinyectados += 1
                        a_marcar.append(int(reg["id_cuarentena"]))
                    elif est <= _YA_REINYECTADOS:
                        n_ya += 1
                        a_marcar.append(int(reg["id_cuarentena"]))
                    else:
                        omitidos += 1
                        detalle.append(
                            f"⚠️ Caso #{reg['id_cuarentena']}: Estado_Carga {'/'.join(sorted(est))} en {nombres} — omitido."
                        )
                reinyectados += n_reinyectados
                ya_en_cola += n_ya
                if n_reinyectados:
                    detalle.append(f"✅ {nombres}: {n_reinyectados} registros reactivados de {len(regs)} candidatos.")
                if n_ya:
                    detalle.append(f"ℹ️ {nombres}: {n_ya} registros ya estaban cargados o procesados; no hizo falta reactivarlos.")

                # 4) Consumir los casos reinyectados en lotes de 500 (< tope 2,100 parámetros SQL Server).
                if a_marcar:
                    for start in range(0, len(a_marcar), 500):
                        lote_marc = a_marcar[start:start + 500]
                        marc = ", ".join(f":c_{i}" for i in range(len(lote_marc)))
                        params_marc = {f"c_{i}": v for i, v in enumerate(lote_marc)}
                        params_marc["tabla_origen"] = regs[0]["tabla_origen"]
                        r = con.execute(
                            text(f"""
                                UPDATE MDM.Cuarentena
                                SET Estado = 'REINYECTADO'
                                WHERE Estado = 'RESUELTO'
                                  AND Tabla_Origen = :tabla_origen
                                  AND ID_Cuarentena IN ({marc})
                            """),
                            params_marc,
                        )
                        marcados += int(r.rowcount or 0)

    except SQLAlchemyError:
        log.exception("Error durante reinyección en Bronce")
        raise ErrorBaseDatos()

    return {"reinyectados": reinyectados, "ya_en_cola": ya_en_cola, "omitidos": omitidos, "marcados": marcados, "detalle": detalle}


def contar_candidatos_reinyeccion(tabla_filtro: str | None = None) -> int:
    """Retorna el conteo rápido de registros RESUELTOS disponibles para reinyectar."""
    clausula_filtro = ""
    params: dict = {}
    if tabla_filtro:
        clausula_filtro = "AND LOWER(Tabla_Origen) LIKE :filtro"
        params["filtro"] = f"%{tabla_filtro.lower()}%"

    try:
        with obtener_engine().connect() as con:
            total = con.execute(
                text(f"""
                    SELECT COUNT(*)
                    FROM MDM.Cuarentena
                    WHERE Estado = 'RESUELTO'
                      AND ID_Registro_Origen IS NOT NULL
                    {clausula_filtro}
                """),
                params,
            ).scalar() or 0
        return int(total)
    except SQLAlchemyError:
        log.exception("Error al contar candidatos para reinyección")
        raise ErrorBaseDatos()
