from __future__ import annotations

import io
import json
import sys
from unittest.mock import patch

import pytest

from scripts.audit_locked_dependencies import query_lock, registry_packages

pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="Optional TOML lock audit requires Python 3.11+")

LOCK = b"""
[[package]]
name = "sample"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
[[package]]
name = "sample"
version = "2.0"
source = { registry = "https://pypi.org/simple" }
[[package]]
name = "local"
version = "1.0"
source = { virtual = "." }
"""


def test_preserves_multiple_platform_versions() -> None:
    assert registry_packages(LOCK) == [("sample", "1.0"), ("sample", "2.0")]


def test_lock_audit_keeps_findings_bound_to_exact_version() -> None:
    payload = {"results": [{"vulns": [{"id": "TEST-1"}]}, {}]}
    with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(payload).encode())):
        result = query_lock(LOCK)
    assert result["package_count"] == 2
    assert result["results"][0]["advisory_ids"] == ["TEST-1"]
    assert result["results"][1]["advisory_ids"] == []


def test_incomplete_response_is_not_clean_audit() -> None:
    with patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"results": [{}]}')):
        with pytest.raises(ValueError, match="incomplete"):
            query_lock(LOCK)
