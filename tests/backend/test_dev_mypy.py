"""Catraca de tipos (review.md, seção 9): parser e veredito do mypy, e limite de type: ignore.

Nada aqui roda o mypy de verdade; a saída é sintética.
"""

import io
import re
import tokenize
import tomllib
from pathlib import Path

import pytest

from scripts.dev import MYPY_MAX_ERRORS, mypy_verdict, parse_mypy_error_count

ROOT = Path(__file__).resolve().parents[2]
# Linha de base de 06/12/2026: app.py (method-assign) e contracts/execution.py (assignment).
MAX_TYPE_IGNORES = 2
IGNORE = re.compile(r"#\s*type:\s*ignore\b")
INLINE_CONFIG = re.compile(r"^#\s*mypy:")
IGNORE_WITH_CODE_AND_REASON = re.compile(r"#\s*type:\s*ignore\[[a-z-]+(,\s*[a-z-]+)*\]\s+#\s*\S+")


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("Success: no issues found in 17 source files\n", 0),
        ("a.py:1: error: x  [misc]\nFound 14 errors in 8 files (checked 17 source files)\n", 14),
        ("a.py:1: error: x  [misc]\nFound 1 error in 1 file (checked 17 source files)\n", 1),
        ("Found 0 errors in 0 files\n", 0),
        ("", None),
        ("Traceback (most recent call last):\nModuleNotFoundError: mypy\n", None),
        ("note: Found 3 errors in prose, not the summary line\n", None),
        ("Found many errors in 3 files\n", None),
    ],
)
def test_parse_mypy_error_count(output, expected):
    assert parse_mypy_error_count(output) == expected


def test_ratchet_fails_above_the_limit_and_when_output_is_unreadable():
    ok, message = mypy_verdict(MYPY_MAX_ERRORS + 1)
    assert not ok and "acima do limite" in message
    ok, message = mypy_verdict(None)
    assert not ok and "interpretar" in message


def test_ratchet_passes_at_the_limit_and_asks_to_lower_it_when_below():
    ok, message = mypy_verdict(14, maximum=14)
    assert ok and "reduza" not in message
    ok, message = mypy_verdict(10, maximum=14)
    assert ok and "reduza MYPY_MAX_ERRORS" in message
    assert mypy_verdict(0, maximum=0)[0]


def test_final_limit_is_zero_errors():
    # A linha de base de 05/12 (14 erros) foi quitada em 06/12; subir a constante é burlar o gate.
    assert MYPY_MAX_ERRORS == 0


def comments_matching(path, pattern):
    source = path.read_text(encoding="utf-8")
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT and pattern.search(token.string):
            yield f"{path.relative_to(ROOT)}:{token.start[0]}", token.string


def comments_in_typed_code(pattern):
    found = []
    for folder in ("services/backend", "contracts"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            found.extend(comments_matching(path, pattern))
    return found


def all_type_ignores():
    return comments_in_typed_code(IGNORE)


def test_type_ignore_count_does_not_grow():
    found = all_type_ignores()
    assert len(found) <= MAX_TYPE_IGNORES, f"type: ignore novo (limite {MAX_TYPE_IGNORES}): {found}"


def test_every_type_ignore_has_code_and_reason():
    for where, comment in all_type_ignores():
        assert IGNORE_WITH_CODE_AND_REASON.search(comment), f"{where}: {comment}"


def test_no_inline_mypy_configuration_comments():
    # "# mypy: ignore-errors" silenciaria o arquivo inteiro sem passar pela catraca.
    assert comments_in_typed_code(INLINE_CONFIG) == []


def test_mypy_configuration_does_not_silence_errors():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["mypy"]
    assert config.get("warn_unused_ignores") is True
    assert not config.get("ignore_errors") and not config.get("disable_error_code")
    assert not config.get("overrides"), "overrides de mypy exigem revisão da catraca"
