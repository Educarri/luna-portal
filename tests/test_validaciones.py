from datetime import date

import pytest

from app.services.validaciones import (
    cbu_valido,
    cuil_coincide_con_dni,
    cuil_valido,
    dni_desde_cuil,
    edad,
    normalizar_dni,
    normalizar_telefono,
    validar_formulario,
)

HOY = date(2026, 11, 27)

FORM_OK = {
    "nombre": "Ana María", "apellido": "Pérez", "dni": "30.123.456", "cuil": "27-30123456-8",
    "fecha_nacimiento": "1984-03-10", "telefono": "11 2345-6789", "localidad": "La Plata, Buenos Aires",
    "cbu": "2850590940090418135201", "tarjeta_marca": "visa", "tarjeta_ultimos4": "1234",
    "declaracion_titular": "si", "acepta_terminos": "si",
}


@pytest.mark.parametrize("cuil,ok", [
    ("20123456786", True), ("27301234568", True), ("20301234563", True),
    ("20123456787", False),          # dígito verificador incorrecto
    ("30123456786", False),          # prefijo de empresa
    ("2012345678", False), ("abc", False), ("", False),
])
def test_cuil(cuil, ok):
    assert cuil_valido(cuil) is ok


def test_cuil_coincide_con_dni():
    assert cuil_coincide_con_dni("20123456786", "12345678")
    assert cuil_coincide_con_dni("27071234561", "7123456")   # DNI de 7 dígitos
    assert cuil_coincide_con_dni("27071234561", "07123456")  # la comparación es numérica
    assert not cuil_coincide_con_dni("20123456786", "12345679")


def test_dni_desde_cuil_es_canonico():
    assert dni_desde_cuil("27071234561") == "7123456"
    assert dni_desde_cuil("20123456786") == "12345678"


@pytest.mark.parametrize("cbu,ok", [
    ("2850590940090418135201", True),
    ("2850590940090418135202", False),  # verificador del bloque 2
    ("2850591940090418135201", False),  # verificador del bloque 1
    ("285059094009041813520", False),   # 21 dígitos
    ("", False),
])
def test_cbu(cbu, ok):
    assert cbu_valido(cbu) is ok


@pytest.mark.parametrize("texto,esperado", [
    ("30123456", "30123456"), ("30.123.456", "30123456"), ("7123456", "7123456"),
    ("01234567", "1234567"), ("1.234.567", "1234567"),  # sin ceros a la izquierda
    ("123", "123"),                                     # LE/LC antiguas: sin largo mínimo
    ("030.123.456", "30123456"),
    ("123456789", None), ("abc", None), ("00000000", None), ("", None), ("1-2", None),
])
def test_dni(texto, esperado):
    assert normalizar_dni(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("11 2345-6789", "+5491123456789"),
    ("+54 9 11 2345 6789", "+5491123456789"),
    ("+54 11 2345 6789", "+5491123456789"),
    ("011 15 2345-6789", "+5491123456789"),
    ("0221 15 456 7890", "+5492214567890"),
    ("(0351) 456-7890", "+5493514567890"),
    ("123", None), ("", None), ("11 2345", None),
])
def test_telefono(texto, esperado):
    assert normalizar_telefono(texto) == esperado


def test_edad():
    assert edad(date(2008, 11, 27), HOY) == 18
    assert edad(date(2008, 11, 28), HOY) == 17


def test_formulario_ok():
    datos, errores = validar_formulario(FORM_OK, HOY)
    assert errores == {}
    assert datos.dni == "30123456" and datos.cuil == "27301234568"
    assert datos.telefono == "+5491123456789" and datos.nombre == "Ana María"


@pytest.mark.parametrize("campo,valor", [
    ("nombre", ""), ("nombre", "<script>"), ("apellido", "x" * 81),
    ("dni", "123456789"), ("dni", "abc"), ("dni", "0"), ("cuil", "20123456786"),  # CUIL válido pero de otro DNI
    ("cuil", "27301234569"), ("fecha_nacimiento", "2010-01-01"), ("fecha_nacimiento", "1900-01-01"),
    ("fecha_nacimiento", "no-es-fecha"), ("telefono", "123"), ("localidad", "x"),
    ("cbu", "123"), ("tarjeta_marca", "diners"), ("tarjeta_ultimos4", "12345"), ("tarjeta_ultimos4", "abcd"),
    ("declaracion_titular", ""), ("acepta_terminos", ""),
])
def test_formulario_errores(campo, valor):
    datos, errores = validar_formulario({**FORM_OK, campo: valor}, HOY)
    assert datos is None and campo in errores


# ── F1: el DNI que se guarda sale del CUIL ────────────────────────────────
def test_dni_con_cero_adelante_es_el_mismo_dni():
    """Antes "01234567" y "1234567" daban HMAC distintos y se salteaban la unicidad y las alertas."""
    base = {**FORM_OK, "cuil": "20012345675"}
    con_cero, _ = validar_formulario({**base, "dni": "01234567"}, HOY)
    sin_cero, _ = validar_formulario({**base, "dni": "1.234.567"}, HOY)
    assert con_cero.dni == sin_cero.dni == "1234567"


def test_dni_guardado_sale_del_cuil():
    datos, errores = validar_formulario({**FORM_OK, "dni": "030.123.456"}, HOY)
    assert errores == {} and datos.dni == "30123456"


def test_cuil_de_dni_cero_no_es_valido():
    datos, errores = validar_formulario({**FORM_OK, "dni": "1", "cuil": "20000000001"}, HOY)
    assert datos is None and "cuil" in errores


# ── R1: solo dígitos ASCII (un dígito Unicode daría otro índice ciego para el mismo número) ──
def ancho_completo(digitos: str) -> str:
    return "".join(chr(0xFF10 + int(d)) for d in digitos)


def arabigo_indico(digitos: str) -> str:
    return "".join(chr(0x0660 + int(d)) for d in digitos)


@pytest.mark.parametrize("convertir", [ancho_completo, arabigo_indico])
@pytest.mark.parametrize("campo,valor", [
    ("cuil", "27301234568"), ("cbu", "2850590940090418135201"), ("telefono", "1123456789"),
    ("dni", "30123456"), ("tarjeta_ultimos4", "1234"),
])
def test_digitos_no_ascii_se_rechazan(convertir, campo, valor):
    # Basta con un solo dígito no ASCII mezclado con el resto.
    mezclado = valor[:2] + convertir(valor[2]) + valor[3:]
    datos, errores = validar_formulario({**FORM_OK, campo: mezclado}, HOY)
    assert datos is None and campo in errores


@pytest.mark.parametrize("fecha", [
    "".join(chr(0xFF10 + int(d)) for d in "1984") + "-03-10",
    "".join(chr(0x0660 + int(d)) for d in "1984") + "-03-10",
])
def test_fecha_con_digitos_no_ascii_se_rechaza(fecha):
    datos, errores = validar_formulario({**FORM_OK, "fecha_nacimiento": fecha}, HOY)
    assert datos is None and "fecha_nacimiento" in errores


def test_solo_digitos_rechaza_digitos_no_ascii():
    from app.services.validaciones import solo_digitos
    assert solo_digitos("27-30123456-8") == "27301234568"
    assert solo_digitos("27" + ancho_completo("301234568")) == ""
    assert solo_digitos("2" + chr(0x0967) + "301234568") == ""  # devanagari
    assert solo_digitos("2730123456" + chr(0x4E09) + "8") == ""  # numérico que no es dígito
    assert solo_digitos("2730123456" + chr(0x00BD) + "8") == ""  # un medio


def test_simulador_rechaza_montos_con_digitos_no_ascii():
    from app.services.simulador import SimulacionInvalida, parsear_monto
    with pytest.raises(SimulacionInvalida):
        parsear_monto(ancho_completo("100000"))
