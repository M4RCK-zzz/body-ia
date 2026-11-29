#!/bin/sh
# Arranque del backend en Render (plan free) y en cualquier PaaS sin
# pre-deploy command.
#
# En Docker Compose las migraciones las aplica el servicio one-shot `migrate`
# antes de levantar la API (decisión D3). El plan free de Render no admite
# `preDeployCommand`, así que aquí se aplican al arrancar el contenedor:
# `alembic upgrade head` es idempotente y con una sola instancia no hay carrera.
#
# `exec` deja a uvicorn como PID 1 para que reciba SIGTERM y apague limpio.
set -eu

python -m alembic upgrade head

# `--forwarded-allow-ips=*` es correcto aquí: el único origen es el proxy de
# Render, que no es alcanzable sin pasar por él. La IP del cliente para el
# rate limit sale de `X-Forwarded-For` (PROXY_MODE=forwarded-for), no de esto.
exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --workers "${WEB_CONCURRENCY:-1}" \
    --proxy-headers \
    --forwarded-allow-ips='*'
