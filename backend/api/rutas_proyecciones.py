from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends, HTTPException
from nucleo.auth import require_rol
from schemas.proyecciones.peticion import PeticionEjecutarProyeccion
from schemas.proyecciones.respuesta import RespuestaProyeccion

enrutador_proyecciones = APIRouter(prefix="/v1/proyecciones", tags=["Proyecciones"])


def _dom():
    import dominio.proyecciones as dom
    return dom


def _svc():
    import servicios.servicio_proyecciones as servicio
    return servicio


def _construir_respuesta_proyeccion(resultado: dict) -> RespuestaProyeccion:
    filas = _dom().calcular_comparativo_semanal(
        resultado["df_semanal"],
        resultado.get("df_anterior"),
    )
    df_detalle_dict = (
        resultado["df_detalle"].to_dict(orient="records")
        if not resultado["df_detalle"].empty
        else []
    )
    return RespuestaProyeccion(
        df_semanal=filas,
        kpis=resultado["kpis"],
        df_detalle=df_detalle_dict,
    )


@enrutador_proyecciones.get("/fechas", dependencies=[Depends(require_rol("viewer"))])
async def fechas_disponibles():
    fechas = await _svc().obtener_fechas_disponibles()
    return {"fechas": fechas}


@enrutador_proyecciones.get("/combinaciones/{id_tiempo}", dependencies=[Depends(require_rol("viewer"))])
async def combinaciones_disponibles(id_tiempo: int):
    import asyncio
    import repositorios.repo_proyecciones as repo
    df = await asyncio.to_thread(repo.obtener_combinaciones_disponibles, id_tiempo)
    return df.to_dict(orient="records") if not df.empty else []


@enrutador_proyecciones.get("/integridad/{id_tiempo}", dependencies=[Depends(require_rol("viewer"))])
async def integridad_datos(
    id_tiempo: int,
    modulo: Optional[int] = None,
    variedad: Optional[str] = None,
    condicion: Optional[str] = None,
):
    import asyncio
    import repositorios.repo_proyecciones as repo
    res = await asyncio.to_thread(repo.verificar_integridad_datos, id_tiempo, modulo, variedad, condicion)
    return res


@enrutador_proyecciones.get("/matriz", dependencies=[Depends(require_rol("viewer"))])
async def cargar_matriz():
    return await _svc().obtener_matriz_proyeccion()


@enrutador_proyecciones.post("/matriz", dependencies=[Depends(require_rol("analista_mdm"))])
async def guardar_matriz(matriz: Dict[str, Dict[str, Any]]):
    try:
        return await _svc().guardar_matriz_proyeccion(matriz)
    except _dom().ErrorValidacionProyeccion as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@enrutador_proyecciones.get("/constantes", dependencies=[Depends(require_rol("viewer"))])
async def cargar_constantes():
    return await _svc().obtener_constantes_biologicas()


@enrutador_proyecciones.put("/constantes", dependencies=[Depends(require_rol("analista_mdm"))])
async def guardar_constantes(constantes: Dict[str, Any]):
    try:
        return await _svc().guardar_constantes_biologicas(constantes)
    except _dom().ErrorValidacionProyeccion as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@enrutador_proyecciones.post("/simular", response_model=RespuestaProyeccion, dependencies=[Depends(require_rol("analista_mdm"))])
async def simular(peticion: PeticionEjecutarProyeccion):
    try:
        resultado = await _svc().simular_proyeccion(
            id_tiempo=peticion.id_tiempo,
            matriz_inputs=peticion.matriz_inputs,
            margen_pesimista=peticion.margen_pesimista,
            margen_optimista=peticion.margen_optimista,
            modulo=peticion.modulo,
            variedad=peticion.variedad,
            condicion=peticion.condicion,
            fundo=peticion.fundo,
            constantes=peticion.constantes,
        )
        return _construir_respuesta_proyeccion(resultado)
    except _dom().ErrorValidacionProyeccion as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@enrutador_proyecciones.post("/ejecutar", response_model=RespuestaProyeccion, dependencies=[Depends(require_rol("analista_mdm"))])
async def ejecutar(peticion: PeticionEjecutarProyeccion):
    try:
        kwargs: Dict[str, Any] = {
            "id_tiempo": peticion.id_tiempo,
            "matriz_inputs": peticion.matriz_inputs,
            "margen_pesimista": peticion.margen_pesimista,
            "margen_optimista": peticion.margen_optimista,
            "modulo": peticion.modulo,
            "variedad": peticion.variedad,
            "condicion": peticion.condicion,
            "fundo": peticion.fundo,
        }
        if peticion.constantes is not None:
            kwargs["constantes"] = peticion.constantes
        resultado = await _svc().ejecutar_proyeccion(**kwargs)
        return _construir_respuesta_proyeccion(resultado)
    except _dom().ErrorValidacionProyeccion as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@enrutador_proyecciones.get("/precision", dependencies=[Depends(require_rol("viewer"))])
async def precision_proyeccion(
    id_tiempo: Optional[int] = None,
    modulo: Optional[int] = None,
    variedad: Optional[str] = None,
    condicion: Optional[str] = None,
    fundo: Optional[str] = None,
):
    try:
        return await _svc().obtener_precision_proyeccion(
            id_tiempo=id_tiempo,
            modulo=modulo,
            variedad=variedad,
            condicion=condicion,
            fundo=fundo,
        )
    except _dom().ErrorValidacionProyeccion as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@enrutador_proyecciones.get("/incidencias-datos", dependencies=[Depends(require_rol("viewer"))])
async def incidencias_datos_proyeccion(
    id_tiempo: Optional[int] = None,
    modulo: Optional[int] = None,
    variedad: Optional[str] = None,
    condicion: Optional[str] = None,
    fundo: Optional[str] = None,
):
    try:
        return await _svc().obtener_incidencias_datos(
            id_tiempo=id_tiempo,
            modulo=modulo,
            variedad=variedad,
            condicion=condicion,
            fundo=fundo,
        )
    except _dom().ErrorValidacionProyeccion as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
