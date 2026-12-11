"""
rutas.py
========
Mapeo carpeta de entrada → tabla Bronce destino.
El ETL usa este diccionario para saber a qué tabla va cada archivo.
Soporta subcarpetas clásicas Y una carpeta única de entrada (configurable vía
ACP_CARPETA_ENTRADA) con auto-detección por nombre de archivo y por encabezados Excel.
"""

from pathlib import Path
import json
import os
import re
import unicodedata


_CARPETA_ENTRADA_DEFAULT = Path(__file__).parent.parent / 'data' / 'entrada'


def _leer_env_carpeta_entrada() -> str | None:
    val = os.environ.get('ACP_CARPETA_ENTRADA', '').strip()
    if val:
        return val
    env_global = Path(__file__).resolve().parents[2] / '.env'
    if env_global.exists():
        try:
            for linea in env_global.read_text(encoding='utf-8').splitlines():
                linea = linea.strip()
                if not linea or linea.startswith('#') or '=' not in linea:
                    continue
                k, v = linea.split('=', 1)
                if k.strip() == 'ACP_CARPETA_ENTRADA':
                    limpio = v.strip().strip('"').strip("'")
                    if limpio:
                        return limpio
        except Exception:
            pass
    return None


def obtener_carpeta_entrada() -> Path:
    """
    Retorna la carpeta raíz de entrada configurada vía ACP_CARPETA_ENTRADA
    (entorno o .env global), o ETL/data/entrada por defecto.
    """
    custom = _leer_env_carpeta_entrada()
    if custom:
        return Path(custom).expanduser()
    return _CARPETA_ENTRADA_DEFAULT


# Carpeta raíz donde el usuario deposita los Excel de campo (subcarpetas o bandeja única)
CARPETA_ENTRADA = obtener_carpeta_entrada()

# Carpeta donde se archivan los Excel ya procesados
CARPETA_PROCESADOS = Path(__file__).parent.parent / 'data' / 'procesados'

# Carpeta donde se mueven archivos rechazados por layout o enrutamiento.
CARPETA_RECHAZADOS = Path(__file__).parent.parent / 'data' / 'rechazados'


# Mapeo carpeta → tabla Bronce
# Clave   : nombre exacto de la subcarpeta en data/entrada/
# Valor   : nombre completo de la tabla destino en SQL Server
RUTAS: dict[str, str] = {
    'conteo_fruta':              'Bronce.Conteo_Fruta',
    'peladas':                   'Bronce.Peladas',
    'ciclos_fenologicos':        'Bronce.Ciclos_Fenologicos',
    'evaluacion_pesos':          'Bronce.Evaluacion_Pesos',
    'induccion_floral':          'Bronce.Induccion_Floral',
    'floracion':                 'Bronce.Floracion',
    'evaluacion_vegetativa':     'Bronce.Evaluacion_Vegetativa',
    'tasa_crecimiento_brotes':   'Bronce.Tasa_Crecimiento_Brotes',
    'evaluacion_calidad_poda':   'Bronce.Evaluacion_Calidad_Poda',
    'fisiologia':                'Bronce.Fisiologia',
    'calibres':                  'Bronce.Calibres',
    'tareos':                    'Bronce.Consolidado_Tareos',
    'fiscalizacion':             'Bronce.Fiscalizacion',
    'seguimiento_errores':       'Bronce.Seguimiento_Errores',
    'pintado_flores':            'Bronce.Pintado_Flores',
    'reporte_cosecha':           'Bronce.Reporte_Cosecha',
    'cierre_mapas_cosecha':      'Bronce.Cierre_Mapas_Cosecha',
    'reporte_clima':             'Bronce.Reporte_Clima',
    'data_sap':                  'Bronce.Data_SAP',
    'proyeccion_pesos':          'Bronce.Proyeccion_Pesos',
    'telemetria_clima':          'Bronce.Telemetria_Clima',
    'base_plantas_area':         'Bronce.Base_Plantas_Area',
    'censo_plantas':             'Bronce.Censo_Plantas',
}

ALIAS_CARPETAS: dict[str, str] = {
    'evaluacion_vegetativa_arandano': 'evaluacion_vegetativa',
    'evaluacion_peso':                'evaluacion_pesos',
    'evaluacion_pesos_reporte':       'evaluacion_pesos',
    'fenologia':                      'conteo_fruta',
}

ALIAS_ARCHIVOS: dict[str, str] = {
    'reporte_evaluacion_peso':        'evaluacion_pesos',
    'evaluacion_peso':                'evaluacion_pesos',
    'evaluacion_pesos':               'evaluacion_pesos',
    'evaluacion_vegetativa':          'evaluacion_vegetativa',
    'vegetativa_arandano':            'evaluacion_vegetativa',
    'tasa_crecimiento':               'tasa_crecimiento_brotes',
    'floracion':                      'floracion',
    'fenologia':                      'conteo_fruta',
    'meteorologia':                   'telemetria_clima',
}


def _normalizar_nombre(texto: str) -> str:
    """
    Normaliza texto para comparacion:
    - elimina acentos
    - minusculas
    - separadores/puntuacion -> underscore
    """
    texto = unicodedata.normalize('NFKD', str(texto))
    texto = ''.join(ch for ch in texto if not unicodedata.combining(ch))
    texto = texto.casefold().strip()
    texto = re.sub(r'[^a-z0-9]+', '_', texto)
    texto = re.sub(r'_+', '_', texto).strip('_')
    return texto


_RUTAS_NORMALIZADAS: dict[str, str] = {
    _normalizar_nombre(carpeta): carpeta
    for carpeta in RUTAS
}
for alias, canonica in ALIAS_CARPETAS.items():
    _RUTAS_NORMALIZADAS[_normalizar_nombre(alias)] = canonica


def _resolver_carpeta_canonica(nombre_carpeta: str) -> str | None:
    return _RUTAS_NORMALIZADAS.get(_normalizar_nombre(nombre_carpeta))


def _inferir_carpeta_por_archivo(nombre_archivo: str) -> str | None:
    """
    Infere carpeta destino cuando el Excel se deja suelto en data/entrada.
    """
    token = _normalizar_nombre(Path(nombre_archivo).stem)
    if not token:
        return None

    for alias, canonica in ALIAS_ARCHIVOS.items():
        if _normalizar_nombre(alias) in token:
            return canonica

    candidatos = sorted(
        ((_normalizar_nombre(carpeta), carpeta) for carpeta in RUTAS),
        key=lambda item: len(item[0]),
        reverse=True
    )
    for clave, canonica in candidatos:
        if clave and clave in token:
            return canonica
    return None


# Firmas de encabezados distintivos (normalizados) para auto-detectar la tabla
# destino cuando un Excel se suelta en la carpeta raíz con un nombre genérico.
# Formato: carpeta_canonica -> (min_coincidencias, conjunto_de_tokens_distintivos)
FIRMAS_ENCABEZADOS: dict[str, tuple[int, frozenset[str]]] = {
    'data_sap': (2, frozenset({
        'kg_neto_mp', 'peso_neto', 'material', 'centro', 'lote',
        'fecha_contabilizacion', 'clase_movimiento', 'codigo_sap', 'doc_material',
    })),
    'tareos': (2, frozenset({
        'horas_normales', 'horas_extras', 'labor', 'actividad',
        'trabajador', 'planilla', 'jornal', 'horas_hombre', 'rendimiento',
    })),
    'telemetria_clima': (2, frozenset({
        'temperatura', 'humedad_relativa', 'radiacion_solar', 'precipitacion',
        'velocidad_viento', 'evapotranspiracion', 'et0', 'estacion', 'punto_rocio',
    })),
    'reporte_clima': (3, frozenset({
        'temp_max', 'temp_min', 'hr_max', 'hr_min', 'lluvia', 'horas_frio',
    })),
    'evaluacion_pesos': (2, frozenset({
        'peso_bayas_pequenas', 'peso_cosechables', 'bayas_pequenas',
        'cosechables', 'peso_promedio_baya', 'peso_baya', 'peso_promedio',
    })),
    'evaluacion_calidad_poda': (2, frozenset({
        'tallos_planta', 'longitud_tallo', 'diametro_tallo', 'ramilla_planta',
        'tocones_planta', 'cortes_defectuosos', 'altura_poda',
    })),
    'induccion_floral': (2, frozenset({
        'plantas_por_cama', 'plantas_con_induccion', 'brotes_con_induccion',
        'brotes_totales', 'brotes_con_flor',
    })),
    'tasa_crecimiento_brotes': (2, frozenset({
        'estado_vegetativo', 'tipo_tallo', 'ensayo', 'medida',
        'fecha_poda_aux', 'tasa_crecimiento',
    })),
    'fisiologia': (2, frozenset({
        'tercio', 'hinchadas', 'productivas', 'total_org',
        'brotes_prod', 'yemas_hinchadas',
    })),
    'floracion': (2, frozenset({
        'n_plantas_evaluadas', 'n_plantas_en_floracion',
        'plantas_evaluadas', 'plantas_en_floracion',
    })),
    'evaluacion_vegetativa': (2, frozenset({
        'altura', 'tallos_basales', 'tallos_basales_nuevos',
        'brotes_generales_1', 'brotes_productivos_totales', 'diametro_brote1',
    })),
    'conteo_fruta': (3, frozenset({
        'botones_florales', 'flores', 'bayas_grandes', 'bayas_cremas',
        'bayas_maduras', 'bayas_cosechables', 'plantas_productivas', 'muestras',
    })),
    'peladas': (1, frozenset({
        'peladas', 'fruto_pelado', 'porcentaje_peladas', 'bayas_peladas',
    })),
    'ciclos_fenologicos': (2, frozenset({
        'color_cinta', 'cinta', 'organo', 'estado_fenologico',
        'dias_ciclo', 'fecha_cinta',
    })),
    'censo_plantas': (2, frozenset({
        'plantas_vivas', 'plantas_muertas', 'plantas_faltantes',
        'censo', 'total_plantas', 'estado_fenolog', 'fecha_movil', 'nro_valvula',
    })),
    'base_plantas_area': (2, frozenset({
        'area_ha', 'hectareas', 'plantas_instaladas',
        'densidad_plantas', 'marco_plantacion',
    })),
    'calibres': (2, frozenset({
        'calibre', 'jumbo', 'extra_large', 'large', 'medium', 'small',
    })),
}


_PATRON_HOJA_BD = re.compile(r'(^|[^a-z0-9])(bd|base|bases|data|raw|general|registro)([^a-z0-9]|$)', re.IGNORECASE)


def _extraer_tokens_hoja_openpyxl(ws, max_filas: int = 15, max_cols: int = 40) -> set[str]:
    tokens: set[str] = set()
    for i, fila in enumerate(ws.iter_rows(max_row=max_filas, max_col=max_cols, values_only=True)):
        if i >= max_filas:
            break
        for celda in fila:
            if isinstance(celda, str):
                norm = _normalizar_nombre(celda)
                if norm and len(norm) >= 2:
                    tokens.add(norm)
    return tokens


def _ordenar_hojas_candidatas(sheet_names: list[str]) -> list[str]:
    """Prioriza la primera hoja y hojas cuyo nombre sugiere tabla cruda (BD, Data, Base, Registro)."""
    if not sheet_names:
        return []
    primera = sheet_names[0]
    resto = sheet_names[1:]
    prioritarias = [s for s in resto if _PATRON_HOJA_BD.search(s)]
    otras = [s for s in resto if s not in prioritarias]
    return [primera, *prioritarias, *otras]


def _leer_encabezados_excel(ruta_archivo: Path, max_filas: int = 15, sheet_name: str | None = None) -> set[str]:
    """
    Lee únicamente las primeras filas de una hoja (o la primera hoja) de un .xlsx para extraer
    los tokens normalizados de sus encabezados en tiempo constante (openpyxl read_only primero).
    """
    tokens: set[str] = set()
    try:
        import openpyxl

        wb = openpyxl.load_workbook(ruta_archivo, read_only=True, data_only=True)
        try:
            ws = wb[sheet_name] if (sheet_name and sheet_name in wb.sheetnames) else wb.active
            if ws is None:
                return tokens
            tokens = _extraer_tokens_hoja_openpyxl(ws, max_filas=max_filas)
            if tokens:
                return tokens
        finally:
            wb.close()
    except Exception:
        pass

    try:
        from python_calamine import CalamineWorkbook

        wb = CalamineWorkbook.from_path(str(ruta_archivo))
        if not wb.sheet_names:
            return tokens
        hoja_obj = sheet_name if (sheet_name and sheet_name in wb.sheet_names) else wb.sheet_names[0]
        filas = wb.get_sheet_by_name(hoja_obj).to_python()
        for fila in filas[:max_filas]:
            for celda in fila[:40]:
                if isinstance(celda, str):
                    norm = _normalizar_nombre(celda)
                    if norm and len(norm) >= 2:
                        tokens.add(norm)
        return tokens
    except Exception:
        return tokens


def detectar_hojas_bd_en_excel(
    ruta_archivo: Path,
    max_filas: int = 15,
    solo_hojas_bd: bool = False,
) -> list[tuple[str, str]]:
    """
    Inspecciona todas las hojas de un .xlsx y retorna una lista de pares
    (nombre_hoja, carpeta_canonica) cuyas cabeceras coinciden con FIRMAS_ENCABEZADOS.
    Permite detectar libros multi-hoja que esconden tablas crudas en pestañas BD / Data / Base.
    """
    hallazgos: list[tuple[str, str]] = []
    carpetas_vistas: set[str] = set()
    try:
        import openpyxl

        wb = openpyxl.load_workbook(ruta_archivo, read_only=True, data_only=True)
        try:
            hojas = _ordenar_hojas_candidatas(list(wb.sheetnames))
            for idx, nombre_hoja in enumerate(hojas):
                if solo_hojas_bd and idx > 0 and not _PATRON_HOJA_BD.search(nombre_hoja):
                    continue
                ws = wb[nombre_hoja]
                tokens = _extraer_tokens_hoja_openpyxl(ws, max_filas=max_filas)
                if not tokens:
                    continue
                carpeta = clasificar_encabezados(tokens)
                if carpeta and carpeta not in carpetas_vistas:
                    carpetas_vistas.add(carpeta)
                    hallazgos.append((nombre_hoja, carpeta))
        finally:
            wb.close()
    except Exception:
        encabezados = _leer_encabezados_excel(ruta_archivo, max_filas=max_filas)
        carpeta = clasificar_encabezados(encabezados) if encabezados else None
        if carpeta:
            hallazgos.append(('', carpeta))
    return hallazgos


def clasificar_encabezados(encabezados_normalizados: set[str]) -> str | None:
    """Función pura: elige la carpeta Bronce con mayor coincidencia de encabezados."""
    mejor_carpeta: str | None = None
    mejor_score = 0
    segundo_score = 0

    for carpeta, (min_hits, firma) in FIRMAS_ENCABEZADOS.items():
        hits = sum(
            1 for clave in firma
            if clave in encabezados_normalizados
            or any(clave in enc for enc in encabezados_normalizados)
        )
        if hits < min_hits:
            continue
        if hits > mejor_score:
            segundo_score = mejor_score
            mejor_score = hits
            mejor_carpeta = carpeta
        elif hits > segundo_score:
            segundo_score = hits

    # Si hay empate exacto entre dos tablas distintas, no adivinar a ciegas
    if mejor_carpeta is not None and mejor_score == segundo_score:
        return None
    return mejor_carpeta


def _inferir_carpeta_por_encabezados(ruta_archivo: Path) -> str | None:
    """
    Clasifica automáticamente un Excel suelto analizando sus encabezados cuando
    el nombre del archivo no coincide con ningún alias conocido.
    Si la primera hoja no coincide, inspecciona pestañas tipo BD / Data / Base.
    """
    hallazgos = detectar_hojas_bd_en_excel(ruta_archivo, max_filas=15, solo_hojas_bd=True)
    if hallazgos:
        return hallazgos[0][1]
    return None


def obtener_archivos_pendientes(carpeta: Path) -> list[Path]:
    """
    Retorna todos los archivos .xlsx pendientes de una carpeta ordenados
    cronológicamente (más antiguo → más reciente) para respetar el orden
    de campañas/años al ingestar varios lotes en una sola corrida.
    """
    return sorted(
        (
            archivo
            for archivo in carpeta.glob('*.xlsx')
            if not archivo.name.startswith('~$') and not _archivo_tiene_marca_vigente(archivo)
        ),
        key=lambda archivo: (archivo.stat().st_mtime, archivo.name.lower()),
    )


def obtener_archivo_mas_reciente(carpeta: Path) -> Path | None:
    """
    Retorna el archivo .xlsx más reciente de una carpeta (ignora temporales ~$).
    Si no hay archivos, retorna None.
    """
    archivos = obtener_archivos_pendientes(carpeta)
    return archivos[-1] if archivos else None


def _ruta_marca_archivo(ruta_archivo: Path) -> Path:
    return ruta_archivo.with_name(f'{ruta_archivo.name}.procesado.json')


def _archivo_tiene_marca_vigente(ruta_archivo: Path) -> bool:
    ruta_marca = _ruta_marca_archivo(ruta_archivo)
    if not ruta_marca.exists():
        return False

    try:
        payload = json.loads(ruta_marca.read_text(encoding='utf-8'))
        stat_actual = ruta_archivo.stat()
    except Exception:
        return False

    return (
        int(payload.get('tamano_bytes', -1)) == int(stat_actual.st_size)
        and int(payload.get('mtime_ns', -1)) == int(stat_actual.st_mtime_ns)
        and str(payload.get('estado', '')).upper() in {'PROCESADO', 'RECHAZADO'}
    )


def listar_carpetas_con_archivos(carpeta_entrada: Path | None = None) -> list[tuple[str, Path, str]]:
    """
    Recorre CARPETA_ENTRADA (o ACP_CARPETA_ENTRADA) y retorna todos los archivos
    .xlsx pendientes agrupados por tabla destino (ordenados cronológicamente
    dentro de cada carpeta).
    Soporta subcarpetas clásicas Y archivos sueltos en la carpeta raíz
    (auto-detectados por nombre o por sus encabezados de columna, incluyendo pestañas BD).

    Retorna lista de tuplas: (nombre_carpeta, ruta_archivo, tabla_destino)
    """
    raiz = carpeta_entrada if carpeta_entrada is not None else obtener_carpeta_entrada()
    pendientes_por_carpeta: dict[str, list[Path]] = {}

    if raiz.exists():
        # 1) Subcarpetas (acepta tildes, mayusculas y separadores distintos).
        for ruta in raiz.iterdir():
            if not ruta.is_dir():
                continue

            carpeta_canonica = _resolver_carpeta_canonica(ruta.name)
            if not carpeta_canonica:
                continue

            archivos = obtener_archivos_pendientes(ruta)
            if not archivos:
                continue

            pendientes_por_carpeta.setdefault(carpeta_canonica, []).extend(archivos)

        # 2) Archivos sueltos en la carpeta única de entrada (nombre → encabezados / pestañas BD).
        for archivo in sorted(raiz.glob('*.xlsx'), key=lambda a: (a.stat().st_mtime, a.name.lower())):
            if archivo.name.startswith('~$') or _archivo_tiene_marca_vigente(archivo):
                continue

            carpeta_canonica = (
                _inferir_carpeta_por_archivo(archivo.name)
                or _inferir_carpeta_por_encabezados(archivo)
            )
            if not carpeta_canonica:
                continue

            pendientes_por_carpeta.setdefault(carpeta_canonica, []).append(archivo)

    pendientes: list[tuple[str, Path, str]] = []
    for carpeta_canonica, tabla_destino in RUTAS.items():
        archivos = pendientes_por_carpeta.get(carpeta_canonica)
        if archivos:
            archivos_ordenados = sorted(
                archivos,
                key=lambda a: (a.stat().st_mtime, a.name.lower()),
            )
            for archivo in archivos_ordenados:
                pendientes.append((carpeta_canonica, archivo, tabla_destino))

    return pendientes


def crear_estructura_carpetas() -> None:
    """
    Crea las carpetas de entrada y procesados si no existen.
    Se llama una sola vez al inicializar el proyecto.
    """
    raiz = obtener_carpeta_entrada()
    for nombre_carpeta in RUTAS:
        (raiz / nombre_carpeta).mkdir(parents=True, exist_ok=True)
        (CARPETA_PROCESADOS / nombre_carpeta).mkdir(parents=True, exist_ok=True)
        (CARPETA_RECHAZADOS / nombre_carpeta).mkdir(parents=True, exist_ok=True)

    print(f'Estructura de carpetas creada en: {raiz}')
