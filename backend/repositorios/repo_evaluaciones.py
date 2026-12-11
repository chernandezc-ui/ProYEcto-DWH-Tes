"""
repositorios/repo_evaluaciones.py
=================================
Consultas operativas y agronómicas de solo lectura sobre la capa Silver para
el Dashboard Operativo de Evaluaciones de Campo.

Diseño orientado a baja memoria en SQL Server Express:
- Todas las lecturas usan WITH (NOLOCK) sin GROUP BY/ORDER BY pesados sobre
  tablas de >100k filas; las agregaciones se realizan en memoria en Python.
- Caché TTL ligera (90 s) con soporte de invalidación explícita (`refrescar=True`)
  para refresco inmediato tras una corrida ETL.
- Excluye deliberadamente datos de cuarentena/rechazos: solo métricas esenciales
  para el seguimiento operativo de campo y preparación de Proyecciones Six-Week.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import pathlib
import threading
import time
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from nucleo.conexion import obtener_engine
from nucleo.excepciones import ErrorBaseDatos
from nucleo.logging import obtener_logger

log = obtener_logger(__name__)

_CACHE_TTL_SEG = 90.0
_LOCK = threading.Lock()
_CACHE_SNAPSHOT: dict[str, Any] | None = None
_CACHE_TS: float = 0.0
_CACHE_REF_EXCEL: list[dict[str, Any]] | None = None

EVALUACIONES_META: list[dict[str, Any]] = [
    {
        "key": "pesos",
        "group": "core",
        "nombre": "Peso de Baya",
        "subtitulo": "Calibre y peso promedio semanal en gramos",
        "tabla": "Fact_Evaluacion_Pesos",
        "unidad": "muestras de peso",
        "unidad_singular": "muestra",
        "badge": "Insumo directo",
        "cutoff_idt": None,
    },
    {
        "key": "conteo",
        "group": "core",
        "nombre": "Conteo de Fruta",
        "subtitulo": "Órganos fenológicos por planta y punto",
        "tabla": "Fact_Conteo_Fenologico",
        "unidad": "mediciones fenológicas",
        "unidad_singular": "medición",
        "badge": "Insumo directo",
        "cutoff_idt": 20250501,
    },
    {
        "key": "peladas",
        "group": "core",
        "nombre": "Peladas",
        "subtitulo": "Fruto remanente en planta tras cosecha",
        "tabla": "Fact_Peladas",
        "unidad": "evaluaciones de pelada",
        "unidad_singular": "evaluación",
        "badge": "Insumo directo",
        "cutoff_idt": None,
    },
    {
        "key": "ciclos",
        "group": "support",
        "nombre": "Ciclos Fenológicos",
        "subtitulo": "Seguimiento de etapas por cinta y cama",
        "tabla": "Fact_Ciclos_Fenologicos",
        "unidad": "observaciones de cinta",
        "unidad_singular": "observación",
        "badge": "Apoyo fenología",
        "cutoff_idt": 20250801,
    },
    {
        "key": "brotes",
        "group": "support",
        "nombre": "Crecimiento de Brotes",
        "subtitulo": "Desarrollo vegetativo por piso de planta",
        "tabla": "Fact_Tasa_Crecimiento_Brotes",
        "unidad": "brotes evaluados",
        "unidad_singular": "brote",
        "badge": "Potencial futuro",
        "cutoff_idt": 20250901,
    },
    {
        "key": "poda",
        "group": "support",
        "nombre": "Ciclo de Poda",
        "subtitulo": "Arquitectura de tallos, altura y ramillas",
        "tabla": "Fact_Ciclo_Poda",
        "unidad": "plantas evaluadas",
        "unidad_singular": "planta",
        "badge": "Inicio campaña",
        "cutoff_idt": None,
    },
]

_ORDEN_BIOLOGICO = [
    "Yema Hinchada",
    "Boton Floral",
    "Botón Floral",
    "Flor",
    "Inicio F1",
    "Inicio F2",
    "Pequena",
    "Pequeña",
    "Verde",
    "Crema",
    "Madura",
    "Cosechable",
]

_ETIQUETA_ESTADO = {
    "Boton Floral": "Botón Floral",
    "Pequena": "Pequeña",
}


def _fmt_idt(idt: int | None) -> str | None:
    if not idt:
        return None
    s = str(int(idt))
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 else s


def _cargar_referencia_peso_baya_excel() -> list[dict[str, Any]]:
    """Lee curvas proyectadas de referencia desde Pronostico_Peso_Baya_ACP.xlsx si existe."""
    global _CACHE_REF_EXCEL
    if _CACHE_REF_EXCEL is not None:
        return _CACHE_REF_EXCEL

    raiz_repo = pathlib.Path(__file__).resolve().parents[2]
    ruta = raiz_repo / "ETL" / "data" / "Pronostico_Peso_Baya_ACP.xlsx"
    if not ruta.exists():
        _CACHE_REF_EXCEL = []
        return _CACHE_REF_EXCEL

    try:
        import openpyxl

        wb = openpyxl.load_workbook(ruta, read_only=True, data_only=True)
        out: list[dict[str, Any]] = []
        if "PROYECCION" in wb.sheetnames:
            ws = wb["PROYECCION"]
            headers: list[str] | None = None
            for row in ws.iter_rows(values_only=True):
                if row and str(row[0]).strip() == "Módulo" and str(row[1]).strip() == "Variedad":
                    headers = [str(x).strip() if x is not None else "" for x in row[:12]]
                    continue
                if headers and row[0] is not None and row[1] is not None:
                    try:
                        real_ult = float(row[2]) if row[2] is not None else None
                    except (TypeError, ValueError):
                        continue
                    serie = []
                    for idx in range(3, min(9, len(headers))):
                        if row[idx] is not None:
                            try:
                                sem_lbl = headers[idx].replace("P. ", "").replace("S", "Sem ")
                                serie.append({"semana": sem_lbl, "peso_g": round(float(row[idx]), 2)})
                            except (TypeError, ValueError):
                                pass
                    if serie:
                        avg_p = round(sum(p["peso_g"] for p in serie) / len(serie), 3)
                        delta_pct = (
                            round(((avg_p - real_ult) / real_ult) * 100.0, 2)
                            if real_ult and real_ult > 0
                            else None
                        )
                        out.append(
                            {
                                "modulo": str(row[0]).strip(),
                                "variedad": str(row[1]).strip(),
                                "real_referencia_g": round(real_ult, 3) if real_ult else None,
                                "promedio_proyectado_g": avg_p,
                                "tendencia_pct": delta_pct,
                                "serie": serie,
                            }
                        )
        wb.close()
        _CACHE_REF_EXCEL = out
        return out
    except Exception as exc:
        log.warning("No se pudo leer referencia Excel de peso de baya: %s", exc)
        _CACHE_REF_EXCEL = []
        return _CACHE_REF_EXCEL


def _construir_snapshot() -> dict[str, Any]:
    """Construye snapshot completo desde SQL Server con consultas sin memory-grant."""
    t0 = time.perf_counter()
    try:
        with obtener_engine().connect() as conn:
            # 1. Dimensiones en memoria
            dim_mod = {
                int(r[0]): int(r[1])
                for r in conn.execute(
                    text("SELECT ID_Modulo_Catalogo, Modulo FROM Silver.Dim_Modulo_Catalogo WITH (NOLOCK)")
                ).fetchall()
                if r[1] is not None
            }
            dim_geo = {
                int(r[0]): dim_mod.get(int(r[1]), -1)
                for r in conn.execute(
                    text("SELECT ID_Geografia, ID_Modulo_Catalogo FROM Silver.Dim_Geografia WITH (NOLOCK)")
                ).fetchall()
                if r[1] is not None
            }
            dim_var = {
                int(r[0]): str(r[1]).strip()
                for r in conn.execute(
                    text("SELECT ID_Variedad, Nombre_Variedad FROM Silver.Dim_Variedad WITH (NOLOCK)")
                ).fetchall()
                if r[1] is not None
            }
            dim_est = {
                int(r[0]): _ETIQUETA_ESTADO.get(str(r[1]).strip(), str(r[1]).strip())
                for r in conn.execute(
                    text("SELECT ID_Estado_Fenologico, Nombre_Estado FROM Silver.Dim_Estado_Fenologico WITH (NOLOCK)")
                ).fetchall()
                if r[1] is not None
            }
            dim_tiempo: dict[int, tuple[str, int, int]] = {}
            for r in conn.execute(
                text("SELECT ID_Tiempo, Fecha, Anio, Semana_ISO FROM Silver.Dim_Tiempo WITH (NOLOCK)")
            ).fetchall():
                if r[1] is not None:
                    f_iso = r[1].isoformat() if hasattr(r[1], "isoformat") else str(r[1])[:10]
                    dim_tiempo[int(r[0])] = (f_iso, int(r[2]), int(r[3]))

            # 2. Padrón de módulos activos desde Censo de Plantas
            censo_plantas: dict[int, int] = defaultdict(int)
            censo_vars: dict[int, set[str]] = defaultdict(set)
            for idg, idv, cant in conn.execute(
                text("SELECT ID_Geografia, ID_Variedad, Cantidad FROM Silver.Fact_Censo_Plantas WITH (NOLOCK)")
            ).fetchall():
                m = dim_geo.get(int(idg), -1)
                if m > 0:
                    censo_plantas[m] += int(cant or 0)
                    if idv is not None and int(idv) in dim_var:
                        censo_vars[m].add(dim_var[int(idv)])

            # 3. Cosecha real SAP por módulo
            cosecha_kg: dict[int, float] = defaultdict(float)
            cosecha_ult: dict[int, int] = defaultdict(int)
            for idg, idt, kg in conn.execute(
                text("SELECT ID_Geografia, ID_Tiempo, Kg_Neto_MP FROM Silver.Fact_Cosecha_SAP WITH (NOLOCK)")
            ).fetchall():
                m = dim_geo.get(int(idg), -1)
                if m > 0:
                    cosecha_kg[m] += float(kg or 0.0)
                    if idt and int(idt) > cosecha_ult[m]:
                        cosecha_ult[m] = int(idt)

            # 4. Cobertura y calendario diario por cada evaluación esencial
            evaluaciones_resumen: list[dict[str, Any]] = []
            detalles_base: dict[str, dict[str, Any]] = {}
            mod_totales: dict[str, Counter[int]] = {}
            mod_ultimos: dict[str, dict[int, int]] = {}

            for spec in EVALUACIONES_META:
                key = spec["key"]
                tbl = spec["tabla"]
                cutoff = spec["cutoff_idt"]

                meta = conn.execute(
                    text(f"SELECT COUNT(*), MIN(ID_Tiempo), MAX(ID_Tiempo) FROM Silver.{tbl} WITH (NOLOCK)")
                ).fetchone()
                total_all = int(meta[0] or 0)
                tmin = int(meta[1]) if meta[1] else None
                tmax = int(meta[2]) if meta[2] else None

                where = f"WHERE ID_Tiempo >= {cutoff}" if cutoff else ""
                mod_day: Counter[tuple[int, int]] = Counter()
                mod_tot: Counter[int] = Counter()
                mod_ult: dict[int, int] = defaultdict(int)
                all_days: set[int] = set()

                for idg, idt in conn.execute(
                    text(f"SELECT ID_Geografia, ID_Tiempo FROM Silver.{tbl} WITH (NOLOCK) {where}")
                ).fetchall():
                    m = dim_geo.get(int(idg), -1)
                    if m <= 0 or not idt:
                        continue
                    ti = int(idt)
                    mod_day[(m, ti)] += 1
                    mod_tot[m] += 1
                    all_days.add(ti)
                    if ti > mod_ult[m]:
                        mod_ult[m] = ti

                ult21 = sorted(all_days, reverse=True)[:21]
                ult21_set = set(ult21)

                celdas_21 = []
                for (m, ti), cnt in sorted(mod_day.items(), key=lambda kv: (kv[0][1], kv[0][0])):
                    if ti in ult21_set:
                        f_iso, _, sem = dim_tiempo.get(ti, (_fmt_idt(ti) or "", 0, 0))
                        celdas_21.append(
                            {"modulo": m, "fecha": f_iso, "semana": sem, "cantidad": cnt}
                        )

                cobertura_mod: dict[int, dict[str, Any]] = {}
                for m, tot in mod_tot.items():
                    f_iso, _, sem = dim_tiempo.get(mod_ult[m], (_fmt_idt(mod_ult[m]) or "", 0, 0))
                    cobertura_mod[m] = {
                        "modulo": m,
                        "total_campana": tot,
                        "ultima_fecha": f_iso,
                        "ultima_semana": sem,
                    }

                mod_totales[key] = mod_tot
                mod_ultimos[key] = mod_ult

                resumen_item = {
                    "key": key,
                    "group": spec["group"],
                    "nombre": spec["nombre"],
                    "subtitulo": spec["subtitulo"],
                    "unidad": spec["unidad"],
                    "unidad_singular": spec["unidad_singular"],
                    "badge": spec["badge"],
                    "total_campana": total_all,
                    "fecha_min": _fmt_idt(tmin),
                    "fecha_max": _fmt_idt(tmax),
                    "modulos_cubiertos": len(mod_tot),
                    "modulos_activos_21d": len({c["modulo"] for c in celdas_21}),
                }
                evaluaciones_resumen.append(resumen_item)
                detalles_base[key] = {
                    "meta": resumen_item,
                    "celdas_21": celdas_21,
                    "cobertura_mod": cobertura_mod,
                }

            # 5. Indicadores agronómicos por evaluación
            # 5a. Peso de Baya (series semanales reales + promedio por módulo)
            pw_acc: dict[tuple[int, int, int, str], list] = defaultdict(lambda: [0.0, 0, 0])
            peso_mod_acc: dict[int, list] = defaultdict(lambda: [0.0, 0])
            for idg, idt, idv, pr, bayas in conn.execute(
                text(
                    "SELECT ID_Geografia, ID_Tiempo, ID_Variedad, Peso_Promedio_Baya_g, Cantidad_Bayas_Muestra "
                    "FROM Silver.Fact_Evaluacion_Pesos WITH (NOLOCK)"
                )
            ).fetchall():
                m = dim_geo.get(int(idg), -1)
                if m <= 0 or pr is None or float(pr) <= 0:
                    continue
                _, anio, sem = dim_tiempo.get(int(idt), ("", 0, 0))
                v = dim_var.get(int(idv), "Sin variedad") if idv is not None else "Sin variedad"
                rec = pw_acc[(anio, sem, m, v)]
                rec[0] += float(pr)
                rec[1] += 1
                rec[2] += int(bayas or 0)
                peso_mod_acc[m][0] += float(pr)
                peso_mod_acc[m][1] += 1

            by_mv: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
            for (anio, sem, m, v), acc in sorted(pw_acc.items()):
                by_mv[(m, v)].append(
                    {
                        "anio": anio,
                        "semana": sem,
                        "peso_real_g": round(acc[0] / acc[1], 3),
                        "bayas_medidas": acc[2],
                    }
                )
            series_pesos = [
                {
                    "lote": f"Módulo {m} · {v}",
                    "modulo": m,
                    "variedad": v,
                    "puntos": rows[-12:],
                }
                for (m, v), rows in sorted(by_mv.items())
                if len(rows) >= 2
            ]

            # 5b. Conteo de Fruta (2026 o último año disponible)
            est_sum: dict[str, int] = defaultdict(int)
            est_cnt: dict[str, int] = defaultdict(int)
            mv_sum: dict[tuple[int, str], int] = defaultdict(int)
            mv_cnt: dict[tuple[int, str], int] = defaultdict(int)
            for idg, idv, ide, cant in conn.execute(
                text(
                    "SELECT ID_Geografia, ID_Variedad, ID_Estado_Fenologico, Cantidad_Organos "
                    "FROM Silver.Fact_Conteo_Fenologico WITH (NOLOCK) WHERE ID_Tiempo >= 20260101"
                )
            ).fetchall():
                e_name = dim_est.get(int(ide), f"Estado {ide}") if ide is not None else "Sin estado"
                val = int(cant or 0)
                est_sum[e_name] += val
                est_cnt[e_name] += 1
                m = dim_geo.get(int(idg), -1)
                if m > 0:
                    v_name = dim_var.get(int(idv), "Sin variedad") if idv is not None else "Sin variedad"
                    mv_sum[(m, v_name)] += val
                    mv_cnt[(m, v_name)] += 1

            def _bio_rank(nombre: str) -> tuple[int, str]:
                return (
                    _ORDEN_BIOLOGICO.index(nombre) if nombre in _ORDEN_BIOLOGICO else 99,
                    nombre,
                )

            ind_conteo_estados = [
                {
                    "estado": k,
                    "total_organos": est_sum[k],
                    "promedio_por_punto": round(est_sum[k] / est_cnt[k], 2),
                }
                for k in sorted(est_sum, key=_bio_rank)
            ]
            ind_conteo_lotes = [
                {
                    "modulo": m,
                    "variedad": v,
                    "promedio_por_punto": round(mv_sum[(m, v)] / mv_cnt[(m, v)], 1),
                    "total_organos": mv_sum[(m, v)],
                }
                for (m, v) in sorted(mv_cnt, key=lambda x: mv_cnt[x], reverse=True)[:16]
            ]

            # 5c. Peladas
            pel_acc: dict[tuple[int, str], list] = defaultdict(lambda: [0, 0, 0.0])
            for idg, idv, cant, mues in conn.execute(
                text("SELECT ID_Geografia, ID_Variedad, Cantidad, Muestras FROM Silver.Fact_Peladas WITH (NOLOCK)")
            ).fetchall():
                m = dim_geo.get(int(idg), -1)
                if m <= 0:
                    continue
                v = dim_var.get(int(idv), "Sin variedad") if idv is not None else "Sin variedad"
                a = pel_acc[(m, v)]
                a[0] += 1
                a[1] += int(mues or 0)
                a[2] += float(cant or 0.0)
            ind_peladas = [
                {
                    "modulo": m,
                    "variedad": v,
                    "muestras": a[1] or a[0],
                    "promedio_remanente": round(a[2] / a[0], 1),
                }
                for (m, v), a in sorted(pel_acc.items(), key=lambda kv: kv[1][0], reverse=True)[:18]
            ]

            # 5d. Ciclos Fenológicos (reciente)
            cic_cnt: Counter[str] = Counter()
            cic_mods: dict[str, set[int]] = defaultdict(set)
            for idg, ide in conn.execute(
                text(
                    "SELECT ID_Geografia, ID_Estado_Fenologico FROM Silver.Fact_Ciclos_Fenologicos WITH (NOLOCK) "
                    "WHERE ID_Tiempo >= 20251201"
                )
            ).fetchall():
                e_name = dim_est.get(int(ide), "Sin estado") if ide is not None else "Sin estado"
                cic_cnt[e_name] += 1
                m = dim_geo.get(int(idg), -1)
                if m > 0:
                    cic_mods[e_name].add(m)
            ind_ciclos = [
                {"estado": k, "observaciones": cic_cnt[k], "modulos": len(cic_mods[k])}
                for k in sorted(cic_cnt, key=_bio_rank)
            ]

            # 5e. Crecimiento de Brotes (reciente)
            br_acc: dict[tuple[str, str], list] = defaultdict(lambda: [0, 0.0])
            for ev_txt, tt, cant in conn.execute(
                text(
                    "SELECT Estado_Vegetativo, Tipo_Tallo, Cantidad FROM Silver.Fact_Tasa_Crecimiento_Brotes WITH (NOLOCK) "
                    "WHERE ID_Tiempo >= 20260601"
                )
            ).fetchall():
                tt_clean = "Tallo verde" if str(tt or "").strip() == "T. Verde" else str(tt or "General").strip()
                k = (str(ev_txt or "Sin clasificar").strip(), tt_clean)
                br_acc[k][0] += 1
                br_acc[k][1] += float(cant or 0.0)
            ind_brotes = [
                {
                    "piso": piso,
                    "tipo_tallo": tt,
                    "plantas_evaluadas": a[0],
                    "promedio_brotes": round(a[1] / a[0], 1),
                    "total_brotes": int(a[1]),
                }
                for (piso, tt), a in sorted(br_acc.items(), key=lambda kv: kv[1][0], reverse=True)[:10]
            ]

            # 5f. Ciclo de Poda
            pd_acc: dict[tuple[int, str], list] = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0, 0.0])
            for idg, idv, tal, lon, dia, ram, alt in conn.execute(
                text(
                    "SELECT ID_Geografia, ID_Variedad, Tallos_Planta, Longitud_Tallo, "
                    "Diametro_Tallo, Ramilla_Planta, Altura_Poda FROM Silver.Fact_Ciclo_Poda WITH (NOLOCK)"
                )
            ).fetchall():
                m = dim_geo.get(int(idg), -1)
                if m <= 0:
                    continue
                v = dim_var.get(int(idv), "Sin variedad") if idv is not None else "Sin variedad"
                a = pd_acc[(m, v)]
                a[0] += 1
                a[1] += float(tal or 0.0)
                a[2] += float(lon or 0.0)
                a[3] += float(dia or 0.0)
                a[4] += float(ram or 0.0)
                a[5] += float(alt or 0.0)
            ind_poda = [
                {
                    "modulo": m,
                    "variedad": v,
                    "plantas_evaluadas": a[0],
                    "tallos_planta": round(a[1] / a[0], 1),
                    "longitud_cm": round(a[2] / a[0], 1),
                    "diametro_mm": round(a[3] / a[0], 2),
                    "ramillas_planta": round(a[4] / a[0], 2),
                    "altura_cm": round(a[5] / a[0], 1),
                }
                for (m, v), a in sorted(pd_acc.items())
            ]

            # 6. Matriz de preparación Six-Week por módulo activo
            modulos_orden = sorted(
                set(censo_plantas) | set(mod_totales["conteo"]) | set(mod_totales["pesos"])
            )
            preparacion = []
            for m in modulos_orden:
                pm = peso_mod_acc.get(m)
                vars_list = sorted(censo_vars.get(m, set()))
                preparacion.append(
                    {
                        "modulo": m,
                        "variedades": vars_list,
                        "plantas_censo": censo_plantas.get(m, 0),
                        "tiene_conteo": mod_totales["conteo"].get(m, 0) > 0,
                        "ultima_conteo": _fmt_idt(mod_ultimos["conteo"].get(m)),
                        "tiene_pesos": mod_totales["pesos"].get(m, 0) > 0,
                        "peso_promedio_g": round(pm[0] / pm[1], 2) if pm and pm[1] else None,
                        "ultima_pesos": _fmt_idt(mod_ultimos["pesos"].get(m)),
                        "tiene_peladas": mod_totales["peladas"].get(m, 0) > 0,
                        "ultima_peladas": _fmt_idt(mod_ultimos["peladas"].get(m)),
                        "cosecha_toneladas": round(cosecha_kg.get(m, 0.0) / 1000.0, 1),
                        "ultima_cosecha": _fmt_idt(cosecha_ult.get(m)),
                    }
                )

            snapshot = {
                "actualizado_en": datetime.now(timezone.utc).isoformat(),
                "total_modulos_censo": len(modulos_orden),
                "modulos_orden": modulos_orden,
                "evaluaciones": evaluaciones_resumen,
                "preparacion": preparacion,
                "detalles_base": detalles_base,
                "indicadores": {
                    "pesos": {
                        "series": series_pesos,
                        "referencia_excel": _cargar_referencia_peso_baya_excel(),
                    },
                    "conteo": {
                        "estados": ind_conteo_estados,
                        "lotes": ind_conteo_lotes,
                    },
                    "peladas": {"lotes": ind_peladas},
                    "ciclos": {"estados": ind_ciclos},
                    "brotes": {"pisos": ind_brotes},
                    "poda": {"lotes": ind_poda},
                },
            }
            log.info(
                "Snapshot operativo de evaluaciones construido en %.2fs (%d módulos)",
                time.perf_counter() - t0,
                len(modulos_orden),
            )
            return snapshot
    except SQLAlchemyError as exc:
        log.exception("Error SQL consultando evaluaciones operativas: %s", exc)
        raise ErrorBaseDatos() from exc


def _obtener_snapshot(refrescar: bool = False) -> dict[str, Any]:
    global _CACHE_SNAPSHOT, _CACHE_TS
    # Singleflight lock: evita Cache Stampede si varios hilos/usuarios vencen TTL o refrescan a la vez
    with _LOCK:
        ahora = time.monotonic()
        if not refrescar and _CACHE_SNAPSHOT is not None and (ahora - _CACHE_TS) < _CACHE_TTL_SEG:
            return _CACHE_SNAPSHOT
        snap = _construir_snapshot()
        _CACHE_SNAPSHOT = snap
        _CACHE_TS = time.monotonic()
        return snap


def obtener_resumen_evaluaciones(refrescar: bool = False) -> dict[str, Any]:
    snap = _obtener_snapshot(refrescar=refrescar)
    return {
        "actualizado_en": snap["actualizado_en"],
        "total_modulos_censo": snap["total_modulos_censo"],
        "evaluaciones": snap["evaluaciones"],
        "preparacion": snap["preparacion"],
    }


def _indicador_destacado(clave: str, snap: dict[str, Any]) -> dict[str, str]:
    ind = snap["indicadores"]
    if clave == "pesos":
        vals = [p["peso_promedio_g"] for p in snap["preparacion"] if p["peso_promedio_g"] is not None]
        if vals:
            avg = sum(vals) / len(vals)
            return {
                "etiqueta": "Peso promedio de campaña",
                "valor": f"{avg:.2f} g",
                "detalle": f"Rango: {min(vals):.2f} g a {max(vals):.2f} g entre módulos",
            }
        return {"etiqueta": "Peso promedio de campaña", "valor": "—", "detalle": "Sin muestras"}

    if clave == "conteo":
        estados = ind["conteo"]["estados"]
        if estados:
            top = max(estados, key=lambda x: x["promedio_por_punto"])
            return {
                "etiqueta": "Estado predominante (2026)",
                "valor": top["estado"],
                "detalle": f"{top['promedio_por_punto']:.1f} órganos promedio por punto",
            }
        return {"etiqueta": "Estado predominante", "valor": "—", "detalle": "Sin conteos recientes"}

    if clave == "peladas":
        lotes = ind["peladas"]["lotes"]
        if lotes:
            avg = sum(x["promedio_remanente"] for x in lotes) / len(lotes)
            return {
                "etiqueta": "Remanente promedio",
                "valor": f"{avg:.1f} frutos",
                "detalle": "Promedio por punto evaluado en campo",
            }
        return {"etiqueta": "Remanente promedio", "valor": "—", "detalle": "Sin evaluaciones"}

    if clave == "ciclos":
        estados = ind["ciclos"]["estados"]
        if estados:
            top = max(estados, key=lambda x: x["observaciones"])
            return {
                "etiqueta": "Estado más observado",
                "valor": top["estado"],
                "detalle": f"{top['observaciones']:,} observaciones en {top['modulos']} módulos",
            }
        return {"etiqueta": "Estado más observado", "valor": "—", "detalle": "Sin observaciones"}

    if clave == "brotes":
        pisos = ind["brotes"]["pisos"]
        if pisos:
            top = max(pisos, key=lambda x: x["promedio_brotes"])
            return {
                "etiqueta": "Mayor densidad de brotes",
                "valor": top["piso"],
                "detalle": f"{top['promedio_brotes']:.1f} brotes promedio ({top['tipo_tallo'].lower()})",
            }
        return {"etiqueta": "Mayor densidad de brotes", "valor": "—", "detalle": "Sin brotes recientes"}

    lotes_poda = ind["poda"]["lotes"]
    if lotes_poda:
        avg_t = sum(x["tallos_planta"] for x in lotes_poda) / len(lotes_poda)
        avg_h = sum(x["altura_cm"] for x in lotes_poda) / len(lotes_poda)
        return {
            "etiqueta": "Promedio de tallos por planta",
            "valor": f"{avg_t:.1f} tallos",
            "detalle": f"Altura media de poda: {avg_h:.1f} cm",
        }
    return {"etiqueta": "Promedio de tallos por planta", "valor": "—", "detalle": "Sin evaluaciones"}


def obtener_detalle_evaluacion(
    clave: str,
    dias: int = 14,
    modulo: Optional[int] = None,
    refrescar: bool = False,
) -> dict[str, Any]:
    snap = _obtener_snapshot(refrescar=refrescar)
    if clave not in snap["detalles_base"]:
        raise ValueError(f"Evaluación desconocida: '{clave}'")

    base = snap["detalles_base"][clave]
    meta = base["meta"]
    celdas_21 = base["celdas_21"]
    cobertura_mod = base["cobertura_mod"]
    modulos_orden = snap["modulos_orden"]

    dias_seguro = max(1, min(21, int(dias)))
    fechas_todas = sorted({c["fecha"] for c in celdas_21})
    fechas_ventana = fechas_todas[-dias_seguro:]
    fechas_set = set(fechas_ventana)

    celdas_filtradas = [
        c
        for c in celdas_21
        if c["fecha"] in fechas_set and (modulo is None or c["modulo"] == modulo)
    ]

    modulos_activos_ventana = sorted({c["modulo"] for c in celdas_21 if c["fecha"] in fechas_set})
    volumen_ventana = sum(c["cantidad"] for c in celdas_21 if c["fecha"] in fechas_set)
    modulos_sin_eval = [m for m in modulos_orden if m not in cobertura_mod]

    prep_por_mod = {p["modulo"]: p for p in snap["preparacion"]}
    filas_cobertura = []
    for m in modulos_orden:
        if modulo is not None and m != modulo:
            continue
        cov = cobertura_mod.get(m)
        prep = prep_por_mod.get(m, {})
        en_ventana = m in modulos_activos_ventana
        estado = "activo" if en_ventana else ("sin_visita_reciente" if cov else "sin_evaluacion")
        filas_cobertura.append(
            {
                "modulo": m,
                "variedades": prep.get("variedades", []),
                "ultima_semana": cov["ultima_semana"] if cov else None,
                "ultima_fecha": cov["ultima_fecha"] if cov else None,
                "total_campana": cov["total_campana"] if cov else 0,
                "estado": estado,
            }
        )

    # Filtrado por módulo sobre indicadores específicos cuando aplica
    ind_raw = snap["indicadores"][clave]
    if modulo is None:
        indicadores = ind_raw
    elif clave == "pesos":
        indicadores = {
            "series": [s for s in ind_raw["series"] if s["modulo"] == modulo],
            "referencia_excel": [
                r
                for r in ind_raw["referencia_excel"]
                if r["modulo"] == str(modulo) or r["modulo"].startswith(f"{modulo}.")
            ],
        }
    elif clave == "conteo":
        indicadores = {
            "estados": ind_raw["estados"],
            "lotes": [x for x in ind_raw["lotes"] if x["modulo"] == modulo],
        }
    elif clave in ("peladas", "poda"):
        indicadores = {"lotes": [x for x in ind_raw["lotes"] if x["modulo"] == modulo]}
    else:
        indicadores = ind_raw

    return {
        "actualizado_en": snap["actualizado_en"],
        "evaluacion": meta,
        "total_modulos_censo": snap["total_modulos_censo"],
        "modulos_sin_evaluacion": modulos_sin_eval,
        "dias_ventana": len(fechas_ventana),
        "modulos_activos_ventana": len(modulos_activos_ventana),
        "volumen_ventana": volumen_ventana,
        "fechas_calendario": fechas_ventana,
        "celdas_calendario": celdas_filtradas,
        "cobertura_modulos": filas_cobertura,
        "indicador_destacado": _indicador_destacado(clave, snap),
        "indicadores": indicadores,
    }
