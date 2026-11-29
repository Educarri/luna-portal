from app.core.templates import templates


def test_filtro_enmascarar():
    f = templates.env.filters["enmascarar"]
    assert f("30123456") == "***3456"
    assert f("1234567") == "***4567"
    assert f("123") == "***123"
    assert f(None) == "***"


def test_filtro_fecha_iso():
    f = templates.env.filters["fecha_iso"]
    assert f("1985-06-15") == "15/06/1985"
    assert f("no-es-fecha-valida-x") == "no-es-fecha-valida-x"
