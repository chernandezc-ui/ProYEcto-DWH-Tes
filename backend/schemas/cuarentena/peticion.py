"""
schemas/cuarentena/peticion.py
===============================
Schemas de ENTRADA para el módulo Cuarentena.
Versión 2: analista se elimina del body — se extrae del token JWT.
"""
from pydantic import BaseModel, Field

class PeticionResolverCuarentena(BaseModel):
    """Cuerpo para aprobar un registro de cuarentena."""
    valor_canonico: str = Field(
        description="Valor canónico al que se homologa el registro.",
        min_length=1,
        max_length=200,
    )
    comentario: str | None = Field(
        default=None,
        description="Comentario de la decisión MDM.",
        max_length=500,
    )
    # analista eliminado: se deriva del token JWT en el endpoint

class PeticionRechazarCuarentena(BaseModel):
    """Cuerpo para descartar un registro de cuarentena."""
    motivo: str = Field(
        description="Razón del descarte.",
        min_length=1,
        max_length=500,
    )
    # analista eliminado: se deriva del token JWT en el endpoint


class ItemLoteCuarentena(BaseModel):
    tabla_origen: str = Field(min_length=1, max_length=100)
    id_registro: str = Field(min_length=1, max_length=30)


class PeticionResolverLote(BaseModel):
    registros: list[ItemLoteCuarentena] = Field(min_length=1, max_length=500)
    valor_canonico: str = Field(min_length=1, max_length=200)
    comentario: str | None = Field(default=None, max_length=500)


class PeticionRechazarLote(BaseModel):
    registros: list[ItemLoteCuarentena] = Field(min_length=1, max_length=500)
    motivo: str = Field(min_length=1, max_length=500)