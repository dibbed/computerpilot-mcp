"""Scoped HWND client capture in the owned UIA watchdog worker."""
from __future__ import annotations

import ctypes
import io
from ctypes import wintypes
from typing import Any

from PIL import Image

from core.errors import ToolError
from core.interaction.models import DesktopAttach
from core.interaction.vision import MAX_PIXELS, PixelBox, crop_redacted_png
from tools.desktop.native import require_windows
from tools.desktop.uia import UIAutomationService


class _BitmapHeader(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
        ("planes", wintypes.WORD), ("bit_count", wintypes.WORD), ("compression", wintypes.DWORD),
        ("size_image", wintypes.DWORD), ("x_pixels_per_meter", wintypes.LONG), ("y_pixels_per_meter", wintypes.LONG),
        ("colors_used", wintypes.DWORD), ("colors_important", wintypes.DWORD),
    ]


def _function(dll: Any, name: str, args: list[Any], result: Any) -> Any:
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = result
    return fn


def _geometry(user: Any, hwnd: int) -> tuple[int, int, int, int]:
    rect, point = wintypes.RECT(), wintypes.POINT()
    visible = _function(user, "IsWindowVisible", [wintypes.HWND], wintypes.BOOL)
    iconic = _function(user, "IsIconic", [wintypes.HWND], wintypes.BOOL)
    client = _function(user, "GetClientRect", [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL)
    origin = _function(user, "ClientToScreen", [wintypes.HWND, ctypes.POINTER(wintypes.POINT)], wintypes.BOOL)
    if not visible(hwnd) or iconic(hwnd) or not client(hwnd, ctypes.byref(rect)) or not origin(hwnd, ctypes.byref(point)):
        raise ToolError("interaction_vision_geometry", "Owned client area is not available.")
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0 or width * height > MAX_PIXELS or max(width, height) > 8192:
        raise ToolError("interaction_vision_budget", "Owned client area exceeds the capture budget.")
    return point.x, point.y, width, height


def _print_client(user: Any, gdi: Any, hwnd: int, width: int, height: int) -> bytes:
    get_dc = _function(user, "GetDC", [wintypes.HWND], wintypes.HDC)
    release_dc = _function(user, "ReleaseDC", [wintypes.HWND, wintypes.HDC], ctypes.c_int)
    create_dc = _function(gdi, "CreateCompatibleDC", [wintypes.HDC], wintypes.HDC)
    delete_dc = _function(gdi, "DeleteDC", [wintypes.HDC], wintypes.BOOL)
    create_dib = _function(
        gdi, "CreateDIBSection",
        [wintypes.HDC, ctypes.POINTER(_BitmapHeader), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD],
        wintypes.HBITMAP,
    )
    select = _function(gdi, "SelectObject", [wintypes.HDC, wintypes.HANDLE], wintypes.HANDLE)
    delete_object = _function(gdi, "DeleteObject", [wintypes.HANDLE], wintypes.BOOL)
    print_window = _function(user, "PrintWindow", [wintypes.HWND, wintypes.HDC, wintypes.UINT], wintypes.BOOL)
    flush = _function(gdi, "GdiFlush", [], wintypes.BOOL)
    dc = get_dc(hwnd)
    if not dc:
        raise ToolError("interaction_vision_capture", "Unable to acquire the owned client DC.")
    memory, bitmap, old = None, None, None
    try:
        memory = create_dc(dc)
        if not memory:
            raise ToolError("interaction_vision_capture", "Unable to allocate the capture DC.")
        header = _BitmapHeader()
        header.size, header.width, header.height, header.planes, header.bit_count = ctypes.sizeof(header), width, -height, 1, 32
        bits = ctypes.c_void_p()
        bitmap = create_dib(dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise ToolError("interaction_vision_capture", "Unable to allocate bounded capture pixels.")
        old = select(memory, bitmap)
        if not old or old == ctypes.c_void_p(-1).value:
            raise ToolError("interaction_vision_capture", "Unable to bind capture pixels.")
        if not print_window(hwnd, memory, 3) or not flush():
            raise ToolError("interaction_vision_capture", "Owned window could not render its client area.")
        image = Image.frombytes("RGB", (width, height), ctypes.string_at(bits.value, width * height * 4), "raw", "BGRX")
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    finally:
        if memory and old and old != ctypes.c_void_p(-1).value:
            select(memory, old)
        if bitmap:
            delete_object(bitmap)
        if memory:
            delete_dc(memory)
        release_dc(hwnd, dc)


def _masks(tree: dict[str, Any], geometry: tuple[int, int, int, int]) -> list[PixelBox]:
    if tree["has_more"]:
        raise ToolError("interaction_vision_scope", "Incomplete UIA tree cannot establish capture masking.")
    x, y, width, height = geometry
    masks = []
    for item in tree["items"]:
        if not item.get("is_password") and item.get("control_type") not in {"EditControl", "DocumentControl", "ComboBoxControl"}:
            continue
        rect = item.get("rect")
        if not isinstance(rect, dict) or any(type(rect.get(k)) is not int for k in ("left", "top", "right", "bottom")):
            raise ToolError("interaction_vision_geometry", "Sensitive control rectangle is unavailable.")
        left, top = max(0, rect["left"] - x), max(0, rect["top"] - y)
        right, bottom = min(width, rect["right"] - x), min(height, rect["bottom"] - y)
        if left < right and top < bottom:
            masks.append(PixelBox(x=left, y=top, width=right-left, height=bottom-top))
    return masks


def capture_client(window: DesktopAttach, crop: PixelBox, service: UIAutomationService) -> bytes:
    from tools.desktop.interaction_adapter import verify_window

    require_windows()
    user = ctypes.WinDLL("user32", use_last_error=True)
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    dpi_context = _function(user, "SetThreadDpiAwarenessContext", [ctypes.c_void_p], ctypes.c_void_p)
    previous = dpi_context(ctypes.c_void_p(-4))
    if not previous:
        raise ToolError("interaction_vision_geometry", "Per-monitor physical coordinates are unavailable.")
    try:
        locator = verify_window(window, service)
        geometry = _geometry(user, window.handle)
        if crop.x + crop.width > geometry[2] or crop.y + crop.height > geometry[3]:
            raise ToolError("interaction_vision_geometry", "Capture crop lies outside the owned client.")
        before = _masks(service.interaction_snapshot(locator, limit=5000), geometry)
        png = _print_client(user, gdi, window.handle, geometry[2], geometry[3])
        verify_window(window, service)
        if _geometry(user, window.handle) != geometry:
            raise ToolError("interaction_vision_geometry", "Owned client geometry changed during capture.")
        after = _masks(service.interaction_snapshot(locator, limit=5000), geometry)
        # Reject changes rather than assuming old/new rectangles cover all
        # possible intermediate content while the app was rendering.
        if set(mask.model_dump_json() for mask in before) != set(mask.model_dump_json() for mask in after):
            raise ToolError("interaction_vision_scope", "Sensitive regions changed during capture.")
        return crop_redacted_png(png, crop, before)
    finally:
        dpi_context(previous)
