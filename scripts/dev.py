"""Comandos iguais para Windows, Linux e macOS: uv run python -m scripts.dev check."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*command: str):
    subprocess.run(command, cwd=ROOT, check=True)


def report_mypy():
    """mypy em services/backend (review.md, seção 8): informativo, só imprime a linha de base."""
    result = subprocess.run(
        (sys.executable, "-m", "mypy"), cwd=ROOT, check=False, capture_output=True, text=True
    )
    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    print(f"mypy (informativo, não barra o check): código de saída {result.returncode}.")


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
            report_mypy()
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
