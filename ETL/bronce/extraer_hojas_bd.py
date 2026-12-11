"""
extraer_hojas_bd.py
===================
Utilidad CLI reutilizable que usa el autodetector multi-hoja de `bronce.rutas`
para escanear libros Excel complejos (reportes BI, seguimientos, proyecciones),
localizar pestañas crudas (`BD`, `BD Floración`, `BD (2)`, `Data de Censo`, etc.)
y extraer cada una como un `.xlsx` limpio de una sola hoja en
`ETL/data/entrada/<carpeta_canonica>/`.

Uso:
    python bronce/extraer_hojas_bd.py [carpeta_origen] [--dry-run]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

_ETL_ROOT = Path(__file__).resolve().parents[1]
if str(_ETL_ROOT) not in sys.path:
    sys.path.insert(0, str(_ETL_ROOT))

from bronce.rutas import (
    CARPETA_ENTRADA,
    detectar_hojas_bd_en_excel,
    _normalizar_nombre,
)


def _sanitizar_slug(texto: str) -> str:
    slug = _normalizar_nombre(texto)
    return re.sub(r'_+', '_', slug).strip('_') or 'hoja'


def _encontrar_fila_encabezado(ruta_excel: Path, hoja: str, max_filas: int = 10) -> int:
    """Detecta la primera fila con >= 4 celdas de texto no vacías (soporta títulos arriba)."""
    import openpyxl

    wb = openpyxl.load_workbook(ruta_excel, read_only=True, data_only=True)
    try:
        ws = wb[hoja]
        mejor_idx = 0
        mejor_score = -1
        for i, fila in enumerate(ws.iter_rows(max_row=max_filas, max_col=30, values_only=True)):
            textos = [c for c in fila if isinstance(c, str) and c.strip()]
            if len(textos) > mejor_score:
                mejor_score = len(textos)
                mejor_idx = i
                if len(textos) >= 6:
                    break
        return mejor_idx
    finally:
        wb.close()


def _limpiar_encabezados_extraidos(df: pd.DataFrame, carpeta: str) -> pd.DataFrame:
    """Normaliza encabezados abreviados de libros de seguimiento antes de exportar."""
    # Eliminar columnas totalmente vacías o Unnamed sin datos
    cols_validas = [
        c for c in df.columns
        if not (str(c).startswith('Unnamed:') and df[c].isna().all())
    ]
    df = df[cols_validas].copy()

    if carpeta == 'evaluacion_pesos':
        renombres = {}
        cols_lower = {str(c).strip().lower(): c for c in df.columns}
        # Si coexisten 'M' y 'Módulo', conservar 'Módulo' y descartar 'M' duplicado
        if 'm' in cols_lower and ('módulo' in cols_lower or 'modulo' in cols_lower):
            df = df.drop(columns=[cols_lower['m']])
        elif 'm' in cols_lower:
            renombres[cols_lower['m']] = 'Modulo'
        if 't' in cols_lower and 'turno' not in cols_lower:
            renombres[cols_lower['t']] = 'Turno'
        if 'var.' in cols_lower and 'variedad' not in cols_lower:
            renombres[cols_lower['var.']] = 'Variedad'
        if renombres:
            df = df.rename(columns=renombres)

    # Descartar filas completamente vacías
    df = df.dropna(how='all')
    return df


def extraer_hojas_bd(
    carpeta_origen: Path,
    carpeta_entrada: Path | None = None,
    dry_run: bool = False,
) -> list[dict]:
    """
    Escanea `carpeta_origen` buscando hojas BD clasificables y extrae la versión
    más completa por cada par (carpeta_destino, tipo_fuente) en `carpeta_entrada`.
    """
    destino_raiz = carpeta_entrada or CARPETA_ENTRADA
    candidatos_por_carpeta: dict[str, list[tuple[Path, str, int]]] = {}

    import openpyxl

    for archivo in sorted(carpeta_origen.rglob('*.xlsx')):
        if archivo.name.startswith('~$'):
            continue
        hallazgos = detectar_hojas_bd_en_excel(archivo, max_filas=15, solo_hojas_bd=True)
        if not hallazgos:
            continue
        try:
            wb = openpyxl.load_workbook(archivo, read_only=True, data_only=True)
            for hoja, carpeta in hallazgos:
                if not hoja or hoja not in wb.sheetnames:
                    continue
                n_filas = int(wb[hoja].max_row or 0)
                if n_filas < 5:
                    continue
                candidatos_por_carpeta.setdefault(carpeta, []).append((archivo, hoja, n_filas))
            wb.close()
        except Exception:
            continue

    # Elegir por cada carpeta la versión más completa si hay dos versiones del mismo libro
    # (ej. Seguimiento de Curva de Flores.xlsx vs Seguimiento de Curva de Flores - 26-27.xlsx)
    resultados: list[dict] = []
    for carpeta, lista in sorted(candidatos_por_carpeta.items()):
        # Agrupar por hoja normalizada y tomar la de mayor tamaño/más filas
        mejores_por_hoja: dict[str, tuple[Path, str, int]] = {}
        for archivo, hoja, n_filas in lista:
            clave_hoja = _sanitizar_slug(hoja)
            actual = mejores_por_hoja.get(clave_hoja)
            if actual is None or n_filas > actual[2]:
                mejores_por_hoja[clave_hoja] = (archivo, hoja, n_filas)

        for clave_hoja, (archivo, hoja, n_filas_est) in mejores_por_hoja.items():
            nombre_salida = f'{_sanitizar_slug(archivo.stem)}__{clave_hoja}.xlsx'
            ruta_salida = destino_raiz / carpeta / nombre_salida

            info = {
                'origen': str(archivo),
                'hoja': hoja,
                'carpeta_destino': carpeta,
                'salida': str(ruta_salida),
                'filas_estimadas': n_filas_est,
                'estado': 'DRY_RUN' if dry_run else 'PENDIENTE',
            }

            if not dry_run:
                header_idx = _encontrar_fila_encabezado(archivo, hoja)
                df = pd.read_excel(str(archivo), sheet_name=hoja, header=header_idx, engine='calamine')
                df = _limpiar_encabezados_extraidos(df, carpeta)
                ruta_salida.parent.mkdir(parents=True, exist_ok=True)
                with pd.ExcelWriter(str(ruta_salida), engine='openpyxl') as writer:
                    df.to_excel(writer, sheet_name='BD', index=False)
                info['filas_extraidas'] = len(df)
                info['estado'] = 'EXTRAIDO'

            resultados.append(info)

    return resultados


def main() -> None:
    parser = argparse.ArgumentParser(description='Extrae hojas BD clasificables a ETL/data/entrada/')
    parser.add_argument(
        'carpeta_origen',
        nargs='?',
        default=str(_ETL_ROOT / 'data' / 'referencia'),
        help='Carpeta a escanear (default: ETL/data/referencia)',
    )
    parser.add_argument('--dry-run', action='store_true', help='Solo listar sin escribir archivos')
    args = parser.parse_args()

    res = extraer_hojas_bd(Path(args.carpeta_origen), dry_run=args.dry_run)
    print(f'Total hojas BD detectadas: {len(res)}')
    for item in res:
        filas = item.get('filas_extraidas', item['filas_estimadas'])
        print(f"  [{item['estado']}] {Path(item['origen']).name} :: [{item['hoja']}] -> entrada/{item['carpeta_destino']}/{Path(item['salida']).name} ({filas:,} filas)")


if __name__ == '__main__':
    main()
