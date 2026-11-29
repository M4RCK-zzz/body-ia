"""Activos de despliegue (Fase 9): invariantes de la composición y del borde.

Se ejecutan sin Docker para que el gate funcione en CI y en cualquier máquina:
el validador reproduce el merge y la interpolación de `docker compose config`.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "backend" / "scripts" / "validate_compose.py"


@pytest.fixture(scope="module")
def env_file(tmp_path_factory) -> Path:
    """Un `.env.prod` de pruebas con secretos falsos pero válidos en forma."""
    env = tmp_path_factory.mktemp("env") / ".env.prod"
    env.write_text(
        "\n".join(
            [
                "APP_VERSION=0.1.0",
                "DOMAIN=bodyvision.example.com",
                "ALLOW_SELFSIGNED=true",
                "POSTGRES_DB=bodyvision",
                "POSTGRES_USER=bodyvision",
                "POSTGRES_PASSWORD=test-password-0123456789",
                "ENVIRONMENT=production",
                "DEBUG=false",
                "LOG_JSON=true",
                "CORS_ORIGINS=https://bodyvision.example.com",
                "TRUSTED_PROXIES=true",
                "ENABLE_API_DOCS=false",
                "JWT_SECRET=" + "x" * 48,
                "UPLOAD_DIR=/app/storage",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return env


def _composed() -> dict:
    """Composición fusionada e interpolada, sin pasar por Docker."""
    import os

    sys.path.insert(0, str(ROOT / "backend" / "scripts"))
    import validate_compose as vc

    env = vc.load_env(ROOT / ".env.prod.example")
    env.setdefault("POSTGRES_PASSWORD", "x" * 40)
    base = vc.yaml.safe_load(vc.BASE_FILE.read_text(encoding="utf-8"))
    overlay = vc.yaml.safe_load(vc.PROD_FILE.read_text(encoding="utf-8"))
    errors: list[str] = []
    os.environ.setdefault("DOMAIN", "bodyvision.example.com")
    return vc.interpolate(vc.merge(base, overlay), env, errors, "test")


def _run(env_file: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--env", str(env_file)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )


def test_production_composition_is_valid(env_file: Path) -> None:
    result = _run(env_file)
    assert result.returncode == 0, result.stderr


def test_missing_required_variable_fails(env_file: Path) -> None:
    """Sin `DOMAIN` no hay `server_name` ni CORS: el validador lo detecta."""
    truncated = env_file.parent / "sin-domain.env"
    truncated.write_text(
        "\n".join(
            line
            for line in env_file.read_text(encoding="utf-8").splitlines()
            if not line.startswith(("DOMAIN=", "CORS_ORIGINS="))
        ),
        encoding="utf-8",
    )
    result = _run(truncated)
    assert result.returncode == 1
    assert "DOMAIN" in result.stderr


def test_nginx_csp_allows_draco_wasm() -> None:
    csp = (ROOT / "docker/nginx/security-headers.conf").read_text(encoding="utf-8")
    directives = [line for line in csp.splitlines() if line.strip().startswith("add_header")]
    joined = "\n".join(directives)
    assert "'wasm-unsafe-eval'" in joined
    assert "worker-src 'self' blob:" in joined
    assert "img-src 'self' blob: data:" in joined
    assert "unsafe-eval" not in joined.replace("wasm-unsafe-eval", "")


def test_dockerfiles_do_not_run_as_root() -> None:
    for dockerfile in ("backend.Dockerfile", "worker-pose.Dockerfile"):
        content = (ROOT / "docker" / dockerfile).read_text(encoding="utf-8")
        assert "USER app" in content, dockerfile
        assert "--no-cache-dir" in content or "PIP_NO_CACHE_DIR=1" in content, dockerfile


def test_dockerignore_excludes_secrets_and_user_data() -> None:
    content = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for entry in (".env", "backend/storage", "node_modules", "**/__pycache__"):
        assert entry in content


def test_ops_image_ships_the_postgresql_client() -> None:
    """A1: `backup`/`restore` usan `pg_dump`, `pg_restore` y `psql`.

    La imagen de la API es `python:3.13-slim` y no trae el cliente, así que los
    servicios de operación se construyen desde `docker/ops.Dockerfile`.
    """
    ops = ROOT / "docker" / "ops.Dockerfile"
    assert ops.is_file(), "falta docker/ops.Dockerfile"
    content = ops.read_text(encoding="utf-8")
    assert content.startswith("# Imagen de operación")
    assert "FROM postgres:" in content, "el cliente debe ser de la misma versión mayor"
    assert "apk add --no-cache bash python3" in content
    assert "USER app" in content, "no se ejecuta como root"

    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    for service in ("backup:", "restore:"):
        block = compose.split(service, 1)[1]
        assert "docker/ops.Dockerfile" in block, service
        assert "PGPASSWORD" in block, service


def test_retention_flags_are_appended_not_substituted() -> None:
    """M3: `run --rm retention --apply` debe añadir el flag al módulo real."""
    composed = _composed()
    retention = composed["services"]["retention"]
    entrypoint = " ".join(retention["entrypoint"])
    command = " ".join(retention["command"])
    assert "app.workers.retention_worker" in entrypoint
    assert command == "--once"
    assert "python" not in command


def test_env_templates_cover_every_setting() -> None:
    """A3: las plantillas no pueden quedarse atrás respecto a `Settings`."""
    import os

    os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    os.environ.setdefault("JWT_SECRET", "x" * 40)
    sys.path.insert(0, str(ROOT / "backend"))

    from app.core.config import Settings

    fields = set(Settings.model_fields)

    def keys(path: Path) -> set[str]:
        found = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                found.add(line.split("=", 1)[0].strip().lower())
        return found

    backend_env = keys(ROOT / "backend" / ".env.example")
    assert not fields - backend_env, f"backend/.env.example sin: {sorted(fields - backend_env)}"

    # En producción `DATABASE_URL` la compone Docker Compose con POSTGRES_*.
    prod_env = keys(ROOT / ".env.prod.example")
    missing = fields - prod_env - {"database_url"}
    assert not missing, f".env.prod.example sin: {sorted(missing)}"


def test_compose_commands_in_docs_pass_the_env_file() -> None:
    """Los runbooks y el README no pueden volver a la forma que aborta en limpio.

    `docker compose -f docker-compose.yml -f docker-compose.prod.yml` sin
    `--env-file .env.prod` interpola desde `.env` (raíz), que no existe en el
    repo, así que `${POSTGRES_PASSWORD:?...}` corta el comando.
    """
    docs = [ROOT / "README.md", *sorted((ROOT / "docs" / "runbooks").glob("*.md"))]
    offenders = []
    for path in docs:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "docker compose -f" not in line or "--env-file" in line:
                continue
            offenders.append(f"{path.relative_to(ROOT)}:{number}")
    assert not offenders, "Compose sin --env-file .env.prod: " + ", ".join(offenders)

    # El atajo está definido y el runbook de despliegue es su fuente.
    deploy = (ROOT / "docs" / "runbooks" / "deploy.md").read_text(encoding="utf-8")
    assert (
        'export DC="docker compose --env-file .env.prod '
        '-f docker-compose.yml -f docker-compose.prod.yml"' in deploy
    )


def test_requirements_dev_pulls_the_runtime_requirements() -> None:
    """El CI instala solo `requirements-dev.txt`: sin `-r requirements.txt` no hay
    `alembic` ni FastAPI y el paso de migraciones falla."""
    dev = (ROOT / "backend" / "requirements-dev.txt").read_text(encoding="utf-8")
    lines = [line.strip() for line in dev.splitlines() if line.strip()]
    assert "-r requirements.txt" in lines
    assert any(line.startswith("pyyaml") for line in lines), "validate_compose.py lo necesita"


def test_env_prod_template_has_no_real_secrets() -> None:
    template = (ROOT / ".env.prod.example").read_text(encoding="utf-8")
    assert "CAMBIA-ESTE-SECRETO" in template
    assert "ENABLE_API_DOCS=false" in template
    assert "RETENTION_DRY_RUN=true" in template
    assert "CORS_ORIGINS=https://" in template


def test_tls_scripts_exist_for_both_shells() -> None:
    """El comentario de `nginx.conf` promete: autofirmado para probar HTTPS local."""
    sh = ROOT / "scripts" / "tls-selfsigned.sh"
    ps1 = ROOT / "scripts" / "tls-selfsigned.ps1"
    assert sh.is_file() and ps1.is_file()
    assert sh.stat().st_mode & 0o111, "tls-selfsigned.sh debe ser ejecutable"

    sh_text = sh.read_text(encoding="utf-8")
    assert "openssl req -x509" in sh_text
    assert "chmod 600" in sh_text
    assert "825" in sh_text, "debe rechazar vigencias que los navegadores no aceptan"

    ps1_text = ps1.read_text(encoding="utf-8")
    assert "openssl req -x509" in ps1_text
    assert "ValidateRange(1, 825)" in ps1_text
    assert "SetAccessRuleProtection" in ps1_text, "la clave privada necesita ACL restringida"


def test_certificates_are_never_committed() -> None:
    """`docker/nginx/certs` es un bind mount: las claves privadas no entran al repo."""
    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "./docker/nginx/certs:/etc/nginx/certs" in compose

    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "docker/nginx/certs/*" in ignore
    assert "!docker/nginx/certs/.gitkeep" in ignore

    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "docker/nginx/certs" in dockerignore, "la clave privada no entra en el contexto de build"


# --- Render (plan free) ------------------------------------------------------

RENDER_YAML = ROOT / "render.yaml"

# Campos aceptados por el JSON Schema de Render (render.yaml.json). Si Render
# añade otros, este conjunto se amplía; el test impide inventar claves o usar
# campos de plan de pago (preDeployCommand, disk) en el blueprint gratuito.
_RENDER_DB_FIELDS = {
    "name", "databaseName", "user", "region", "plan", "diskSizeGB",
    "storageAutoscalingEnabled", "connectionPool", "previewPlan",
    "previewDiskSizeGB", "postgresMajorVersion", "highAvailability",
    "ipAllowList", "readReplicas",
}
_RENDER_SERVICE_FIELDS = {
    "type", "name", "region", "plan", "runtime", "repo", "branch", "image",
    "rootDir", "dockerCommand", "dockerContext", "dockerfilePath",
    "numInstances", "healthCheckPath", "scaling", "buildCommand",
    "startCommand", "preDeployCommand", "registryCredential", "domain",
    "domains", "envVars", "autoDeploy", "autoDeployTrigger",
    "initialDeployHook", "disk", "buildFilter", "previews",
    "maxShutdownDelaySeconds", "ipAllowList", "renderSubdomainPolicy",
}
_RENDER_ENV_FIELDS = {
    "key", "value", "generateValue", "sync", "previewValue",
    "fromDatabase", "fromService", "fromGroup",
}


def _render_doc() -> dict:
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(RENDER_YAML.read_text(encoding="utf-8"))


def test_render_blueprint_uses_only_documented_fields() -> None:
    doc = _render_doc()
    assert set(doc) <= {"databases", "services", "envVarGroups", "projects"}

    database = doc["databases"][0]
    assert set(database) <= _RENDER_DB_FIELDS, set(database) - _RENDER_DB_FIELDS

    service = doc["services"][0]
    assert set(service) <= _RENDER_SERVICE_FIELDS, set(service) - _RENDER_SERVICE_FIELDS
    for env_var in service["envVars"]:
        assert set(env_var) <= _RENDER_ENV_FIELDS, env_var.get("key")


def test_render_blueprint_fits_the_free_plan() -> None:
    """El plan free no admite disco ni pre-deploy: el blueprint no puede usarlos."""
    doc = _render_doc()
    assert doc["databases"][0]["plan"] == "free"

    service = doc["services"][0]
    assert service["plan"] == "free"
    assert "disk" not in service
    assert "preDeployCommand" not in service
    # Solo la API: los workers y el cron son de pago.
    assert [s["type"] for s in doc["services"]] == ["web"]


def test_render_service_builds_the_api_image_and_migrates_at_boot() -> None:
    service = _render_doc()["services"][0]
    assert service["runtime"] == "docker"
    assert service["dockerfilePath"] == "./docker/backend.Dockerfile"
    assert service["dockerContext"] == "."
    # Ruta relativa al WORKDIR de la imagen (`/app`), no a la raíz del repo.
    assert service["dockerCommand"] == "sh scripts/render_start.sh"
    assert service["healthCheckPath"] == "/api/health/live"


def test_render_env_wires_the_proxy_and_the_database() -> None:
    service = _render_doc()["services"][0]
    env = {item["key"]: item for item in service["envVars"]}

    # Detrás del proxy de Render: la IP del cliente sale de X-Forwarded-For.
    assert env["PROXY_MODE"]["value"] == "forwarded-for"
    assert env["ENVIRONMENT"]["value"] == "production"
    assert env["DATABASE_URL"]["fromDatabase"] == {
        "name": "bodyvision-db",
        "property": "connectionString",
    }
    assert env["JWT_SECRET"]["generateValue"] is True
    # Producción exige https:// y registro cerrado por defecto.
    assert env["CORS_ORIGINS"]["value"].startswith("https://")
    assert env["ALLOW_REGISTRATION"]["value"] == "false"


def test_render_start_script_is_executable_and_migrates_before_serving() -> None:
    script = ROOT / "backend" / "scripts" / "render_start.sh"
    content = script.read_text(encoding="utf-8")
    assert "alembic upgrade head" in content
    assert content.index("alembic upgrade head") < content.index("exec uvicorn")
    assert "${PORT:-8000}" in content
    subprocess.run(["sh", "-n", str(script)], check=True)


def test_vercel_proxy_points_at_the_render_backend() -> None:
    """La demo de Vercel reenvía `/api` al host del blueprint de Render.

    Si el proyecto de Render se renombra, este test falla: hay que actualizar
    `frontend/vercel.json` y el `DOMAIN` del blueprint a la vez.
    """
    import json

    cfg = json.loads((ROOT / "frontend" / "vercel.json").read_text(encoding="utf-8"))
    env = {item["key"]: item for item in _render_doc()["services"][0]["envVars"]}
    api_host = f"https://{env['DOMAIN']['value']}"

    api_rewrite = next(r for r in cfg["rewrites"] if r["source"].startswith("/api"))
    assert api_rewrite["destination"] == f"{api_host}/api/:path*"
    # Fallback de React Router: los activos no se reescriben.
    assert any("index.html" in r["destination"] for r in cfg["rewrites"])
    # Mismo origen: el cliente pide `/api` al propio Vercel.
    assert cfg["outputDirectory"] == "dist"

