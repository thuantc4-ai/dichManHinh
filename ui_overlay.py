from PyQt6.QtCore import Qt, QRect, QPoint, QEvent, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QFont
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QFrame, QScrollArea, QVBoxLayout
)

from utils import exclude_from_capture


class RegionSelector(QWidget):
    """Lớp phủ mờ toàn màn hình để kéo chuột chọn vùng OCR."""
    region_selected = pyqtSignal(dict)

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)

        screen = QApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.origin = QPoint()
        self.current = QPoint()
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
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()
            self.current = self.origin
            self.selecting = True
            self.update()

    def mouseMoveEvent(self, event):
        if self.selecting:
            self.current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.selecting:
            self.selecting = False
            rect = QRect(self.origin, self.current).normalized()
            self.close()
            if rect.width() > 10 and rect.height() > 10:
                dpr = self.devicePixelRatioF()
                global_top_left = self.mapToGlobal(rect.topLeft())
                region = {
                    "left": int(global_top_left.x() * dpr),
                    "top": int(global_top_left.y() * dpr),
                    "width": int(rect.width() * dpr),
                    "height": int(rect.height() * dpr),
                }
                self.region_selected.emit(region)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()


class SubtitleOverlay(QWidget):
    """Khung hiển thị bản dịch nổi, giữ nguyên xuống dòng và hỗ trợ lăn chuột khi dài."""
    restore_requested = pyqtSignal()

    def __init__(self):
        super().__init__()
        self._drag_pos = None
        self._click_through = False

        screen_h = QApplication.primaryScreen().availableGeometry().height()
        self._max_height = min(440, int(screen_h * 0.45))

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(8, 8, 8, 8)

        self.container = QFrame()
        self.container.setObjectName("subtitleContainer")
        self.container.setStyleSheet(
            """
            QFrame#subtitleContainer {
                background-color: rgba(18, 18, 22, 215);
                border: 1px solid rgba(255, 255, 255, 45);
                border-radius: 10px;
            }
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: rgba(255, 255, 255, 15);
                width: 8px;
                margin: 2px 0px 2px 4px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 110);
                min-height: 28px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 175);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
            """
        )

        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(14, 10, 10, 10)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.viewport().setStyleSheet("background: transparent;")
        self.scroll_area.viewport().installEventFilter(self)

        self.label = QLabel("Chọn vùng màn hình để bắt đầu dịch tự động...")
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.label.setFont(QFont("Segoe UI", 13, QFont.Weight.Medium))
        self.label.setStyleSheet("background: transparent; color: #FFFFFF; padding-right: 4px;")
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.scroll_area.setWidget(self.label)
        container_layout.addWidget(self.scroll_area)
        outer_layout.addWidget(self.container)

        self.set_text("Chọn vùng màn hình để bắt đầu dịch tự động...")

    def showEvent(self, event):
        super().showEvent(event)
        exclude_from_capture(self)

    def set_text(self, text: str):
        self.label.setText(text)
        self.scroll_area.verticalScrollBar().setValue(0)

        fm = self.label.fontMetrics()
        max_text_w = 720
        text_rect = fm.boundingRect(
            0, 0, max_text_w, 100000, Qt.TextFlag.TextWordWrap, text
        )

        box_w = max(380, min(max_text_w + 60, text_rect.width() + 72))
        inner_w = box_w - 56

        needed_h = self.label.heightForWidth(inner_w)
        if needed_h <= 0:
            needed_h = text_rect.height()

        box_h = min(self._max_height, max(68, needed_h + 46))
        self.resize(box_w, box_h)

    def set_click_through(self, enabled: bool):
        was_visible = self.isVisible()
        self._click_through = enabled
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        if enabled:
            flags |= Qt.WindowType.WindowTransparentForInput
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
            exclude_from_capture(self)

    def eventFilter(self, obj, event):
        if obj is self.scroll_area.viewport() and not self._click_through:
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            elif etype == QEvent.Type.MouseMove and self._drag_pos is not None:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                return True
            elif etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self._drag_pos = None
                return True
            elif etype == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                self._drag_pos = None
                self.restore_requested.emit()
                return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if not self._click_through and event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if not self._click_through and self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None