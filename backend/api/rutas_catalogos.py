"""
api/rutas_catalogos.py
======================
Router /api/v1/catalogos — Catálogos MDM y Silver de solo lectura.

Seguridad: viewer+ en todos los endpoints.
"""

from __future__ import annotations

import asyncio
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from nucleo.auth import require_rol
from nucleo.cache import cache
import repositorios.repo_catalogos as repo_catalogos
from schemas.catalogos.peticion import PeticionCrearDimVariedad
from schemas.catalogos.respuesta import (
    RespuestaDimVariedad,
    RespuestaGeografia,
    RespuestaOperacionVariedad,
    RespuestaPaginadaCatalogo,
    RespuestaPersonal,
    RespuestaVariedad,
)
from servicios.servicio_catalogos import (
    cambiar_estado_dim_variedad,
    crear_dim_variedad,
    listar_dim_variedades,
    listar_geografia,
    listar_personal,
    listar_variedades,
)

enrutador_catalogos = APIRouter(prefix="/v1/catalogos", tags=["Catálogos"])


def _construir_respuesta_paginada(resultado: dict, schema_fila) -> RespuestaPaginadaCatalogo:
    return RespuestaPaginadaCatalogo(
        total=resultado["total"],
        pagina=resultado["pagina"],
        tamano=resultado["tamano"],
        datos=[schema_fila(**fila) for fila in resultado["datos"]],
    )


@enrutador_catalogos.get(
    "/variedades",
    summary="Catálogo MDM de variedades (MDM.Catalogo_Variedades)",
    dependencies=[Depends(require_rol("viewer"))],
)
async def obtener_variedades(
    pagina: int = Query(default=1, ge=1),
    tamano: int = Query(default=20, ge=1, le=10000),
) -> RespuestaPaginadaCatalogo:
    resultado = await listar_variedades(pagina=pagina, tamano=tamano)
    return _construir_respuesta_paginada(resultado, RespuestaVariedad)


@enrutador_catalogos.get(
    "/variedades/dim",
    summary="Dimensión DWH de variedades (Silver.Dim_Variedad)",
    description="Retorna todas las variedades ya homologadas en la dimensión Silver del DWH.",
    dependencies=[Depends(require_rol("viewer"))],
)
async def obtener_dim_variedades(
    pagina: int = Query(default=1, ge=1),
    tamano: int = Query(default=20, ge=1, le=10000),
) -> RespuestaPaginadaCatalogo:
    resultado = await listar_dim_variedades(pagina=pagina, tamano=tamano)
    return _construir_respuesta_paginada(resultado, RespuestaDimVariedad)


@enrutador_catalogos.post(
    "/variedades/dim",
    summary="Crear variedad en Silver.Dim_Variedad (solo admin)",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_rol("admin"))],
)
async def crear_variedad_dim(
    peticion: PeticionCrearDimVariedad,
) -> RespuestaOperacionVariedad:
    """Crea una nueva variedad activa en Silver.Dim_Variedad."""
    try:
        dato = await crear_dim_variedad(
            nombre_variedad=peticion.nombre_variedad,
            breeder=peticion.breeder,
        )
        return RespuestaOperacionVariedad(
            ok=True,
            mensaje=f"Variedad '{peticion.nombre_variedad}' creada con ID {dato['ID_Variedad']}.",
            dato=dato,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@enrutador_catalogos.patch(
    "/variedades/dim/{id_variedad}/desactivar",
    summary="Desactivar variedad (soft-delete) — solo admin",
    dependencies=[Depends(require_rol("admin"))],
)
async def desactivar_variedad_dim(id_variedad: int) -> RespuestaOperacionVariedad:
    """Marca Es_Activa=0 en Silver.Dim_Variedad. El registro se conserva para trazabilidad."""
    try:
        dato = await cambiar_estado_dim_variedad(id_variedad=id_variedad, es_activa=False)
        return RespuestaOperacionVariedad(
            ok=True,
            mensaje=f"Variedad ID {id_variedad} desactivada correctamente.",
            dato=dato,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.patch(
    "/variedades/dim/{id_variedad}/reactivar",
    summary="Reactivar variedad — solo admin",
    dependencies=[Depends(require_rol("admin"))],
)
async def reactivar_variedad_dim(id_variedad: int) -> RespuestaOperacionVariedad:
    """Restaura Es_Activa=1 en Silver.Dim_Variedad."""
    try:
        dato = await cambiar_estado_dim_variedad(id_variedad=id_variedad, es_activa=True)
        return RespuestaOperacionVariedad(
            ok=True,
            mensaje=f"Variedad ID {id_variedad} reactivada correctamente.",
            dato=dato,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.get(
    "/geografia",
    summary="Lista la geografía vigente (filtros server-side)",
    dependencies=[Depends(require_rol("viewer"))],
)
async def obtener_geografia(
    pagina: int = Query(default=1, ge=1),
    # Tope reducido a 200 — antes 10000 generaba payloads de ~36k filas
    # innecesariamente. Filtros server-side hacen viable la página de 50.
    tamano: int = Query(default=50, ge=1, le=200),
    texto: str | None = Query(
        default=None,
        min_length=1,
        max_length=80,
        description="Substring sobre fundo, sector, válvula, código SAP, cama (accent-insensitive).",
    ),
    fundo: str | None = Query(default=None, max_length=80),
    sector: str | None = Query(default=None, max_length=80),
) -> RespuestaPaginadaCatalogo:
    resultado = await listar_geografia(
        pagina=pagina,
        tamano=tamano,
        texto=texto,
        fundo=fundo,
        sector=sector,
    )
    return _construir_respuesta_paginada(resultado, RespuestaGeografia)


@enrutador_catalogos.get(
    "/personal",
    summary="Lista el catálogo de personal",
    dependencies=[Depends(require_rol("viewer"))],
)
async def obtener_personal(
    pagina: int = Query(default=1, ge=1),
    tamano: int = Query(default=20, ge=1, le=10000),
) -> RespuestaPaginadaCatalogo:
    resultado = await listar_personal(pagina=pagina, tamano=tamano)
    return _construir_respuesta_paginada(resultado, RespuestaPersonal)


# ── Etapa 2: Geografía, Variedades MDM, Campañas y Personal ──────────────────

class PeticionGeografia(BaseModel):
    fundo: str = Field(min_length=1, max_length=100)
    sector: str = Field(min_length=1, max_length=100)
    modulo: int | None = None
    turno: int | None = None
    valvula: str | None = Field(default=None, max_length=50)
    cama: str | None = Field(default=None, max_length=50)
    codigo_sap_campo: str | None = Field(default=None, max_length=50)
    es_test_block: bool = False
    es_vigente: bool = True


class PeticionVigencia(BaseModel):
    es_vigente: bool


class PeticionVariedadMdm(BaseModel):
    nombre_canonico: str = Field(min_length=1, max_length=100)
    breeder: str | None = Field(default=None, max_length=100)
    es_activa: bool = True


class PeticionEstadoMdm(BaseModel):
    es_activa: bool


class PeticionCampana(BaseModel):
    codigo: str | None = Field(default=None, max_length=20)
    nombre_campana: str = Field(min_length=1, max_length=100)
    fecha_inicio: str = Field(min_length=10, max_length=10)
    fecha_fin: str = Field(min_length=10, max_length=10)
    es_activa: bool = True
    descripcion: str | None = Field(default=None, max_length=100)


class PeticionOperario(BaseModel):
    dni: str = Field(min_length=4, max_length=20)
    nombre_completo: str = Field(min_length=2, max_length=200)
    rol: str | None = Field(default=None, max_length=100)
    sexo: str | None = Field(default=None, max_length=10)
    id_planilla: str | None = Field(default=None, max_length=20)
    es_activo: bool = True


@enrutador_catalogos.post("/geografia", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_rol("admin"))])
async def crear_geografia(cuerpo: PeticionGeografia) -> RespuestaOperacionVariedad:
    dato = await asyncio.to_thread(repo_catalogos.insertar_geografia, cuerpo.model_dump())
    await asyncio.to_thread(cache.limpiar_todo)
    return RespuestaOperacionVariedad(ok=True, mensaje="Unidad geográfica creada.", dato=dato)


@enrutador_catalogos.patch("/geografia/{id_geografia}", dependencies=[Depends(require_rol("admin"))])
async def editar_geografia(id_geografia: int, cuerpo: PeticionGeografia) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(repo_catalogos.actualizar_geografia, id_geografia, cuerpo.model_dump())
        await asyncio.to_thread(cache.limpiar_todo)
        return RespuestaOperacionVariedad(ok=True, mensaje="Unidad geográfica actualizada.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.patch("/geografia/{id_geografia}/vigencia", dependencies=[Depends(require_rol("admin"))])
async def vigencia_geografia(id_geografia: int, cuerpo: PeticionVigencia) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(repo_catalogos.cambiar_vigencia_geografia, id_geografia, cuerpo.es_vigente)
        await asyncio.to_thread(cache.limpiar_todo)
        return RespuestaOperacionVariedad(ok=True, mensaje="Vigencia geográfica actualizada.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.post("/variedades", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_rol("admin"))])
async def crear_variedad_mdm(cuerpo: PeticionVariedadMdm) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(
            repo_catalogos.insertar_variedad_mdm, cuerpo.nombre_canonico, cuerpo.breeder, cuerpo.es_activa,
        )
        await asyncio.to_thread(cache.limpiar_todo)
        return RespuestaOperacionVariedad(ok=True, mensaje=f"Variedad MDM '{cuerpo.nombre_canonico}' creada.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@enrutador_catalogos.patch("/variedades/{nombre}", dependencies=[Depends(require_rol("admin"))])
async def editar_variedad_mdm(nombre: str, cuerpo: PeticionVariedadMdm) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(
            repo_catalogos.actualizar_variedad_mdm, nombre, cuerpo.nombre_canonico, cuerpo.breeder, cuerpo.es_activa,
        )
        await asyncio.to_thread(cache.limpiar_todo)
        return RespuestaOperacionVariedad(ok=True, mensaje=f"Variedad MDM '{nombre}' actualizada.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.patch("/variedades/{nombre}/estado", dependencies=[Depends(require_rol("admin"))])
async def estado_variedad_mdm(nombre: str, cuerpo: PeticionEstadoMdm) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(repo_catalogos.cambiar_estado_variedad_mdm, nombre, cuerpo.es_activa)
        await asyncio.to_thread(cache.limpiar_todo)
        return RespuestaOperacionVariedad(ok=True, mensaje=f"Estado de variedad MDM '{nombre}' actualizado.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.get("/campanas", dependencies=[Depends(require_rol("viewer"))])
async def obtener_campanas(
    pagina: int = Query(default=1, ge=1),
    tamano: int = Query(default=50, ge=1, le=500),
) -> dict:
    return await asyncio.to_thread(repo_catalogos.listar_campanas, pagina, tamano)


@enrutador_catalogos.post("/campanas", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_rol("admin"))])
async def crear_campana(cuerpo: PeticionCampana) -> RespuestaOperacionVariedad:
    dato = await asyncio.to_thread(repo_catalogos.insertar_campana, cuerpo.model_dump())
    return RespuestaOperacionVariedad(ok=True, mensaje=f"Campaña '{cuerpo.nombre_campana}' creada.", dato=dato)


@enrutador_catalogos.patch("/campanas/{id_campana}", dependencies=[Depends(require_rol("admin"))])
async def editar_campana(id_campana: int, cuerpo: PeticionCampana) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(repo_catalogos.actualizar_campana, id_campana, cuerpo.model_dump())
        return RespuestaOperacionVariedad(ok=True, mensaje=f"Campaña #{id_campana} actualizada.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.patch("/campanas/{id_campana}/activar", dependencies=[Depends(require_rol("admin"))])
async def activar_campana(id_campana: int) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(repo_catalogos.cambiar_estado_campana, id_campana, True)
        return RespuestaOperacionVariedad(ok=True, mensaje=f"Campaña #{id_campana} activada.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.patch("/campanas/{id_campana}/cerrar", dependencies=[Depends(require_rol("admin"))])
async def cerrar_campana(id_campana: int) -> RespuestaOperacionVariedad:
    try:
        dato = await asyncio.to_thread(repo_catalogos.cambiar_estado_campana, id_campana, False)
        return RespuestaOperacionVariedad(ok=True, mensaje=f"Campaña #{id_campana} cerrada.", dato=dato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.post("/personal", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_rol("analista_mdm"))])
async def crear_operario(cuerpo: PeticionOperario) -> dict:
    try:
        await asyncio.to_thread(repo_catalogos.insertar_personal, cuerpo.model_dump())
        await asyncio.to_thread(cache.limpiar_todo)
        return {"ok": True, "mensaje": f"Operario '{cuerpo.dni}' creado."}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@enrutador_catalogos.patch("/personal/{dni}", dependencies=[Depends(require_rol("analista_mdm"))])
async def editar_operario(dni: str, cuerpo: PeticionOperario) -> dict:
    try:
        await asyncio.to_thread(repo_catalogos.actualizar_personal, dni, cuerpo.model_dump())
        await asyncio.to_thread(cache.limpiar_todo)
        return {"ok": True, "mensaje": f"Operario '{dni}' actualizado."}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.patch("/personal/{dni}/desactivar", dependencies=[Depends(require_rol("analista_mdm"))])
async def desactivar_operario(dni: str) -> dict:
    try:
        await asyncio.to_thread(repo_catalogos.cambiar_estado_personal, dni, False)
        await asyncio.to_thread(cache.limpiar_todo)
        return {"ok": True, "mensaje": f"Operario '{dni}' desactivado."}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.patch("/personal/{dni}/reactivar", dependencies=[Depends(require_rol("analista_mdm"))])
async def reactivar_operario(dni: str) -> dict:
    try:
        await asyncio.to_thread(repo_catalogos.cambiar_estado_personal, dni, True)
        await asyncio.to_thread(cache.limpiar_todo)
        return {"ok": True, "mensaje": f"Operario '{dni}' reactivado."}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@enrutador_catalogos.get("/personal/{dni}/incidencias", dependencies=[Depends(require_rol("viewer"))])
async def incidencias_operario(
    dni: str,
    pagina: int = Query(default=1, ge=1),
    tamano: int = Query(default=50, ge=1, le=200),
    estado: str | None = Query(default=None),
) -> dict:
    return await asyncio.to_thread(repo_catalogos.listar_incidencias_personal, dni, pagina, tamano, estado)
