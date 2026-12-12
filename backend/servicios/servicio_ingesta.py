"""
servicios/servicio_ingesta.py
================================
Servicio para validar archivos CSV en memoria (stdlib csv, sin sobrecarga de RAM en boot).
"""

from __future__ import annotations
import csv
import io
from nucleo.logging import obtener_logger
from fastapi import UploadFile

log = obtener_logger(__name__)

async def validar_csv_polars(archivo: UploadFile, tabla_destino: str) -> dict:
    """
    Lee un CSV en memoria y retorna un diccionario con filas válidas y con errores.
    Usa csv.DictReader estándar para evitar cargar ~16 MB de Polars al arranque.
    """
    contenido = await archivo.read()

    try:
        try:
            texto = contenido.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto = contenido.decode("latin-1")
        reader = csv.DictReader(io.StringIO(texto))
        columnas = [c for c in (reader.fieldnames or []) if c is not None]
        if not columnas:
            raise ValueError("El CSV no contiene encabezados válidos.")
        filas = list(reader)
    except Exception as e:
        log.error("Error al leer CSV", exc_info=True)
        return {
            "valido": False,
            "error_general": f"No se pudo parsear el CSV. Verifica que sea un archivo separado por comas. Detalles: {str(e)}"
        }
    
    validos = []
    con_errores = []

    # Ejemplo de validación básica: revisar si hay nulos en columnas numéricas o formatos extraños.
    # En un caso real, aquí cruzaríamos con las reglas de 'tabla_destino'.
    for i, fila in enumerate(filas):
        errores_fila = []
        
        # Validación genérica dummy: detectar nulos
        for col, val in fila.items():
            if val is None or (isinstance(val, str) and val.strip() == ""):
                # Omitimos marcar nulos genéricamente como error fatal para esta prueba,
                # pero aquí iría la lógica de negocio.
                pass
                
        # Si la tabla es Fact_Proyecciones, revisar que no haya montos negativos
        if "proyecciones" in tabla_destino.lower():
            for col in ["Monto", "Valor", "monto", "valor"]:
                if col in fila:
                    try:
                        monto_float = float(fila[col])
                        if monto_float < 0:
                            errores_fila.append(f"El campo {col} no puede ser negativo.")
                    except (ValueError, TypeError):
                        errores_fila.append(f"El campo {col} debe ser numérico.")
                        
        # Si la tabla es Fact_Ciclo_Poda, revisar que Costo y Horas_Hombre no sean negativos
        elif "ciclo_poda" in tabla_destino.lower():
            for col in ["Costo", "Horas_Hombre"]:
                if col in fila:
                    try:
                        val_float = float(fila[col])
                        if val_float < 0:
                            errores_fila.append(f"El campo {col} no puede ser negativo.")
                    except (ValueError, TypeError):
                        errores_fila.append(f"El campo {col} debe ser numérico.")

        if errores_fila:
            con_errores.append({
                "fila_id": i + 1,
                "datos": fila,
                "errores": errores_fila
            })
        else:
            validos.append({
                "fila_id": i + 1,
                "datos": fila
            })

    # Resumen estructurado
    return {
        "valido": True,
        "total_filas": len(filas),
        "columnas": columnas,
        "filas_validas": validos,
        "filas_con_errores": con_errores,
    }
