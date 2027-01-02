import math
import os
import sys
import ctypes
import threading

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import (
    QAction,
    QColor,
    QGuiApplication,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from config import APP_VERSION
from ui_overlay import RegionSelector, SubtitleOverlay
from ui_window_base import (
    FramelessResizableWindow,
    ResizableCard,
    enable_safe_resizing,
)
from utils import (
    apply_rounded_window,
    create_tray_icon,
    get_window_physical_rect,
    is_win11,
    rects_intersect,
    set_exclude_from_capture,
)


LANGUAGE_OPTIONS = [
    ("Anh → Việt", "en-US", "vi", "us", "vn"),
    ("Trung (Giản) → Việt", "zh-Hans", "vi", "cn", "vn"),
    ("Trung (Phồn) → Việt", "zh-Hant", "vi", "tw", "vn"),
    ("Trung (Giản) → Anh", "zh-Hans", "en", "cn", "us"),
    ("Trung (Phồn) → Anh", "zh-Hant", "en", "tw", "us"),
]


def get_app_icon() -> QIcon:
    """Nạp logo ứng dụng (hỗ trợ cả chạy file .py và đóng gói PyInstaller --onefile)."""
    base_dir = getattr(
        sys,
        "_MEIPASS",
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..")),
    )
    for filename in ("app_icon.ico", "app_icon.png"):
        icon_path = os.path.join(base_dir, "assets", filename)
        if os.path.exists(icon_path):
            icon = QIcon(icon_path)
            if not icon.isNull():
                return icon
    return create_tray_icon()


def _draw_star(
    painter: QPainter,
    cx: float,
    cy: float,
    r_outer: float,
    r_inner: float,
    color: QColor,
):
    pts = []
    for i in range(10):
        angle = -math.pi / 2 + i * (math.pi / 5)
        r = r_outer if i % 2 == 0 else r_inner
        pts.append(QPointF(cx + r * math.cos(angle), cy + r * math.sin(angle)))
    painter.setBrush(color)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPolygon(QPolygonF(pts))


def _draw_flag(painter: QPainter, rect: QRectF, code: str):
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    clip = QPainterPath()
    clip.addRoundedRect(rect, 1.8, 1.8)

    painter.save()
    painter.setClipPath(clip)
    painter.setPen(Qt.PenStyle.NoPen)

    if code == "vn":
        painter.fillRect(rect, QColor("#DA251D"))
        _draw_star(
            painter, x + w * 0.5, y + h * 0.52, h * 0.30, h * 0.12, QColor("#FFCD00")
        )
    elif code == "cn":
        painter.fillRect(rect, QColor("#DE2910"))
        _draw_star(
            painter, x + w * 0.27, y + h * 0.35, h * 0.21, h * 0.085, QColor("#FFDE00")
        )
        painter.setBrush(QColor("#FFDE00"))
        for dx, dy in ((0.48, 0.19), (0.56, 0.31), (0.56, 0.46), (0.48, 0.58)):
            painter.drawEllipse(QPointF(x + w * dx, y + h * dy), 0.55, 0.55)
    elif code == "tw":
        painter.fillRect(rect, QColor("#FE0000"))
        painter.fillRect(QRectF(x, y, w * 0.52, h * 0.54), QColor("#000095"))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(
            QPointF(x + w * 0.26, y + h * 0.27), h * 0.16, h * 0.16
        )
    elif code == "us":
        painter.fillRect(rect, QColor("#FFFFFF"))
        stripe_h = h / 7.0
        for i in range(0, 7, 2):
            painter.fillRect(
                QRectF(x, y + i * stripe_h, w, stripe_h), QColor("#B22234")
            )
        painter.fillRect(
            QRectF(x, y, w * 0.48, stripe_h * 4.0), QColor("#3C3B6E")
        )
        painter.setBrush(QColor("#FFFFFF"))
        for rx in (0.12, 0.24, 0.36):
            for ry in (0.14, 0.29, 0.44):
                painter.drawEllipse(QPointF(x + w * rx, y + h * ry), 0.45, 0.45)

    painter.restore()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 85), 0.6))
    painter.drawRoundedRect(rect, 1.8, 1.8)


def make_lang_icon(src_code: str, tgt_code: str) -> QIcon:
    """Tạo icon cặp cờ nguồn -> đích sắc nét @2x cho từng tùy chọn ngôn ngữ."""
    logical_w, logical_h = 31, 13
    dpr = 2.0
    pixmap = QPixmap(int(logical_w * dpr), int(logical_h * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    _draw_flag(painter, QRectF(0.5, 2.0, 12.0, 9.0), src_code)

    arrow_pen = QPen(QColor("#CBD5E1"), 1.15)
    arrow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    arrow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(arrow_pen)
    painter.drawLine(QPointF(13.8, 6.5), QPointF(17.1, 6.5))
    painter.drawLine(QPointF(15.9, 5.1), QPointF(17.2, 6.5))
    painter.drawLine(QPointF(15.9, 7.9), QPointF(17.2, 6.5))

    _draw_flag(painter, QRectF(18.5, 2.0, 12.0, 9.0), tgt_code)

    painter.end()
    return QIcon(pixmap)


class ControlBar(FramelessResizableWindow):
    """Thanh điều khiển chính: gọn nhẹ, không nút tạm dừng, có thanh chỉnh độ trong suốt nền dịch."""

    DEFAULT_OVERLAY_OPACITY = 85

    def __init__(self, app_icon: QIcon):
        super().__init__(
            min_size=(84, 30),
            tool_window=False,
            stay_on_top=True,
            translucent=False,
        )
        self.app_icon = app_icon
        self.region: dict | None = None
        self._menu_collapsed = False
        self._capture_off_timers: dict[int, QTimer] = {}

        self.worker = None
        self.selector: RegionSelector | None = None
        self.dict_window = None
        self.update_checker = None
        self.update_downloader = None

        self.setWindowTitle(f"Dịch Màn Hình v{APP_VERSION}")
        self.setWindowIcon(self.app_icon)

        self.overlay = SubtitleOverlay(
            initial_opacity_percent=self.DEFAULT_OVERLAY_OPACITY
        )
        self.overlay.setWindowIcon(self.app_icon)
        self.overlay.restore_requested.connect(self.show_control_bar)
        self.overlay.select_region_requested.connect(self.open_region_selector)
        self.overlay.reset_requested.connect(self.reset_translation_content)
        self.overlay.close_requested.connect(self.close_app)
        self.overlay.geometry_changed.connect(self._sync_capture_exclusion)

        self._build_ui()
        self._apply_styles()
        self._build_tray()
        self._position_initial_windows()

        self.overlay.show()
        self.show()

        QTimer.singleShot(250, self._warmup_background_modules)
        QTimer.singleShot(1500, lambda: self.check_for_updates(silent=True))

    def _warmup_background_modules(self):
        """Nạp trước các module nặng ở luồng nền sau khi cửa sổ đã hiện ngay lập tức."""
        def _load():
            try:
                import ocr_worker  # noqa: F401
            except Exception:
                pass

        threading.Thread(target=_load, daemon=True).start()

    def _build_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)

        self.menu_card = ResizableCard(self)
        self.menu_card.setObjectName("menuCard")
        root_layout.addWidget(self.menu_card)
        self.bind_resizable_card(self.menu_card)
        self.set_resize_enabled(False)

        self.card_layout = QVBoxLayout(self.menu_card)
        self.card_layout.setContentsMargins(10, 8, 10, 9)
        self.card_layout.setSpacing(7)

        # --- Hàng tiêu đề gọn (luôn hiển thị kể cả khi thu gọn) ---
        self.header_layout = QHBoxLayout()
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_layout.setSpacing(6)

        self.logo_label = QLabel(self.menu_card)
        self.logo_label.setFixedSize(15, 15)
        self.logo_label.setStyleSheet("background: transparent;")
        self.logo_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        if not self.app_icon.isNull():
            self.logo_label.setPixmap(self.app_icon.pixmap(15, 15))

        self.title_label = QLabel(f"Dịch Màn Hình v{APP_VERSION}", self.menu_card)
        self.title_label.setObjectName("menuTitle")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.btn_collapse = QPushButton("−", self.menu_card)
        self.btn_collapse.setObjectName("collapseBtn")
        self.btn_collapse.setFixedSize(20, 20)
        self.btn_collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_collapse.setToolTip("Thu gọn khung chức năng")
        self.btn_collapse.clicked.connect(self.toggle_collapse)

        self.header_layout.addWidget(self.logo_label)
        self.header_layout.addWidget(self.title_label)
        self.header_layout.addStretch(1)
        self.header_layout.addWidget(self.btn_collapse)
        self.card_layout.addLayout(self.header_layout)

        # --- Phần thân menu (khoảng cách đều 6px) ---
        self.menu_body = QWidget(self.menu_card)
        self.menu_body.setObjectName("menuBody")
        self.watch_drag_surface(self.menu_body)

        body_layout = QVBoxLayout(self.menu_body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(6)

        # Hàng 1: Chọn ngôn ngữ + Chọn vùng
        row_top = QHBoxLayout()
        row_top.setContentsMargins(0, 0, 0, 0)
        row_top.setSpacing(6)

        self.lang_combo = QComboBox(self.menu_body)
        self.lang_combo.setFixedSize(204, 27)
        self.lang_combo.setIconSize(QSize(31, 13))
        self.lang_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        for label, ocr_lang, target_lang, src_flag, tgt_flag in LANGUAGE_OPTIONS:
            self.lang_combo.addItem(
                make_lang_icon(src_flag, tgt_flag),
                label,
                (ocr_lang, target_lang),
            )
        self.lang_combo.view().setMinimumWidth(204)
        self.lang_combo.currentIndexChanged.connect(self.on_language_changed)

        self.btn_select = QPushButton("Chọn vùng", self.menu_body)
        self.btn_select.setObjectName("primaryBtn")
        self.btn_select.setFixedSize(88, 27)
        self.btn_select.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select.clicked.connect(self.open_region_selector)

        row_top.addWidget(self.lang_combo)
        row_top.addWidget(self.btn_select)

        # Hàng 2: Căn chỉnh độ trong suốt nền khung dịch
        row_opacity = QHBoxLayout()
        row_opacity.setContentsMargins(2, 0, 2, 0)
        row_opacity.setSpacing(8)

        self.opacity_title_label = QLabel("Nền dịch", self.menu_body)
        self.opacity_title_label.setObjectName("opacityLabel")
        self.opacity_title_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal, self.menu_body)
        self.opacity_slider.setObjectName("opacitySlider")
        self.opacity_slider.setRange(30, 100)
        self.opacity_slider.setValue(self.DEFAULT_OVERLAY_OPACITY)
        self.opacity_slider.setFixedHeight(18)
        self.opacity_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.opacity_slider.setToolTip(
            "Kéo sang trái để trong suốt hơn, sang phải để đậm hơn (100% = nền đặc)"
        )
        self.opacity_slider.valueChanged.connect(self.on_opacity_changed)

        self.opacity_value_label = QLabel(
            f"{self.DEFAULT_OVERLAY_OPACITY}%", self.menu_body
        )
        self.opacity_value_label.setObjectName("opacityValue")
        self.opacity_value_label.setFixedWidth(32)
        self.opacity_value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.opacity_value_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )

        row_opacity.addWidget(self.opacity_title_label)
        row_opacity.addWidget(self.opacity_slider, 1)
        row_opacity.addWidget(self.opacity_value_label)

        # Hàng 3: 4 nút chức năng dưới
        row_bottom = QHBoxLayout()
        row_bottom.setContentsMargins(0, 0, 0, 0)
        row_bottom.setSpacing(6)

        self.btn_dict = QPushButton("Tra từ", self.menu_body)
        self.btn_dict.setFixedHeight(25)
        self.btn_dict.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_dict.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dict.clicked.connect(self.toggle_dictionary)

        self.btn_hide = QPushButton("Ẩn", self.menu_body)
        self.btn_hide.setFixedHeight(25)
        self.btn_hide.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_hide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hide.setToolTip("Ẩn thanh chức năng xuống khay (nhấp đúp khung dịch để hiện lại)")
        self.btn_hide.clicked.connect(self.hide_control_bar)

        self.btn_update = QPushButton("Cập nhật", self.menu_body)
        self.btn_update.setFixedHeight(25)
        self.btn_update.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.clicked.connect(lambda: self.check_for_updates(silent=False))

        self.btn_quit = QPushButton("Thoát", self.menu_body)
        self.btn_quit.setObjectName("dangerBtn")
        self.btn_quit.setFixedHeight(25)
        self.btn_quit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_quit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_quit.clicked.connect(self.close_app)

        row_bottom.addWidget(self.btn_dict, 1)
        row_bottom.addWidget(self.btn_hide, 1)
        row_bottom.addWidget(self.btn_update, 1)
        row_bottom.addWidget(self.btn_quit, 1)

        body_layout.addLayout(row_top)
        body_layout.addLayout(row_opacity)
        body_layout.addLayout(row_bottom)
        self.card_layout.addWidget(self.menu_body)

    def _apply_styles(self):
        radius = 8 if is_win11() else 0
        self.setStyleSheet("ControlBar { background-color: #111827; }")
        self.menu_card.setStyleSheet(
            f"""
            QFrame#menuCard {{
                background-color: #111827;
                border: 1px solid #334155;
                border-radius: {radius}px;
            }}
            QWidget#menuBody {{
                background: transparent;
            }}
            QLabel#menuTitle {{
                color: #F8FAFC;
                font-family: "Segoe UI";
                font-size: 11px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#opacityLabel {{
                color: #CBD5E1;
                font-family: "Segoe UI";
                font-size: 11px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#opacityValue {{
                color: #38BDF8;
                font-family: "Segoe UI";
                font-size: 11px;
                font-weight: 700;
                background: transparent;
            }}
            QSlider#opacitySlider::groove:horizontal {{
                height: 4px;
                background: #243042;
                border-radius: 2px;
            }}
            QSlider#opacitySlider::sub-page:horizontal {{
                height: 4px;
                background: #38BDF8;
                border-radius: 2px;
            }}
            QSlider#opacitySlider::handle:horizontal {{
                background: #F8FAFC;
                border: 2px solid #38BDF8;
                width: 10px;
                height: 10px;
                margin: -5px 0;
                border-radius: 7px;
            }}
            QSlider#opacitySlider::handle:horizontal:hover {{
                background: #38BDF8;
                border-color: #BAE6FD;
            }}
            QPushButton {{
                background-color: #1E293B;
                color: #F8FAFC;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 0px 6px;
                font-family: "Segoe UI";
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background-color: #38BDF8;
                color: #0F172A;
                border-color: #7DD3FC;
            }}
            QPushButton:pressed {{
                background-color: #0EA5E9;
                color: #0F172A;
            }}
            QPushButton:disabled {{
                background-color: #172030;
                color: #64748B;
                border-color: #243042;
            }}
            QPushButton#primaryBtn {{
                background-color: #0EA5E9;
                color: #0F172A;
                border: 1px solid #7DD3FC;
            }}
            QPushButton#primaryBtn:hover {{
                background-color: #38BDF8;
                color: #0F172A;
            }}
            QPushButton#dangerBtn:hover {{
                background-color: #EF4444;
                color: #FFFFFF;
                border-color: #FCA5A5;
            }}
            QPushButton#collapseBtn {{
                background-color: #243042;
                color: #F8FAFC;
                border: 1px solid #3E4C61;
                border-radius: 7px;
                padding: 0px;
                font-size: 12px;
                font-weight: 700;
            }}
            QPushButton#collapseBtn:hover {{
                background-color: #38BDF8;
                color: #0F172A;
            }}
            QComboBox {{
                background-color: #1E293B;
                color: #F8FAFC;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 0px 4px 0px 7px;
                font-family: "Segoe UI";
                font-size: 11px;
                font-weight: 700;
            }}
            QComboBox:hover {{
                border-color: #38BDF8;
            }}
            QComboBox::drop-down {{
                border: none;
                width: 18px;
            }}
            QComboBox::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
                border-left: 3px solid transparent;
                border-right: 3px solid transparent;
                border-top: 4px solid #CBD5E1;
                margin-right: 5px;
            }}
            QComboBox::down-arrow:hover {{
                border-top-color: #38BDF8;
            }}
            QComboBox QAbstractItemView {{
                background-color: #111827;
                color: #F8FAFC;
                border: 1px solid #475569;
                border-radius: 8px;
                padding: 3px;
                font-family: "Segoe UI";
                font-size: 11px;
                font-weight: 700;
                selection-background-color: #38BDF8;
                selection-color: #0F172A;
                outline: 0;
            }}
            QComboBox QAbstractItemView::item {{
                padding: 5px 7px;
                border-radius: 5px;
            }}
            """
        )

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip(f"Dịch Màn Hình v{APP_VERSION}")

        self.tray_menu = QMenu()
        self.tray_menu.setWindowFlags(
            self.tray_menu.windowFlags()
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.tray_menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.tray_menu.setStyleSheet(
            """
            QMenu {
                background-color: rgba(17, 24, 39, 246);
                color: #F8FAFC;
                border: 1.2px solid rgba(148, 163, 184, 85);
                border-radius: 10px;
                padding: 4px;
                font-family: "Segoe UI";
                font-size: 11px;
                font-weight: 700;
            }
            QMenu::item {
                padding: 5px 14px;
                border-radius: 6px;
                font-weight: 700;
            }
            QMenu::item:selected {
                background-color: #38BDF8;
                color: #0F172A;
            }
            QMenu::item:disabled {
                color: rgba(148, 163, 184, 150);
            }
            QMenu::separator {
                height: 1px;
                background: rgba(148, 163, 184, 48);
                margin: 3px 8px;
            }
            """
        )

        act_show = QAction("Hiện khung chức năng", self.tray_menu)
        act_show.triggered.connect(self.show_control_bar)

        act_show_overlay = QAction("Hiện khung dịch", self.tray_menu)
        act_show_overlay.triggered.connect(self.show_overlay)

        act_select = QAction("Chọn vùng dịch", self.tray_menu)
        act_select.triggered.connect(self.open_region_selector)

        act_dict = QAction("Tra từ điển", self.tray_menu)
        act_dict.triggered.connect(self.toggle_dictionary)

        act_update = QAction(f"Kiểm tra cập nhật (v{APP_VERSION})", self.tray_menu)
        act_update.triggered.connect(lambda: self.check_for_updates(silent=False))

        act_quit = QAction("Thoát", self.tray_menu)
        act_quit.triggered.connect(self.close_app)

        self.tray_menu.addAction(act_show)
        self.tray_menu.addAction(act_show_overlay)
        self.tray_menu.addAction(act_select)
        self.tray_menu.addAction(act_dict)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(act_update)
        self.tray_menu.addAction(act_quit)

        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_control_bar()

    def _position_initial_windows(self):
        screen = QApplication.primaryScreen().availableGeometry()
        self.adjustSize()
        self.move(screen.left() + (screen.width() - self.width()) // 2, screen.top() + 20)

        ox = screen.left() + (screen.width() - self.overlay.width()) // 2
        oy = screen.bottom() - self.overlay.height() - 48
        self.overlay.move(ox, max(screen.top() + 120, oy))

    def showEvent(self, event):
        super().showEvent(event)
        apply_rounded_window(self)
        self._sync_capture_exclusion()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._sync_capture_exclusion()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_capture_exclusion()

    def _set_win_capture_state(self, win: QWidget, overlap: bool):
        if win is None or not win.isVisible():
            return
        key = id(win)
        timer = self._capture_off_timers.get(key)
        if overlap:
            if timer is not None:
                timer.stop()
            set_exclude_from_capture(win, True)
        else:
            prev = getattr(win, "_capture_state", None)
            if prev is None or not prev[1]:
                return
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(
                    lambda w=win: set_exclude_from_capture(w, False) if w.isVisible() else None
                )
                self._capture_off_timers[key] = timer
            if not timer.isActive():
                timer.start(300)

    def _sync_capture_exclusion(self):
        active_region = (
            self.region
            if (self.region is not None and self.overlay.isVisible())
            else None
        )
        for win in (self, getattr(self, "overlay", None)):
            if win is None or not win.isVisible():
                continue
            if active_region is None:
                self._set_win_capture_state(win, False)
                continue
            wrect = get_window_physical_rect(win)
            overlap = rects_intersect(wrect, active_region, pad=8) if wrect else False
            self._set_win_capture_state(win, overlap)

    def _on_selector_destroyed(self):
        self.selector = None

    def get_current_ocr_lang(self) -> str:
        data = self.lang_combo.currentData()
        if isinstance(data, tuple) and len(data) == 2:
            return data[0]
        return "en-US"

    def get_current_target_lang(self) -> str:
        data = self.lang_combo.currentData()
        if isinstance(data, tuple) and len(data) == 2:
            return data[1]
        return "vi"

    def on_opacity_changed(self, value: int):
        self.opacity_value_label.setText(f"{value}%")
        self.overlay.set_opacity_percent(value)

    def toggle_collapse(self):
        self._menu_collapsed = not self._menu_collapsed
        self.menu_body.setVisible(not self._menu_collapsed)

        if self._menu_collapsed:
            self.title_label.setText("Dịch")
            self.btn_collapse.setText("+")
            self.btn_collapse.setToolTip("Mở rộng khung chức năng")
            self.header_layout.setSpacing(8)
            self.card_layout.setContentsMargins(8, 5, 7, 5)
            self.card_layout.setSpacing(0)
        else:
            self.title_label.setText(f"Dịch Màn Hình v{APP_VERSION}")
            self.btn_collapse.setText("−")
            self.btn_collapse.setToolTip("Thu gọn khung chức năng")
            self.header_layout.setSpacing(6)
            self.card_layout.setContentsMargins(10, 8, 10, 9)
            self.card_layout.setSpacing(7)

        self.card_layout.activate()
        self.adjustSize()
        self.clamp_to_current_screen(adjust_pos=True)

    def show_control_bar(self):
        if self._menu_collapsed:
            self.toggle_collapse()
        self.show()
        self.clamp_to_current_screen(adjust_pos=True)
        self.raise_()
        self.activateWindow()

    def hide_control_bar(self):
        self.hide()

    def show_overlay(self):
        self.overlay.show()
        self.overlay.clamp_to_current_screen(adjust_pos=True)
        self.overlay.raise_()
        if self.region is not None and self.worker is None:
            self.start_translation()
        self._sync_capture_exclusion()

    def hide_overlay(self):
        self.stop_translation()
        self.overlay.hide()
        self._sync_capture_exclusion()

    def open_region_selector(self):
        if self.selector is not None:
            try:
                self.selector.close()
            except RuntimeError:
                pass
            self.selector = None

        self.selector = RegionSelector()
        self.selector.destroyed.connect(self._on_selector_destroyed)
        self.selector.region_selected.connect(self.on_region_selected)
        self.selector.show()
        self.selector.raise_()
        self.selector.activateWindow()

    def on_region_selected(self, region: dict):
        self.region = region
        if not self.overlay.isVisible():
            self.overlay.show()
        self.overlay.set_text("Đang quét vùng đã chọn...")
        self._sync_capture_exclusion()
        self.start_translation()

    def reset_translation_content(self):
        self.stop_translation()
        self.region = None
        self._sync_capture_exclusion()
        self.overlay.reset_to_initial()

    def on_language_changed(self):
        if self.region is not None and self.overlay.isVisible():
            target_name = "tiếng Anh" if self.get_current_target_lang() == "en" else "tiếng Việt"
            self.overlay.set_text(f"Đang chuyển sang dịch {target_name}...")
            self.start_translation()

    def start_translation(self):
        self.stop_translation()
        if self.region is None:
            return

        from ocr_worker import TranslationWorker

        self.worker = TranslationWorker(
            region=self.region,
            ocr_lang=self.get_current_ocr_lang(),
            target_lang=self.get_current_target_lang(),
            interval_ms=160,
        )
        self.worker.translated.connect(self.overlay.set_text)
        self.worker.status_changed.connect(self.overlay.set_text)
        self.worker.start()

    def stop_translation(self):
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait(1500)
            self.worker = None

    def toggle_dictionary(self):
        if self.dict_window is None:
            from ui_dictionary import DictionaryWindow

            self.dict_window = DictionaryWindow(self.get_current_ocr_lang)
            self.dict_window.setWindowIcon(self.app_icon)
            enable_safe_resizing(self.dict_window, min_size=(340, 260))

        if self.dict_window.isVisible():
            self.dict_window.hide()
        else:
            self.dict_window.show()
            ctrl = getattr(self.dict_window, "_mm_window_controller", None)
            if ctrl is not None:
                ctrl.clamp_to_current_screen(adjust_pos=True)
            self.dict_window.raise_()
            self.dict_window.activateWindow()

    def check_for_updates(self, silent: bool = False):
        if self.update_checker is not None and self.update_checker.isRunning():
            return
        from updater import UpdateChecker

        self.update_checker = UpdateChecker(silent=silent)
        self.update_checker.update_available.connect(self._on_update_available)
        self.update_checker.up_to_date.connect(
            lambda msg: QMessageBox.information(None, "Cập nhật", msg)
        )
        self.update_checker.error_occurred.connect(
            lambda msg: QMessageBox.warning(None, "Kiểm tra cập nhật", msg)
        )
        self.update_checker.start()

    def _on_update_available(self, latest_ver: str, download_url: str, notes: str):
        is_frozen = getattr(sys, "frozen", False)
        is_exe_url = download_url.lower().endswith(".exe")

        prompt = (
            f"Đã có phiên bản mới: v{latest_ver} (hiện tại: v{APP_VERSION})\n\n"
            f"Nội dung cập nhật:\n{notes}\n\n"
            + (
                "Bạn có muốn tải và tự động cập nhật ngay không?"
                if is_frozen and is_exe_url
                else "Bạn có muốn mở trang tải bản mới trên trình duyệt không?"
            )
        )
        reply = QMessageBox.question(
            None,
            "Có bản cập nhật mới",
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        if is_frozen and is_exe_url:
            if self.update_downloader is not None and self.update_downloader.isRunning():
                return
            from updater import UpdateDownloader

            self.btn_update.setEnabled(False)
            self.btn_update.setText("Đang tải...")
            self.overlay.set_text(f"Đang tải bản cập nhật v{latest_ver}...")

            self.update_downloader = UpdateDownloader(download_url)
            self.update_downloader.finished_download.connect(self._on_update_downloaded)
            self.update_downloader.failed.connect(self._on_update_failed)
            self.update_downloader.start()
        elif download_url:
            import webbrowser

            webbrowser.open(download_url)

    def _on_update_downloaded(self, new_exe_path: str):
        self.btn_update.setEnabled(True)
        self.btn_update.setText("Cập nhật")
        if not os.path.exists(new_exe_path) or os.path.getsize(new_exe_path) < 100_000:
            QMessageBox.warning(None, "Lỗi cập nhật", "File cập nhật tải về không hợp lệ.")
            return
        try:
            from updater import launch_self_replace_bat

            launch_self_replace_bat(new_exe_path)
            QTimer.singleShot(150, self.close_app)
        except Exception as e:
            QMessageBox.warning(None, "Lỗi cập nhật", f"Không thể khởi chạy cập nhật: {e}")

    def _on_update_failed(self, err: str):
        self.btn_update.setEnabled(True)
        self.btn_update.setText("Cập nhật")
        QMessageBox.warning(None, "Lỗi tải cập nhật", f"Không tải được bản cập nhật:\n{err}")

    def close_app(self):
        for timer in self._capture_off_timers.values():
            timer.stop()
        self.stop_translation()
        if self.selector is not None:
            try:
                self.selector.close()
            except RuntimeError:
                pass
            self.selector = None
        if self.dict_window is not None:
            self.dict_window.close()
        self.overlay.close()
        self.tray.hide()
        QApplication.quit()


def _ensure_shortcuts_async():
    def _run():
        try:
            from shortcut_manager import ensure_default_shortcuts

            ensure_default_shortcuts()
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def main():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DichManHinh.App.1")
    except Exception:
        pass

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    app_icon = get_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    controller = ControlBar(app_icon)
    QTimer.singleShot(400, _ensure_shortcuts_async)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()