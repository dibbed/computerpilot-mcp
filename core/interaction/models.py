"""Bounded, versioned native interaction data contracts."""

from __future__ import annotations

from pathlib import PureWindowsPath
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SurfaceKind = Literal["browser", "desktop"]
OpaqueId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
OwnerId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
NodeRef = Annotated[str, Field(min_length=1, max_length=100)]
ShortText = Annotated[str, Field(max_length=2000)]
AncestorIds = Annotated[tuple[Annotated[str, Field(min_length=1, max_length=500)], ...], Field(max_length=16)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class BrowserOpen(Contract):
    kind: Literal["browser"] = "browser"
    url: Annotated[str, Field(min_length=1, max_length=8192)]
    headless: bool = True

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if any(ord(char) < 33 or ord(char) == 127 for char in value) or "\\" in value:
            raise ValueError("URL contains an invalid character")
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None or parts.password is not None:
            raise ValueError("An explicit HTTP(S) URL without credentials is required")
        _ = parts.port
        return value


class DesktopAttach(Contract):
    kind: Literal["desktop"] = "desktop"
    pid: Annotated[int, Field(gt=0)]
    process_created: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    handle: Annotated[int, Field(gt=0)]
    session_id: Annotated[int, Field(ge=0)]
    modal_parent_handle: Annotated[int | None, Field(gt=0)] = None

    @model_validator(mode="after")
    def check_modal_identity(self) -> DesktopAttach:
        if self.modal_parent_handle == self.handle:
            raise ValueError("Modal and parent HWND must differ")
        return self


class DesktopLaunch(Contract):
    """Trusted local caller only. Never accept this from an untrusted planner."""

    kind: Literal["desktop_launch"] = "desktop_launch"
    executable: Annotated[str, Field(min_length=1, max_length=32767)]
    argv: Annotated[tuple[Annotated[str, Field(max_length=4096)], ...], Field(max_length=32)] = ()
    window_title: Annotated[str, Field(min_length=1, max_length=500)]
    timeout_sec: Annotated[float, Field(gt=0, le=30, allow_inf_nan=False)] = 10.0

    @model_validator(mode="after")
    def validate_executable(self) -> DesktopLaunch:
        path = PureWindowsPath(self.executable)
        if not path.is_absolute() or path.suffix.casefold() != ".exe" or len(path.drive) != 2:
            raise ValueError("An explicit local absolute Windows executable is required")
        if any("\x00" in value for value in (self.executable, self.window_title, *self.argv)):
            raise ValueError("NUL is not allowed in launch arguments")
        return self


class ExplorerAttach(Contract):
    """Trusted local read-only attachment to an exact Explorer test folder."""
    kind: Literal["explorer_attach"] = "explorer_attach"
    window: DesktopAttach
    test_root: Annotated[str, Field(min_length=4, max_length=4096)]

    @model_validator(mode="after")
    def check_root(self) -> ExplorerAttach:
        path = PureWindowsPath(self.test_root)
        if (
            not path.is_absolute() or len(path.drive) != 2 or path == PureWindowsPath(path.anchor)
            or ".." in path.parts or "\x00" in self.test_root or self.window.modal_parent_handle is not None
        ):
            raise ValueError("An exact local Explorer test folder and root HWND are required")
        return self


OpenRequest = Annotated[BrowserOpen | DesktopAttach | DesktopLaunch | ExplorerAttach, Field(discriminator="kind")]


class SurfaceRef(Contract):
    schema_version: Literal[1] = 1
    surface_id: OpaqueId
    owner: OwnerId
    epoch: OpaqueId
    kind: SurfaceKind


class SurfaceTab(Contract):
    page_id: Annotated[str, Field(pattern=r"^p[1-9][0-9]{0,15}$")]
    active: bool


class UINode(Contract):
    ref: NodeRef
    role: ShortText
    name: ShortText = ""
    identifier: ShortText = ""
    label: ShortText = ""
    text: Annotated[str, Field(max_length=4000)] = ""
    enabled: bool = True
    visible: bool = True
    sensitive: bool = False
    checked: bool | None = None
    expanded: bool | None = None
    selected: bool | None = None
    provenance: Literal["dom", "uia", "vision", "shell"]
    ancestors: AncestorIds = ()
    frame: Annotated[str, Field(pattern=r"^(?:[A-Za-z0-9_-]{1,100}(?:/[A-Za-z0-9_-]{1,100}){0,3})?$")] = ""


class DriverObservation(Contract):
    nodes: Annotated[tuple[UINode, ...], Field(max_length=5000)]
    truncated: bool = False


class Observation(Contract):
    schema_version: Literal[1] = 1
    surface: SurfaceRef
    snapshot_id: OpaqueId
    revision: Annotated[int, Field(ge=1)]
    nodes: Annotated[tuple[UINode, ...], Field(max_length=5000)]
    truncated: bool


class Locator(Contract):
    role: Annotated[str | None, Field(min_length=1, max_length=2000)] = None
    name: Annotated[str | None, Field(min_length=1, max_length=2000)] = None
    identifier: Annotated[str | None, Field(min_length=1, max_length=2000)] = None
    label: Annotated[str | None, Field(min_length=1, max_length=2000)] = None
    text: Annotated[str | None, Field(min_length=1, max_length=4000)] = None
    enabled: bool | None = None
    visible: bool | None = None
    ancestors: AncestorIds | None = None
    frame: Annotated[str | None, Field(pattern=r"^(?:[A-Za-z0-9_-]{1,100}(?:/[A-Za-z0-9_-]{1,100}){0,3})?$")] = None

    @model_validator(mode="after")
    def require_target(self) -> Locator:
        if all(getattr(self, field) is None for field in ("role", "name", "identifier", "label", "text", "enabled", "visible")):
            raise ValueError("A scoped semantic locator is required")
        return self

    def matches(self, node: UINode) -> bool:
        return all(
            getattr(self, field) is None or getattr(self, field) == getattr(node, field)
            for field in ("role", "name", "identifier", "label", "text", "enabled", "visible", "ancestors", "frame")
        )


class TargetRef(Contract):
    target_id: OpaqueId
    surface: SurfaceRef
    snapshot_id: OpaqueId
    revision: Annotated[int, Field(ge=1)]
    node_ref: NodeRef
