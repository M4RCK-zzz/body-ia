# Runbook · Base de datos no disponible

> **Comandos de Compose: usa `$DC`.** En este runbook todas las órdenes de Compose son
> `$DC <subcomando>`, con el atajo definido en `docs/runbooks/deploy.md`:
>
> ```bash
> export DC="docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml"
> ```
>
> `--env-file .env.prod` **no es opcional**: sin él Compose interpola `${POSTGRES_PASSWORD}`
> y `${DOMAIN}` desde `.env` (raíz), que no existe en el repo, y la orden aborta.

## Síntoma

- `/api/health/ready` → `503` con `database: false`.
- Errores 500 con `OperationalError`/`connection refused` en los logs.
- Los workers no laten (`health/workers` degradado).

## Diagnóstico

```bash
$DC ps db
$DC logs --tail 100 db
$DC exec db \
  pg_isready -U bodyvision -d bodyvision
$DC exec db \
  psql -U bodyvision -d bodyvision -c "SELECT 1;"
```

## Causas y solución

| Causa | Señal en el log | Solución |
|---|---|---|
| Contenedor parado | `ps` sin `db` | `up -d db` |
| Credenciales mal | `password authentication failed` | Revisar `POSTGRES_PASSWORD` en `.env.prod` |
| Conexiones agotadas | `too many clients already` | Subir `max_connections` o cerrar las ociosas |
| Disco lleno | `No space left on device` | `docs/runbooks/disk-full.md` |
| Corrupción | `invalid page` / `PANIC` | **No improvisar**: restaurar desde backup (`backup-restore.md`) |

## Conexiones ociosas (síntoma habitual)

```sql
SELECT pid, usename, state, query_start, left(query, 80)
FROM pg_stat_activity
WHERE state = 'idle' AND query_start < now() - interval '30 minutes';

-- Terminar solo las claramente huérfanas y de la app
SELECT pg_terminate_backend(pid) FROM pg_stat_activity
WHERE state = 'idle' AND query_start < now() - interval '30 minutes'
  AND usename = 'bodyvision';
```

## Recuperación

1. Restablecer `db` y confirmar `pg_isready`.
2. `docker compose ... restart backend worker-pose worker-report worker-simulation`
   (Compose no expande comodines: hay que nombrarlos).
3. `/api/health/ready` 200 y `/api/health/workers` con los 3 vivos.
4. Verificar integridad: `SELECT count(*) FROM measurements;` coincide con lo esperado.

**Nunca** se restaura un backup por un corte transitorio: primero se agota el diagnóstico.
