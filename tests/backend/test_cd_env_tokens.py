"""O deploy na VPS garante as credenciais internas que o Compose exige (o .env fica fora do Git)."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
# Segredo do operador: o deploy não gera senha de banco; ela continua manual no .env da VPS.
OPERATOR_SECRETS = {"POSTGRES_PASSWORD"}


def deploy_script() -> str:
    workflow = yaml.safe_load((ROOT / ".github/workflows/cd.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["deploy"]["steps"]
    return next(step["run"] for step in steps if step.get("name") == "Deploy on Hostinger VPS")


def token_loop() -> str:
    found = re.search(r"^\s*for name in [^\n]*\n.*?^\s*done$", deploy_script(), re.M | re.S)
    assert found, "laço que garante as credenciais no .env não encontrado no deploy"
    return found.group(0)


def bash() -> str | None:
    if sys.platform == "win32":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


def test_every_required_compose_variable_is_ensured_before_compose_runs():
    compose = (ROOT / "infra/compose.yml").read_text(encoding="utf-8")
    required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", compose)) - OPERATOR_SECRETS
    loop_names = set(re.search(r"for name in ([^;\n]*)", token_loop()).group(1).split())
    assert required, "o Compose deixou de exigir variáveis; revise este teste"
    assert required <= loop_names
    script = deploy_script()
    assert script.index(token_loop().strip()) < script.index("docker compose")


@pytest.mark.skipif(bash() is None, reason="bash indisponível")
def test_loop_generates_missing_or_empty_tokens_and_preserves_existing(tmp_path):
    env = tmp_path / ".env"
    keep = "k" * 40
    # Sem quebra de linha final e com um token vazio: os dois casos vistos na VPS.
    env.write_text(f"POSTGRES_PASSWORD=x\nBACKEND_WORKER_TOKEN=\nOTHER={keep}", encoding="utf-8")
    script = "set -euo pipefail\n" + token_loop()

    first = subprocess.run(
        [bash(), "-c", script], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    lines = env.read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines)
    assert values["POSTGRES_PASSWORD"] == "x"
    assert values["OTHER"] == keep
    for name in ("BACKEND_OPERATOR_TOKEN", "BACKEND_WORKER_TOKEN"):
        assert sum(line.startswith(f"{name}=") for line in lines) == 1
        assert re.fullmatch(r"[0-9a-f]{64}", values[name])
        assert values[name] not in first.stdout + first.stderr

    subprocess.run([bash(), "-c", script], cwd=tmp_path, check=True, capture_output=True)
    assert env.read_text(encoding="utf-8").splitlines() == lines
