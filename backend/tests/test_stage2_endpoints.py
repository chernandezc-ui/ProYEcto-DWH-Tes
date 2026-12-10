"""Pruebas HTTP de los endpoints Etapa 2 (registro OpenAPI, seguridad y contratos)."""

from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from nucleo.auth import UsuarioActual, obtener_usuario_actual


@pytest.fixture
def app_admin(monkeypatch):
    from main import aplicacion

    usuario = UsuarioActual("admin.test", "admin", "Admin Test")

    async def _usr():
        return usuario

    monkeypatch.setitem(aplicacion.dependency_overrides, obtener_usuario_actual, _usr)
    return aplicacion, usuario


def test_openapi_expone_todas_las_rutas_etapa2():
    from main import aplicacion

    paths = aplicacion.openapi()["paths"]
    esperadas = {
        "/api/v1/etl/programaciones": {"get", "post"},
        "/api/v1/etl/programaciones/{id_programacion}": {"patch", "delete"},
        "/api/v1/etl/programaciones/{id_programacion}/ejecutar": {"post"},
        "/api/v1/cuarentena/resolver-lote": {"post"},
        "/api/v1/cuarentena/rechazar-lote": {"post"},
        "/api/v1/auditoria/frescura": {"get"},
        "/api/v1/auditoria/accesos": {"get"},
        "/api/v1/catalogos/geografia": {"get", "post"},
        "/api/v1/catalogos/geografia/{id_geografia}": {"patch"},
        "/api/v1/catalogos/geografia/{id_geografia}/vigencia": {"patch"},
        "/api/v1/catalogos/variedades": {"get", "post"},
        "/api/v1/catalogos/variedades/{nombre}": {"patch"},
        "/api/v1/catalogos/variedades/{nombre}/estado": {"patch"},
        "/api/v1/catalogos/campanas": {"get", "post"},
        "/api/v1/catalogos/campanas/{id_campana}": {"patch"},
        "/api/v1/catalogos/campanas/{id_campana}/activar": {"patch"},
        "/api/v1/catalogos/campanas/{id_campana}/cerrar": {"patch"},
        "/api/v1/catalogos/personal": {"get", "post"},
        "/api/v1/catalogos/personal/{dni}": {"patch"},
        "/api/v1/catalogos/personal/{dni}/desactivar": {"patch"},
        "/api/v1/catalogos/personal/{dni}/reactivar": {"patch"},
        "/api/v1/catalogos/personal/{dni}/incidencias": {"get"},
        "/api/v1/config/reglas": {"get", "post"},
        "/api/v1/config/reglas/{clave}": {"patch"},
        "/auth/usuarios/{nombre_usuario}": {"patch"},
        "/auth/usuarios/{nombre_usuario}/reset-clave": {"post"},
        "/api/v1/ingesta/excel/archivos": {"get", "delete"},
        "/api/v1/ingesta/excel/subir": {"post"},
    }
    for ruta, metodos in esperadas.items():
        assert ruta in paths, f"Falta ruta {ruta}"
        assert metodos <= set(paths[ruta]), f"Faltan métodos {metodos} en {ruta}: {set(paths[ruta])}"


@pytest.mark.asyncio
async def test_cuarentena_filtros_contexto_lote_y_rbac(app_admin, monkeypatch):
    import api.rutas_cuarentena as rutas_c
    import servicios.servicio_cuarentena as srv_c

    app, usuario = app_admin
    listar_mock = AsyncMock(return_value={
        "total": 1, "pagina": 1, "tamano": 1,
        "datos": [{
            "tabla_origen": "Bronce.Conteo_Fruta",
            "id_registro": "42",
            "columna_origen": "Variedad",
            "valor_raw": "BILOX",
            "nombre_archivo": None,
            "fecha_ingreso": "2026-12-10 10:00:00",
            "estado": "PENDIENTE",
            "motivo": "Homologación fallida",
            "valor_corregido": None,
            "id_registro_origen": 99,
            "contexto": {"tipo_error": "HOMOLOGACION", "fila_bronce": {"ID": 99}},
        }],
    })
    monkeypatch.setattr(rutas_c, "listar_cuarentena", listar_mock)
    monkeypatch.setattr(rutas_c, "registrar_accion", AsyncMock())
    monkeypatch.setattr(srv_c.repo, "marcar_resuelto", Mock(return_value=1))
    monkeypatch.setattr(srv_c.repo_auditoria, "insertar_decision_mdm", Mock())
    monkeypatch.setattr(srv_c.cache, "limpiar_por_prefijo", Mock())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as cli:
        r = await cli.get("/api/v1/cuarentena?id_registro=42&incluir_contexto=true&q=BILOX")
        assert r.status_code == 200
        assert r.json()["datos"][0]["contexto"]["tipo_error"] == "HOMOLOGACION"
        assert listar_mock.call_args.kwargs["id_registro"] == "42"
        assert listar_mock.call_args.kwargs["incluir_contexto"] is True

        lote = await cli.post("/api/v1/cuarentena/resolver-lote", json={
            "registros": [{"tabla_origen": "Bronce.Conteo_Fruta", "id_registro": "42"}],
            "valor_canonico": "Biloxi",
        })
        assert lote.status_code == 200
        assert lote.json()["procesados"] == 1

        usuario.rol = "viewer"
        forb = await cli.post("/api/v1/cuarentena/resolver-lote", json={
            "registros": [{"tabla_origen": "Bronce.Conteo_Fruta", "id_registro": "42"}],
            "valor_canonico": "Biloxi",
        })
        assert forb.status_code == 403


@pytest.mark.asyncio
async def test_ingesta_excel_seguridad_y_ciclo_subir_listar_eliminar(app_admin, monkeypatch, tmp_path):
    import api.rutas_ingesta as rutas_i

    app, _ = app_admin
    monkeypatch.setattr(rutas_i, "_ETL_DATA_DIR", tmp_path)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as cli:
        # Rechaza path traversal y archivos temporales
        bad = await cli.post(
            "/api/v1/ingesta/excel/subir",
            files={"archivo": ("~$temp.xlsx", b"PK\x03\x04", "application/octet-stream")},
            data={"carpeta_destino": "conteo_fruta"},
        )
        assert bad.status_code == 400

        bad_dir = await cli.post(
            "/api/v1/ingesta/excel/subir",
            files={"archivo": ("ok.xlsx", b"PK\x03\x04", "application/octet-stream")},
            data={"carpeta_destino": "../secrets"},
        )
        assert bad_dir.status_code == 400

        ok = await cli.post(
            "/api/v1/ingesta/excel/subir",
            files={"archivo": ("conteo_s48.xlsx", b"PK\x03\x04test", "application/octet-stream")},
            data={"carpeta_destino": "conteo_fruta", "sobreescribir": "false"},
        )
        assert ok.status_code == 200
        assert ok.json()["carpeta"] == "conteo_fruta"

        dup = await cli.post(
            "/api/v1/ingesta/excel/subir",
            files={"archivo": ("conteo_s48.xlsx", b"PK\x03\x04test", "application/octet-stream")},
            data={"carpeta_destino": "conteo_fruta", "sobreescribir": "false"},
        )
        assert dup.status_code == 409

        lista = await cli.get("/api/v1/ingesta/excel/archivos?estado=entrada")
        assert lista.status_code == 200
        assert any(a["nombre"] == "conteo_s48.xlsx" for a in lista.json()["archivos"])

        borrado = await cli.delete("/api/v1/ingesta/excel/archivos?carpeta=conteo_fruta&nombre=conteo_s48.xlsx")
        assert borrado.status_code == 200


@pytest.mark.asyncio
async def test_auditoria_y_auth_admin_rbac(app_admin, monkeypatch):
    import repositorios.repo_log_acceso as repo_acc
    import repositorios.repo_usuarios as repo_usr

    app, usuario = app_admin
    monkeypatch.setattr(repo_acc, "listar_accesos", Mock(return_value={"items": [], "total": 0, "pagina": 1, "tamano": 50}))
    monkeypatch.setattr(repo_acc, "obtener_frescura_tablas", Mock(return_value=[{"tabla": "Silver.Fact_Cosecha_SAP", "ultima_carga": "2026-12-10T10:00:00", "filas": 100, "estado": "OK", "atraso_horas": 1.0}]))
    monkeypatch.setattr(repo_usr, "resetear_hash_clave", Mock())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as cli:
        assert (await cli.get("/api/v1/auditoria/accesos")).status_code == 200
        f = await cli.get("/api/v1/auditoria/frescura")
        assert f.status_code == 200
        assert f.json()["tablas"][0]["estado"] == "OK"

        r_ok = await cli.post("/auth/usuarios/ana/reset-clave", json={"nueva_clave": "ClaveSegura123"})
        assert r_ok.status_code == 200

        usuario.rol = "viewer"
        r_forb = await cli.post("/auth/usuarios/ana/reset-clave", json={"nueva_clave": "ClaveSegura123"})
        assert r_forb.status_code == 403
