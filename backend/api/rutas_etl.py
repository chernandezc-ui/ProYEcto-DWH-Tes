"""
api/rutas_etl.py
================
Router /api/v1/etl — Pipeline ETL v3 (modelo controlado persistente)

Endpoints:
  POST   /api/v1/etl/corridas                         — Encola corrida
  GET    /api/v1/etl/corridas                         — Historial
  GET    /api/v1/etl/corridas/activas                 — Solo PENDIENTE/EJECUTANDO
  GET    /api/v1/etl/corridas/{id}                    — Estado de una corrida
  GET    /api/v1/etl/corridas/{id}/eventos            — Stream SSE
  DELETE /api/v1/etl/corridas/{id}                    — Solicitar cancelación

Seguridad:
  - GET   → viewer+
  - POST  → operador_etl+
  - DELETE → operador_etl+
"""

from __future__ import annotations

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse
import repositorios.repo_programaciones as repo_programaciones

from nucleo.auth import UsuarioActual, obtener_usuario_actual, require_rol
from nucleo.excepciones import ErrorRecursoNoEncontrado
from nucleo.http_utils import obtener_ip_cliente, obtener_request_id
from nucleo.rate_limit import verificar_rate_limit
from schemas.etl.peticion import PeticionIniciarCorrida
from schemas.etl.respuesta import (
    RespuestaCorridaIniciada,
    RespuestaDetalleCorrida,
    RespuestaEventoCorrida,
    RespuestaFactDisponible,
    RespuestaHistorialCorrida,
    RespuestaPasoCorrida,
)
from servicios.servicio_auth import registrar_accion
from servicios.servicio_etl import (
    cancelar_corrida,
    corrida_existe,
    iniciar_corrida,
    listar_catalogo_facts,
    listar_corridas_activas,
    obtener_corrida,
    obtener_pasos_corrida,
    obtener_salida_corrida,
    stream_eventos_corrida,
    obtener_vista_previa,
)
from servicios.servicio_auditoria import obtener_historial
from repositorios.repo_auditoria import contar_fallos_recientes
from repositorios.repo_corridas import obtener_resumen_control_plane

enrutador_etl = APIRouter(prefix="/v1/etl", tags=["ETL"])

# Políticas de rate-limit por endpoint sensible.
#
# IMPORTANTE: estas dependencias deben recibir `request: Request` con anotación
# de tipo explícita. Si se declaran como `lambda r: ...` FastAPI ve el
# parámetro sin tipo y lo trata como query-parameter obligatorio, devolviendo
# 422 "query.r: Field required" en cada POST.
def _rl_iniciar(request: Request) -> None:
    """Rate-limit: máx 10 intentos de iniciar corrida por 60s por IP."""
    verificar_rate_limit(request, max_intentos=10, ventana_segundos=60)


def _rl_cancelar(request: Request) -> None:
    """Rate-limit: máx 20 solicitudes de cancelación por 60s por IP."""
    verificar_rate_limit(request, max_intentos=20, ventana_segundos=60)


# ── POST /corridas ─────────────────────────────────────────────────────────────

@enrutador_etl.post(
    "/corridas",
    response_model=RespuestaCorridaIniciada,
    summary="Encola una corrida del pipeline ETL",
    description=(
        "Crea el registro en Control.Corrida y lo pone en la cola del runner externo. "
        "Retorna inmediatamente. El runner procesará la corrida de forma asíncrona. "
        "Requiere rol **operador_etl** o superior."
    ),
    dependencies=[Depends(require_rol("operador_etl")), Depends(_rl_iniciar)],
)
async def iniciar_corrida_etl(
    cuerpo: PeticionIniciarCorrida,
    request: Request,
    usuario: Annotated[UsuarioActual, Depends(obtener_usuario_actual)],
) -> RespuestaCorridaIniciada:
    datos = await iniciar_corrida(
        iniciado_por=usuario.nombre_usuario,
        comentario=cuerpo.comentario,
        modo_ejecucion=cuerpo.modo_ejecucion,
        facts=cuerpo.facts,
        incluir_dependencias=cuerpo.incluir_dependencias,
        refrescar_gold=cuerpo.refrescar_gold,
        forzar_relectura_bronce=cuerpo.forzar_relectura_bronce,
    )
    await registrar_accion(
        nombre_usuario=usuario.nombre_usuario,
        accion="LANZAR_ETL",
        endpoint=str(request.url),
        request_id=obtener_request_id(request),
        ip_origen=obtener_ip_cliente(request),
        detalle=json.dumps({
            "id_corrida": datos["id_corrida"],
            "modo": cuerpo.modo_ejecucion,
            "facts": cuerpo.facts or [],
        }, ensure_ascii=False),
    )
    return RespuestaCorridaIniciada(
        id_corrida=datos["id_corrida"],
        id_log=datos.get("id_log"),
        iniciado_por=datos["iniciado_por"],
        fecha_inicio=datos["fecha_inicio"],
        url_stream=f"/api/v1/etl/corridas/{datos['id_corrida']}/eventos",
    )


# ── GET /corridas ──────────────────────────────────────────────────────────────

@enrutador_etl.get(
    "/corridas",
    response_model=list[RespuestaHistorialCorrida],
    summary="Historial de corridas ETL",
    description="Retorna las últimas N ejecuciones desde Auditoria.Log_Carga.",
    dependencies=[Depends(require_rol("viewer"))],
)
async def listar_historial(
    limite: int = Query(default=50, ge=1, le=500),
) -> list[RespuestaHistorialCorrida]:
    registros = await obtener_historial(limite=limite)
    return [RespuestaHistorialCorrida(**r) for r in registros]


# ── GET /fallos-recientes ──────────────────────────────────────────────────────

@enrutador_etl.get(
    "/fallos-recientes",
    summary="Conteo de fallos ETL recientes (resumen para dashboard)",
    description=(
        "Retorna `{fallos, ultimo_fallo_fecha, ultimo_fallo_tabla}` sobre las "
        "últimas N horas (default 24h). Una sola consulta agregada sobre "
        "Auditoria.Log_Carga con índice por Fecha_Inicio — pensado para alimentar "
        "el indicador de salud sin bajar el historial completo. "
        "Requiere rol **viewer** o superior."
    ),
    dependencies=[Depends(require_rol("viewer"))],
)
async def fallos_recientes(
    horas: int = Query(default=24, ge=1, le=168),
) -> dict:
    return contar_fallos_recientes(horas=horas)


# ── GET /corridas/activas ──────────────────────────────────────────────────────

@enrutador_etl.get(
    "/corridas/activas",
    summary="Corridas activas (PENDIENTE o EJECUTANDO)",
    description=(
        "Lista las corridas en estado PENDIENTE o EJECUTANDO. Pensado para "
        "alimentar dashboards en vivo (polling cada pocos segundos). "
        "Requiere rol **viewer** o superior."
    ),
    dependencies=[Depends(require_rol("viewer"))],
)
async def corridas_activas(
    limite: int = Query(default=50, ge=1, le=500),
) -> list[dict]:
    return await listar_corridas_activas(limite=limite)


# ── GET /resumen ───────────────────────────────────────────────────────────────

@enrutador_etl.get(
    "/resumen",
    summary="Resumen del control-plane ETL (una query agregada)",
    description=(
        "Retorna corridas_activas, comandos_pendientes y comandos_procesando en una "
        "sola query agregada. Pensado para polling de alta frecuencia desde dashboards. "
        "Requiere rol **viewer** o superior."
    ),
    dependencies=[Depends(require_rol("viewer"))],
)
async def resumen_control_plane() -> dict:
    return await asyncio.to_thread(obtener_resumen_control_plane)


@enrutador_etl.get(
    "/facts",
    response_model=list[RespuestaFactDisponible],
    summary="Catálogo de facts soportadas por rerun",
    dependencies=[Depends(require_rol("viewer"))],
)
async def catalogo_facts() -> list[RespuestaFactDisponible]:
    facts = await listar_catalogo_facts()
    return [RespuestaFactDisponible(**fact) for fact in facts]


@enrutador_etl.get(
    "/preview/{tabla}",
    summary="Vista previa de datos de una tabla",
    dependencies=[Depends(require_rol("viewer"))],
)
async def preview_tabla(tabla: str) -> dict:
    return await obtener_vista_previa(tabla)

# ── GET /corridas/{id} ─────────────────────────────────────────────────────────

@enrutador_etl.get(
    "/corridas/{id_corrida}",
    response_model=RespuestaDetalleCorrida,
    summary="Estado de una corrida",
    dependencies=[Depends(require_rol("viewer"))],
)
async def estado_corrida(id_corrida: str) -> RespuestaDetalleCorrida:
    datos = await obtener_corrida(id_corrida)
    if datos is None:
        raise ErrorRecursoNoEncontrado(f"Corrida '{id_corrida}'")
    return RespuestaDetalleCorrida(**datos)


@enrutador_etl.get(
    "/corridas/{id_corrida}/pasos",
    response_model=list[RespuestaPasoCorrida],
    summary="Traza de pasos de una corrida",
    dependencies=[Depends(require_rol("viewer"))],
)
async def pasos_corrida(id_corrida: str) -> list[RespuestaPasoCorrida]:
    if not await corrida_existe(id_corrida):
        raise ErrorRecursoNoEncontrado(f"Corrida '{id_corrida}'")
    pasos = await obtener_pasos_corrida(id_corrida)
    return [RespuestaPasoCorrida(**paso) for paso in pasos]


# ── GET /corridas/{id}/salida ─────────────────────────────────────────────────

@enrutador_etl.get(
    "/corridas/{id_corrida}/salida",
    response_model=list[RespuestaEventoCorrida],
    summary="Últimas líneas de salida de una corrida",
    description=(
        "Devuelve las últimas N líneas que escribió el subproceso del pipeline (stdout y stderr mezclados), "
        "guardadas en Control.Corrida_Evento. Es la forma de ver por qué una corrida terminó con error "
        "sin abrir el canal SSE. Solo lectura. Requiere rol **viewer** o superior."
    ),
    dependencies=[Depends(require_rol("viewer"))],
)
async def salida_corrida(
    id_corrida: str,
    ultimas: int = Query(default=200, ge=1, le=1000, description="Cuántas líneas finales devolver."),
) -> list[RespuestaEventoCorrida]:
    if not await corrida_existe(id_corrida):
        raise ErrorRecursoNoEncontrado(f"Corrida '{id_corrida}'")
    eventos = await obtener_salida_corrida(id_corrida, limite=ultimas)
    return [RespuestaEventoCorrida(**e) for e in eventos]


# ── GET /corridas/{id}/eventos (SSE) ──────────────────────────────────────────

@enrutador_etl.get(
    "/corridas/{id_corrida}/eventos",
    summary="Stream SSE de una corrida",
    description=(
        "Abre un canal SSE que transmite eventos de la corrida leyendo de "
        "Control.Corrida_Evento. Sobrevive reinicios del servidor web. "
        "Múltiples clientes pueden suscribirse simultáneamente. "
        "Termina cuando la corrida llega a estado terminal. "
        "Requiere rol **viewer** o superior."
    ),
    dependencies=[Depends(require_rol("viewer"))],
)
async def stream_corrida(id_corrida: str) -> EventSourceResponse:
    if not await corrida_existe(id_corrida):
        raise ErrorRecursoNoEncontrado(f"Corrida '{id_corrida}'")
    return EventSourceResponse(stream_eventos_corrida(id_corrida), ping=20)


# ── DELETE /corridas/{id} — Cancelar ─────────────────────────────────────────

@enrutador_etl.delete(
    "/corridas/{id_corrida}",
    summary="Solicitar cancelación de una corrida",
    description=(
        "Marca la corrida como CANCELADO. "
        "El runner detecta el cambio en su próximo ciclo de heartbeat (≤30s). "
        "Requiere rol **operador_etl** o superior."
    ),
    dependencies=[Depends(require_rol("operador_etl")), Depends(_rl_cancelar)],
)
async def cancelar(
    id_corrida: str,
    request: Request,
    usuario: Annotated[UsuarioActual, Depends(obtener_usuario_actual)],
) -> dict:
    datos = await obtener_corrida(id_corrida)
    if datos is None:
        raise ErrorRecursoNoEncontrado(f"Corrida '{id_corrida}'")

    cancelado = await cancelar_corrida(id_corrida, usuario.nombre_usuario)

    await registrar_accion(
        nombre_usuario=usuario.nombre_usuario,
        accion="CANCELAR_ETL",
        endpoint=str(request.url),
        request_id=obtener_request_id(request),
        ip_origen=obtener_ip_cliente(request),
        detalle=f"id_corrida={id_corrida} cancelado={cancelado}",
    )

    if not cancelado:
        return {"mensaje": "La corrida ya no estaba en estado activo.", "cancelado": False}
    return {"mensaje": "Cancelación solicitada. El runner detendrá el proceso en breve.", "cancelado": True}


# ── Programaciones ETL (Control.Programacion_ETL) ────────────────────────────

class PeticionProgramacionEtl(BaseModel):
    nombre: str = Field(min_length=1, max_length=150)
    descripcion: str | None = Field(default=None, max_length=500)
    activo: bool = True
    tipo_frecuencia: str = Field(default="DIARIO", pattern="^(DIARIO|SEMANAL|INTERVALO_HORAS)$")
    zona_horaria: str = Field(default="America/Lima", max_length=64)
    hora_ejecucion: str | None = Field(default=None, max_length=8)
    dias_semana: list[str] | None = None
    intervalo_horas: int | None = Field(default=None, ge=1, le=168)
    modo_ejecucion: str = Field(default="completo", pattern="^(completo|facts)$")
    facts: list[str] | None = None
    incluir_dependencias: bool = True
    refrescar_gold: bool = True
    forzar_relectura: bool = False
    max_reintentos: int = Field(default=1, ge=0, le=5)
    timeout_seg: int = Field(default=3600, ge=60, le=86400)
    evitar_solapamiento: bool = True


class PeticionPatchProgramacionEtl(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=150)
    descripcion: str | None = Field(default=None, max_length=500)
    activo: bool | None = None
    tipo_frecuencia: str | None = Field(default=None, pattern="^(DIARIO|SEMANAL|INTERVALO_HORAS)$")
    zona_horaria: str | None = Field(default=None, max_length=64)
    hora_ejecucion: str | None = Field(default=None, max_length=8)
    dias_semana: list[str] | None = None
    intervalo_horas: int | None = Field(default=None, ge=1, le=168)
    modo_ejecucion: str | None = Field(default=None, pattern="^(completo|facts)$")
    facts: list[str] | None = None
    incluir_dependencias: bool | None = None
    refrescar_gold: bool | None = None
    forzar_relectura: bool | None = None
    max_reintentos: int | None = Field(default=None, ge=0, le=5)
    timeout_seg: int | None = Field(default=None, ge=60, le=86400)
    evitar_solapamiento: bool | None = None


@enrutador_etl.get(
    "/programaciones",
    summary="Lista programaciones ETL",
    dependencies=[Depends(require_rol("viewer"))],
)
async def listar_programaciones_etl() -> list[dict]:
    return await asyncio.to_thread(repo_programaciones.listar_programaciones)


@enrutador_etl.post(
    "/programaciones",
    status_code=status.HTTP_201_CREATED,
    summary="Crea una programación ETL",
    dependencies=[Depends(require_rol("operador_etl"))],
)
async def crear_programacion_etl(
    cuerpo: PeticionProgramacionEtl,
    usuario: Annotated[UsuarioActual, Depends(obtener_usuario_actual)],
) -> dict:
    return await asyncio.to_thread(
        repo_programaciones.crear_programacion,
        cuerpo.model_dump(),
        usuario.nombre_usuario,
    )


@enrutador_etl.patch(
    "/programaciones/{id_programacion}",
    summary="Actualiza o pausa una programación ETL",
    dependencies=[Depends(require_rol("operador_etl"))],
)
async def actualizar_programacion_etl(
    id_programacion: int,
    cuerpo: PeticionPatchProgramacionEtl,
    usuario: Annotated[UsuarioActual, Depends(obtener_usuario_actual)],
) -> dict:
    return await asyncio.to_thread(
        repo_programaciones.actualizar_programacion,
        id_programacion,
        cuerpo.model_dump(exclude_unset=True),
        usuario.nombre_usuario,
    )


@enrutador_etl.delete(
    "/programaciones/{id_programacion}",
    summary="Elimina una programación ETL",
    dependencies=[Depends(require_rol("operador_etl"))],
)
async def eliminar_programacion_etl(id_programacion: int) -> dict:
    await asyncio.to_thread(repo_programaciones.eliminar_programacion, id_programacion)
    return {"ok": True, "mensaje": f"Programación #{id_programacion} eliminada."}


@enrutador_etl.post(
    "/programaciones/{id_programacion}/ejecutar",
    response_model=RespuestaCorridaIniciada,
    summary="Dispara manualmente una programación ETL",
    dependencies=[Depends(require_rol("operador_etl")), Depends(_rl_iniciar)],
)
async def ejecutar_programacion_etl(
    id_programacion: int,
    request: Request,
    usuario: Annotated[UsuarioActual, Depends(obtener_usuario_actual)],
) -> RespuestaCorridaIniciada:
    prog = await asyncio.to_thread(repo_programaciones.obtener_programacion, id_programacion)
    datos = await iniciar_corrida(
        iniciado_por=usuario.nombre_usuario,
        comentario=f"Disparo manual programación #{id_programacion}: {prog['nombre']}",
        modo_ejecucion=prog["modo_ejecucion"],
        facts=prog["facts"] or None,
        incluir_dependencias=prog["incluir_dependencias"],
        refrescar_gold=prog["refrescar_gold"],
        forzar_relectura_bronce=prog["forzar_relectura"],
        max_reintentos=prog["max_reintentos"],
        timeout_segundos=prog["timeout_seg"],
    )
    await asyncio.to_thread(
        repo_programaciones.marcar_disparo, id_programacion, datos["id_corrida"], datos.get("estado", "PENDIENTE"),
    )
    await registrar_accion(
        nombre_usuario=usuario.nombre_usuario,
        accion="LANZAR_ETL",
        endpoint=str(request.url),
        request_id=obtener_request_id(request),
        ip_origen=obtener_ip_cliente(request),
        detalle=json.dumps({
            "id_corrida": datos["id_corrida"],
            "id_programacion": id_programacion,
            "modo": prog["modo_ejecucion"],
            "facts": prog["facts"] or [],
        }, ensure_ascii=False),
    )
    return RespuestaCorridaIniciada(
        id_corrida=datos["id_corrida"],
        id_log=datos.get("id_log"),
        iniciado_por=datos["iniciado_por"],
        fecha_inicio=datos["fecha_inicio"],
        url_stream=f"/api/v1/etl/corridas/{datos['id_corrida']}/eventos",
        estado=datos.get("estado", "PENDIENTE"),
    )
