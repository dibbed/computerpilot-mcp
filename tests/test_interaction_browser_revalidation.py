"""Regression for one-roundtrip exact DOM identity and bounded verification polling."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.interaction.engine import NotDispatched
from core.interaction.models import UINode
from tools.browser import interaction_adapter as adapter


@pytest.mark.parametrize(("probe", "visible", "enabled", "kind", "expected"), [
    ([[], True], True, True, "text", None),
    ([[], False], True, True, "text", "interaction_stale_target"),
    ([[], True], False, True, "text", "interaction_stale_target"),
    ([[], True], False, RuntimeError("secondary read"), "text", "interaction_stale_target"),
    ([[], True], True, False, "text", "interaction_stale_target"),
    ([[], True], True, True, "password", "interaction_sensitive_target"),
])
def test_exact_revalidation_uses_one_locator_probe(
    monkeypatch: pytest.MonkeyPatch, probe: list[object], visible: bool,
    enabled: bool | RuntimeError, kind: str, expected: str | None,
) -> None:
    page = object()
    manager = SimpleNamespace(semantic_generation=lambda sid: 1)
    driver = adapter.BrowserInteractionDriver(manager)  # type: ignore[arg-type]
    binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
    enabled_read = AsyncMock(side_effect=enabled) if isinstance(enabled, RuntimeError) else AsyncMock(return_value=enabled)
    handle = SimpleNamespace(is_visible=AsyncMock(return_value=visible), is_enabled=enabled_read,
                             get_attribute=AsyncMock(return_value=kind))
    prepared = adapter.BrowserPrepared(handle, 1, page)
    node = UINode(ref="n1", role="textbox", name="Fixture", provenance="dom")
    locator = SimpleNamespace(evaluate_all=AsyncMock(return_value=probe))
    monkeypatch.setattr(adapter, "_locator", lambda *args: locator)
    monkeypatch.setattr(driver, "_page", lambda value: page)
    monkeypatch.setattr(driver, "_scope", AsyncMock(return_value=page))
    monkeypatch.setattr(driver, "_live_locator", AsyncMock(side_effect=AssertionError("redundant exact lookup")))
    if expected is None:
        assert asyncio.run(driver._revalidate(binding, prepared, node)) is page
    else:
        with pytest.raises(NotDispatched) as exc:
            asyncio.run(driver._revalidate(binding, prepared, node))
        assert exc.value.code == expected
    locator.evaluate_all.assert_awaited_once()
    assert locator.evaluate_all.await_args.args[1] is handle
    if expected == "interaction_stale_target":
        handle.get_attribute.assert_not_awaited()


@pytest.mark.parametrize("probe", [[["group"], True], [["other"], True], [["group"], False], None])
def test_prepare_resolves_unique_ancestry_in_one_read(monkeypatch: pytest.MonkeyPatch, probe: object) -> None:
    page = object()
    driver = adapter.BrowserInteractionDriver()
    binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
    node = UINode(ref="n1", role="textbox", name="Name", ancestors=("group",), provenance="dom")
    locator = SimpleNamespace(evaluate_all=AsyncMock(return_value=probe),
                              count=AsyncMock(side_effect=AssertionError("separate count RPC")))
    monkeypatch.setattr(adapter, "_locator", lambda *args: locator)
    if probe == [["group"], True]:
        assert asyncio.run(driver._live_locator(binding, page, node)) is locator
    else:
        with pytest.raises(NotDispatched) as exc:
            asyncio.run(driver._live_locator(binding, page, node))
        assert exc.value.code == "interaction_target_changed"
    locator.evaluate_all.assert_awaited_once()


def test_cancel_at_locator_completion_cannot_return_a_target(monkeypatch: pytest.MonkeyPatch) -> None:
    async def exercise() -> None:
        page = object()
        driver = adapter.BrowserInteractionDriver()
        binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
        node = UINode(ref="n1", role="textbox", name="Name", provenance="dom")

        async def resolve(*args: object) -> list[object]:
            task.cancel()
            return [[], True]

        monkeypatch.setattr(adapter, "_locator", lambda *args: SimpleNamespace(evaluate_all=resolve))
        task = asyncio.create_task(driver._live_locator(binding, page, node))
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())


@pytest.mark.parametrize("cancel", [False, True])
def test_revalidation_overlaps_native_reads_after_identity(monkeypatch: pytest.MonkeyPatch, cancel: bool) -> None:
    async def exercise() -> None:
        page = object()
        driver = adapter.BrowserInteractionDriver(SimpleNamespace(semantic_generation=lambda sid: 1))  # type: ignore[arg-type]
        binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
        node = UINode(ref="n1", role="button", name="Submit", provenance="dom")
        started = asyncio.Event()
        settled: set[str] = set()
        locator = SimpleNamespace(evaluate_all=AsyncMock(return_value=[[], True]))
        monkeypatch.setattr(adapter, "_locator", lambda *args: locator)
        monkeypatch.setattr(driver, "_page", lambda value: page)

        async def read(name: str) -> bool:
            locator.evaluate_all.assert_awaited_once()
            try:
                if name == "enabled":
                    started.set()
                async with asyncio.timeout(1):
                    await started.wait()
                    if cancel:
                        await asyncio.Event().wait()
                return True
            finally:
                settled.add(name)

        handle = SimpleNamespace(is_visible=lambda: read("visible"), is_enabled=lambda: read("enabled"),
                                 get_attribute=AsyncMock(return_value="text"))
        task = asyncio.create_task(driver._revalidate(binding, adapter.BrowserPrepared(handle, 1, page), node))
        if cancel:
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            handle.get_attribute.assert_not_awaited()
        else:
            assert await task is page
            handle.get_attribute.assert_awaited_once_with("type")
        assert settled == {"visible", "enabled"}

    asyncio.run(exercise())


def test_false_predicate_polls_are_bounded_without_shortening_stability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = adapter.BrowserInteractionDriver()
    page = object()
    binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
    request = SimpleNamespace(expected=SimpleNamespace(locator=SimpleNamespace(frame=None)))
    values = iter([False, False, False, False, True, True])
    sleeps: list[float] = []
    now = [0.0]

    async def sleep(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr(adapter, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(adapter, "asyncio", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(driver, "_page", lambda value: page)
    monkeypatch.setattr(driver, "_scope", AsyncMock(return_value=page))
    monkeypatch.setattr(adapter, "_matches_expected", AsyncMock(side_effect=lambda *args: next(values)))
    asyncio.run(driver._verify_transition(binding, page, request, 10.0))  # type: ignore[arg-type]
    assert sleeps == [.01, .01, .01, .05, .05]


def test_predispatch_read_timeout_is_not_dispatched(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.interaction.actions import Expectation
    from core.interaction.models import Locator

    driver = adapter.BrowserInteractionDriver()
    page = object()
    binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
    request = SimpleNamespace(expected=Expectation(
        locator=Locator(role="button", name="Fixture"), property="in_viewport", equals="true",
    ))
    monkeypatch.setattr(driver, "_scope", AsyncMock(return_value=page))
    monkeypatch.setattr(adapter, "_matches_expected", AsyncMock(side_effect=TimeoutError("synthetic private value")))
    with pytest.raises(NotDispatched) as exc:
        asyncio.run(driver._check_precondition(binding, page, request, 10.0))  # type: ignore[arg-type]
    assert exc.value.code == "interaction_precondition_failed"
    assert "synthetic private value" not in str(exc.value)


@pytest.mark.parametrize(("probe", "visible", "kind", "connected", "error", "read"), [
    ([1, True, []], True, "text", True, None, True),
    ([1, True, []], False, "text", True, None, False),
    ([2, False, []], True, "text", True, "interaction_ambiguous_expectation", False),
    ([1, False, []], True, "text", True, "interaction_stale_target", False),
    ([1, True, ["different"]], True, "text", True, "interaction_stale_target", False),
    ([1, True, []], True, "password", True, "interaction_sensitive_value", False),
    ([1, True, []], True, "text", False, "interaction_stale_target", True),
])
def test_held_probe_overlaps_only_metadata_and_preserves_guards(
    monkeypatch: pytest.MonkeyPatch, probe: list[object], visible: bool,
    kind: str, connected: bool, error: str | None, read: bool,
) -> None:
    from core.interaction.actions import Expectation
    from core.interaction.models import Locator

    async def exercise() -> None:
        identity_started, visibility_started = asyncio.Event(), asyncio.Event()

        async def identity(*args: object) -> list[object]:
            identity_started.set()
            await asyncio.wait_for(visibility_started.wait(), timeout=1.0)
            return probe

        async def visibility() -> bool:
            visibility_started.set()
            await asyncio.wait_for(identity_started.wait(), timeout=1.0)
            return visible

        handle = SimpleNamespace(is_visible=AsyncMock(side_effect=visibility),
                                 get_attribute=AsyncMock(return_value=kind),
                                 input_value=AsyncMock(return_value="fixture"),
                                 evaluate=AsyncMock(return_value=connected))
        locator = SimpleNamespace(evaluate_all=AsyncMock(side_effect=identity))
        monkeypatch.setattr(adapter, "_locator", lambda *args: locator)
        expected = Expectation(locator=Locator(identifier="fixture", ancestors=()),
                               property="value", equals="fixture")
        if error is None:
            assert await adapter._matches_expected(object(), expected, 3000, handle) is visible
        else:
            with pytest.raises(NotDispatched) as exc:
                await adapter._matches_expected(object(), expected, 3000, handle)
            assert exc.value.code == error
        assert handle.input_value.await_count == int(read)
        assert handle.evaluate.await_count == int(read)
        if not read and kind != "password":
            handle.get_attribute.assert_not_awaited()

    asyncio.run(exercise())


def test_held_probe_cancels_both_reads_on_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.interaction.actions import Expectation
    from core.interaction.models import Locator

    async def exercise() -> None:
        cancelled: set[str] = set()

        async def blocked(name: str) -> None:
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.add(name)

        locator = SimpleNamespace(evaluate_all=AsyncMock(side_effect=lambda *a: None))
        async def identity(*args: object) -> None:
            await blocked("identity")

        async def visibility() -> None:
            await blocked("visibility")

        locator.evaluate_all = AsyncMock(side_effect=identity)
        handle = SimpleNamespace(is_visible=AsyncMock(side_effect=visibility), input_value=AsyncMock())
        monkeypatch.setattr(adapter, "_locator", lambda *args: locator)
        expected = Expectation(locator=Locator(identifier="fixture"), property="value", equals="fixture")
        with pytest.raises(TimeoutError):
            await adapter._matches_expected(object(), expected, 50, handle)
        assert cancelled == {"identity", "visibility"}
        handle.input_value.assert_not_awaited()

    asyncio.run(exercise())


@pytest.mark.parametrize(("probe", "kind", "visibility_error", "error", "read"), [
    ([1, True, []], "checkbox", False, None, True),
    ([1, True, []], "text", False, "interaction_expectation_unsupported", False),
    ([1, False, []], "checkbox", True, "interaction_stale_target", False),
])
def test_held_checked_probe_preserves_error_precedence(
    monkeypatch: pytest.MonkeyPatch, probe: list[object], kind: str,
    visibility_error: bool, error: str | None, read: bool,
) -> None:
    from core.interaction.actions import Expectation
    from core.interaction.models import Locator

    handle = SimpleNamespace(
        is_visible=AsyncMock(side_effect=RuntimeError("private") if visibility_error else None, return_value=True),
        get_attribute=AsyncMock(return_value=kind),
        is_checked=AsyncMock(return_value=True), evaluate=AsyncMock(return_value=True),
    )
    locator = SimpleNamespace(evaluate_all=AsyncMock(return_value=probe))
    monkeypatch.setattr(adapter, "_locator", lambda *args: locator)
    expected = Expectation(locator=Locator(identifier="fixture"), property="checked", equals="true")
    if error is None:
        assert asyncio.run(adapter._matches_expected(object(), expected, 1000, handle)) is True
    else:
        with pytest.raises(NotDispatched) as exc:
            asyncio.run(adapter._matches_expected(object(), expected, 1000, handle))
        assert exc.value.code == error
        assert "private" not in str(exc.value)
    assert handle.is_checked.await_count == int(read)
