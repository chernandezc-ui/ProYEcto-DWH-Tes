"""Contratos HTTP reales de proyecciones con identidad y repositorios sintéticos."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pandas as pd
import pytest

from dominio.proyecciones import ErrorValidacionProyeccion
from nucleo.auth import UsuarioActual, obtener_usuario_actual
from nucleo.excepciones import ErrorBaseDatos
from servicios import servicio_proyecciones as servicio


BASE = "/api/v1/proyecciones"
SQL_PRIVADO = "SELECT SQL_SINTETICO_PRIVADO FROM tabla_interna"


@pytest.fixture
def api_proyecciones(monkeypatch):
    # Usar la aplicación y sus handlers reales sin ejecutar su lifespan SQL.
    from main import aplicacion

    usuario = UsuarioActual("pruebas-proyeccion", "analista_mdm", "Pruebas locales")

    async def usuario_sintetico():
        return usuario

    monkeypatch.setitem(aplicacion.dependency_overrides, obtener_usuario_actual, usuario_sintetico)
    return aplicacion, usuario


@pytest.fixture
def repositorio_http(monkeypatch):
    conteo = pd.DataFrame([{
        "id_geografia": 101, "id_variedad": 5, "id_fundo": 1,
        "fundo": "A", "modulo": 1, "turno": 2, "valvula": 3,
        "variedad": "V", "condicion": "C", "certificacion": "X",
        "puntos": 1, "id_estado": 9, "total_organos": 10,
    }])
    plantas = pd.DataFrame([{
        "id_geografia": 101, "plantas_sampleadas": 100, "pct_productivas_s1": 1.,
    }])
    pesos = pd.DataFrame([{
        "id_fundo": 1, "modulo": 1, "variedad": "V", "semana_iso": 2,
        "peso_baya_kg": .002,
    }])
    mocks = SimpleNamespace(
        extraer=Mock(return_value=(conteo, plantas, pesos)),
        guardar=Mock(side_effect=lambda detalle, *_: {
            "insertados": len(detalle), "saltados": 0, "errores": [],
        }),
        leer_matriz=Mock(return_value={"cosechable": {"1": 1.}}),
        guardar_matriz=Mock(return_value=True),
    )
    for nombre, doble in [
        ("extraer_datos_granulares", mocks.extraer),
        ("guardar_proyeccion", mocks.guardar),
        ("leer_param_json", mocks.leer_matriz),
        ("guardar_param_json", mocks.guardar_matriz),
    ]:
        monkeypatch.setattr(servicio.repo, nombre, doble)
    return mocks


async def _peticion(aplicacion, metodo, ruta, cuerpo=None):
    parametros = {"headers": {"X-Request-ID": "pruebas-proyecciones"}}
    if cuerpo is not None:
        # Incluye NaN/Infinity crudos para comprobar su rechazo antes del SQL.
        parametros["content"] = json.dumps(cuerpo)
        parametros["headers"]["Content-Type"] = "application/json"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=aplicacion, raise_app_exceptions=False),
        base_url="http://test",
    ) as cliente:
        return await cliente.request(metodo, BASE + ruta, **parametros)


def _error_seguro(respuesta, codigo):
    assert respuesta.status_code == codigo, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["success"] is False
    assert cuerpo["data"] is None
    assert isinstance(cuerpo["error"], str)
    assert cuerpo["metadata"]["codigo_http"] == codigo
    assert cuerpo["metadata"]["request_id"] == "pruebas-proyecciones"
    assert "timestamp" in cuerpo["metadata"]
    assert "SQL_SINTETICO_PRIVADO" not in respuesta.text
    assert "tabla_interna" not in respuesta.text


@pytest.mark.asyncio
@pytest.mark.parametrize("cuerpo", [
    {"id_tiempo": 20260229},
    {"id_tiempo": True},
    {"id_tiempo": 20260101, "margen_pesimista": True},
    {"id_tiempo": 20260101, "margen_optimista": float("inf")},
    {"id_tiempo": 20260101, "margen_pesimista": 1.2, "margen_optimista": 1.1},
    {"id_tiempo": 20260101, "matriz_inputs": {}},
    {"id_tiempo": 20260101, "matriz_inputs": {"cosechable": {"1": True}}},
    {"id_tiempo": 20260101, "matriz_inputs": {"cosechable": {"1": float("nan")}}},
    {"id_tiempo": 20260101, "matriz_inputs": {"cosechable": {"1": None, "2": .2}}},
])
async def test_ejecutar_http_422_antes_de_lecturas_y_escrituras(api_proyecciones, repositorio_http, cuerpo):
    respuesta = await _peticion(api_proyecciones[0], "POST", "/ejecutar", cuerpo)
    _error_seguro(respuesta, 422)
    repositorio_http.extraer.assert_not_called()
    repositorio_http.guardar.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("matriz", [
    {}, {"ajeno": {"1": 1.}}, {"cosechable": {"7": 0.}},
    {"cosechable": {"1": True}},
    {"cosechable": {"1": float("nan")}},
    {"cosechable": {"1": .6, "2": .5}},
    {"cosechable": {"1": None, "2": .2}},
])
async def test_matriz_http_422_antes_de_escribir(api_proyecciones, repositorio_http, matriz):
    respuesta = await _peticion(api_proyecciones[0], "POST", "/matriz", matriz)
    _error_seguro(respuesta, 422)
    repositorio_http.guardar_matriz.assert_not_called()
    repositorio_http.leer_matriz.assert_not_called()


@pytest.mark.asyncio
async def test_ejecutar_http_conserva_respuesta_filtros_y_guardado(api_proyecciones, repositorio_http):
    respuesta = await _peticion(api_proyecciones[0], "POST", "/ejecutar", {
        "id_tiempo": "20260101", "matriz_inputs": {"cosechable": {"1": 1.}},
        "margen_pesimista": .9, "margen_optimista": 1.1,
        "modulo": 1, "variedad": "V", "condicion": "C", "fundo": "A",
    })
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert set(cuerpo) == {"df_semanal", "df_detalle", "kpis"}
    assert len(cuerpo["df_semanal"]) == len(cuerpo["df_detalle"]) == 6
    assert cuerpo["df_semanal"][0] == {
        "semana": 1, "semana_label": "W1 (08/01)", "fecha_semana": "2026-01-08",
        "kg_proyectados": .2, "kg_pesimista": .18, "kg_optimista": .22,
        "kg_anterior": 0., "pct_variacion": 0., "tendencia": "Estable",
    }
    detalle = cuerpo["df_detalle"][0]
    assert (detalle["id_geografia"], detalle["id_variedad"], detalle["id_fundo"]) == (101, 5, 1)
    assert (detalle["fundo"], detalle["condicion"], detalle["certificacion"]) == ("A", "C", "X")
    assert cuerpo["kpis"]["total_base"] == .2
    assert cuerpo["kpis"]["total_plantas"] == 100
    repositorio_http.extraer.assert_called_once_with(20260101, 1, "V", "C", "A")
    repositorio_http.guardar.assert_called_once()
    assert len(repositorio_http.guardar.call_args.args[0]) == 6


@pytest.mark.asyncio
async def test_ejecutar_http_vacio_conserva_contrato_y_no_guarda(api_proyecciones, repositorio_http):
    repositorio_http.extraer.return_value = (pd.DataFrame(), pd.DataFrame(), pd.DataFrame())
    respuesta = await _peticion(api_proyecciones[0], "POST", "/ejecutar", {"id_tiempo": 20260101})
    assert respuesta.status_code == 200
    assert respuesta.json() == {"df_semanal": [], "df_detalle": [], "kpis": {}}
    repositorio_http.guardar.assert_not_called()


@pytest.mark.asyncio
async def test_matriz_http_guardado_exitoso_y_lectura_compatible(api_proyecciones, repositorio_http):
    lectura = await _peticion(api_proyecciones[0], "GET", "/matriz")
    assert lectura.status_code == 200
    assert lectura.json() == {"cosechable": {"1": 1.}}
    escritura = await _peticion(api_proyecciones[0], "POST", "/matriz", {"fase_2": {"1": .14, "2": .40}})
    assert escritura.status_code == 200
    assert escritura.json() == {"ok": True}
    normalizada = repositorio_http.guardar_matriz.call_args.args[1]
    assert normalizada["fase_2"][1] == .14
    assert normalizada["fase_2"][2] == .40
    assert all(type(semana) is int for semana in normalizada["fase_2"])


@pytest.mark.asyncio
@pytest.mark.parametrize("ruta,cuerpo", [
    ("/ejecutar", {"id_tiempo": 20260101}),
    ("/matriz", {"cosechable": {"1": 1.}}),
])
async def test_viewer_no_puede_escribir_ni_ejecutar(api_proyecciones, repositorio_http, ruta, cuerpo):
    aplicacion, usuario = api_proyecciones
    usuario.rol = "viewer"
    respuesta = await _peticion(aplicacion, "POST", ruta, cuerpo)
    _error_seguro(respuesta, 403)
    repositorio_http.extraer.assert_not_called()
    repositorio_http.guardar.assert_not_called()
    repositorio_http.guardar_matriz.assert_not_called()


@pytest.mark.asyncio
async def test_viewer_conserva_acceso_a_lectura_matriz(api_proyecciones, repositorio_http):
    aplicacion, usuario = api_proyecciones
    usuario.rol = "viewer"
    respuesta = await _peticion(aplicacion, "GET", "/matriz")
    assert respuesta.status_code == 200
    repositorio_http.leer_matriz.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("metodo,ruta,atributo,cuerpo", [
    ("POST", "/ejecutar", "extraer", {"id_tiempo": 20260101}),
    ("GET", "/matriz", "leer_matriz", None),
    ("POST", "/matriz", "guardar_matriz", {"cosechable": {"1": 1.}}),
])
async def test_http_preserva_503_de_repositorio(api_proyecciones, repositorio_http, metodo, ruta, atributo, cuerpo):
    getattr(repositorio_http, atributo).side_effect = ErrorBaseDatos()
    respuesta = await _peticion(api_proyecciones[0], metodo, ruta, cuerpo)
    _error_seguro(respuesta, 503)


@pytest.mark.asyncio
async def test_guardado_incompleto_http_503_sin_sql_crudo(api_proyecciones, repositorio_http):
    repositorio_http.guardar.side_effect = None
    repositorio_http.guardar.return_value = {"insertados": 5, "saltados": 0, "errores": [SQL_PRIVADO]}
    respuesta = await _peticion(api_proyecciones[0], "POST", "/ejecutar", {"id_tiempo": 20260101})
    _error_seguro(respuesta, 503)


@pytest.mark.asyncio
async def test_matriz_no_guardada_http_503(api_proyecciones, repositorio_http):
    repositorio_http.guardar_matriz.return_value = False
    respuesta = await _peticion(api_proyecciones[0], "POST", "/matriz", {"cosechable": {"1": 1.}})
    _error_seguro(respuesta, 503)


@pytest.mark.asyncio
@pytest.mark.parametrize("metodo,ruta,atributo,cuerpo", [
    ("POST", "/ejecutar", "extraer", {"id_tiempo": 20260101}),
    ("GET", "/matriz", "leer_matriz", None),
    ("POST", "/matriz", "guardar_matriz", {"cosechable": {"1": 1.}}),
])
async def test_http_error_imprevisto_no_expone_sql(api_proyecciones, repositorio_http, metodo, ruta, atributo, cuerpo):
    getattr(repositorio_http, atributo).side_effect = RuntimeError(SQL_PRIVADO)
    respuesta = await _peticion(api_proyecciones[0], metodo, ruta, cuerpo)
    _error_seguro(respuesta, 500)


@pytest.mark.asyncio
async def test_error_de_dominio_del_servicio_se_traduce_a_422(api_proyecciones, repositorio_http, monkeypatch):
    ejecutar = AsyncMock(side_effect=ErrorValidacionProyeccion("Parámetros inválidos."))
    monkeypatch.setattr(servicio, "ejecutar_proyeccion", ejecutar)
    respuesta = await _peticion(api_proyecciones[0], "POST", "/ejecutar", {"id_tiempo": 20260101})
    _error_seguro(respuesta, 422)
    repositorio_http.extraer.assert_not_called()
    repositorio_http.guardar.assert_not_called()


@pytest.mark.asyncio
async def test_constantes_http_get_y_put_con_validacion_y_rbac(api_proyecciones, repositorio_http):
    aplicacion, usuario = api_proyecciones
    repositorio_http.leer_matriz.return_value = None

    lectura = await _peticion(aplicacion, "GET", "/constantes")
    assert lectura.status_code == 200, lectura.text
    assert lectura.json()["plantas_por_punto"] == 10

    payload_ok = {
        "plantas_por_punto": 12,
        "decay_factor": {"1": 1.0, "2": 1.0, "3": 0.85, "4": 0.8, "5": 0.8, "6": 0.75},
        "delta_productivas": {"1": 0.0, "2": 0.02, "3": 0.0, "4": -0.02, "5": 0.01, "6": 0.01},
    }
    guardado = await _peticion(aplicacion, "PUT", "/constantes", payload_ok)
    assert guardado.status_code == 200, guardado.text
    assert guardado.json()["plantas_por_punto"] == 12
    repositorio_http.guardar_matriz.assert_called_once()

    invalido = await _peticion(aplicacion, "PUT", "/constantes", {**payload_ok, "plantas_por_punto": 0})
    _error_seguro(invalido, 422)

    usuario.rol = "viewer"
    prohibido = await _peticion(aplicacion, "PUT", "/constantes", payload_ok)
    _error_seguro(prohibido, 403)


@pytest.mark.asyncio
async def test_simular_http_no_persiste_y_aplica_comparativo_anterior(
    api_proyecciones, repositorio_http, monkeypatch,
):
    aplicacion, _ = api_proyecciones
    df_ant = pd.DataFrame([{"semana": 1, "kg_anterior": 0.1}])
    monkeypatch.setattr(servicio.repo, "extraer_proyeccion_anterior", Mock(return_value=df_ant))

    respuesta = await _peticion(aplicacion, "POST", "/simular", {
        "id_tiempo": 20260101,
        "margen_pesimista": 0.9,
        "margen_optimista": 1.1,
    })
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert len(cuerpo["df_semanal"]) == 6
    assert cuerpo["df_semanal"][0]["kg_proyectados"] == 0.2
    assert cuerpo["df_semanal"][0]["kg_anterior"] == 0.1
    assert cuerpo["df_semanal"][0]["pct_variacion"] == 100.0
    assert cuerpo["df_semanal"][0]["tendencia"] == "Alza"
    repositorio_http.guardar.assert_not_called()


@pytest.mark.asyncio
async def test_precision_http_agrega_semanas_permite_viewer_y_valida_fecha(
    api_proyecciones, monkeypatch,
):
    aplicacion, usuario = api_proyecciones
    usuario.rol = "viewer"
    df_raw = pd.DataFrame([
        {
            "id_tiempo_proy": 20260108, "fecha_semana": "2026-01-08",
            "id_geografia": 101, "id_variedad": 5, "fundo": "ACP NORTE",
            "modulo": 1, "turno": 2, "valvula": "01", "variedad": "Biloxi",
            "condicion": "Suelo - Orgánico",
            "kg_proyectados": 1000.0, "kg_pesimista": 950.0,
            "kg_optimista": 1050.0, "kg_real": 900.0,
            "fecha_cutoff": "2026-01-01", "version_modelo": "sixweek-manual-ui-v1",
        },
        {
            "id_tiempo_proy": 20260108, "fecha_semana": "2026-01-08",
            "id_geografia": 102, "id_variedad": 8, "fundo": "ACP NORTE",
            "modulo": 1, "turno": 2, "valvula": "02", "variedad": "Sekoya",
            "condicion": "Suelo - Orgánico",
            "kg_proyectados": 500.0, "kg_pesimista": 450.0,
            "kg_optimista": 550.0, "kg_real": 520.0,
            "fecha_cutoff": "2026-01-01", "version_modelo": "sixweek-manual-ui-v1",
        },
    ])
    extraer_prec = Mock(return_value=df_raw)
    monkeypatch.setattr(servicio.repo, "extraer_precision_proyeccion", extraer_prec)

    invalido = await _peticion(aplicacion, "GET", "/precision?id_tiempo=20260229")
    _error_seguro(invalido, 422)
    extraer_prec.assert_not_called()

    ok = await _peticion(aplicacion, "GET", "/precision?id_tiempo=20260101&fundo=ACP%20NORTE")
    assert ok.status_code == 200, ok.text
    cuerpo = ok.json()
    assert cuerpo["id_tiempo"] == 20260101
    assert len(cuerpo["semanas"]) == 1
    assert cuerpo["semanas"][0]["kg_proyectados"] == 1500.0
    assert cuerpo["semanas"][0]["kg_real"] == 1420.0
    assert len(cuerpo["unidades"]) == 2


@pytest.mark.asyncio
async def test_incidencias_datos_detecta_faltantes_y_sanitiza_errores_guardado(
    api_proyecciones, repositorio_http,
):
    aplicacion, usuario = api_proyecciones
    servicio._ERRORES_EJECUCION.clear()

    # Forzar un fallo de guardado con SQL privado y comprobar que /incidencias-datos no lo filtra
    repositorio_http.guardar.side_effect = None
    repositorio_http.guardar.return_value = {"insertados": 0, "saltados": 6, "errores": [SQL_PRIVADO]}
    fallo = await _peticion(aplicacion, "POST", "/ejecutar", {"id_tiempo": 20260101})
    _error_seguro(fallo, 503)

    # Unidad sin censo y sin pesos de variedad
    conteo = pd.DataFrame([{
        "id_geografia": 303, "id_variedad": 9, "id_fundo": 1,
        "fundo": "ACP", "modulo": 2, "turno": 1, "valvula": "07",
        "variedad": "Ventura", "condicion": "Suelo - Conv", "certificacion": "Conv",
        "puntos": 1, "id_estado": 9, "total_organos": 5,
    }])
    repositorio_http.extraer.return_value = (conteo, pd.DataFrame(), pd.DataFrame())

    usuario.rol = "viewer"
    inc = await _peticion(aplicacion, "GET", "/incidencias-datos?id_tiempo=20260101")
    assert inc.status_code == 200, inc.text
    cuerpo = inc.json()
    assert cuerpo["unidades_totales"] == 1
    assert cuerpo["unidades_cubiertas"] == 0
    tipos = {u["tipo"] for u in cuerpo["unidades_sin_cobertura"]}
    assert {"sin_censo", "sin_pesos"} <= tipos
    assert len(cuerpo["errores_ejecucion"]) == 1
    assert "SQL_SINTETICO_PRIVADO" not in inc.text


def test_guardar_param_json_usa_esquema_real_y_respeta_limite_500(monkeypatch):
    from dominio.proyecciones import MATRIZ_INPUTS_DEFAULT
    import repositorios.repo_proyecciones as repo_real

    captura = {}
    monkeypatch.setattr(
        repo_real,
        "_ejecutar_comando",
        lambda sql, params=None: captura.update({"sql": sql, "params": params}),
    )

    assert repo_real.guardar_param_json("PROY_SIXWEEK_MATRIZ_INPUTS", MATRIZ_INPUTS_DEFAULT, "desc") is True
    assert "Modulo" not in captura["sql"]
    assert "Tipo_Dato" not in captura["sql"]
    assert "Modificado_Por" in captura["sql"]
    assert len(captura["params"]["valor"]) <= 500

    captura.clear()
    gigante = {f"k{i}": "x" * 60 for i in range(12)}
    assert repo_real.guardar_param_json("GIGANTE", gigante, "desc") is False
    assert captura == {}
