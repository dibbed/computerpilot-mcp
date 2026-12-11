"""The existing loader remains authoritative; candidate failures never retry."""
from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from core import native_acceleration as native

NAME = "interaction_match_indices_v1"


@pytest.fixture(autouse=True)
def clear() -> Iterator[None]:
    native._load_native.cache_clear()
    native._observed_states.clear()
    native._candidate_observations.clear()
    yield
    native._load_native.cache_clear()
    native._observed_states.clear()
    native._candidate_observations.clear()


def fake_wheel(**fields: object) -> SimpleNamespace:
    return SimpleNamespace(API_VERSION=1, changed_bytes=lambda a, b: 0,
                           scan_json_depth_utf8=lambda a, b: 0, **fields)


def test_health_never_imports_and_old_wheel_retains_legacy_api(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    wheel = fake_wheel()

    def load() -> SimpleNamespace:
        calls.append("load")
        return wheel

    monkeypatch.setattr(native, "_import_native", load)
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "rust")
    assert native.interaction_candidate_status()["production_enabled"] is False
    assert not calls
    assert native.native_kernels() is wheel
    with pytest.raises(native.NativeBackendUnavailable):
        native.interaction_candidate_kernel(NAME)
    assert calls == ["load"]


@pytest.mark.parametrize("mode", ["auto", "rust"])
@pytest.mark.parametrize("revision", [None, 0, 2, True, "1"])
def test_candidate_revision_is_independent_of_existing_api(monkeypatch: pytest.MonkeyPatch, mode: str, revision: object) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", mode)
    monkeypatch.setattr(native, "_import_native", lambda: fake_wheel(
        INTERACTION_CANDIDATE_API=1, INTERACTION_MATCH_REVISION=revision, interaction_match_indices_v1=lambda raw: [],
    ))
    with pytest.raises(native.NativeBackendUnavailable):
        native.interaction_candidate_kernel(NAME)


def test_one_native_failure_no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bytes] = []

    def fail(raw: bytes) -> list[int]:
        calls.append(raw)
        raise RuntimeError("private diagnostic")

    monkeypatch.setenv("MCP_NATIVE_BACKEND", "auto")
    monkeypatch.setattr(native, "_import_native", lambda: fake_wheel(
        INTERACTION_CANDIDATE_API=1, INTERACTION_MATCH_REVISION=1, interaction_match_indices_v1=fail,
    ))
    kernel = native.interaction_candidate_kernel(NAME)
    with pytest.raises(native.NativeCandidateExecutionError, match="no fallback") as error:
        kernel(b"packet")
    assert "private diagnostic" not in str(error.value)
    assert calls == [b"packet"]


def test_python_mode_and_unavailable_auto_do_not_run_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable() -> SimpleNamespace:
        raise ImportError("not installed")

    monkeypatch.setattr(native, "_import_native", unavailable)
    for mode in ("python", "auto", "rust"):
        monkeypatch.setenv("MCP_NATIVE_BACKEND", mode)
        with pytest.raises(native.NativeBackendUnavailable):
            native.interaction_candidate_kernel(NAME)


_ALL_CANDIDATES = (
    ("interaction_match_indices_v1", "INTERACTION_MATCH_REVISION"),
    ("interaction_reuse_indices_v1", "INTERACTION_REUSE_REVISION"),
    ("interaction_batch_indices_v1", "INTERACTION_BATCH_REVISION"),
    ("interaction_clip_rects_v1", "INTERACTION_CLIP_REVISION"),
    ("interaction_transform_rects_v1", "INTERACTION_TRANSFORM_REVISION"),
    ("interaction_redaction_mask_v1", "INTERACTION_REDACTION_REVISION"),
)


@pytest.mark.parametrize(("symbol", "rev_attr"), _ALL_CANDIDATES)
def test_all_candidate_symbols_enforce_api_revision_and_panic_safety(
    monkeypatch: pytest.MonkeyPatch, symbol: str, rev_attr: str,
) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "auto")
    native._load_native.cache_clear()
    monkeypatch.setattr(native, "_import_native", lambda: fake_wheel(
        INTERACTION_CANDIDATE_API=2, **{rev_attr: 1, symbol: lambda raw: []},
    ))
    with pytest.raises(native.NativeBackendUnavailable):
        native.interaction_candidate_kernel(symbol)

    native._load_native.cache_clear()
    monkeypatch.setattr(native, "_import_native", lambda: fake_wheel(
        INTERACTION_CANDIDATE_API=1, **{rev_attr: 1, symbol: "not-callable"},
    ))
    with pytest.raises(native.NativeBackendUnavailable):
        native.interaction_candidate_kernel(symbol)

    class PanicException(BaseException):
        __module__ = "pyo3_runtime"

    calls = 0

    def panic(raw: bytes) -> object:
        nonlocal calls
        calls += 1
        raise PanicException("rust panic detail")

    native._load_native.cache_clear()
    monkeypatch.setattr(native, "_import_native", lambda: fake_wheel(
        INTERACTION_CANDIDATE_API=1, **{rev_attr: 1, symbol: panic},
    ))
    kernel = native.interaction_candidate_kernel(symbol)
    with pytest.raises(native.NativeCandidateExecutionError, match="no fallback") as err:
        kernel(b"abc")
    assert "rust panic detail" not in str(err.value)
    assert calls == 1
    with pytest.raises(ValueError, match="packet"):
        kernel(b"x" * (16 * 1024 * 1024 + 1))


def test_legacy_api_mismatch_auto_fallback_vs_strict_rust_and_invalid_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(native, "_import_native", lambda: SimpleNamespace(API_VERSION=2))
    native._load_native.cache_clear()
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "auto")
    assert native.native_kernels() is None
    assert native.native_backend_status()["selected"] == "python"

    native._load_native.cache_clear()
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "rust")
    with pytest.raises(native.NativeBackendUnavailable):
        native.native_kernels()

    native._load_native.cache_clear()
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "invalid_backend")
    with pytest.raises(native.NativeBackendUnavailable):
        native.native_kernels()
