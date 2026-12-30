import re
import sys
import ctypes
from ctypes import wintypes

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL

    try:
        _dwmapi = ctypes.windll.dwmapi
        _dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    except Exception:
        _dwmapi = None
else:
    _user32 = None
    _dwmapi = None


def parse_version(ver_str: str) -> tuple[int, ...]:
    """Chuyển chuỗi phiên bản (ví dụ 'v1.2.3' hoặc '1.2.3') thành tuple số nguyên để so sánh."""
    cleaned = str(ver_str or "").strip().lstrip("vV")
    parts = [int(x) for x in re.findall(r"\d+", cleaned)]
    return tuple(parts) if parts else (0,)


def create_tray_icon() -> QIcon:
    """Tạo icon dự phòng cho khay hệ thống khi không tìm thấy file assets/app_icon.ico."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QColor("#0F172A"))
    painter.setPen(QColor("#38BDF8"))
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)

    painter.setPen(QColor("#38BDF8"))
    painter.setFont(QFont("Segoe UI", 30, QFont.Weight.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "D")
    painter.end()

    return QIcon(pixmap)


def is_win11() -> bool:
    return sys.platform == "win32" and sys.getwindowsversion().build >= 22000


def apply_rounded_window(widget) -> bool:
    """Bo góc tròn native bằng Windows 11 DWM (không cần WA_TranslucentBackground / WS_EX_LAYERED)."""
    if not is_win11() or _dwmapi is None:
        return False
    try:
        hwnd = wintypes.HWND(int(widget.winId()))
        pref = ctypes.c_int(DWMWCP_ROUND)
        hr = _dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
        return hr == 0
    except Exception:
        return False


def set_exclude_from_capture(widget, enabled: bool) -> bool:
    """Chỉ gọi SetWindowDisplayAffinity khi trạng thái hoặc HWND thực sự thay đổi."""
    if _user32 is None:
        return False
    try:
        hwnd_val = int(widget.winId())
        state = (hwnd_val, bool(enabled))
        prev = getattr(widget, "_capture_state", None)
        if not enabled and prev is None:
            return True
        if prev == state:
            return True
        affinity = WDA_EXCLUDEFROMCAPTURE if enabled else WDA_NONE
        ok = bool(_user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd_val), affinity))
        if ok:
            widget._capture_state = state
        return ok
    except Exception:
        return False


def exclude_from_capture(widget) -> bool:
    """Giữ tương thích với các chỗ gọi cũ."""
    return set_exclude_from_capture(widget, True)


def get_window_physical_rect(widget) -> dict | None:
    """Lấy tọa độ pixel vật lý chuẩn Windows để so khớp chính xác với vùng OCR của mss."""
    if _user32 is None:
        return None
    try:
        rect = wintypes.RECT()
        hwnd = wintypes.HWND(int(widget.winId()))
        if _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return {
                "left": int(rect.left),
                "top": int(rect.top),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top),
            }
    except Exception:
        pass
    return None


def rects_intersect(a: dict, b: dict, pad: int = 8) -> bool:
    return not (
        a["left"] + a["width"] + pad <= b["left"]
        or b["left"] + b["width"] + pad <= a["left"]
        or a["top"] + a["height"] + pad <= b["top"]
        or b["top"] + b["height"] + pad <= a["top"]
    )
