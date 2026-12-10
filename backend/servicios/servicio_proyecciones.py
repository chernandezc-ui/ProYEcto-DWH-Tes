"""Orquestación de proyecciones: validar, leer, calcular y guardar.

El cálculo puro vive en dominio.proyecciones. ejecutar_proyeccion conserva
el contrato existente de calcular y persistir; también puede utilizarse el
calculador puro directamente para obtener resultados sin efectos externos.
"""

from __future__ import annotations

from collections import deque
from copy import deepcopy
import asyncio
import datetime as dt

import pandas as pd

from dominio.proyecciones import (
    DECAY_FACTOR,
    DEFAULT_CONSTANTES_BIOLOGICAS,
    DELTA_PRODUCTIVAS,
    ESTADOS_POR_SEMANA,
    ID_ESTADO_MAP,
    MATRIZ_INPUTS_DEFAULT,
    PLANTAS_POR_PUNTO,
    ErrorValidacionProyeccion,
    _semanas_en_anio,
    calcular_comparativo_semanal,
    calcular_pct_productivas,
    calcular_proyeccion,
    cerrar_matriz,
    construir_precision_proyeccion,
    diagnosticar_cobertura_datos,
    kg_unidad_semana,
    lookup_peso_baya,
    normalizar_constantes_biologicas,
    normalizar_matriz_inputs,
    preparar_parametros,
    validar_matriz_inputs,
)
from nucleo.excepciones import ErrorBaseDatos
from nucleo.logging import obtener_logger
import repositorios.repo_proyecciones as repo

# Reexportar los helpers anteriores conserva consumidores del módulo de servicio.
log = obtener_logger(__name__)
_CLAVE_MATRIZ = 'PROY_SIXWEEK_MATRIZ_INPUTS'
_CLAVE_CONSTANTES = 'PROY_SIXWEEK_CONSTANTES_BIOLOGICAS'
# shortcut: buffer circular en memoria (máx. 50 eventos); mover a tabla Control si se requiere historial entre reinicios
_ERRORES_EJECUCION: deque[dict] = deque(maxlen=50)


def _registrar_error_ejecucion(id_tiempo: int, esperado: int, resumen: object) -> None:
    ins = resumen.get('insertados', 0) if isinstance(resumen, dict) else 0
    sal = resumen.get('saltados', esperado) if isinstance(resumen, dict) else esperado
    errores = resumen.get('errores') if isinstance(resumen, dict) else None
    primero = str(errores[0]) if isinstance(errores, list) and errores else ''
    # Nunca exponer texto SQL arbitrario por HTTP; solo conservar motivo seguro de Dim_Tiempo.
    if primero.startswith('Dim_Tiempo sin registro para fecha '):
        mensaje = primero[:80]
    else:
        mensaje = 'No se pudo completar el guardado atómico de la proyección'
    estado = 'PARCIAL' if isinstance(ins, int) and ins > 0 else 'REVERTIDO'
    _ERRORES_EJECUCION.appendleft({
        'id': f'proy-err-{len(_ERRORES_EJECUCION) + 1}-{id_tiempo}',
        'fecha_hora': dt.datetime.now(dt.timezone.utc).isoformat(),
        'id_tiempo': id_tiempo,
        'usuario': None,
        'estado': estado,
        'insertados': int(ins) if isinstance(ins, (int, float)) else 0,
        'saltados': int(sal) if isinstance(sal, (int, float)) else esperado,
        'mensaje': mensaje,
        'detalle': f'Filas esperadas: {esperado}',
    })


async def guardar_resultado_proyeccion(
    df_detalle: pd.DataFrame,
    id_tiempo: int,
    margen_pesimista: float,
    margen_optimista: float,
) -> None:
    """Guardar un detalle calculado con parámetros previamente validados."""
    if df_detalle.empty:
        return
    resumen = await asyncio.to_thread(
        repo.guardar_proyeccion, df_detalle, id_tiempo, margen_pesimista, margen_optimista,
    )
    if (
        not isinstance(resumen, dict)
        or resumen.get('insertados') != len(df_detalle)
        or resumen.get('saltados') != 0
        or resumen.get('errores') != []
    ):
        _registrar_error_ejecucion(id_tiempo, len(df_detalle), resumen)
        # No registrar el resumen crudo: sus errores pueden incluir SQL/inputs.
        log.error('Guardado incompleto de proyección', extra={'filas_esperadas': len(df_detalle)})
        raise ErrorBaseDatos('No se pudo guardar completamente la proyección.')


async def ejecutar_proyeccion(
    id_tiempo: int,
    matriz_inputs: dict[str, dict[int, float | None]] | None = None,
    margen_pesimista: float = 0.9906,
    margen_optimista: float = 1.0107,
    modulo: int | None = None,
    variedad: str | None = None,
    condicion: str | None = None,
    fundo: str | None = None,
    constantes: dict | None = None,
) -> dict:
    # Validar antes de cualquier lectura, incluso si las fuentes estarían vacías.
    _, matriz = preparar_parametros(id_tiempo, matriz_inputs, margen_pesimista, margen_optimista)
    constantes_norm = normalizar_constantes_biologicas(constantes) if constantes is not None else None
    margen_pesimista, margen_optimista = float(margen_pesimista), float(margen_optimista)
    conteo, plantas, pesos = await asyncio.to_thread(
        repo.extraer_datos_granulares, id_tiempo, modulo, variedad, condicion, fundo,
    )
    resultado = await asyncio.to_thread(
        calcular_proyeccion, conteo, plantas, pesos, id_tiempo,
        matriz, margen_pesimista, margen_optimista, constantes_norm,
    )
    await guardar_resultado_proyeccion(
        resultado['df_detalle'], id_tiempo, margen_pesimista, margen_optimista,
    )
    return resultado


async def simular_proyeccion(
    id_tiempo: int,
    matriz_inputs: dict[str, dict[int, float | None]] | None = None,
    margen_pesimista: float = 0.9906,
    margen_optimista: float = 1.0107,
    modulo: int | None = None,
    variedad: str | None = None,
    condicion: str | None = None,
    fundo: str | None = None,
    constantes: dict | None = None,
) -> dict:
    """Calcula la proyección Six-Week sin persistir en Silver.Fact_Proyecciones.

    Resuelve automáticamente la matriz guardada en Config.Parametros_Pipeline cuando
    matriz_inputs es None, aplica las constantes biológicas persistidas y enriquece
    con el comparativo histórico de proyección anterior.
    """
    _, matriz = preparar_parametros(id_tiempo, matriz_inputs, margen_pesimista, margen_optimista)
    margen_pesimista, margen_optimista = float(margen_pesimista), float(margen_optimista)

    if matriz_inputs is None:
        matriz_guardada = await obtener_matriz_proyeccion()
        if matriz_guardada:
            matriz = normalizar_matriz_inputs(matriz_guardada)

    constantes_activas = (
        normalizar_constantes_biologicas(constantes)
        if constantes is not None
        else await obtener_constantes_biologicas()
    )

    conteo, plantas, pesos = await asyncio.to_thread(
        repo.extraer_datos_granulares, id_tiempo, modulo, variedad, condicion, fundo,
    )
    resultado = await asyncio.to_thread(
        calcular_proyeccion, conteo, plantas, pesos, id_tiempo,
        matriz, margen_pesimista, margen_optimista, constantes_activas,
    )
    if not resultado['df_semanal'].empty:
        df_anterior = await asyncio.to_thread(
            repo.extraer_proyeccion_anterior, id_tiempo, modulo, variedad, condicion, fundo,
        )
        resultado['df_anterior'] = df_anterior
    return resultado


async def obtener_matriz_proyeccion() -> dict:
    return await asyncio.to_thread(repo.leer_param_json, _CLAVE_MATRIZ) or {}


async def guardar_matriz_proyeccion(matriz: dict) -> dict:
    normalizada = normalizar_matriz_inputs(matriz)
    guardada = await asyncio.to_thread(
        repo.guardar_param_json, _CLAVE_MATRIZ, normalizada,
        'Matriz de inputs % maduración Six-Week',
    )
    if not guardada:
        raise ErrorBaseDatos('No se pudo guardar la matriz de proyección.')
    return {'ok': True}


async def obtener_constantes_biologicas() -> dict:
    guardadas = await asyncio.to_thread(repo.leer_param_json, _CLAVE_CONSTANTES)
    if not guardadas:
        return deepcopy(DEFAULT_CONSTANTES_BIOLOGICAS)
    try:
        return normalizar_constantes_biologicas(guardadas)
    except ErrorValidacionProyeccion:
        return deepcopy(DEFAULT_CONSTANTES_BIOLOGICAS)


async def guardar_constantes_biologicas(constantes: dict) -> dict:
    normalizadas = normalizar_constantes_biologicas(constantes)
    guardada = await asyncio.to_thread(
        repo.guardar_param_json, _CLAVE_CONSTANTES, normalizadas,
        'Constantes biológicas motor Six-Week (PLANTAS_POR_PUNTO, DECAY_FACTOR, DELTA_PRODUCTIVAS)',
    )
    if not guardada:
        raise ErrorBaseDatos('No se pudieron guardar las constantes biológicas.')
    return normalizadas


async def obtener_fechas_disponibles() -> list[int]:
    return await asyncio.to_thread(repo.obtener_fechas_disponibles)


async def obtener_precision_proyeccion(
    id_tiempo: int | None = None,
    modulo: int | None = None,
    variedad: str | None = None,
    condicion: str | None = None,
    fundo: str | None = None,
) -> dict:
    if id_tiempo is not None:
        preparar_parametros(id_tiempo)
        id_tiempo = int(id_tiempo)
    df_raw = await asyncio.to_thread(
        repo.extraer_precision_proyeccion, id_tiempo, modulo, variedad, condicion, fundo,
    )
    return construir_precision_proyeccion(df_raw, id_tiempo)


async def obtener_incidencias_datos(
    id_tiempo: int | None = None,
    modulo: int | None = None,
    variedad: str | None = None,
    condicion: str | None = None,
    fundo: str | None = None,
) -> dict:
    if id_tiempo is None:
        fechas = await obtener_fechas_disponibles()
        if not fechas:
            return {
                'id_tiempo': None,
                'unidades_totales': 0,
                'unidades_cubiertas': 0,
                'unidades_sin_cobertura': [],
                'errores_ejecucion': list(_ERRORES_EJECUCION),
            }
        id_tiempo = int(fechas[0])
    else:
        preparar_parametros(id_tiempo)
        id_tiempo = int(id_tiempo)

    conteo, plantas, pesos = await asyncio.to_thread(
        repo.extraer_datos_granulares, id_tiempo, modulo, variedad, condicion, fundo,
    )
    diag = diagnosticar_cobertura_datos(conteo, plantas, pesos)
    errores = [
        ev for ev in _ERRORES_EJECUCION
        if ev.get('id_tiempo') in (None, id_tiempo)
    ]
    return {
        'id_tiempo': id_tiempo,
        **diag,
        'errores_ejecucion': errores,
    }
