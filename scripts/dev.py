"""Comandos iguais para Windows, Linux e macOS: uv run python -m scripts.dev check."""

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*command: str):
    subprocess.run(command, cwd=ROOT, check=True)


MYPY_MAX_ERRORS = 0  # catraca (review.md, seção 9): só pode diminuir; ao reduzir erros, baixe-a


def parse_mypy_error_count(output: str) -> int | None:
    """Número de erros da saída do mypy; None se a saída não puder ser interpretada."""
    if re.search(r"^Success: no issues found", output, re.MULTILINE):
        return 0
    found = re.search(r"^Found (\d+) errors? in ", output, re.MULTILINE)
    return int(found.group(1)) if found else None


def mypy_verdict(count: int | None, maximum: int = MYPY_MAX_ERRORS) -> tuple[bool, str]:
    """(aprovado, mensagem) da catraca do mypy para a contagem observada."""
    if count is None:
        return False, "mypy: não foi possível interpretar a saída (sem contagem de erros)."
    if count > maximum:
        return False, f"mypy: {count} erros, acima do limite {maximum} (MYPY_MAX_ERRORS)."
    if count < maximum:
        return True, (
            f"mypy: {count} erros, abaixo do limite {maximum}; reduza MYPY_MAX_ERRORS em "
            "scripts/dev.py para travar o ganho."
        )
    return True, f"mypy: {count} erros (limite {maximum})."


def check_mypy():
    """mypy em services/backend como catraca (review.md, seção 9): falha se piorar."""
    result = subprocess.run(
        (sys.executable, "-m", "mypy"), cwd=ROOT, check=False, capture_output=True, text=True
    )
    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    ok, message = mypy_verdict(parse_mypy_error_count(result.stdout + result.stderr))
    print(message, file=sys.stdout if ok else sys.stderr)
    if not ok:
        raise subprocess.CalledProcessError(result.returncode or 1, "mypy")


def run_mutation():
    """Mutação sob demanda (review.md, seção 2): configuração em [tool.mutmut]; não é gate de CI."""
    try:
        run(sys.executable, "-m", "mutmut", "run")
    finally:
        # Sobreviventes são o resultado esperado; o resumo é impresso mesmo se o run falhar.
        subprocess.run((sys.executable, "-m", "mutmut", "results"), cwd=ROOT, check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "setup",
            "up",
            "down",
            "demo",
            "demo-compose",
            "check",
            "test-backend",
            "test-documents",
            "test-integration",
            "test-coverage",
            "mutation",
            "serve",
        ],
    )
    args = parser.parse_args()
    python = sys.executable
    try:
        if args.command == "setup":
            run("uv", "sync", "--locked")
        elif args.command in {"up", "down", "demo-compose"}:
            if not shutil.which("docker"):
                parser.exit(
                    1, "Docker não encontrado. Use a demo local ou instale Docker Compose.\n"
                )
            from scripts.chat import load

            config = ROOT / ".env"
            if not config.exists():
                config = ROOT / "data/chat.env"
            if not config.exists():
                parser.exit(1, "Execute scripts.chat setup ou configure .env com senha e tokens.\n")
            if config == ROOT / "data/chat.env":
                load(config)
            compose = ("docker", "compose", "--env-file", str(config), "-f", "infra/compose.yml")
            if config == ROOT / "data/chat.env":
                compose += ("--project-name", "ciia-chat-local")
            if args.command == "up":
                run(*compose, "up", "--build", "--wait")
            elif args.command == "down":
                run(*compose, "down")
            else:
                run(
                    *compose, "exec", "-T", "backend", "python", "-m", "scripts.demo", "--seed-only"
                )
                run(
                    *compose,
                    "exec",
                    "-T",
                    "backend",
                    "python",
                    "-m",
                    "scripts.demo",
                    "--url",
                    "http://127.0.0.1:8000",
                )
        elif args.command == "demo":
            run(python, "-m", "scripts.demo")
        elif args.command == "serve":
            run(
                python,
                "-m",
                "uvicorn",
                "services.backend.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
                "--no-access-log",
            )
        elif args.command == "check":
            run(python, "-m", "ruff", "check", ".")
            run(python, "-m", "ruff", "format", "--check", ".")
            run(python, "-c", "from importlinter.cli import lint_imports_command as c; c()")
            run(python, "-m", "scripts.validate_repository")
            check_mypy()
            run(python, "-m", "pytest")
        elif args.command == "test-coverage":
            run(
                python,
                "-m",
                "pytest",
                "tests/backend",
                "tests/integration",
                "--cov=services/backend",
                "--cov-branch",
                "--cov-report=term-missing:skip-covered",
                "--cov-report=xml",
                "--cov-fail-under=94",
            )
        elif args.command == "mutation":
            run_mutation()
        else:
            run(python, "-m", "pytest", "tests/" + args.command.removeprefix("test-"))
    except FileNotFoundError as exc:
        parser.exit(1, f"Comando ausente: {exc.filename}. Consulte docs/getting-started.md.\n")
    except subprocess.CalledProcessError as exc:
        parser.exit(
            exc.returncode, f"Comando falhou (código {exc.returncode}). Veja o erro acima.\n"
        )


if __name__ == "__main__":
    main()
