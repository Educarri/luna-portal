"""
Cifrado de datos personales a nivel columna (Ley 25.326, docs/requisitos-seguridad-portal.md).

- `TextoCifrado`: columna que se guarda cifrada con Fernet (AES-128-CBC + HMAC-SHA256) y se lee en claro
  desde Python. Un SELECT directo a la base no muestra los datos.
- `indice_ciego()`: HMAC-SHA256 del valor normalizado. Permite buscar duplicados (mismo DNI, CBU o teléfono)
  sin guardar el dato en claro.
"""
import hashlib
import hmac

from cryptography.fernet import Fernet, MultiFernet
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from app.core.config import DATOS_CLAVE, DATOS_HMAC_CLAVE

# MultiFernet: para rotar, se antepone la clave nueva separada por coma y se re-cifra en segundo plano.
_fernet = MultiFernet([Fernet(k.strip()) for k in DATOS_CLAVE.split(",") if k.strip()])
_hmac_clave = DATOS_HMAC_CLAVE.encode()


def cifrar(valor: str) -> str:
    return _fernet.encrypt(valor.encode()).decode()


def descifrar(token: str) -> str:
    return _fernet.decrypt(token.encode()).decode()


def indice_ciego(tipo: str, valor: str) -> str:
    """`tipo` separa los espacios (un DNI y un teléfono iguales no colisionan)."""
    return hmac.new(_hmac_clave, f"{tipo}:{valor}".encode(), hashlib.sha256).hexdigest()


class TextoCifrado(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else cifrar(str(value))

    def process_result_value(self, value, dialect):
        return None if value is None else descifrar(value)


_SEPARADOR = chr(31)  # separador de unidades: no aparece en ningún campo validado


def mac_integridad(dominio: str, campos: list[str]) -> str:
    """HMAC de una fila completa (con su id): copiar un campo con su índice ciego desde otra fila no lo engaña."""
    contenido = _SEPARADOR.join([f"integridad:{dominio}:v1", *campos])
    return hmac.new(_hmac_clave, contenido.encode(), hashlib.sha256).hexdigest()
