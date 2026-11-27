"""
Límite de intentos (rate limiting) en memoria, por ventana deslizante.

Alcanza para un único proceso (MVP). Si en producción se corre con varios procesos o instancias,
hay que pasar a un almacenamiento compartido (Redis o la base): ver docs/requisitos-seguridad-portal.md.
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

MENSAJE_429 = "Hiciste demasiados intentos seguidos. Esperá unos minutos y probá de nuevo."


class Limitador:
    def __init__(self) -> None:
        self._eventos: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._llamadas = 0

    def permitir(self, clave: str, maximo: int, ventana_s: float) -> bool:
        ahora = time.monotonic()
        with self._lock:
            eventos = self._eventos[clave]
            while eventos and ahora - eventos[0] >= ventana_s:
                eventos.popleft()
            if len(eventos) >= maximo:
                return False
            eventos.append(ahora)
            self._llamadas += 1
            if self._llamadas % 1000 == 0:
                self._limpiar(ahora)
            return True

    def _limpiar(self, ahora: float, ventana_max_s: float = 3600) -> None:
        for clave in [c for c, e in self._eventos.items() if not e or ahora - e[-1] >= ventana_max_s]:
            del self._eventos[clave]

    def reiniciar(self) -> None:
        with self._lock:
            self._eventos.clear()


limitador = Limitador()


def ip_cliente(request: Request) -> str:
    # Detrás del proxy del hosting, uvicorn --proxy-headers completa request.client con la IP real.
    return request.client.host if request.client else "desconocida"


def limitar_por_ip(nombre: str, maximo: int, ventana_s: float):
    """Dependencia de FastAPI: 429 si la IP supera `maximo` pedidos en `ventana_s` segundos."""
    def dependencia(request: Request) -> None:
        if not limitador.permitir(f"{nombre}:{ip_cliente(request)}", maximo, ventana_s):
            raise HTTPException(status_code=429, detail=MENSAJE_429)
    return dependencia


def exigir_limite(clave: str, maximo: int, ventana_s: float) -> None:
    if not limitador.permitir(clave, maximo, ventana_s):
        raise HTTPException(status_code=429, detail=MENSAJE_429)
