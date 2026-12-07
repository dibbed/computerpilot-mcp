from types import SimpleNamespace

import pytest

from scripts.compare_filesystem import quantiles, verify_text


def test_quantiles_nearest_rank() -> None:
    assert quantiles([5.0, 1.0, 2.0, 3.0, 4.0]) == {"median_ms": 3.0, "p95_ms": 5.0}


def test_read_comparison_requires_exact_content() -> None:
    response = SimpleNamespace(is_error=False, structured_content={"ok": True, "content": "abc"}, content=[])
    verify_text(response, "abc")
    with pytest.raises(RuntimeError, match="different content"):
        verify_text(response, "abcd")
    response.structured_content["ok"] = False
    with pytest.raises(RuntimeError, match="failure"):
        verify_text(response, "abc")
