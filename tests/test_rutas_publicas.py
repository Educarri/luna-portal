def test_inicio(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Simulá tu adelanto" in r.text
    assert "Luna nunca te pide pagos por adelantado" in r.text


def test_simular_ok(client, tarifas):
    r = client.get("/simular", params={"efectivo": "100.000", "cuotas": "6"})
    assert r.status_code == 200
    assert "$125.509" in r.text
    assert "$100.000" in r.text
    assert "6.682,10" in r.text


def test_simular_sin_tarifas(client):
    r = client.get("/simular", params={"efectivo": "100000", "cuotas": "6"})
    assert "no hay tarifas" in r.text


def test_simular_monto_invalido(client, tarifas):
    r = client.get("/simular", params={"efectivo": "abc", "cuotas": "6"})
    assert r.status_code == 200
    assert 'role="alert"' in r.text


def test_simular_cuotas_invalidas(client, tarifas):
    for cuotas in ("2", "x", "", "999"):
        r = client.get("/simular", params={"efectivo": "100000", "cuotas": cuotas})
        assert 'role="alert"' in r.text


def test_simular_escapa_html(client, tarifas):
    r = client.get("/simular", params={"efectivo": "<script>", "cuotas": "6"})
    assert "<script>" not in r.text


def test_parametro_demasiado_largo(client):
    r = client.get("/simular", params={"efectivo": "1" * 50, "cuotas": "6"})
    assert r.status_code == 422


def test_headers_de_seguridad(client):
    r = client.get("/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"


def test_salud(client):
    assert client.get("/salud").json() == {"ok": True}
