import ctypes
from ctypes import wintypes

from PyQt6.QtCore import Qt, QRect, QPoint, QPointF, QEvent, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QFont, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QWidget,
    QLabel,
    QFrame,
    QScrollArea,
    QVBoxLayout,
    QPushButton,
)

from ui_window_base import FramelessResizableWindow, ResizableCard
from utils import apply_rounded_window, is_win11


def _get_physical_cursor_pos() -> tuple[int, int] | None:
    try:
        pt = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


class RegionSelector(QWidget):
    """Lớp phủ mờ đa màn hình để chọn vùng OCR; tự đóng khi mất focus."""
    region_selected = pyqtSignal(dict)

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        virtual_rect = QRect()
        for screen in QApplication.screens():
            virtual_rect = virtual_rect.united(screen.geometry())
        if virtual_rect.isNull():
            primary = QApplication.primaryScreen()
            virtual_rect = primary.geometry() if primary else QRect(0, 0, 1920, 1080)
        self.setGeometry(virtual_rect)

        self.origin = QPoint()
        self.current = QPoint()
        self._origin_phys: tuple[int, int] | None = None
        self.selecting = False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 90))
        if self.selecting:
            rect = QRect(self.origin, self.current).normalized()
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(rect, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor(0, 220, 130), 2))
            painter.drawRect(rect)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.close()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()
            self.current = self.origin
            self._origin_phys = _get_physical_cursor_pos()
            self.selecting = True
            self.update()

    def mouseMoveEvent(self, event):
        if self.selecting:
            self.current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.selecting:
            self.selecting = False
            end_phys = _get_physical_cursor_pos()
            rect = QRect(self.origin, self.current).normalized()
            self.close()

            if rect.width() <= 10 or rect.height() <= 10:
                return

            if self._origin_phys is not None and end_phys is not None:
                x1, y1 = self._origin_phys
                x2, y2 = end_phys
                left, right = min(x1, x2), max(x1, x2)
                top, bottom = min(y1, y2), max(y1, y2)
                if (right - left) > 10 and (bottom - top) > 10:
                    self.region_selected.emit({
                        "left": left,
                        "top": top,
                        "width": right - left,
                        "height": bottom - top,
                    })
                    return

            dpr = self.devicePixelRatioF()
            global_top_left = self.mapToGlobal(rect.topLeft())
            self.region_selected.emit({
                "left": int(global_top_left.x() * dpr),
                "top": int(global_top_left.y() * dpr),
                "width": int(rect.width() * dpr),
                "height": int(rect.height() * dpr),
            })

    def focusOutEvent(self, event):
        self.close()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()


class _MiniRegionButton(QPushButton):
    """Nút nhỏ 22x22 vẽ biểu tượng khung chọn vùng 4 góc ở góc phải trên."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hovered = False
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Chọn lại vùng dịch")
        self.setFlat(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bg = QColor(56, 189, 248, 225) if self._hovered else QColor("#232834")
        border = QColor(125, 211, 252, 240) if self._hovered else QColor("#3F4758")
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        fg = QColor("#0F172A") if self._hovered else QColor("#E2E8F0")
        pen = QPen(fg, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)

        l, t, r, b, s = 6, 6, 16, 16, 3
        painter.drawLine(l, t, l + s, t)
        painter.drawLine(l, t, l, t + s)
        painter.drawLine(r - s, t, r, t)
        painter.drawLine(r, t, r, t + s)
        painter.drawLine(l, b - s, l, b)
        painter.drawLine(l, b, l + s, b)
        painter.drawLine(r, b - s, r, b)
        painter.drawLine(r - s, b, r, b)


class _MiniResetButton(QPushButton):
    """Nút nhỏ 22x22 vẽ biểu tượng thùng rác để xóa nội dung về trạng thái ban đầu."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hovered = False
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Xóa nội dung về ban đầu")
        self.setFlat(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bg = QColor(239, 68, 68, 225) if self._hovered else QColor("#232834")
        border = QColor(252, 165, 165, 240) if self._hovered else QColor("#3F4758")
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        fg = QColor("#FFFFFF") if self._hovered else QColor("#E2E8F0")
        pen = QPen(fg, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        painter.drawLine(QPointF(9.5, 5.8), QPointF(12.5, 5.8))
        painter.drawLine(QPointF(6.5, 7.6), QPointF(15.5, 7.6))
        painter.drawLine(QPointF(7.8, 7.6), QPointF(8.4, 15.6))
        painter.drawLine(QPointF(8.4, 15.6), QPointF(13.6, 15.6))
        painter.drawLine(QPointF(13.6, 15.6), QPointF(14.2, 7.6))

        inner_pen = QPen(fg, 1.1)
        inner_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(inner_pen)
        painter.drawLine(QPointF(10.0, 9.8), QPointF(10.2, 13.6))
        painter.drawLine(QPointF(12.0, 9.8), QPointF(11.8, 13.6))


class _MiniCloseButton(QPushButton):
    """Nút nhỏ 22x22 hình dấu trừ (−) đặt cạnh nút reset để đóng/ẩn khung dịch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hovered = False
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Thoát ứng dụng")
        self.setFlat(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bg = QColor("#EF4444") if self._hovered else QColor("#232834")
        border = QColor("#FCA5A5") if self._hovered else QColor("#3F4758")
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        fg = QColor("#FFFFFF") if self._hovered else QColor("#E2E8F0")
        pen = QPen(fg, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(6.5, 11.0), QPointF(15.5, 11.0))


class SubtitleOverlay(FramelessResizableWindow):
    """Khung dịch hỗ trợ chỉnh độ trong suốt, có 3 nút nhỏ góc phải trên: [−] [Reset] [Chọn vùng]."""
    restore_requested = pyqtSignal()
    select_region_requested = pyqtSignal()
    reset_requested = pyqtSignal()
    close_requested = pyqtSignal()
    geometry_changed = pyqtSignal()

    _MIN_WIDTH = 220
    _MIN_HEIGHT = 68
    _DEFAULT_WIDTH = 460
    _DEFAULT_HEIGHT = 140
    _BG_HEX = "#14161D"
    _DEFAULT_TEXT = "Chọn vùng màn hình để bắt đầu dịch tự động..."

    def __init__(self, initial_opacity_percent: int = 85):
        super().__init__(
            min_size=(self._MIN_WIDTH, self._MIN_HEIGHT),
            tool_window=True,
            stay_on_top=True,
            translucent=False,
        )
        self._last_text: str | None = None
        self._opacity_percent = 100

        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(self._BG_HEX))
        self.setPalette(pal)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        radius = 8 if is_win11() else 0
        self.setStyleSheet(f"SubtitleOverlay {{ background-color: {self._BG_HEX}; }}")

        self.container = ResizableCard(self)
        self.container.setObjectName("subtitleContainer")
        self.container.setStyleSheet(
            f"""
            QFrame#subtitleContainer {{
                background-color: {self._BG_HEX};
                border: 1px solid #303645;
                border-radius: {radius}px;
            }}
            QScrollArea {{
                background-color: {self._BG_HEX};
                border: none;
            }}
            QScrollBar:vertical {{
                background-color: #1D212B;
                width: 8px;
                margin: 26px 0px 8px 4px;
                border-radius: 4px;
            }}
            QScrollBar::handle:vertical {{
                background-color: #4B5568;
                min-height: 28px;
                border-radius: 4px;
            }}
            QScrollBar::handle:vertical:hover {{
                background-color: #7D899E;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
            """
        )
        self.bind_resizable_card(self.container)

        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(14, 10, 10, 10)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.viewport().setStyleSheet(f"background-color: {self._BG_HEX};")
        self.watch_drag_surface(self.scroll_area.viewport())
        self.scroll_area.viewport().installEventFilter(self)

        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.label.setFont(QFont("Segoe UI", 13, QFont.Weight.Medium))
        # Chừa 78px bên phải cho 3 nút nhỏ [−] [Reset] [Chọn vùng]
        self.label.setStyleSheet(
            f"background-color: {self._BG_HEX}; color: #FFFFFF; padding-right: 78px;"
        )
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.scroll_area.setWidget(self.label)
        container_layout.addWidget(self.scroll_area)
        outer_layout.addWidget(self.container)

        # Ba nút nhỏ đặt nổi ở góc phải trên: [−] [Reset] [Chọn vùng]
        self.btn_close = _MiniCloseButton(self.container)
        self.btn_close.clicked.connect(self.close_requested.emit)

        self.btn_reset = _MiniResetButton(self.container)
        self.btn_reset.clicked.connect(self.reset_requested.emit)

        self.btn_region = _MiniRegionButton(self.container)
        self.btn_region.clicked.connect(self.select_region_requested.emit)

        self.container.installEventFilter(self)

        self.set_opacity_percent(initial_opacity_percent)
        self.set_text(self._DEFAULT_TEXT)
        self.resize(self._DEFAULT_WIDTH, self._DEFAULT_HEIGHT)
        self.set_opacity_percent(initial_opacity_percent)
        self.set_text(self._DEFAULT_TEXT)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(self._BG_HEX))

    def set_opacity_percent(self, percent: int):
        """Chỉnh độ rõ/trong suốt khung dịch (30% = trong suốt nhiều, 100% = nền đặc)."""
        clamped = max(30, min(100, int(percent)))
        self._opacity_percent = clamped
        self.setWindowOpacity(clamped / 100.0)

    def _reposition_corner_btns(self):
        region_x = max(4, self.container.width() - self.btn_region.width() - 8)
        reset_x = max(4, region_x - self.btn_reset.width() - 4)
        close_x = max(4, reset_x - self.btn_close.width() - 4)

        self.btn_close.move(close_x, 8)
        self.btn_reset.move(reset_x, 8)
        self.btn_region.move(region_x, 8)

        self.btn_close.raise_()
        self.btn_reset.raise_()
        self.btn_region.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        apply_rounded_window(self)
        self._reposition_corner_btns()
        self.geometry_changed.emit()

    def moveEvent(self, event):
        super().moveEvent(event)
        self.geometry_changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reposition_corner_btns()
        self.geometry_changed.emit()

    def reset_to_initial(self):
        """Xóa toàn bộ nội dung dịch và đưa khung về trạng thái lúc mới mở."""
        self._last_text = None
        self.set_text(self._DEFAULT_TEXT)

    def set_text(self, text: str):
        if text == self._last_text:
            return
        self._last_text = text

        self.label.setText(text)
        self.scroll_area.verticalScrollBar().setValue(0)

    def eventFilter(self, obj, event):
        etype = event.type()

        if obj is self.container and etype == QEvent.Type.Resize:
            self._reposition_corner_btns()
            return False

        if (
            obj is self.scroll_area.viewport()
            and etype == QEvent.Type.MouseButtonDblClick
            and event.button() == Qt.MouseButton.LeftButton
            and self.window_controller.hit_test_edges(event.globalPosition().toPoint()) is None
        ):
            self.restore_requested.emit()
            return True

        return super().eventFilter(obj, event)