"""Numeración paraguaya de presentación del plan de cuentas (cuenta.codigo_py)."""
import pytest

from contabilidad import cuentas
from contabilidad.cuentas import ErrorCuenta
from contabilidad.plan_base import CODIGO_PY, PLAN_BASE

_RUBRO = {"ACTIVO": "1", "PASIVO": "2", "PATRIMONIO": "3", "INGRESO": "4", "GASTO": "5"}


def test_mapeo_cubre_todo_el_plan_base_sin_repetir_y_en_su_rubro():
    assert {c for c, *_ in PLAN_BASE} == set(CODIGO_PY)
    assert len(set(CODIGO_PY.values())) == len(CODIGO_PY)
    for cod, _n, nat, _p in PLAN_BASE:
        assert CODIGO_PY[cod].split(".")[0] == _RUBRO[nat], cod


def test_plan_sembrado_tiene_codigo_py(con):
    c = cuentas.obtener(con, "5720")
    assert c["codigo_py"] == "1.1.1.02"
    orden = [r["codigo_py"] for r in cuentas.listar(con) if r["codigo_py"]]
    assert orden == sorted(orden)
    assert cuentas.listar(con)[0]["codigo_py"].startswith("1")


def test_cuenta_nueva_y_cambio_de_codigo_py(con):
    cuentas.crear(con, "6299", "Seguros", "GASTO", "62", codigo_py="5.2.10")
    assert cuentas.obtener(con, "6299")["codigo_py"] == "5.2.10"
    with pytest.raises(ErrorCuenta):            # repetido
        cuentas.crear(con, "6298", "Otro", "GASTO", "62", codigo_py="5.2.10")
    with pytest.raises(ErrorCuenta):            # rubro equivocado
        cuentas.crear(con, "6297", "Otro", "GASTO", "62", codigo_py="1.9.01")
    with pytest.raises(ErrorCuenta):            # formato
        cuentas.cambiar_codigo_py(con, "6299", "5.2.a")
    cuentas.cambiar_codigo_py(con, "6299", "5.2.99")
    assert cuentas.obtener(con, "6299")["codigo_py"] == "5.2.99"
    cuentas.cambiar_codigo_py(con, "6299", None)        # vuelve al código interno
    assert cuentas.obtener(con, "6299")["codigo_py"] is None


@pytest.fixture
def api(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import empresas, seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    slug = empresas.crear(control, "Empresa A")["slug"]
    control.commit()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "admin",
                                            "clave": "clave-larga-123"}).json()["token"]
        cli.h = {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
        yield cli


def test_api_lista_y_cambia_codigo_py(api):
    cs = api.get("/cuentas", headers=api.h).json()
    assert {c["codigo"]: c["codigo_py"] for c in cs}["5700"] == "1.1.1.01"
    r = api.put("/cuentas/7690/codigo-py", json={"codigo_py": "4.2.09"}, headers=api.h)
    assert r.status_code == 200 and r.json()["codigo_py"] == "4.2.09"
    assert api.put("/cuentas/7690/codigo-py", json={"codigo_py": "5.9"}, headers=api.h).status_code == 400


def test_base_existente_se_completa_al_iniciar(con):
    from contabilidad import db as _db
    con.execute("UPDATE cuenta SET codigo_py = NULL")
    con.execute("UPDATE cuenta SET codigo_py = '1.1.1.09' WHERE codigo = '5700'")   # cambio del usuario
    con.commit()
    _db.inicializar(con, forzar=True)
    assert cuentas.obtener(con, "5720")["codigo_py"] == "1.1.1.02"
    assert cuentas.obtener(con, "5700")["codigo_py"] == "1.1.1.09"     # no se pisa
