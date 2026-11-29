"""
Comandos de mantenimiento (se corren en el servidor, nunca desde la web).

    python -m app.cli sub <email>     → `sub` de Google de una cuenta que ya entró al portal (para ADMIN_SUBS)
    python -m app.cli demo            → datos de ejemplo para la demo local (solo en desarrollo)
    python -m app.cli demo --reiniciar → vacía la base de desarrollo (salvo tarifas) y vuelve a cargar la demo
"""
import sys

from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.usuario import Usuario


def sub_de(email: str) -> int:
    with SessionLocal() as db:
        subs = db.scalars(select(Usuario.google_sub).where(func.lower(Usuario.email) == email.strip().lower())).all()
    if not subs:
        print("No hay ninguna cuenta con ese email. Primero tiene que entrar una vez al portal con Google.")
        return 1
    for sub in subs:
        print(sub)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "sub":
        return sub_de(argv[1])
    if argv == ["demo"]:
        from app.demo import cargar
        return cargar()
    if argv == ["demo", "--reiniciar"]:
        from app.demo import reiniciar
        return reiniciar()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
