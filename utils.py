import re
import ctypes
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPainter, QColor, QFont, QIcon, QPixmap
from PyQt6.QtWidgets import QWidget

from config import WDA_EXCLUDEFROMCAPTURE


def exclude_from_capture(widget: QWidget):
    """Ẩn cửa sổ khỏi trình chụp màn hình để không bị tự dịch lặp."""
    try:
        hwnd = int(widget.winId())
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def parse_version(ver: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", ver)]
    return tuple(nums) if nums else (0,)


def create_tray_icon() -> QIcon:
    """Tạo biểu tượng chữ D cho khay hệ thống mà không cần file ảnh ngoài."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#00897B"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(QFont("Segoe UI", 30, QFont.Weight.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "D")
    painter.end()
    return QIcon(pixmap)