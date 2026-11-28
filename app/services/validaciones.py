"""
Validación de los datos de la solicitud. Los mensajes se muestran al cliente.
"""
import re
from dataclasses import dataclass
from datetime import date

from app.core.config import EDAD_MINIMA

MARCAS_TARJETA = {
    "visa": "Visa",
    "mastercard": "Mastercard",
    "amex": "American Express",
    "naranja": "Naranja",
    "cabal": "Cabal",
    "otra": "Otra",
}

_RE_NOMBRE = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' -]{1,80}")


def solo_digitos(texto: str) -> str:
    """
    Deja solo 0-9 ASCII. Si el texto trae un dígito de otro sistema (ancho completo "３", arábigo-índico, etc.)
    devuelve "" para que la validación falle: descartarlo en silencio podría dejar otro número válido, y
    aceptarlo daría un índice ciego distinto para el mismo número (se saltearían unicidad y alertas).
    """
    texto = texto or ""
    if any(ch.isnumeric() and ch not in "0123456789" for ch in texto):
        return ""
    return re.sub(r"[^0-9]", "", texto)


# ── DNI / CUIL ────────────────────────────────────────────────────────────
def normalizar_dni(texto: str) -> str | None:
    """
    De 1 a 8 dígitos (acepta puntos y espacios), sin ceros a la izquierda: "01234567" → "1234567".
    No hay largo mínimo para no dejar afuera LE/LC antiguas: el control real es el CUIL.
    """
    limpio = (texto or "").strip().replace(".", "").replace(" ", "")
    if not re.fullmatch(r"[0-9]{1,12}", limpio):
        return None
    significativo = limpio.lstrip("0")
    return significativo if 1 <= len(significativo) <= 8 else None


def dni_desde_cuil(cuil: str) -> str:
    """Forma canónica del DNI (la que se indexa y se muestra): str(int(cuil[2:10]))."""
    return str(int(cuil[2:10]))


def cuil_valido(cuil: str) -> bool:
    """Dígito verificador módulo 11. Solo prefijos de personas humanas."""
    if not re.fullmatch(r"[0-9]{11}", cuil) or cuil[:2] not in {"20", "23", "24", "27"}:
        return False
    pesos = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
    resto = sum(int(d) * p for d, p in zip(cuil[:10], pesos)) % 11
    verificador = 0 if resto == 0 else 11 - resto
    if verificador == 10:
        return False
    return verificador == int(cuil[10])


def cuil_coincide_con_dni(cuil: str, dni: str) -> bool:
    """Comparación numérica: los ceros adelante no generan diferencias."""
    return int(cuil[2:10]) == int(dni)


# ── CBU / CVU ─────────────────────────────────────────────────────────────
def cbu_valido(cbu: str) -> bool:
    """22 dígitos con los dos dígitos verificadores (sirve para CBU y CVU)."""
    if not re.fullmatch(r"[0-9]{22}", cbu):
        return False

    def verificador(bloque: str, pesos: tuple[int, ...]) -> int:
        return (10 - sum(int(d) * p for d, p in zip(bloque, pesos)) % 10) % 10

    bloque1, bloque2 = cbu[:8], cbu[8:]
    ok1 = verificador(bloque1[:7], (7, 1, 3, 9, 7, 1, 3)) == int(bloque1[7])
    ok2 = verificador(bloque2[:13], (3, 9, 7, 1, 3, 9, 7, 1, 3, 9, 7, 1, 3)) == int(bloque2[13])
    return ok1 and ok2


# ── Teléfono ──────────────────────────────────────────────────────────────
def normalizar_telefono(texto: str) -> str | None:
    """
    Celular argentino → +549 + 10 dígitos (código de área + número, sin 0 ni 15).
    Acepta: "11 2345-6789", "+54 9 11 2345 6789", "011 15 2345-6789", "0221 15 456 7890".
    """
    d = solo_digitos(texto)
    if d.startswith("549"):
        d = d[3:]
    elif d.startswith("54"):
        d = d[2:]
    d = d.lstrip("0")
    if len(d) == 12:
        # Quitar el "15" que va después del código de área (2, 3 o 4 dígitos).
        for largo_area in (2, 3, 4):
            if d[largo_area:largo_area + 2] == "15":
                d = d[:largo_area] + d[largo_area + 2:]
                break
    return f"+549{d}" if re.fullmatch(r"[1-9][0-9]{9}", d) else None


# ── Fecha de nacimiento ───────────────────────────────────────────────────
def edad(nacimiento: date, hoy: date) -> int:
    return hoy.year - nacimiento.year - ((hoy.month, hoy.day) < (nacimiento.month, nacimiento.day))


# ── Formulario completo ───────────────────────────────────────────────────
@dataclass(frozen=True)
class DatosSolicitud:
    nombre: str
    apellido: str
    dni: str
    cuil: str
    fecha_nacimiento: date
    telefono: str
    localidad: str
    cbu: str
    tarjeta_marca: str
    tarjeta_ultimos4: str


def validar_formulario(form: dict[str, str], hoy: date) -> tuple[DatosSolicitud | None, dict[str, str]]:
    """Devuelve (datos, {}) si todo está bien, o (None, {campo: mensaje})."""
    errores: dict[str, str] = {}

    def texto(campo: str) -> str:
        return " ".join((form.get(campo) or "").split())

    nombre, apellido = texto("nombre"), texto("apellido")
    if not _RE_NOMBRE.fullmatch(nombre):
        errores["nombre"] = "Ingresá tu nombre como figura en el DNI."
    if not _RE_NOMBRE.fullmatch(apellido):
        errores["apellido"] = "Ingresá tu apellido como figura en el DNI."

    # El DNI escrito es solo un control cruzado (detecta errores de tipeo). El que se guarda sale del CUIL.
    dni_escrito = normalizar_dni(form.get("dni", ""))
    if dni_escrito is None:
        errores["dni"] = "Ingresá tu DNI, solo los números."

    cuil = solo_digitos(form.get("cuil", ""))
    if not cuil_valido(cuil) or int(cuil[2:10]) == 0:
        errores["cuil"] = "El CUIL no es válido. Revisá los 11 números."
    elif dni_escrito and not cuil_coincide_con_dni(cuil, dni_escrito):
        errores["cuil"] = "El CUIL no corresponde al DNI ingresado."

    nacimiento = None
    try:
        valor_fecha = form.get("fecha_nacimiento", "")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", valor_fecha):
            raise ValueError
        nacimiento = date.fromisoformat(valor_fecha)
    except ValueError:
        errores["fecha_nacimiento"] = "Ingresá tu fecha de nacimiento."
    if nacimiento is not None:
        anios = edad(nacimiento, hoy)
        if anios < EDAD_MINIMA:
            errores["fecha_nacimiento"] = f"Tenés que ser mayor de {EDAD_MINIMA} años."
        elif anios > 100:
            errores["fecha_nacimiento"] = "Revisá la fecha de nacimiento."

    telefono = normalizar_telefono(form.get("telefono", ""))
    if telefono is None:
        errores["telefono"] = "Ingresá un celular con código de área, por ejemplo 11 2345-6789."

    localidad = texto("localidad")
    if not 2 <= len(localidad) <= 120:
        errores["localidad"] = "Ingresá tu localidad y provincia."

    cbu = solo_digitos(form.get("cbu", ""))
    if not cbu_valido(cbu):
        errores["cbu"] = "El CBU o CVU no es válido. Son 22 números (lo encontrás en tu home banking o billetera)."

    marca = form.get("tarjeta_marca", "")
    if marca not in MARCAS_TARJETA:
        errores["tarjeta_marca"] = "Elegí la marca de tu tarjeta."
    ultimos4 = (form.get("tarjeta_ultimos4") or "").strip()
    if not re.fullmatch(r"[0-9]{4}", ultimos4):
        errores["tarjeta_ultimos4"] = "Ingresá solo los últimos 4 números de tu tarjeta."

    if form.get("declaracion_titular") != "si":
        errores["declaracion_titular"] = "Necesitamos tu confirmación de que la tarjeta, el DNI y la cuenta son tuyos."
    if form.get("acepta_terminos") != "si":
        errores["acepta_terminos"] = "Tenés que aceptar los términos y la política de privacidad."

    if errores:
        return None, errores
    return DatosSolicitud(
        nombre=nombre, apellido=apellido, dni=dni_desde_cuil(cuil), cuil=cuil, fecha_nacimiento=nacimiento,
        telefono=telefono, localidad=localidad, cbu=cbu, tarjeta_marca=marca, tarjeta_ultimos4=ultimos4,
    ), {}
