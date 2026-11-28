FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORTAL_ENTORNO=prod
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini .

RUN useradd --create-home portal
USER portal

EXPOSE 8000
# --workers 1: el límite de intentos vive en memoria (S2). --log-config: el access log tapa el token de las
# invitaciones. Falta S1: FORWARDED_ALLOW_IPS (variable que lee uvicorn) con el rango exacto del proxy, nunca "*".
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --workers 1 --log-config logging.json"]
