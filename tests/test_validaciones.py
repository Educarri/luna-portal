from datetime import date

import pytest

from app.services.validaciones import (
    cbu_valido,
    cuil_coincide_con_dni,
    cuil_valido,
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
    assert cuil_coincide_con_dni("27071234561", "7123456")  # DNI de 7 dígitos se completa con 0
    assert not cuil_coincide_con_dni("20123456786", "12345679")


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
    ("123", None), ("123456789", None), ("abc", None), ("00000000", None),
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
    ("dni", "12"), ("cuil", "20123456786"),  # CUIL válido pero de otro DNI
    ("cuil", "27301234569"), ("fecha_nacimiento", "2010-01-01"), ("fecha_nacimiento", "1900-01-01"),
    ("fecha_nacimiento", "no-es-fecha"), ("telefono", "123"), ("localidad", "x"),
    ("cbu", "123"), ("tarjeta_marca", "diners"), ("tarjeta_ultimos4", "12345"), ("tarjeta_ultimos4", "abcd"),
    ("declaracion_titular", ""), ("acepta_terminos", ""),
])
def test_formulario_errores(campo, valor):
    datos, errores = validar_formulario({**FORM_OK, campo: valor}, HOY)
    assert datos is None and campo in errores
