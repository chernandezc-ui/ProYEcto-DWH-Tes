"""Validación y cálculo de proyecciones sobre snapshots en memoria."""

from __future__ import annotations

from collections.abc import Mapping
import datetime as dt
import math

import pandas as pd


ESTADOS_POR_SEMANA = {
    1: ["cosechable", "maduras", "cremas", "fase_2", "fase_1"],
    2: ["cremas", "fase_2", "fase_1", "maduras", "cosechable"],
    3: ["fase_1", "verdes", "fase_2"],
    4: ["verdes", "pequena", "fase_1", "fase_2"],
    5: ["verdes", "pequena", "fase_1"],
    6: ["verdes", "pequena", "fase_1"],
}
DECAY_FACTOR = {1: 1.0, 2: 1.0, 3: 0.8, 4: 0.8, 5: 0.8, 6: 0.8}
DELTA_PRODUCTIVAS = {1: 0.0, 2: +0.02, 3: 0.0, 4: -0.03, 5: +0.01, 6: +0.01}
MATRIZ_INPUTS_DEFAULT = {
    "cosechable": {1: 1.0, 2: None},
    "maduras": {1: 1.0, 2: None},
    "cremas": {1: 1.0, 2: None},
    "fase_2": {1: 0.14, 2: 0.40, 3: None},
    "fase_1": {1: 0.0, 2: 0.0, 3: 0.10, 4: 0.60, 5: None, 6: None},
    "verdes": {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.16, 6: 0.17},
    "pequena": {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0, 6: 0.0},
}
ID_ESTADO_MAP = {
    9: "cosechable", 8: "maduras", 7: "cremas", 6: "fase_2",
    5: "fase_1", 4: "verdes", 3: "pequena",
}
PLANTAS_POR_PUNTO = 10
_TOLERANCIA_SUMA = 1e-6

DEFAULT_CONSTANTES_BIOLOGICAS: dict[str, object] = {
    "plantas_por_punto": PLANTAS_POR_PUNTO,
    "decay_factor": {str(w): float(DECAY_FACTOR[w]) for w in range(1, 7)},
    "delta_productivas": {str(w): float(DELTA_PRODUCTIVAS[w]) for w in range(1, 7)},
}


class ErrorValidacionProyeccion(ValueError):
    """Parámetros de un escenario de proyección inválidos."""


def _normalizar_mapa_semanal(
    mapa: object,
    nombre: str,
    minimo: float,
    maximo: float,
) -> dict[str, float]:
    if not isinstance(mapa, Mapping):
        raise ErrorValidacionProyeccion(f"{nombre}: debe ser un objeto con semanas 1 a 6.")
    normalizado: dict[int, float] = {}
    for clave, valor in mapa.items():
        if type(clave) is int and 1 <= clave <= 6:
            semana = clave
        elif isinstance(clave, str) and clave in {"1", "2", "3", "4", "5", "6"}:
            semana = int(clave)
        else:
            raise ErrorValidacionProyeccion(f"{nombre}: las semanas deben estar entre 1 y 6.")
        if semana in normalizado:
            raise ErrorValidacionProyeccion(f"{nombre}: contiene una semana repetida.")
        numero = _numero_finito(valor, f"{nombre}.W{semana}")
        if not minimo <= numero <= maximo:
            raise ErrorValidacionProyeccion(
                f"{nombre}.W{semana}: fuera del rango [{minimo}, {maximo}]."
            )
        normalizado[semana] = numero
    if len(normalizado) != 6:
        raise ErrorValidacionProyeccion(f"{nombre}: debe definir exactamente las semanas 1 a 6.")
    return {str(w): normalizado[w] for w in range(1, 7)}


def normalizar_constantes_biologicas(raw: object) -> dict[str, object]:
    """Valida y normaliza PLANTAS_POR_PUNTO, DECAY_FACTOR y DELTA_PRODUCTIVAS."""
    if not isinstance(raw, Mapping):
        raise ErrorValidacionProyeccion("Las constantes biológicas deben ser un objeto.")
    plantas_raw = raw.get("plantas_por_punto")
    if isinstance(plantas_raw, bool) or not isinstance(plantas_raw, (int, float)):
        raise ErrorValidacionProyeccion("plantas_por_punto: debe ser un entero entre 1 y 1000.")
    if isinstance(plantas_raw, float) and (not math.isfinite(plantas_raw) or not plantas_raw.is_integer()):
        raise ErrorValidacionProyeccion("plantas_por_punto: debe ser un entero entre 1 y 1000.")
    plantas = int(plantas_raw)
    if not 1 <= plantas <= 1000:
        raise ErrorValidacionProyeccion("plantas_por_punto: fuera del rango [1, 1000].")

    decay = _normalizar_mapa_semanal(raw.get("decay_factor"), "decay_factor", 0.0, 2.0)
    delta = _normalizar_mapa_semanal(raw.get("delta_productivas"), "delta_productivas", -1.0, 1.0)
    return {
        "plantas_por_punto": plantas,
        "decay_factor": decay,
        "delta_productivas": delta,
    }


def _resolver_constantes_internas(
    constantes: Mapping[str, object] | None,
) -> tuple[int, dict[int, float], dict[int, float]]:
    if constantes is None:
        return PLANTAS_POR_PUNTO, DECAY_FACTOR, DELTA_PRODUCTIVAS
    norm = normalizar_constantes_biologicas(constantes)
    plantas = int(norm["plantas_por_punto"])  # type: ignore[arg-type]
    decay_raw = norm["decay_factor"]  # type: ignore[assignment]
    delta_raw = norm["delta_productivas"]  # type: ignore[assignment]
    decay = {w: float(decay_raw[str(w)]) for w in range(1, 7)}  # type: ignore[index]
    delta = {w: float(delta_raw[str(w)]) for w in range(1, 7)}  # type: ignore[index]
    return plantas, decay, delta


def _numero_finito(valor: object, nombre: str) -> float:
    if isinstance(valor, bool):
        raise ErrorValidacionProyeccion(f"{nombre}: debe ser un número finito.")
    try:
        numero = float(valor)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ErrorValidacionProyeccion(
            f"{nombre}: debe ser un número finito."
        ) from exc
    if not math.isfinite(numero):
        raise ErrorValidacionProyeccion(f"{nombre}: debe ser un número finito.")
    return numero


def _porcentaje(valor: object, semana: int) -> float:
    numero = _numero_finito(valor, f"W{semana}")
    if not 0.0 <= numero <= 1.0:
        raise ErrorValidacionProyeccion(
            f"W{semana}: fuera del rango [0, 1]."
        )
    return numero


def _semanas_en_anio(anio: int) -> int:
    return dt.date(anio, 12, 28).isocalendar()[1]


def cerrar_matriz(
    inputs: dict[str, dict[int, float | None]],
) -> dict[str, list[float]]:
    """Conserva el cierre residual secuencial de las semanas sin porcentaje."""
    matriz_cerrada = {}
    for estado, semanas in inputs.items():
        valores = {
            w: None if semanas.get(w) is None else float(semanas[w])
            for w in range(1, 7)
        }
        for w in range(1, 7):
            if valores[w] is None:
                suma_anteriores = sum(
                    valores[s] for s in range(1, w) if valores[s] is not None
                )
                valores[w] = max(0.0, round(1.0 - suma_anteriores, 10))
        matriz_cerrada[estado] = [float(valores[w]) for w in range(1, 7)]
    return matriz_cerrada


def validar_matriz_inputs(
    inputs: dict[str, dict[int, float | None]],
) -> dict[str, dict]:
    """Devuelve el informe por estado usado por consumidores existentes."""
    reporte = {}
    for estado, semanas in inputs.items():
        valores = []
        tiene_nones = False
        errores = []
        advertencias = []
        for w in range(1, 7):
            valor = semanas.get(w)
            if valor is None:
                tiene_nones = True
                continue
            try:
                valores.append(_porcentaje(valor, w))
            except ErrorValidacionProyeccion as exc:
                errores.append(str(exc))
        suma = math.fsum(valores)
        if suma > 1.0 + _TOLERANCIA_SUMA:
            errores.append(
                f"Suma de inputs = {suma:.3f} > 1.00 (excede el 100%)."
            )
        if not errores:
            cierre = cerrar_matriz({estado: semanas})[estado]
            # Conserva la tolerancia del validador anterior también al cierre.
            if math.fsum(cierre) > 1.0 + _TOLERANCIA_SUMA:
                errores.append("El cierre residual excede el 100%.")
        if not tiene_nones and suma < 1.0 - _TOLERANCIA_SUMA:
            advertencias.append(
                f"Suma = {suma:.3f} < 1.00 — queda fuera del corte W1-W6."
            )
        reporte[estado] = {
            "suma": round(suma, 6),
            "tiene_nones": tiene_nones,
            "errores": errores,
            "advertencias": advertencias,
        }
    return reporte


def normalizar_matriz_inputs(inputs: object) -> dict[str, dict[int, float | None]]:
    """Normaliza claves JSON y valida sin completar porcentajes residuales."""
    if not isinstance(inputs, Mapping) or not inputs:
        raise ErrorValidacionProyeccion("La matriz debe contener al menos un estado.")
    normalizada = {}
    for estado, semanas in inputs.items():
        if estado not in MATRIZ_INPUTS_DEFAULT:
            raise ErrorValidacionProyeccion("La matriz contiene un estado desconocido.")
        if not isinstance(semanas, Mapping):
            raise ErrorValidacionProyeccion("Las semanas de cada estado deben ser un objeto.")
        valores = {}
        for clave, valor in semanas.items():
            if type(clave) is int and 1 <= clave <= 6:
                semana = clave
            elif isinstance(clave, str) and clave in {"1", "2", "3", "4", "5", "6"}:
                semana = int(clave)
            else:
                raise ErrorValidacionProyeccion("Las semanas deben estar entre 1 y 6.")
            if semana in valores:
                raise ErrorValidacionProyeccion("La matriz contiene una semana repetida.")
            valores[semana] = None if valor is None else _porcentaje(valor, semana)
        normalizada[estado] = {w: valores.get(w) for w in range(1, 7)}
    for estado, resultado in validar_matriz_inputs(normalizada).items():
        if resultado["errores"]:
            raise ErrorValidacionProyeccion(
                f"{estado}: {' '.join(resultado['errores'])}"
            )
    return normalizada


def preparar_parametros(
    id_tiempo: int,
    matriz_inputs: dict[str, dict[int, float | None]] | None = None,
    margen_pesimista: float = 0.9906,
    margen_optimista: float = 1.0107,
) -> tuple[dt.datetime, dict[str, dict[int, float | None]]]:
    """Valida los parámetros antes de leer fuentes o efectuar el cálculo."""
    if isinstance(id_tiempo, bool) or not isinstance(id_tiempo, (int, str)):
        raise ErrorValidacionProyeccion("id_tiempo debe ser una fecha YYYYMMDD válida.")
    texto_fecha = str(id_tiempo)
    if len(texto_fecha) != 8 or not texto_fecha.isascii() or not texto_fecha.isdigit():
        raise ErrorValidacionProyeccion("id_tiempo debe ser una fecha YYYYMMDD válida.")
    try:
        fecha_base = dt.datetime.strptime(texto_fecha, "%Y%m%d")
    except ValueError as exc:
        raise ErrorValidacionProyeccion(
            "id_tiempo debe ser una fecha YYYYMMDD válida."
        ) from exc
    pesimista = _numero_finito(margen_pesimista, "margen_pesimista")
    optimista = _numero_finito(margen_optimista, "margen_optimista")
    if pesimista < 0 or optimista < 0:
        raise ErrorValidacionProyeccion("Los márgenes deben ser no negativos.")
    if pesimista > optimista:
        raise ErrorValidacionProyeccion(
            "El margen pesimista no puede superar al optimista."
        )
    matriz = MATRIZ_INPUTS_DEFAULT if matriz_inputs is None else matriz_inputs
    return fecha_base, normalizar_matriz_inputs(matriz)


def lookup_peso_baya(
    modulo: int, variedad: str, df_pesos: pd.DataFrame,
    sem_base: int, anio_base: int, id_fundo: int,
) -> dict[int, float]:
    PESO_FALLBACK_KG = 0.00289
    df_pesos = df_pesos[df_pesos["id_fundo"] == id_fundo]
    max_sem = _semanas_en_anio(anio_base)
    subset_mv = df_pesos[
        (df_pesos["modulo"] == modulo) & (df_pesos["variedad"] == variedad)
    ]
    subset_v = df_pesos[df_pesos["variedad"] == variedad]
    pesos = {}
    for w in range(1, 7):
        target_sem = sem_base + w
        if target_sem > max_sem:
            target_sem -= max_sem
        val = subset_mv[subset_mv["semana_iso"] == target_sem]["peso_baya_kg"].mean()
        if pd.isna(val) or val == 0:
            val = subset_v[subset_v["semana_iso"] == target_sem]["peso_baya_kg"].mean()
        if pd.isna(val) or val == 0:
            recientes = subset_mv[subset_mv["semana_iso"] <= sem_base]
            if not recientes.empty:
                val = recientes.sort_values("semana_iso", ascending=False).iloc[0]["peso_baya_kg"]
        if pd.isna(val) or val == 0:
            val = subset_v["peso_baya_kg"].mean()
        pesos[w] = PESO_FALLBACK_KG if pd.isna(val) or val == 0 else float(val)
    return pesos


def calcular_pct_productivas(
    s1: float,
    delta_productivas: Mapping[int, float] | None = None,
) -> list[float]:
    deltas = DELTA_PRODUCTIVAS if delta_productivas is None else delta_productivas
    res = [0.0] * 6
    curr = s1 if pd.notna(s1) else 0.0
    for w in range(1, 7):
        delta = deltas.get(w, 0.0)
        curr = min(1.0, max(0.0, curr + delta))
        res[w - 1] = curr
    return res


def kg_unidad_semana(
    conteo_estados: dict[int, float], matriz_cerrada: dict[str, list[float]],
    plantas: float, pesos_w: dict[int, float], pct_prod_w: list[float],
    decay_factor: Mapping[int, float] | None = None,
) -> list[float]:
    decay = DECAY_FACTOR if decay_factor is None else decay_factor
    kg_semanas = [0.0] * 6
    for w_idx in range(6):
        w_num = w_idx + 1
        sum_estados = 0.0
        for id_est, cant in conteo_estados.items():
            estado_nom = ID_ESTADO_MAP.get(id_est)
            if estado_nom and estado_nom in matriz_cerrada:
                pct_mad = matriz_cerrada[estado_nom][w_idx]
                sum_estados += cant * pct_mad * plantas * pesos_w[w_num] * pct_prod_w[w_idx]
        kg_semanas[w_idx] = sum_estados * decay[w_num]
    return kg_semanas


def calcular_comparativo_semanal(
    df_semanal: pd.DataFrame,
    df_anterior: pd.DataFrame | None = None,
) -> list[dict[str, object]]:
    """Enriquece filas semanales con kg_anterior, pct_variacion y tendencia reales."""
    if df_semanal.empty:
        return []
    anteriores: dict[int, float] = {}
    if df_anterior is not None and not df_anterior.empty and "semana" in df_anterior.columns:
        for _, row_ant in df_anterior.iterrows():
            sem_ant = int(row_ant["semana"])
            val_ant = float(row_ant.get("kg_anterior", 0.0) or 0.0)
            if math.isfinite(val_ant) and val_ant >= 0.0:
                anteriores[sem_ant] = val_ant

    filas: list[dict[str, object]] = []
    for _, r in df_semanal.iterrows():
        sem = int(r["semana"])
        kg_proy = float(r["kg_base"])
        kg_ant = anteriores.get(sem, 0.0)
        if kg_ant > 0.0:
            pct_var = round(((kg_proy - kg_ant) / kg_ant) * 100.0, 2)
            tendencia = "Alza" if pct_var > 0.5 else ("Baja" if pct_var < -0.5 else "Estable")
        else:
            pct_var = 0.0
            tendencia = "Estable"
        filas.append({
            "semana": sem,
            "semana_label": str(r["semana_label"]),
            "fecha_semana": str(r["fecha_semana"]),
            "kg_proyectados": kg_proy,
            "kg_pesimista": float(r["kg_pesimista"]),
            "kg_optimista": float(r["kg_optimista"]),
            "kg_anterior": round(kg_ant, 2),
            "pct_variacion": pct_var,
            "tendencia": tendencia,
        })
    return filas


def calcular_proyeccion(
    df_conteo: pd.DataFrame,
    df_plantas: pd.DataFrame,
    df_pesos: pd.DataFrame,
    id_tiempo: int,
    matriz_inputs: dict[str, dict[int, float | None]] | None = None,
    margen_pesimista: float = 0.9906,
    margen_optimista: float = 1.0107,
    constantes: Mapping[str, object] | None = None,
) -> dict:
    """Calcula las seis semanas sin leer ni persistir datos externos."""
    fecha_base, matriz_inputs = preparar_parametros(
        id_tiempo, matriz_inputs, margen_pesimista, margen_optimista
    )
    plantas_por_punto, decay_factor, delta_productivas = _resolver_constantes_internas(constantes)
    margen_pesimista = float(margen_pesimista)
    margen_optimista = float(margen_optimista)
    if df_conteo.empty:
        return {"df_semanal": pd.DataFrame(), "df_detalle": pd.DataFrame(), "kpis": {}}

    matriz_cerrada = cerrar_matriz(matriz_inputs)
    sem_base = fecha_base.isocalendar()[1]
    anio_base = fecha_base.year
    unidades = df_conteo.groupby(["id_geografia", "id_variedad"], dropna=False)
    filas_detalle = []
    total_plantas_proy = 0
    unidades_con_datos = 0

    for (id_geo, id_var), group in unidades:
        if pd.isna(id_geo) or pd.isna(id_var):
            raise ValueError("Conteo sin identidad dimensional de origen.")
        mod, tur, valv, var = (
            group[c].iloc[0] for c in ("modulo", "turno", "valvula", "variedad")
        )
        id_fundo = int(group["id_fundo"].iloc[0])
        fundo_unidad = str(group["fundo"].iloc[0]) if "fundo" in group.columns else "—"
        condicion_unidad = str(group["condicion"].iloc[0]) if "condicion" in group.columns else "Sin condición"
        certificacion_unidad = str(group["certificacion"].iloc[0]) if "certificacion" in group.columns else "Sin certificación"
        puntos_val = group["puntos"].max()
        if puntos_val == 0:
            puntos_val = 1

        conteo_estados = {}
        for _, row in group.iterrows():
            conteo_estados[row["id_estado"]] = (
                conteo_estados.get(row["id_estado"], 0.0)
                + row["total_organos"] / (puntos_val * plantas_por_punto)
            )

        p_row = df_plantas[df_plantas["id_geografia"] == id_geo]
        if p_row.empty:
            num_plantas_total = 1500.0
            pct_prod_s1 = 0.80
        else:
            val_p = p_row.iloc[0].get(
                "plantas_sampleadas", p_row.iloc[0].get("Plantas_Productivas", 1500.0)
            )
            num_plantas_total = float(val_p) if pd.notna(val_p) and val_p > 0 else 1500.0
            val_pct = p_row.iloc[0].get("pct_productivas_s1", 0.0)
            pct_prod_s1 = float(val_pct) if pd.notna(val_pct) else 0.0
            unidades_con_datos += 1

        total_plantas_proy += num_plantas_total
        pesos_w = lookup_peso_baya(mod, var, df_pesos, sem_base, anio_base, id_fundo)
        prod_w = calcular_pct_productivas(pct_prod_s1, delta_productivas=delta_productivas)
        kg_semanas = kg_unidad_semana(
            conteo_estados, matriz_cerrada, num_plantas_total, pesos_w, prod_w,
            decay_factor=decay_factor,
        )
        for i, kg in enumerate(kg_semanas):
            w_num = i + 1
            fecha_sem = fecha_base + dt.timedelta(days=w_num * 7)
            filas_detalle.append({
                "id_geografia": int(id_geo), "id_variedad": int(id_var), "id_fundo": id_fundo,
                "fundo": fundo_unidad, "condicion": condicion_unidad,
                "certificacion": certificacion_unidad, "modulo": mod, "turno": tur,
                "valvula": valv, "variedad": var, "semana": w_num,
                "id_tiempo_proy": int(fecha_sem.strftime("%Y%m%d")),
                "semana_label": f"W{w_num} ({fecha_sem.strftime('%d/%m')})",
                "fecha_semana": fecha_sem.date(), "kg_base": round(kg, 2),
                "kg_pesimista": round(kg * margen_pesimista, 2),
                "kg_optimista": round(kg * margen_optimista, 2),
            })

    df_detalle = pd.DataFrame(filas_detalle)
    if df_detalle.empty:
        return {"df_semanal": pd.DataFrame(), "df_detalle": pd.DataFrame(), "kpis": {}}
    df_semanal = (
        df_detalle.groupby(["semana", "semana_label", "fecha_semana"])
        .agg(
            kg_base=("kg_base", "sum"), kg_pesimista=("kg_pesimista", "sum"),
            kg_optimista=("kg_optimista", "sum"),
        )
        .reset_index()
        .sort_values("semana")
    )
    total_base = df_semanal["kg_base"].sum()
    total_opt = df_semanal["kg_optimista"].sum()
    total_pes = df_semanal["kg_pesimista"].sum()
    try:
        variedad_top = (
            df_detalle.groupby("variedad")["kg_base"].sum().idxmax()
            if total_base > 0 else "—"
        )
    except (ValueError, KeyError):
        variedad_top = "—"
    return {
        "df_semanal": df_semanal,
        "df_detalle": df_detalle,
        "kpis": {
            "total_base": total_base, "total_opt": total_opt, "total_pes": total_pes,
            "variedad_top": variedad_top, "total_plantas": total_plantas_proy,
            "kg_por_planta": total_base / total_plantas_proy if total_plantas_proy > 0 else 0,
            "unidades_cubiertas": unidades_con_datos, "unidades_totales": len(unidades),
        },
    }


def construir_precision_proyeccion(
    df_raw: pd.DataFrame,
    id_tiempo: int | None = None,
) -> dict:
    """Agrega serie semanal y detalle por unidad para Proyectado vs. Cosecha Real."""
    if df_raw.empty:
        return {
            "id_tiempo": id_tiempo,
            "fecha_cutoff": None,
            "version_modelo": None,
            "semanas": [],
            "unidades": [],
        }

    fechas_ordenadas = sorted(df_raw["fecha_semana"].dropna().unique())
    indice_semana = {f: idx + 1 for idx, f in enumerate(fechas_ordenadas)}

    def _fmt_fecha(val: object) -> str:
        if hasattr(val, "strftime"):
            return val.strftime("%Y-%m-%d")
        return str(val or "")[:10]

    def _fmt_ddmm(val: object) -> str:
        if hasattr(val, "strftime"):
            return val.strftime("%d/%m")
        texto = _fmt_fecha(val)
        return f"{texto[8:10]}/{texto[5:7]}" if len(texto) == 10 else texto

    unidades = []
    por_semana: dict[int, dict] = {}
    cutoff_global: str | None = None
    version_global: str | None = None

    for _, row in df_raw.iterrows():
        sem = indice_semana.get(row["fecha_semana"], 1)
        f_iso = _fmt_fecha(row["fecha_semana"])
        sem_label = f"W{sem} ({_fmt_ddmm(row['fecha_semana'])})"
        kg_proy = round(float(row["kg_proyectados"]), 2)
        kg_pes = round(float(row["kg_pesimista"]), 2)
        kg_opt = round(float(row["kg_optimista"]), 2)
        kg_real = round(float(row["kg_real"]), 2)
        cutoff = _fmt_fecha(row.get("fecha_cutoff")) or None
        version = str(row.get("version_modelo") or "") or None
        cutoff_global = cutoff_global or cutoff
        version_global = version_global or version

        unidades.append({
            "id_geografia": int(row["id_geografia"]),
            "id_variedad": int(row["id_variedad"]),
            "fundo": str(row["fundo"]),
            "modulo": str(row["modulo"]),
            "turno": str(row["turno"]),
            "valvula": str(row["valvula"]),
            "variedad": str(row["variedad"]),
            "condicion": str(row["condicion"]),
            "semana": sem,
            "semana_label": sem_label,
            "kg_proyectados": kg_proy,
            "kg_pesimista": kg_pes,
            "kg_optimista": kg_opt,
            "kg_real": kg_real,
            "fecha_cutoff": cutoff,
            "version_modelo": version,
        })

        acum = por_semana.setdefault(sem, {
            "semana": sem,
            "semana_label": sem_label,
            "fecha_semana": f_iso,
            "id_tiempo_proy": int(row["id_tiempo_proy"]),
            "kg_proyectados": 0.0,
            "kg_pesimista": 0.0,
            "kg_optimista": 0.0,
            "kg_real": 0.0,
        })
        acum["kg_proyectados"] = round(acum["kg_proyectados"] + kg_proy, 2)
        acum["kg_pesimista"] = round(acum["kg_pesimista"] + kg_pes, 2)
        acum["kg_optimista"] = round(acum["kg_optimista"] + kg_opt, 2)
        acum["kg_real"] = round(acum["kg_real"] + kg_real, 2)

    semanas = [por_semana[k] for k in sorted(por_semana)]
    return {
        "id_tiempo": id_tiempo,
        "fecha_cutoff": cutoff_global,
        "version_modelo": version_global,
        "semanas": semanas,
        "unidades": unidades,
    }


def diagnosticar_cobertura_datos(
    df_conteo: pd.DataFrame,
    df_plantas: pd.DataFrame,
    df_pesos: pd.DataFrame,
) -> dict:
    """Detecta unidades del corte sin censo de plantas, sin pesos o con fallback."""
    if df_conteo.empty:
        return {
            "unidades_totales": 0,
            "unidades_cubiertas": 0,
            "unidades_sin_cobertura": [],
        }

    geos_con_censo: set[int] = set()
    if not df_plantas.empty and "id_geografia" in df_plantas.columns:
        validas = df_plantas[df_plantas["plantas_sampleadas"].fillna(0) > 0]
        geos_con_censo = {int(g) for g in validas["id_geografia"].tolist()}

    pesos_mod: set[tuple[int, str, str]] = set()
    pesos_var: set[str] = set()
    if not df_pesos.empty:
        for _, prow in df_pesos.iterrows():
            var_p = str(prow["variedad"])
            pesos_var.add(var_p)
            pesos_mod.add((int(prow["id_fundo"]), str(prow["modulo"]), var_p))

    unidades = df_conteo.drop_duplicates(subset=["id_geografia", "id_variedad"])
    incidencias = []
    cubiertas = 0

    for _, u in unidades.iterrows():
        id_geo = int(u["id_geografia"])
        id_fundo = int(u["id_fundo"])
        mod = str(u["modulo"])
        tur = str(u["turno"])
        valv = str(u["valvula"])
        var = str(u["variedad"])
        fundo = str(u["fundo"])
        cond = str(u.get("condicion") or "Sin condición")

        base = {
            "id_geografia": id_geo,
            "fundo": fundo,
            "modulo": mod,
            "turno": tur,
            "valvula": valv,
            "variedad": var,
        }

        if id_geo in geos_con_censo:
            cubiertas += 1
        else:
            incidencias.append({
                **base,
                "tipo": "sin_censo",
                "detalle": "Sin plantas en Fact_Censo_Plantas; usa estimación por puntos",
                "impacto": "alto",
            })

        if var not in pesos_var:
            incidencias.append({
                **base,
                "tipo": "sin_pesos",
                "detalle": "Sin evaluación de pesos para la variedad; usa peso constante",
                "impacto": "alto",
            })
        elif (id_fundo, mod, var) not in pesos_mod:
            incidencias.append({
                **base,
                "tipo": "fallback_historico",
                "detalle": "Sin peso medido en el módulo; usa promedio de respaldo",
                "impacto": "medio",
            })

        if cond == "Sin condición":
            incidencias.append({
                **base,
                "tipo": "sin_condicion",
                "detalle": "Sin condición de cultivo asociada en cosecha SAP",
                "impacto": "bajo",
            })

    return {
        "unidades_totales": len(unidades),
        "unidades_cubiertas": cubiertas,
        "unidades_sin_cobertura": incidencias,
    }
