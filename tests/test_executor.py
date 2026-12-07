import io
import sys
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO, cast

import pytest

from core import artifacts
from core.executor import OutputCapture, _read_pipe, run_bounded


@pytest.mark.parametrize("explicit", [False, True])
def test_explicit_native_ownership_fails_closed_without_resource_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit: bool,
) -> None:
    from core import executor
    from core.process_ownership import NativeOwnershipRequiredError

    def denied(*args: object, **kwargs: object) -> object:
        assert kwargs["require_native"] is True
        raise NativeOwnershipRequiredError("fixture ownership unavailable")

    monkeypatch.setattr(executor, "spawn_owned_process", denied)
    monkeypatch.setattr(executor, "resource_requires_native_ownership", lambda: not explicit)
    with pytest.raises(NativeOwnershipRequiredError):
        run_bounded([sys.executable, "-c", "pass"], cwd=tmp_path, timeout_sec=1, require_native=explicit)


def test_explicit_native_ownership_does_not_skip_inherited_dispatch_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import executor
    from core.errors import ToolError

    def denied() -> bool:
        raise ToolError("workflow_dispatch_barrier_required", "Missing dispatch barrier")

    monkeypatch.setattr(executor, "resource_requires_native_ownership", denied)
    monkeypatch.setattr(executor, "spawn_owned_process", lambda *args, **kwargs: pytest.fail("denied process dispatched"))
    with pytest.raises(ToolError, match="Missing dispatch barrier"):
        run_bounded([sys.executable, "-c", "pass"], cwd=tmp_path, timeout_sec=1, require_native=True)


def test_reused_background_pid_closes_previous_capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import executor

    class FinishedProcess:
        pid = 8123
        ownership_backend = "test"

        def __init__(self) -> None:
            self.stdout = io.BytesIO()
            self.stderr = io.BytesIO()

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def poll(self) -> int:
            return 0

        def close_ownership(self) -> None:
            pass

    monkeypatch.setattr(executor, "spawn_owned_process", lambda *args, **kwargs: FinishedProcess())
    try:
        executor.start_background(["fake"], cwd=tmp_path, output_mode="tail")
        old = executor._BACKGROUND[8123]
        executor.start_background(["fake"], cwd=tmp_path, output_mode="tail")
        assert old.stdout.closed and old.stderr.closed
    finally:
        executor.close_background_captures()


def test_background_thread_start_failure_reaps_real_owned_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from core import executor
    from core.process_ownership import OwnedProcess

    spawned: list[OwnedProcess] = []
    original_spawn = executor.spawn_owned_process
    original_start = threading.Thread.start

    def spawn(*args: object, **kwargs: object) -> OwnedProcess:
        process = original_spawn([sys.executable, "-c", "import time;time.sleep(60)"], **kwargs)  # type: ignore[arg-type]
        spawned.append(process)
        return process

    def fail_reader(thread: threading.Thread) -> None:
        if getattr(thread, "_target", None) is executor._read_pipe:
            raise RuntimeError("fixture reader start failed")
        original_start(thread)

    monkeypatch.setattr(executor, "spawn_owned_process", spawn)
    monkeypatch.setattr(threading.Thread, "start", fail_reader)
    try:
        with pytest.raises(RuntimeError, match="fixture reader start failed"):
            executor.start_background([sys.executable, "-c", "pass"], cwd=tmp_path, output_mode="tail")
        assert len(spawned) == 1
        assert spawned[0].poll() is not None
        assert spawned[0].pid not in executor._BACKGROUND
    finally:
        for child in spawned:
            child.close_ownership()


def test_terminal_deadline_includes_spawn_overhead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typing import Any

    from core import executor

    original = executor.spawn_owned_process

    def delayed_spawn(*args: Any, **kwargs: Any) -> Any:
        process = original([sys.executable, "-c", "import time;time.sleep(.4)"], **kwargs)
        process.wait(timeout=10)
        return process

    monkeypatch.setattr(executor, "spawn_owned_process", delayed_spawn)
    result = run_bounded([sys.executable, "-c", "pass"], cwd=tmp_path, timeout_sec=.1)
    assert result["timed_out"] is True
    assert result["ok"] is False
    assert result["capture_complete"] is True


def test_final_capture_reuses_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(artifacts, "SETTINGS", replace(artifacts.SETTINGS, state_dir=tmp_path))
    capture = OutputCapture(None, "tail")
    try:
        capture.feed(b"a" * 2000000)
        first = capture.result("utf-8", delivery="auto")
        second = capture.result("utf-8", delivery="auto")
        assert first["path"] == second["path"]
        assert len(list((tmp_path / "artifacts").iterdir())) == 1
    finally:
        capture.close()
    assert Path(first["path"]).stat().st_size == 2000000


def test_large_process_auto_and_limited_capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(artifacts, "SETTINGS", replace(artifacts.SETTINGS, state_dir=tmp_path))
    result = run_bounded(
        [sys.executable, "-c", "import sys;sys.stdout.buffer.write(b'x'*2000000)"], cwd=tmp_path, timeout_sec=10, delivery="auto"
    )
    assert result["ok"] and result["capture_complete"]
    assert result["stdout"]["delivery"] == "file"
    assert Path(result["stdout"]["path"]).stat().st_size == 2000000
    capture = OutputCapture(10, "head")
    try:
        capture.feed(b"x" * 100)
        value = capture.result("utf-8", delivery="auto")
        assert value["truncated"] and value["total_bytes"] == 100
        assert value["text"] == "x" * 10
    finally:
        capture.close()


def test_reader_failure_recorded() -> None:
    class Broken:
        def read(self, size: int) -> bytes:
            raise OSError("read failure")

        def close(self) -> None:
            pass

    capture = OutputCapture(None, "tail")
    try:
        _read_pipe(cast(BinaryIO, Broken()), capture)
        assert capture.read_error == "OSError: read failure"
    finally:
        capture.close()


def test_capture_failure_not_reported_complete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import executor

    def fail(pipe: BinaryIO | None, capture: OutputCapture) -> None:
        capture.read_error = "injected drain failure"
        if pipe is not None:
            pipe.close()

    monkeypatch.setattr(executor, "_read_pipe", fail)
    result = run_bounded([sys.executable, "-c", "pass"], cwd=tmp_path, timeout_sec=5)
    assert not result["ok"]
    assert not result["capture_complete"]
    assert result["capture_error"] == "injected drain failure"
    assert result["stdout"]["final"] is False
