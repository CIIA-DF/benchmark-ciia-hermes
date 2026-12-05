"""Catraca de tamanho dos módulos do backend (review.md, seção 9).

app.py e execution.py não podem crescer além da linha de base de 03/12/2026; os demais
módulos ficam em até 400 linhas. Ao adicionar funcionalidade, extraia um módulo novo.
"""

from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2] / "services" / "backend"
BASELINES = {"app.py": 827, "execution.py": 1286}
DEFAULT_LIMIT = 400


@pytest.mark.parametrize("path", sorted(BACKEND.glob("*.py")), ids=lambda path: path.name)
def test_backend_module_does_not_grow_beyond_its_limit(path):
    lines = len(path.read_text(encoding="utf-8").splitlines())
    limit = BASELINES.get(path.name, DEFAULT_LIMIT)
    assert lines <= limit, f"{path.name}: {lines} linhas (limite {limit})"


def test_baselines_point_to_existing_modules():
    assert all((BACKEND / name).is_file() for name in BASELINES)
