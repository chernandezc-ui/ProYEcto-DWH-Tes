"""
servicios/servicio_cuarentena.py
================================
Lógica para consultar y gestionar registros en MDM.Cuarentena.
Todos los métodos son async — I/O delegado a asyncio.to_thread.
Emite señales Blinker al EventBus al resolver/rechazar.
"""

from __future__ import annotations

import asyncio
import json

from nucleo.cache import cache
from nucleo.excepciones import ErrorRecursoNoEncontrado
from nucleo.logging import obtener_logger
from servicios.event_bus import EventBus
import repositorios.repo_auditoria as repo_auditoria
import repositorios.repo_cuarentena as repo

log = obtener_logger(__name__)


_TTL_CACHE_LISTAR_SEG = 60
_TTL_CACHE_RESUMEN_SEG = 30
_CACHE_PREFIJO_CUARENTENA = "cuarentena:"
_CLAVE_CACHE_RESUMEN = "cuarentena:resumen"


def _clave_cache_listar(
    pagina: int,
    tamano: int,
    tabla_filtro: str | None,
    estado_filtro: str | None,
    id_registro: str | None = None,
    q: str | None = None,
    columna: str | None = None,
) -> str:
    # La tupla distingue None, textos literales y separadores dentro de filtros.
    return "cuarentena:listar:" + json.dumps(
        [pagina, tamano, tabla_filtro, estado_filtro, id_registro, q, columna],
        ensure_ascii=False,
    )


async def listar_cuarentena(
    pagina: int = 1,
    tamano: int = 20,
    tabla_filtro: str | None = None,
    estado_filtro: str | None = "PENDIENTE",
    id_registro: str | None = None,
    q: str | None = None,
    columna: str | None = None,
    incluir_contexto: bool = False,
) -> dict:
    """Read-through cache: TTL corto para reducir presion sobre MDM.Cuarentena."""
    clave = None if incluir_contexto else _clave_cache_listar(
        pagina, tamano, tabla_filtro, estado_filtro, id_registro, q, columna,
    )
    if clave is not None:
        cacheado = cache.obtener(clave)
        if cacheado is not None:
            return cacheado

    kwargs = {
        "pagina": pagina,
        "tamano": tamano,
        "tabla_filtro": tabla_filtro,
        "estado_filtro": estado_filtro,
    }
    if id_registro or q or columna or incluir_contexto:
        kwargs.update({
            "id_registro": id_registro,
            "q": q,
            "columna": columna,
            "incluir_contexto": incluir_contexto,
        })

    resultado = await asyncio.to_thread(repo.listar_pendientes, **kwargs)
    if clave is not None:
        try:
            cache.guardar(clave, resultado, ttl_segundos=_TTL_CACHE_LISTAR_SEG)
        except (TypeError, ValueError):
            log.debug("Cache no serializable; salto guardado", extra={"clave": clave})
    return resultado

async def resolver_registro(
    tabla_origen: str,
    id_registro: str,
    valor_canonico: str,
    analista: str,
    comentario: str | None,
) -> dict:
    """Marca un registro de MDM.Cuarentena como RESUELTO."""
    rowcount = await asyncio.to_thread(
        repo.marcar_resuelto,
        tabla_origen=tabla_origen,
        id_registro=id_registro,
        valor_canonico=valor_canonico,
        analista=analista,
    )
    if rowcount == 0:
        raise ErrorRecursoNoEncontrado(f"Registro #{id_registro} en {tabla_origen}")

    await asyncio.to_thread(cache.limpiar_por_prefijo, _CACHE_PREFIJO_CUARENTENA)
    await asyncio.to_thread(
        repo_auditoria.insertar_decision_mdm,
        tabla_origen=tabla_origen,
        id_registro=id_registro,
        valor_canonico=valor_canonico,
        decision="RESUELTO",
        analista=analista,
        comentario=comentario or "",
    )

    EventBus.mdm_decision.send(
        "servicio_cuarentena",
        accion="RESUELTO",
        tabla_origen=tabla_origen,
        id_registro=id_registro,
        analista=analista,
    )
    log.info(
        "Registro de cuarentena resuelto",
        extra={"id_registro": id_registro, "tabla_origen": tabla_origen},
    )
    return {
        "id_registro":  id_registro,
        "estado_nuevo": "RESUELTO",
        "mensaje":      f"Registro resuelto con valor corregido '{valor_canonico}'.",
    }


async def rechazar_registro(
    tabla_origen: str,
    id_registro: str,
    motivo: str,
    analista: str,
) -> dict:
    """Marca un registro de MDM.Cuarentena como DESCARTADO."""
    rowcount = await asyncio.to_thread(
        repo.marcar_descartado,
        tabla_origen=tabla_origen,
        id_registro=id_registro,
        analista=analista,
    )
    if rowcount == 0:
        raise ErrorRecursoNoEncontrado(f"Registro #{id_registro} en {tabla_origen}")

    await asyncio.to_thread(cache.limpiar_por_prefijo, _CACHE_PREFIJO_CUARENTENA)
    await asyncio.to_thread(
        repo_auditoria.insertar_decision_mdm,
        tabla_origen=tabla_origen,
        id_registro=id_registro,
        valor_canonico="",
        decision="DESCARTADO",
        analista=analista,
        comentario=motivo,
    )

    EventBus.mdm_decision.send(
        "servicio_cuarentena",
        accion="DESCARTADO",
        tabla_origen=tabla_origen,
        id_registro=id_registro,
        analista=analista,
    )
    log.info(
        "Registro de cuarentena descartado",
        extra={"id_registro": id_registro, "tabla_origen": tabla_origen},
    )
    return {
        "id_registro":  id_registro,
        "estado_nuevo": "DESCARTADO",
        "mensaje":      f"Registro descartado. Motivo: {motivo}",
    }
async def obtener_resumen_cuarentena() -> dict:
    """
    Retorna conteos resumidos por estado.
    Cache TTL corto (30s) para evitar GROUP BY en cada hit del dashboard.
    Se invalida con `cache.limpiar_por_prefijo("cuarentena:")` al resolver/rechazar.
    """
    cacheado = cache.obtener(_CLAVE_CACHE_RESUMEN)
    if cacheado is not None:
        return cacheado

    resumen = await asyncio.to_thread(repo.obtener_resumen)
    try:
        cache.guardar(_CLAVE_CACHE_RESUMEN, resumen, ttl_segundos=_TTL_CACHE_RESUMEN_SEG)
    except (TypeError, ValueError):
        log.debug("Cache de resumen no serializable; salto guardado")
    return resumen


async def resolver_lote(
    registros: list[dict],
    valor_canonico: str,
    analista: str,
    comentario: str | None = None,
) -> dict:
    procesados = 0
    omitidos = 0
    for item in registros:
        rc = await asyncio.to_thread(
            repo.marcar_resuelto,
            tabla_origen=item["tabla_origen"],
            id_registro=item["id_registro"],
            valor_canonico=valor_canonico,
            analista=analista,
        )
        if rc > 0:
            procesados += 1
            await asyncio.to_thread(
                repo_auditoria.insertar_decision_mdm,
                tabla_origen=item["tabla_origen"],
                id_registro=item["id_registro"],
                valor_canonico=valor_canonico,
                decision="RESUELTO",
                analista=analista,
                comentario=comentario or "",
            )
        else:
            omitidos += 1
    if procesados > 0:
        await asyncio.to_thread(cache.limpiar_por_prefijo, _CACHE_PREFIJO_CUARENTENA)
    return {
        "procesados": procesados,
        "omitidos": omitidos,
        "mensaje": f"Lote resuelto: {procesados} procesados, {omitidos} omitidos.",
    }


async def rechazar_lote(
    registros: list[dict],
    motivo: str,
    analista: str,
) -> dict:
    procesados = 0
    omitidos = 0
    for item in registros:
        rc = await asyncio.to_thread(
            repo.marcar_descartado,
            tabla_origen=item["tabla_origen"],
            id_registro=item["id_registro"],
            analista=analista,
        )
        if rc > 0:
            procesados += 1
            await asyncio.to_thread(
                repo_auditoria.insertar_decision_mdm,
                tabla_origen=item["tabla_origen"],
                id_registro=item["id_registro"],
                valor_canonico="",
                decision="DESCARTADO",
                analista=analista,
                comentario=motivo,
            )
        else:
            omitidos += 1
    if procesados > 0:
        await asyncio.to_thread(cache.limpiar_por_prefijo, _CACHE_PREFIJO_CUARENTENA)
    return {
        "procesados": procesados,
        "omitidos": omitidos,
        "mensaje": f"Lote descartado: {procesados} procesados, {omitidos} omitidos.",
    }
