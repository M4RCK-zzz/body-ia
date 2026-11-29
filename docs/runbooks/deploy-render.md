# Runbook · API en Render (plan free)

**Objetivo:** publicar la **API** en Render para una demo con URL pública.
**Tiempo esperado:** 20–30 min. **Riesgo:** bajo (no hay datos reales).

No sustituye al despliegue de producción (`docs/runbooks/deploy.md`): es una demo
que sirve para enseñar el panel, los expedientes y las mediciones sin servidor.

## Qué funciona y qué no

| Capacidad | En Render free |
|---|---|
| Login, registro (si se activa), panel, expedientes, mediciones, catálogo | ✅ |
| Analítica descriptiva (CSV) | ✅ |
| Reportes PDF | ❌ se quedan `queued` (sin worker) |
| Análisis de pose | ❌ se quedan `queued` (sin worker) |
| Simulaciones | ❌ se quedan `queued` (sin worker) |
| Fotos y PDFs persistentes | ❌ el filesystem es efímero: se pierden en cada despliegue |
| Purga por retención | ❌ los cron jobs son de pago |
| Shell para crear el admin | ❌ el plan free no da shell |

Los tres workers y el disco persistente requieren plan de pago: en ese caso, el
camino correcto sigue siendo `docker-compose.prod.yml` en un VPS.

## El blueprint

`render.yaml` (raíz del repo) declara dos recursos:

| Recurso | Detalle |
|---|---|
| `bodyvision-db` | PostgreSQL 16, `plan: free` (caduca a los ~30 días) |
| `bodyvision-api` | Web service Docker, `docker/backend.Dockerfile`, `plan: free` |

Detalles que no son obvios:

- **Migraciones al arrancar.** El plan free no admite `preDeployCommand`, así que
  `backend/scripts/render_start.sh` ejecuta `alembic upgrade head` y luego
  `exec uvicorn`. Con una sola instancia no hay carrera entre migraciones.
- **Puerto.** La imagen honra `${PORT:-8000}`; Render inyecta el suyo y Compose
  sigue usando 8000 sin definir nada.
- **`DATABASE_URL`.** Render entrega `postgres://…`; `config.py` lo normaliza a
  `postgresql+psycopg://…`, así que la cadena del panel se pega tal cual.
- **Rate limit.** `PROXY_MODE=forwarded-for` hace que la IP salga del **último**
  salto de `X-Forwarded-For` (el que añade Render). Sin esto, todos los clientes
  compartirían la IP del balanceador y el límite de 5 logins/minuto sería global.
- **`ALLOW_REGISTRATION=false`.** Sin shell no se puede crear el admin; ver abajo.

## Despliegue

1. Render → **New → Blueprint** → conecta `M4RCK-zzz/body-ia` → rama `main`.
2. Revisa los dos recursos y pulsa **Apply**. El primer build tarda ~5 min.
3. Cuando el servicio esté **Live**, anota su URL (`https://<nombre>.onrender.com`).
4. Comprueba:

```bash
curl -fsS https://$RENDER_HOST/api/health/live     # {"status":"ok"}
curl -fsS https://$RENDER_HOST/api/health/ready    # database/storage/migrations en ok
```

`ready` sale en **200** aunque no haya workers: informan `degraded` en
`/api/health/workers`, no bloquean la readiness.

## Crear el primer administrador (sin shell)

El plan free no tiene shell, así que se hace desde tu máquina contra la base de
Render:

1. Render → `bodyvision-db` → **Connections** → copia la **External Database
   URL** (la interna no sale de la red de Render).
2. En Render → `bodyvision-db` → **Access Control**, añade tu IP (o `0.0.0.0/0`
   de forma temporal) o usa el *PSQL Command* del panel.
3. En local, con el venv del backend:

```bash
cd backend
export DATABASE_URL="<External Database URL>"      # postgres://… sirve tal cual
export JWT_SECRET="$(python -c 'import secrets;print(secrets.token_urlsafe(48))')"
python scripts/create_admin.py                     # correo, nombre y contraseña
```

4. Quita la regla de acceso que abriste en el paso 2.

Como `ALLOW_REGISTRATION=false`, este es el **único** camino para el primer
usuario. Si prefieres activar el registro público para la demo, cambia
`ALLOW_REGISTRATION` a `true` en `render.yaml` y deja `CORS_ORIGINS` con el
dominio del frontend.

## Conectar la demo de Vercel

`frontend/vercel.json` ya reenvía `/api/*` a `https://bodyvision-api.onrender.com`.
Si el servicio se llama distinto:

1. Actualiza `destination` en `frontend/vercel.json`.
2. Actualiza `DOMAIN` en `render.yaml` (y redespliega).
3. `CORS_ORIGINS` debe contener el dominio del frontend (`https://…` sin barra
   final); `config.py` aborta el arranque si algún origen no es `https://`.

## Limitaciones que conviene decir en voz alta

- **Cold start:** el plan free se duerme a los 15 min sin tráfico; la primera
  petición tarda ~30–60 s.
- **Postgres gratuito caduca** a los ~30 días. Para algo duradero, sube el plan o
  apunta `DATABASE_URL` a otra base gestionada.
- **Sin disco:** cualquier foto subida desaparece al redesplegar. No subas datos
  de salud reales.
- **Render puede reiniciar el servicio** cuando quiera: no hay garantía de
  disponibilidad en free.
- **Los reportes no se generan.** Si los necesitas, el camino es el stack Docker
  completo (los workers son de pago en Render).

## Si algo falla

| Síntoma | Causa probable | Solución |
|---|---|---|
| El build falla al instalar `mediapipe` | wheel no disponible para la plataforma | La API no importa MediaPipe; revisa que el build use `docker/backend.Dockerfile` |
| Arranque aborta con `CORS_ORIGINS debe usar https://` | origen mal escrito | Corrige la variable en el blueprint |
| Arranque aborta con `JWT_SECRET` | valor de ejemplo o <32 caracteres | Usa `generateValue: true` |
| `connection refused` a la base | regla de acceso o URL interna desde fuera | Usa la **External** Database URL |
| Todo 429 en login | `PROXY_MODE` sin definir | `PROXY_MODE=forwarded-for` |
| `/api/health/ready` 503 con `migrations` en error | `alembic upgrade` falló | Revisa los logs del deploy |

Registro del despliegue:

| Campo | Valor |
|---|---|
| URL del servicio | |
| Revisión Alembic | |
| Fecha / hora (UTC) | |
| Ejecutado por | |
| Incidencias | |
