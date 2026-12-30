from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFrame,
    QLineEdit,
    QPlainTextEdit,
    QScrollBar,
    QTabBar,
    QTextEdit,
    QWidget,
)

_INTERACTIVE_WIDGETS = (
    QAbstractButton,
    QComboBox,
    QLineEdit,
    QTextEdit,
    QPlainTextEdit,
    QScrollBar,
    QAbstractSlider,
    QAbstractSpinBox,
    QTabBar,
    QAbstractItemView,
)


def _combine_edge(current, edge: Qt.Edge):
    return edge if current is None else (current | edge)


def _is_interactive_widget(widget: QWidget | None) -> bool:
    cur = widget
    while cur is not None:
        if isinstance(cur, _INTERACTIVE_WIDGETS):
            return True
        if cur.isWindow():
            break
        cur = cur.parentWidget()
    return False


class ResizableCard(QFrame):
    """Khung QFrame có 2 vạch kéo đổi cỡ mờ ở góc phải dưới (không tốn diện tích)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._show_grip = True
        self._corner_hovered = False

    def set_grip_visible(self, visible: bool):
        if self._show_grip != visible:
            self._show_grip = visible
            self.update()

    def set_corner_hovered(self, hovered: bool):
        if self._corner_hovered != hovered:
            self._corner_hovered = hovered
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._show_grip:
            return
        w, h = self.width(), self.height()
        if w < 30 or h < 30:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = (
            QColor(56, 189, 248, 225)
            if self._corner_hovered
            else QColor(255, 255, 255, 95)
        )
        pen = QPen(color, 1.35)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(w - 9, h - 4, w - 4, h - 9)
        painter.drawLine(w - 13, h - 4, w - 4, h - 13)


class MultiMonitorWindowController(QObject):
    """Điều khiển kéo/đổi cỡ gốc Windows (startSystemMove/Resize) và chống lỗi đa màn hình."""

    def __init__(
        self,
        window: QWidget,
        *,
        frameless: bool,
        min_size: tuple[int, int] = (200, 68),
        border_width: int = 6,
        corner_size: int = 14,
        drag_enabled: bool = True,
        resize_enabled: bool = True,
        card: ResizableCard | None = None,
    ):
        super().__init__(window)
        self._win = window
        self._frameless = frameless
        self._border_width = border_width
        self._corner_size = corner_size
        self._drag_enabled = drag_enabled
        self._resize_enabled = resize_enabled
        self._card = card

        self._user_resized = False
        self._last_cursor: Qt.CursorShape | None = None
        self._last_corner_hot: bool | None = None
        self._press_global: QPoint | None = None
        self._drag_armed = False
        self._fallback_drag_offset: QPoint | None = None
        self._fallback_edges = None
        self._fallback_start_global: QPoint | None = None
        self._fallback_start_geo: QRect | None = None

        self._hooked_handle = None
        self._watched: set[QWidget] = set()
        self._clamp_timer = QTimer(self)
        self._clamp_timer.setSingleShot(True)
        self._clamp_timer.timeout.connect(self._clamp_when_idle)

        self._win.setMinimumSize(min_size[0], min_size[1])
        self._win.setMaximumSize(16777215, 16777215)

        if not self._frameless:
            flags = self._win.windowFlags()
            if flags & Qt.WindowType.MSWindowsFixedSizeDialogHint:
                self._win.setWindowFlags(
                    flags & ~Qt.WindowType.MSWindowsFixedSizeDialogHint
                )

        self.watch_widget(self._win)
        if self._card is not None:
            self.watch_widget(self._card)

    @property
    def user_resized(self) -> bool:
        return self._user_resized

    def set_user_resized(self, value: bool):
        self._user_resized = value

    def set_card(self, card: ResizableCard | None):
        self._card = card
        if card is not None:
            card.set_grip_visible(self._resize_enabled)
            self.watch_widget(card)

    def set_resize_enabled(self, enabled: bool):
        self._resize_enabled = enabled
        if self._card is not None:
            self._card.set_grip_visible(enabled)
        if not enabled:
            self._clear_cursor()

    def set_drag_enabled(self, enabled: bool):
        self._drag_enabled = enabled
        if not enabled:
            self._reset_pointer()

    def watch_widget(self, widget: QWidget):
        if widget in self._watched:
            return
        self._watched.add(widget)
        widget.setMouseTracking(True)
        widget.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        widget.installEventFilter(self)

    def _hook_screen_signal(self):
        wh = self._win.windowHandle()
        if wh is None or wh is self._hooked_handle:
            return
        self._hooked_handle = wh
        try:
            wh.screenChanged.connect(self._on_screen_changed)
        except Exception:
            pass

    def _on_screen_changed(self, _screen):
        self._clamp_timer.start(70)

    def _clamp_when_idle(self):
        if not self._win.isVisible():
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._clamp_timer.start(90)
            return
        self.clamp_to_current_screen(adjust_pos=True)

    def get_current_screen(self):
        wh = self._win.windowHandle()
        if wh is not None and wh.screen() is not None:
            return wh.screen()
        scr = self._win.screen()
        if scr is not None:
            return scr
        return QApplication.primaryScreen()

    def clamp_to_current_screen(self, adjust_pos: bool = True):
        screen = self.get_current_screen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        if avail.width() <= 0 or avail.height() <= 0:
            return

        margin = 12
        max_w = max(self._win.minimumWidth(), avail.width() - margin)
        max_h = max(self._win.minimumHeight(), avail.height() - margin)

        cur_w, cur_h = self._win.width(), self._win.height()
        new_w = min(cur_w, max_w)
        new_h = min(cur_h, max_h)
        if new_w != cur_w or new_h != cur_h:
            self._win.resize(new_w, new_h)

        if adjust_pos:
            x, y = self._win.x(), self._win.y()
            min_x = avail.left() - max(0, new_w - 80)
            max_x = avail.right() - min(new_w, 80)
            min_y = avail.top()
            max_y = max(avail.top(), avail.bottom() - min(new_h, 48))

            nx = max(min_x, min(x, max_x))
            ny = max(min_y, min(y, max_y))
            if nx != x or ny != y:
                self._win.move(nx, ny)

    def _hit_rect(self) -> QRect:
        if self._card is not None and self._card.isVisible():
            top_left = self._card.mapToGlobal(QPoint(0, 0))
            return QRect(top_left, self._card.size())
        return self._win.frameGeometry()

    def hit_test_edges(self, global_pos: QPoint):
        if not self._frameless or not self._resize_enabled:
            return None

        under = QApplication.widgetAt(global_pos)
        if _is_interactive_widget(under):
            return None

        rect = self._hit_rect()
        if not rect.contains(global_pos):
            return None

        x = global_pos.x() - rect.left()
        y = global_pos.y() - rect.top()
        w = rect.width()
        h = rect.height()

        if x >= w - self._corner_size and y >= h - self._corner_size:
            return Qt.Edge.BottomEdge | Qt.Edge.RightEdge

        edges = None
        m = self._border_width
        if x <= m:
            edges = _combine_edge(edges, Qt.Edge.LeftEdge)
        elif x >= w - m:
            edges = _combine_edge(edges, Qt.Edge.RightEdge)

        if y <= m:
            edges = _combine_edge(edges, Qt.Edge.TopEdge)
        elif y >= h - m:
            edges = _combine_edge(edges, Qt.Edge.BottomEdge)

        return edges

    @staticmethod
    def _cursor_for_edges(edges) -> Qt.CursorShape:
        if edges is None:
            return Qt.CursorShape.ArrowCursor
        left = bool(edges & Qt.Edge.LeftEdge)
        right = bool(edges & Qt.Edge.RightEdge)
        top = bool(edges & Qt.Edge.TopEdge)
        bottom = bool(edges & Qt.Edge.BottomEdge)

        if (left and top) or (right and bottom):
            return Qt.CursorShape.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def _apply_cursor(self, cursor: Qt.CursorShape, corner_hot: bool):
        if cursor != self._last_cursor:
            self._last_cursor = cursor
            for w in self._watched:
                w.setCursor(cursor)
        if corner_hot != self._last_corner_hot:
            self._last_corner_hot = corner_hot
            if self._card is not None:
                self._card.set_corner_hovered(corner_hot)

    def _clear_cursor(self):
        self._apply_cursor(Qt.CursorShape.ArrowCursor, False)

    def _update_hover(self, global_pos: QPoint):
        edges = self.hit_test_edges(global_pos)
        cursor = self._cursor_for_edges(edges)
        corner_hot = edges == (Qt.Edge.BottomEdge | Qt.Edge.RightEdge)
        self._apply_cursor(cursor, corner_hot)

    def _reset_pointer(self):
        self._press_global = None
        self._drag_armed = False
        self._fallback_drag_offset = None
        self._fallback_edges = None
        self._fallback_start_global = None
        self._fallback_start_geo = None

    def _perform_fallback_resize(self, global_pos: QPoint):
        if (
            self._fallback_edges is None
            or self._fallback_start_global is None
            or self._fallback_start_geo is None
        ):
            return

        delta = global_pos - self._fallback_start_global
        geo = QRect(self._fallback_start_geo)
        min_w = max(80, self._win.minimumWidth())
        min_h = max(32, self._win.minimumHeight())

        if self._fallback_edges & Qt.Edge.LeftEdge:
            geo.setLeft(min(geo.right() - min_w + 1, geo.left() + delta.x()))
        elif self._fallback_edges & Qt.Edge.RightEdge:
            geo.setRight(max(geo.left() + min_w - 1, geo.right() + delta.x()))

        if self._fallback_edges & Qt.Edge.TopEdge:
            geo.setTop(min(geo.bottom() - min_h + 1, geo.top() + delta.y()))
        elif self._fallback_edges & Qt.Edge.BottomEdge:
            geo.setBottom(max(geo.top() + min_h - 1, geo.bottom() + delta.y()))

        self._win.setGeometry(geo)
        self._user_resized = True

    def eventFilter(self, obj, event):
        etype = event.type()

        if obj is self._win and etype == QEvent.Type.Show:
            self._hook_screen_signal()
            QTimer.singleShot(0, lambda: self.clamp_to_current_screen(adjust_pos=True))
            return False

        if not self._frameless:
            return False

        if etype == QEvent.Type.HoverMove:
            if not self._drag_armed and self._fallback_edges is None and self._fallback_drag_offset is None:
                self._update_hover(event.globalPosition().toPoint())
            return False

        if etype == QEvent.Type.HoverLeave:
            if self._fallback_edges is None and self._fallback_drag_offset is None:
                self._clear_cursor()
            return False

        if etype == QEvent.Type.MouseButtonDblClick:
            self._reset_pointer()
            return False

        if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            global_pos = event.globalPosition().toPoint()
            edges = self.hit_test_edges(global_pos)
            if edges is not None:
                self._user_resized = True
                wh = self._win.windowHandle()
                if wh is not None and wh.startSystemResize(edges):
                    self._reset_pointer()
                    return True
                self._fallback_edges = edges
                self._fallback_start_global = global_pos
                self._fallback_start_geo = QRect(self._win.geometry())
                return True

            if self._drag_enabled and not _is_interactive_widget(QApplication.widgetAt(global_pos)):
                self._press_global = global_pos
                self._drag_armed = True
                return False

        if etype == QEvent.Type.MouseMove:
            global_pos = event.globalPosition().toPoint()
            left_held = bool(event.buttons() & Qt.MouseButton.LeftButton)

            if self._fallback_edges is not None:
                if left_held:
                    self._perform_fallback_resize(global_pos)
                    return True
                self._reset_pointer()
                self._update_hover(global_pos)
                return True

            if self._fallback_drag_offset is not None:
                if left_held:
                    self._win.move(global_pos - self._fallback_drag_offset)
                    return True
                self._reset_pointer()
                return True

            if self._drag_armed and left_held and self._press_global is not None:
                if (global_pos - self._press_global).manhattanLength() >= 4:
                    self._drag_armed = False
                    wh = self._win.windowHandle()
                    if wh is not None and wh.startSystemMove():
                        self._press_global = None
                        return True
                    self._fallback_drag_offset = global_pos - self._win.frameGeometry().topLeft()
                    self._win.move(global_pos - self._fallback_drag_offset)
                    return True
                return False

            if not left_held:
                self._update_hover(global_pos)
            return False

        if etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            had_action = (
                self._fallback_edges is not None
                or self._fallback_drag_offset is not None
            )
            self._reset_pointer()
            self._update_hover(event.globalPosition().toPoint())
            if had_action:
                self._clamp_timer.start(50)
                return True
            return False

        return False


class FramelessResizableWindow(QWidget):
    """Mặc định dùng cửa sổ đặc native (không WS_EX_LAYERED) để tránh nền chập chờn trên Windows."""

    def __init__(
        self,
        *,
        min_size: tuple[int, int] = (200, 68),
        tool_window: bool = False,
        stay_on_top: bool = True,
        translucent: bool = False,
        border_width: int = 6,
        corner_size: int = 14,
    ):
        super().__init__()
        flags = Qt.WindowType.FramelessWindowHint
        if stay_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if tool_window:
            flags |= Qt.WindowType.Tool

        self.setWindowFlags(flags)
        if translucent:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self.window_controller = MultiMonitorWindowController(
            self,
            frameless=True,
            min_size=min_size,
            border_width=border_width,
            corner_size=corner_size,
        )

    def bind_resizable_card(self, card: ResizableCard):
        self.window_controller.set_card(card)

    def watch_drag_surface(self, widget: QWidget):
        self.window_controller.watch_widget(widget)

    def set_resize_enabled(self, enabled: bool):
        self.window_controller.set_resize_enabled(enabled)

    def set_drag_enabled(self, enabled: bool):
        self.window_controller.set_drag_enabled(enabled)

    def clamp_to_current_screen(self, adjust_pos: bool = True):
        self.window_controller.clamp_to_current_screen(adjust_pos=adjust_pos)


def enable_safe_resizing(
    window: QWidget,
    min_size: tuple[int, int] = (320, 220),
    border_width: int = 6,
    corner_size: int = 14,
) -> MultiMonitorWindowController:
    existing = getattr(window, "_mm_window_controller", None)
    if existing is not None:
        return existing

    is_frameless = bool(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
    controller = MultiMonitorWindowController(
        window,
        frameless=is_frameless,
        min_size=min_size,
        border_width=border_width,
        corner_size=corner_size,
    )
    window._mm_window_controller = controller
    return controller