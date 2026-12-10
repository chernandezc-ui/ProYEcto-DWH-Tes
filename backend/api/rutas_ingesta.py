"""
api/rutas_ingesta.py
========================
Router /api/v1/ingesta — Carga y Validación de CSV con Polars
"""

from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import StreamingResponse
import io
import re
from typing import Annotated
from nucleo.auth import UsuarioActual, obtener_usuario_actual, require_rol
from nucleo.conexion import obtener_engine
from nucleo.etl_catalogo import es_tabla_consultable
from servicios.servicio_ingesta import validar_csv_polars

enrutador_ingesta = APIRouter(prefix="/v1/ingesta", tags=["Ingesta"])

_ETL_DATA_DIR = Path(__file__).resolve().parents[2] / "ETL" / "data"
_MAX_EXCEL_BYTES = 50 * 1024 * 1024
_CARPETAS_EXCEL: tuple[str, ...] = (
    "conteo_fruta", "peladas", "ciclos_fenologicos", "evaluacion_pesos",
    "induccion_floral", "floracion", "evaluacion_vegetativa", "tasa_crecimiento_brotes",
    "evaluacion_calidad_poda", "fisiologia", "calibres", "tareos", "fiscalizacion",
    "seguimiento_errores", "pintado_flores", "reporte_cosecha", "cierre_mapas_cosecha",
    "reporte_clima", "data_sap", "proyeccion_pesos", "telemetria_clima",
    "base_plantas_area", "censo_plantas",
)
_CARPETAS_EXCEL_SET = frozenset(_CARPETAS_EXCEL)
_ESTADOS_EXCEL = frozenset({"entrada", "procesados", "rechazados"})


def _validar_nombre_excel(nombre: str) -> str:
    limpio = Path(nombre or "").name.strip()
    lower = limpio.lower()
    if not limpio or limpio != (nombre or "").strip() or "/" in nombre or "\\" in nombre:
        raise HTTPException(status_code=400, detail="Nombre de archivo inválido.")
    if limpio.startswith("~$") or not lower.endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Solo se permiten archivos Excel .xlsx válidos.")
    base = lower[:-5]
    if base.endswith((".exe", ".bat", ".cmd")):
        raise HTTPException(status_code=400, detail="Nombre de archivo no permitido por seguridad.")
    return limpio


def _inferir_carpeta_excel(nombre: str, carpeta_destino: str | None) -> str:
    if carpeta_destino and carpeta_destino.strip() and carpeta_destino.strip().upper() != "AUTO":
        c = carpeta_destino.strip()
        if c not in _CARPETAS_EXCEL_SET:
            raise HTTPException(status_code=400, detail=f"Carpeta destino no permitida: '{c}'.")
        return c
    stem = re.sub(r"[^a-z0-9]+", "_", Path(nombre).stem.lower())
    for c in _CARPETAS_EXCEL:
        if c in stem:
            return c
    raise HTTPException(
        status_code=400,
        detail="No se pudo inferir la carpeta destino por el nombre del archivo; selecciona una carpeta explícita.",
    )

@enrutador_ingesta.post(
    "/validar",
    summary="Valida un archivo CSV contra las reglas de la tabla destino",
    description="Lee el CSV en memoria con Polars y devuelve un diagnóstico (filas válidas vs errores). No inserta en Base de Datos.",
    dependencies=[Depends(require_rol("analista_mdm"))], # Asumiendo que se necesita este rol
)
async def validar_archivo(
    archivo: UploadFile = File(...),
    tabla_destino: str = Form(...),
    usuario: Annotated[UsuarioActual, Depends(obtener_usuario_actual)] = None,
):
    if not archivo.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Solo se permiten archivos .csv")
        
    resultado = await validar_csv_polars(archivo, tabla_destino)
    
    if not resultado.get("valido"):
        raise HTTPException(status_code=400, detail=resultado.get("error_general", "Error al procesar el archivo"))
        
    return resultado

@enrutador_ingesta.get(
    "/descargar/{tabla}",
    summary="Descargar los datos actuales de una tabla en formato CSV",
    description="Obtiene todos los registros de la tabla especificada y los retorna como un archivo CSV para facilitar ajustes manuales.",
    dependencies=[Depends(require_rol("analista_mdm"))], 
)
async def descargar_tabla(
    tabla: str,
    usuario: Annotated[UsuarioActual, Depends(obtener_usuario_actual)] = None,
):
    # Sanitizar el nombre de la tabla para evitar SQL Injection (ej. Schema.Tabla)
    if not re.match(r"^[a-zA-Z0-9_.]+$", tabla):
        raise HTTPException(status_code=400, detail="Nombre de tabla inválido")

    # Whitelist desde el catálogo ETL: impide exportar esquemas sensibles
    # (Seguridad.Usuarios, Auditoria, Control…) vía este endpoint (V-03 / IDOR).
    if not es_tabla_consultable(tabla):
        raise HTTPException(status_code=403, detail="La tabla no está disponible para exportación.")

    engine = obtener_engine()
    try:
        import polars as pl
        query = f"SELECT * FROM {tabla}"
        df = pl.read_database(query=query, connection=engine)
        
        # Convertir el DataFrame a un CSV en memoria
        stream = io.BytesIO()
        df.write_csv(stream)
        stream.seek(0)
        
        return StreamingResponse(
            stream,
            media_type="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename={tabla}_export.csv",
                "Access-Control-Expose-Headers": "Content-Disposition"
            }
        )
    except Exception as e:
        # Detalle solo a logs, no al cliente (V-07).
        import logging
        logging.getLogger("ACP_Backend").error(f"Error al exportar tabla {tabla}: {e}")
        raise HTTPException(status_code=500, detail="Error al exportar la tabla.")


@enrutador_ingesta.get(
    "/excel/archivos",
    summary="Lista archivos Excel en ETL/data/{entrada|procesados|rechazados}",
    dependencies=[Depends(require_rol("viewer"))],
)
async def listar_archivos_excel(
    estado: str = Query(default="entrada"),
) -> dict:
    est = estado.strip().lower()
    if est not in _ESTADOS_EXCEL:
        raise HTTPException(status_code=400, detail="Estado inválido. Usa entrada, procesados o rechazados.")
    raiz = _ETL_DATA_DIR / est
    archivos = []
    if raiz.exists():
        for carpeta in _CARPETAS_EXCEL:
            sub = raiz / carpeta
            if not sub.is_dir():
                continue
            for item in sorted(sub.iterdir(), key=lambda p: p.name.lower()):
                if not item.is_file() or not item.name.lower().endswith(".xlsx") or item.name.startswith("~$"):
                    continue
                st = item.stat()
                archivos.append({
                    "carpeta": carpeta,
                    "nombre": item.name,
                    "tamano_bytes": st.st_size,
                    "fecha_modificacion": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                    "estado": est,
                    "tiene_marca_procesado": (sub / f"{item.name}.done").exists(),
                })
    return {"carpetas": list(_CARPETAS_EXCEL), "archivos": archivos}


@enrutador_ingesta.post(
    "/excel/subir",
    summary="Sube un libro Excel .xlsx hacia ETL/data/entrada/{carpeta}",
    dependencies=[Depends(require_rol("analista_mdm"))],
)
async def subir_archivo_excel(
    archivo: UploadFile = File(...),
    carpeta_destino: str | None = Form(default=None),
    sobreescribir: bool = Form(default=False),
) -> dict:
    nombre = _validar_nombre_excel(archivo.filename or "")
    carpeta = _inferir_carpeta_excel(nombre, carpeta_destino)
    contenido = await archivo.read(_MAX_EXCEL_BYTES + 1)
    if not contenido:
        raise HTTPException(status_code=400, detail="El archivo Excel está vacío.")
    if len(contenido) > _MAX_EXCEL_BYTES:
        raise HTTPException(status_code=413, detail="El archivo excede el límite máximo de 50 MB.")

    destino_dir = (_ETL_DATA_DIR / "entrada" / carpeta).resolve()
    destino_dir.mkdir(parents=True, exist_ok=True)
    destino = (destino_dir / nombre).resolve()
    if not destino.is_relative_to(destino_dir):
        raise HTTPException(status_code=400, detail="Ruta de destino inválida.")
    if destino.exists() and not sobreescribir:
        raise HTTPException(status_code=409, detail=f"Ya existe '{nombre}' en '{carpeta}'. Marca sobreescribir para reemplazarlo.")

    destino.write_bytes(contenido)
    return {
        "ok": True,
        "carpeta": carpeta,
        "nombre": nombre,
        "tamano_bytes": len(contenido),
        "mensaje": f"Archivo '{nombre}' cargado en entrada/{carpeta}.",
    }


@enrutador_ingesta.delete(
    "/excel/archivos",
    summary="Elimina un archivo Excel de ETL/data/entrada/{carpeta}",
    dependencies=[Depends(require_rol("analista_mdm"))],
)
async def eliminar_archivo_excel(
    carpeta: str = Query(...),
    nombre: str = Query(...),
) -> dict:
    c = carpeta.strip()
    if c not in _CARPETAS_EXCEL_SET:
        raise HTTPException(status_code=400, detail="Carpeta no permitida.")
    limpio = _validar_nombre_excel(nombre)
    destino_dir = (_ETL_DATA_DIR / "entrada" / c).resolve()
    destino = (destino_dir / limpio).resolve()
    if not destino.is_relative_to(destino_dir) or not destino.is_file():
        raise HTTPException(status_code=404, detail=f"No existe '{limpio}' en entrada/{c}.")
    destino.unlink()
    return {"ok": True, "mensaje": f"Archivo '{limpio}' eliminado de entrada/{c}."}
