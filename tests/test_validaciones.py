from datetime import date

import pytest

from app.services.validaciones import (
    cbu_valido,
    cuil_coincide_con_dni,
    cuil_valido,
    dni_desde_cuil,
    edad,
    limpiar_texto_libre,
    limpiar_user_agent,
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
    ("nombre", "-Ana"), ("nombre", "'"), ("nombre", " - "), ("apellido", "'Pérez"),
    ("dni", "123456789"), ("dni", "abc"), ("dni", "0"), ("cuil", "20123456786"),  # CUIL válido pero de otro DNI
    ("cuil", "27301234569"), ("fecha_nacimiento", "2010-01-01"), ("fecha_nacimiento", "1900-01-01"),
    ("fecha_nacimiento", "no-es-fecha"), ("telefono", "123"), ("localidad", "x"),
    ("localidad", "<script>alert(1)</script>"), ("localidad", "=HYPERLINK(\"http://x\")"),
    ("localidad", "+cmd"), ("localidad", "-1+1"), ("localidad", "@SUM(A1)"), ("localidad", "La Plata; DROP"),
    ("localidad", "x" * 121),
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


# ── F7: texto libre y localidad ───────────────────────────────────────────
RLO, LRI, PDI, ZWSP, LRM, BOM = chr(0x202E), chr(0x2066), chr(0x2069), chr(0x200B), chr(0x200E), chr(0xFEFF)


@pytest.mark.parametrize("sucio,limpio", [
    ("La Plata" + RLO, "La Plata"),
    (LRI + "Rosario" + PDI, "Rosario"),
    ("Ro" + ZWSP + "sario" + LRM + BOM, "Rosario"),
    ("Mar\x00 del\x07 Plata", "Mar del Plata"),
    ("Mar\tdel\nPlata\r\n", "Mar del Plata"),
    ("  San   Isidro  ", "San Isidro"),
    ("Mar" + chr(0xE000) + "cos Paz", "Marcos Paz"),        # uso privado
    ("C" + "o" + chr(0x0301) + "rdoba", "Córdoba"),        # NFD → NFC
    ("O" + chr(0x2019) + "Higgins", "O'Higgins"),           # apóstrofo del teclado del celular
])
def test_limpiar_texto_libre(sucio, limpio):
    assert limpiar_texto_libre(sucio) == limpio


@pytest.mark.parametrize("localidad", [
    "La Plata, Buenos Aires", "Villa Gral. Belgrano (Córdoba)", "25 de Mayo, Bs. As.",
    "O'Higgins", "Ñorquincó", "Güemes - Salta", "Río Cuarto/Córdoba",
])
def test_localidad_valida(localidad):
    datos, errores = validar_formulario({**FORM_OK, "localidad": localidad}, HOY)
    assert errores == {} and datos.localidad == localidad


def test_localidad_con_bidi_se_guarda_limpia():
    datos, _ = validar_formulario({**FORM_OK, "localidad": "La Plata" + RLO + ", Buenos Aires" + ZWSP}, HOY)
    assert datos.localidad == "La Plata, Buenos Aires"


def test_nombre_con_bidi_se_guarda_limpio():
    datos, _ = validar_formulario({**FORM_OK, "nombre": "Ana" + RLO + " María" + LRM}, HOY)
    assert datos.nombre == "Ana María"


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


@pytest.mark.parametrize("nombre,apellido", [
    ("João", "Gonçalves"), ("François", "Lefèvre"), ("Zoë", "Müller"), ("Ana", "D'Angelo"),
])
def test_nombres_latinos_con_diacriticos(nombre, apellido):
    datos, errores = validar_formulario({**FORM_OK, "nombre": nombre, "apellido": apellido}, HOY)
    assert errores == {} and (datos.nombre, datos.apellido) == (nombre, apellido)


@pytest.mark.parametrize("nombre", [
    chr(0x0410) + "na",            # A cirílica
    chr(0xFF21) + "na",            # A de ancho completo
    "Ana" + chr(0x0301) * 2,       # combinantes que no componen
])
def test_nombres_con_homoglifos_se_rechazan(nombre):
    datos, errores = validar_formulario({**FORM_OK, "nombre": nombre}, HOY)
    assert datos is None and "nombre" in errores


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


# ── R6: el orden filtro → NFC deja la salida siempre en NFC ───────────────
def test_invisible_entre_letra_y_tilde_igual_compone():
    import unicodedata
    resultado = limpiar_texto_libre("Co" + chr(0x200B) + chr(0x0301) + "rdoba")
    assert resultado == "Córdoba" and unicodedata.is_normalized("NFC", resultado)


# ── R8: guiones tipográficos ──────────────────────────────────────────────
@pytest.mark.parametrize("guion", [chr(0x2010), chr(0x2011), chr(0x2012), chr(0x2013)])
def test_guion_tipografico_en_apellido(guion):
    datos, errores = validar_formulario({**FORM_OK, "apellido": "Pérez" + guion + "Gómez"}, HOY)
    assert errores == {} and datos.apellido == "Pérez-Gómez"


# ── R5: user-agent solo ASCII imprimible ──────────────────────────────────
def test_user_agent_solo_ascii_imprimible():
    zalgo = "a" + chr(0x0338) * 50
    rellenos = chr(0x3164) + chr(0x115F) + chr(0xFFA0) + chr(0x2800) + chr(0x034F) + chr(0xFE0F)
    ua = "Mozilla/5.0 " + rellenos + zalgo + " (X11)" + chr(0x202E) + chr(10) + "Fin"
    assert limpiar_user_agent(ua) == "Mozilla/5.0 a (X11) Fin"


def test_user_agent_se_trunca():
    assert len(limpiar_user_agent("x" * 1000)) == 300


# ── Comparación de nombres (alertas nombre_distinto_invitacion y mismo_dni_otro_nombre) ──
@pytest.mark.parametrize("solicitud,otro,esperado", [
    (("Ana María", "Pérez"), ("Ana", "Perez"), "igual"),               # segundo nombre omitido, sin tilde
    (("ANA", "PÉREZ"), ("ana", "pérez"), "igual"),                     # mayúsculas
    (("José", "D'Angelo"), ("Jose", "DAngelo"), "igual"),              # forma pegada
    (("María", "Pérez-Gómez"), ("María", "Pérez Gómez"), "igual"),     # guion = espacio
    (("María", "Pérez"), ("María", "Pérez de Gómez"), "igual"),        # apellido de casada
    (("María", "García Fernández"), ("María", "García"), "igual"),     # compuesto incompleto
    (("Lucía", "De la Fuente"), ("Lucia", "Delafuente"), "igual"),     # partículas
    (("Pablo", "Di Stefano"), ("Pablo", "Distefano"), "igual"),
    (("Ana", "Gómez"), ("Ana", "Pérez"), "parcial"),                   # solo el nombre
    (("Carlos", "Pérez"), ("Ana", "Pérez"), "parcial"),                # solo el apellido
    (("Carlos", "Gómez"), ("Ana", "Pérez"), "distinto"),
    (("Ana", "de la"), ("Juan", "de los"), "distinto"),                # las partículas solas no cuentan
])
def test_comparar_nombres(solicitud, otro, esperado):
    from app.services.validaciones import comparar_nombres, nombres_coinciden
    assert comparar_nombres(*solicitud, *otro) == esperado
    assert comparar_nombres(*otro, *solicitud) == esperado                 # simétrica
    assert nombres_coinciden(*solicitud, *otro) is (esperado == "igual")


def test_nombre_para_comparar():
    from app.services.validaciones import nombre_para_comparar
    assert nombre_para_comparar("  D'Ángelo-PÉREZ  ") == ["d", "angelo", "perez"]
    assert nombre_para_comparar("Gonçalves") == ["goncalves"]


@pytest.mark.parametrize("texto", ["15 2345-6789", "15-4567-8901", "1523456789"])
def test_celular_sin_codigo_de_area_se_rechaza(texto):
    """QA: "15 2345-6789" se guardaba como +5491523456789, un número que no existe."""
    assert normalizar_telefono(texto) is None


def test_datos_ficticios_del_guion_de_la_demo_son_validos():
    datos, errores = validar_formulario({**FORM_OK, "dni": "32111222", "cuil": "20-32111222-7",
                                         "cbu": "1430001700000099988874", "telefono": "11 4000-9999"}, HOY)
    assert errores == {}
