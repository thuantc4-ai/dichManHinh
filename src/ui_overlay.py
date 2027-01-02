import ctypes
from ctypes import wintypes

from PyQt6.QtCore import (
    QElapsedTimer,
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QCursor, QFont, QPainter, QPen, QRegion
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui_window_base import FramelessResizableWindow, ResizableCard


def _get_physical_cursor_pos() -> tuple[int, int] | None:
    try:
        pt = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def _make_passthrough_flags():
    return (
        Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Tool
        | Qt.WindowType.WindowTransparentForInput
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )


class _SelectionBorder(QWidget):
    """Khung viền xanh lá 2px rỗng giữa bằng SetWindowRgn -> chỉ 1 cửa sổ, không hở góc, không sụt FPS."""

    def __init__(self, thickness: int = 2, color: str = "#00DC82"):
        super().__init__()
        self._thickness = thickness
        self.setWindowFlags(_make_passthrough_flags())
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setStyleSheet(f"background-color: {color};")

    def update_rect(self, rect: QRect):
        w, h = rect.width(), rect.height()
        if w < 2 or h < 2:
            self.hide()
            return
        t = self._thickness
        outer = rect.adjusted(-t, -t, t, t)
        self.setGeometry(outer)
        if not self.isVisible():
            self.show()
        outer_local = QRect(0, 0, outer.width(), outer.height())
        inner_local = QRect(t, t, w, h)
        self.setMask(QRegion(outer_local).subtracted(QRegion(inner_local)))
        self.raise_()


class _ScreenDimOverlay(QWidget):
    """Lớp phủ tối GPU cho từng màn hình phụ, cắt lỗ sáng khớp đúng DPI từng màn bằng setMask."""

    def __init__(self, screen_rect: QRect, controller: "RegionSelector", opacity: float = 0.35):
        super().__init__()
        self._screen_rect = QRect(screen_rect)
        self._controller = controller
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setStyleSheet("background-color: #000000;")
        self.setWindowOpacity(opacity)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(self._screen_rect)

    def showEvent(self, event):
        super().showEvent(event)
        if self.geometry() != self._screen_rect:
            self.setGeometry(self._screen_rect)

    def update_hole(self, global_rect: QRect | None):
        if global_rect is None:
            self.clearMask()
            return
        geo = self.geometry()
        inter = global_rect.intersected(geo)
        if inter.width() < 2 or inter.height() < 2:
            self.clearMask()
            return
        local_hole = inter.translated(-geo.topLeft())
        self.setMask(QRegion(self.rect()).subtracted(QRegion(local_hole)))

    def mousePressEvent(self, event):
        self._controller._handle_mouse_press(event)

    def mouseMoveEvent(self, event):
        self._controller._handle_mouse_move(event)

    def mouseReleaseEvent(self, event):
        self._controller._handle_mouse_release(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._controller.close()

    def focusOutEvent(self, event):
        self._controller._schedule_focus_check()
        super().focusOutEvent(event)


class RegionSelector(QWidget):
    """Phủ tối toàn màn hình bằng GPU và cắt sáng rõ vùng đang kéo bằng SetWindowRgn -> mượt không tụt FPS."""

    region_selected = pyqtSignal(dict)

    @classmethod
    def clear_last_region(cls):
        pass

    def __init__(self, dim_opacity: float = 0.35):
        super().__init__()
        self._dim_opacity = dim_opacity
        self._selecting = False
        self._initializing = True
        self._closing = False
        self._cursor_overridden = False

        self._origin_global = QPoint()
        self._current_global = QPoint()
        self._origin_phys: tuple[int, int] | None = None
        self._move_timer = QElapsedTimer()

        screens = QApplication.screens()
        active_screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if active_screen is not None:
            self._screen_rect = QRect(active_screen.geometry())
        elif screens:
            self._screen_rect = QRect(screens[0].geometry())
        else:
            self._screen_rect = QRect(0, 0, 1920, 1080)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setStyleSheet("background-color: #000000;")
        self.setWindowOpacity(self._dim_opacity)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(self._screen_rect)

        self._companions: list[_ScreenDimOverlay] = []
        for scr in screens:
            if scr is active_screen:
                continue
            self._companions.append(_ScreenDimOverlay(scr.geometry(), self, opacity=self._dim_opacity))

        self._border = _SelectionBorder(thickness=2, color="#00DC82")

    def _all_overlays(self):
        return (self, *self._companions)

    def _set_override_cursor(self):
        if not self._cursor_overridden:
            QApplication.setOverrideCursor(Qt.CursorShape.CrossCursor)
            self._cursor_overridden = True

    def _restore_override_cursor(self):
        if self._cursor_overridden:
            QApplication.restoreOverrideCursor()
            self._cursor_overridden = False

    def showEvent(self, event):
        super().showEvent(event)
        if self.geometry() != self._screen_rect:
            self.setGeometry(self._screen_rect)
        self._set_override_cursor()
        for ov in self._companions:
            ov.show()
        self.raise_()
        QTimer.singleShot(100, self._finish_init)

    def _finish_init(self):
        self._initializing = False

    def _schedule_focus_check(self):
        if self._selecting or self._initializing or self._closing:
            return
        QTimer.singleShot(20, self._check_focus_lost)

    def _check_focus_lost(self):
        if self._selecting or self._initializing or self._closing:
            return
        active = QApplication.activeWindow()
        if active not in self._all_overlays():
            self.close()

    def update_hole(self, global_rect: QRect | None):
        if global_rect is None:
            self.clearMask()
            return
        geo = self.geometry()
        inter = global_rect.intersected(geo)
        if inter.width() < 2 or inter.height() < 2:
            self.clearMask()
            return
        local_hole = inter.translated(-geo.topLeft())
        self.setMask(QRegion(self.rect()).subtracted(QRegion(local_hole)))

    def _update_all_visuals(self, global_rect: QRect | None):
        for ov in self._all_overlays():
            ov.update_hole(global_rect)
        if global_rect is None:
            self._border.hide()
        else:
            self._border.update_rect(global_rect)

    def _hide_all_visuals(self):
        self._border.hide()
        for ov in self._companions:
            ov.hide()
        self.hide()

    def _handle_mouse_press(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.close()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.globalPosition().toPoint()
            self._origin_global = pos
            self._current_global = pos
            self._origin_phys = _get_physical_cursor_pos()
            self._selecting = True
            self._move_timer.start()
            self._update_all_visuals(None)

    def _handle_mouse_move(self, event):
        if not self._selecting:
            return
        self._current_global = event.globalPosition().toPoint()
        if self._move_timer.isValid() and self._move_timer.elapsed() < 16:
            return
        self._move_timer.restart()
        g_rect = QRect(self._origin_global, self._current_global).normalized()
        self._update_all_visuals(g_rect)

    def _handle_mouse_release(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._selecting = False
            self._current_global = event.globalPosition().toPoint()
            end_phys = _get_physical_cursor_pos()
            g_rect = QRect(self._origin_global, self._current_global).normalized()

            self._closing = True
            self._hide_all_visuals()
            self._restore_override_cursor()

            if g_rect.width() > 10 and g_rect.height() > 10:
                region = None
                if self._origin_phys is not None and end_phys is not None:
                    x1, y1 = self._origin_phys
                    x2, y2 = end_phys
                    left, right = min(x1, x2), max(x1, x2)
                    top, bottom = min(y1, y2), max(y1, y2)
                    if (right - left) > 10 and (bottom - top) > 10:
                        region = {
                            "left": left,
                            "top": top,
                            "width": right - left,
                            "height": bottom - top,
                        }

                if region is None:
                    scr = QApplication.screenAt(g_rect.center()) or QApplication.primaryScreen()
                    dpr = scr.devicePixelRatio() if scr else self.devicePixelRatioF()
                    region = {
                        "left": int(g_rect.left() * dpr),
                        "top": int(g_rect.top() * dpr),
                        "width": int(g_rect.width() * dpr),
                        "height": int(g_rect.height() * dpr),
                    }

                self.region_selected.emit(region)

            self.close()

    def mousePressEvent(self, event):
        self._handle_mouse_press(event)

    def mouseMoveEvent(self, event):
        self._handle_mouse_move(event)

    def mouseReleaseEvent(self, event):
        self._handle_mouse_release(event)

    def focusOutEvent(self, event):
        self._schedule_focus_check()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()

    def closeEvent(self, event):
        self._closing = True
        self._restore_override_cursor()
        self._border.close()
        for ov in self._companions:
            ov.close()
        self._companions.clear()
        super().closeEvent(event)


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

        bg = QColor(56, 189, 248, 235) if self._hovered else QColor(35, 40, 52, 210)
        border = QColor(125, 211, 252, 245) if self._hovered else QColor(255, 255, 255, 65)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        fg = QColor("#0F172A") if self._hovered else QColor("#FFFFFF")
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

        bg = QColor(239, 68, 68, 235) if self._hovered else QColor(35, 40, 52, 210)
        border = QColor(252, 165, 165, 245) if self._hovered else QColor(255, 255, 255, 65)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        fg = QColor("#FFFFFF")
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
    """Nút nhỏ 22x22 hình dấu trừ (−) đặt cạnh nút reset để thoát hẳn ứng dụng."""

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

        bg = QColor(239, 68, 68, 235) if self._hovered else QColor(35, 40, 52, 210)
        border = QColor(252, 165, 165, 245) if self._hovered else QColor(255, 255, 255, 65)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        fg = QColor("#FFFFFF")
        pen = QPen(fg, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(6.5, 11.0), QPointF(15.5, 11.0))


class _SubtitleContainer(ResizableCard):
    """Khung vẽ trực tiếp độ mờ của nền bằng QPainter, giữ 100% độ rõ của chữ và nút."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bg_alpha = 255
        self._border_alpha = 65

    def set_bg_opacity_percent(self, percent: int):
        clamped = max(0, min(100, int(percent)))
        self._bg_alpha = max(1, int(round(255 * clamped / 100.0)))
        self._border_alpha = max(22, int(round(65 * clamped / 100.0)))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setBrush(QColor(20, 22, 29, self._bg_alpha))
        painter.setPen(QPen(QColor(255, 255, 255, self._border_alpha), 1.0))
        painter.drawRoundedRect(rect, 12.0, 12.0)
        painter.end()
        super().paintEvent(event)


class SubtitleOverlay(FramelessResizableWindow):
    """Khung dịch cố định cỡ, chỉ chỉnh độ mờ nền, chữ trắng viền/bóng đen dễ đọc trên nền sáng."""

    restore_requested = pyqtSignal()
    select_region_requested = pyqtSignal()
    reset_requested = pyqtSignal()
    close_requested = pyqtSignal()
    geometry_changed = pyqtSignal()

    _MIN_WIDTH = 220
    _MIN_HEIGHT = 86
    _DEFAULT_WIDTH = 460
    _DEFAULT_HEIGHT = 152
    _DEFAULT_TEXT = "Chọn vùng màn hình để bắt đầu dịch tự động..."

    def __init__(self, initial_opacity_percent: int = 100):
        super().__init__(
            min_size=(self._MIN_WIDTH, self._MIN_HEIGHT),
            tool_window=True,
            stay_on_top=True,
            translucent=True,
        )
        self._last_text: str | None = None
        self._opacity_percent = 100

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(2, 2, 2, 2)
        outer_layout.setSpacing(0)

        self.container = _SubtitleContainer(self)
        self.container.setObjectName("subtitleContainer")
        self.container.setStyleSheet(
            """
            QFrame#subtitleContainer {
                background: transparent;
                border: none;
            }
            QWidget#overlayToolbar {
                background: transparent;
            }
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: rgba(255, 255, 255, 18);
                width: 8px;
                margin: 2px 0px 4px 4px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 115);
                min-height: 28px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 185);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
            """
        )
        self.bind_resizable_card(self.container)

        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(10, 6, 10, 8)
        container_layout.setSpacing(4)

        # --- Thanh công cụ riêng ở hàng trên cùng ---
        self.toolbar = QWidget(self.container)
        self.toolbar.setObjectName("overlayToolbar")
        self.watch_drag_surface(self.toolbar)

        toolbar_layout = QHBoxLayout(self.toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(4)

        self.btn_close = _MiniCloseButton(self.toolbar)
        self.btn_close.clicked.connect(self.close_requested.emit)

        self.btn_reset = _MiniResetButton(self.toolbar)
        self.btn_reset.clicked.connect(self.reset_requested.emit)

        self.btn_region = _MiniRegionButton(self.toolbar)
        self.btn_region.clicked.connect(self.select_region_requested.emit)

        toolbar_layout.addStretch(1)
        toolbar_layout.addWidget(self.btn_close)
        toolbar_layout.addWidget(self.btn_reset)
        toolbar_layout.addWidget(self.btn_region)

        # --- Khu vực nội dung dịch nằm hoàn toàn bên dưới thanh công cụ ---
        self.scroll_area = QScrollArea(self.container)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.viewport().setStyleSheet("background: transparent;")
        self.watch_drag_surface(self.scroll_area.viewport())
        self.scroll_area.viewport().installEventFilter(self)

        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.label.setFont(QFont("Segoe UI", 13, QFont.Weight.DemiBold))
        self.label.setContentsMargins(2, 2, 4, 3)
        self.label.setStyleSheet("color: #F8FAFC; background: transparent;")
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.scroll_area.setWidget(self.label)
        self.toolbar.installEventFilter(self)

        container_layout.addWidget(self.toolbar)
        container_layout.addWidget(self.scroll_area, 1)
        outer_layout.addWidget(self.container)

        self.resize(self._DEFAULT_WIDTH, self._DEFAULT_HEIGHT)
        self.set_opacity_percent(initial_opacity_percent)
        self.set_text(self._DEFAULT_TEXT)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(event.rect(), Qt.GlobalColor.transparent)

    def set_opacity_percent(self, percent: int):
        clamped = max(0, min(100, int(percent)))
        self._opacity_percent = clamped
        self.container.set_bg_opacity_percent(clamped)

    def showEvent(self, event):
        super().showEvent(event)
        self.geometry_changed.emit()

    def moveEvent(self, event):
        super().moveEvent(event)
        self.geometry_changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.geometry_changed.emit()

    def reset_to_initial(self):
        """Xóa toàn bộ nội dung dịch và đưa khung về trạng thái lúc mới mở."""
        RegionSelector.clear_last_region()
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
        scroll = getattr(self, "scroll_area", None)
        toolbar = getattr(self, "toolbar", None)

        if (
            ((scroll is not None and obj is scroll.viewport()) or obj is toolbar)
            and etype == QEvent.Type.MouseButtonDblClick
            and event.button() == Qt.MouseButton.LeftButton
            and self.window_controller.hit_test_edges(event.globalPosition().toPoint()) is None
        ):
            self.restore_requested.emit()
            return True

        return super().eventFilter(obj, event)