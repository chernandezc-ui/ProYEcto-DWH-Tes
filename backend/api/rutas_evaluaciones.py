"""
api/rutas_evaluaciones.py
=========================
Router /api/v1/evaluaciones — Dashboard Operativo de Evaluaciones de Campo.

Endpoints (solo lectura, rol viewer+):
    GET /v1/evaluaciones/resumen           Resumen de las 6 evaluaciones esenciales + preparación Six-Week
    GET /v1/evaluaciones/{clave}/detalle   Calendario diario Módulo × Día, cobertura e indicadores propios
"""
from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from nucleo.auth import require_rol
import repositorios.repo_evaluaciones as repo_eval

enrutador_evaluaciones = APIRouter(prefix="/v1/evaluaciones", tags=["Evaluaciones"])

_AUTH = [Depends(require_rol("viewer"))]

ClaveEvaluacion = Literal["pesos", "conteo", "peladas", "ciclos", "brotes", "poda"]


@enrutador_evaluaciones.get(
    "/resumen",
    dependencies=_AUTH,
    summary="Resumen operativo de evaluaciones y preparación Six-Week",
)
async def get_resumen_evaluaciones(
    refrescar: bool = Query(default=False, description="Omite caché TTL para leer directo de SQL Server"),
) -> dict[str, Any]:
    return await asyncio.to_thread(repo_eval.obtener_resumen_evaluaciones, refrescar)


@enrutador_evaluaciones.get(
    "/{clave}/detalle",
    dependencies=_AUTH,
    summary="Detalle diario por módulo, cobertura e indicadores agronómicos",
)
async def get_detalle_evaluacion(
    clave: ClaveEvaluacion,
    dias: int = Query(default=14, ge=7, le=21, description="Cantidad de días evaluados en el calendario"),
    modulo: Optional[int] = Query(default=None, ge=1, description="Filtro opcional por número de módulo"),
    refrescar: bool = Query(default=False, description="Omite caché TTL para leer directo de SQL Server"),
) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            repo_eval.obtener_detalle_evaluacion,
            clave,
            dias,
            modulo,
            refrescar,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
