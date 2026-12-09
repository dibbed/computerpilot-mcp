from typing import Any, cast

import pytest
from test_desktop_uia import FakeBackend, Node

from core.errors import ToolError
from tools.desktop.uia import ElementLocator, NativeUIABackend, UIAutomationService, WindowLocator


class Apartment:
    def InitializeUIAutomationInCurrentThread(self) -> None:
        pass

    def UninitializeUIAutomationInCurrentThread(self) -> None:
        pass


class ExactBackend(FakeBackend, NativeUIABackend):
    def __init__(self) -> None:
        FakeBackend.__init__(self)
        self._automation = cast(Any, Apartment())
        self.lookups: list[tuple[int, int]] = []

    def windows(self) -> list[Node]:
        raise AssertionError("Exact interaction must not enumerate unrelated windows.")

    def window_from_handle(self, handle: int, pid: int) -> Node:
        self.lookups.append((handle, pid))
        return self.window


def test_exact_interaction_uses_only_bound_root() -> None:
    backend = ExactBackend()
    service = UIAutomationService(backend)
    window = WindowLocator(pid=1, handle=10)
    service.interaction_verify_window(window)
    page, count = service._find_raw(window, ElementLocator(automation_id="save"), interaction=True)
    assert count == 1 and page[0][0] is backend.window.children[0]
    assert backend.lookups == [(10, 1), (10, 1)]
    with pytest.raises(ToolError, match=r"window|Window"):
        service.interaction_verify_window(WindowLocator(pid=2, handle=10))
