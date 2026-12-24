import sys
import webbrowser
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication, QWidget, QHBoxLayout, QPushButton,
    QComboBox, QSystemTrayIcon, QMenu, QMessageBox
)

from config import APP_VERSION
from utils import exclude_from_capture, create_tray_icon
from ocr_worker import TranslationWorker
from updater import UpdateChecker, UpdateDownloader, launch_self_replace_bat
from ui_overlay import RegionSelector, SubtitleOverlay
from ui_dictionary import DictionaryWindow


class ControlBar(QWidget):
    """Thanh điều khiển chính và quản lý khay hệ thống."""
    def __init__(self):
        super().__init__()
        self._drag_pos = None
        self._force_quit = False
        self._notified_tray = False
        self.region = None
        self.worker = None
        self.selector = None
        self.updater = None
        self.downloader = None

        self.app_icon = create_tray_icon()
        self.setWindowIcon(self.app_icon)

        self.overlay = SubtitleOverlay()
        self.overlay.move(250, 520)
        self.overlay.restore_requested.connect(self.show_control_bar)
        self.overlay.show()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setStyleSheet(
            """
            QWidget {
                background-color: #1E1E24;
                color: #EAEAEA;
                font-family: "Segoe UI";
                font-size: 12px;
                border-radius: 8px;
            }
            QPushButton {
                background-color: #2E2E38;
                border: 1px solid #3E3E4E;
                border-radius: 5px;
                padding: 5px 10px;
            }
            QPushButton:hover { background-color: #3E3E4E; }
            QPushButton:checked { background-color: #00897B; border-color: #00BFA5; }
            QPushButton:disabled {
                background-color: #23232A;
                color: #6E6E7A;
                border-color: #2E2E38;
            }
            QPushButton#btnStop {
                background-color: #B71C1C;
                border-color: #E53935;
                color: #FFFFFF;
            }
            QPushButton#btnStop:hover { background-color: #D32F2F; }
            QPushButton#btnStop:disabled {
                background-color: #23232A;
                color: #6E6E7A;
                border-color: #2E2E38;
            }
            QComboBox {
                background-color: #2E2E38;
                border: 1px solid #3E3E4E;
                border-radius: 5px;
                padding: 4px 8px;
            }
            """
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self.btn_region = QPushButton("🎯 Chọn vùng")
        self.btn_region.clicked.connect(self.open_selector)

        self.lang_combo = QComboBox()
        self.lang_combo.addItem("Anh -> Việt", "en-US")
        self.lang_combo.addItem("Nhật -> Việt", "ja")
        self.lang_combo.addItem("Trung -> Việt", "zh-Hans")
        self.lang_combo.addItem("Hàn -> Việt", "ko")
        self.lang_combo.currentIndexChanged.connect(self.on_language_changed)

        self.btn_start = QPushButton("▶ Bắt đầu")
        self.btn_start.clicked.connect(self.start_translation)

        self.btn_stop = QPushButton("⏹ Dừng dịch")
        self.btn_stop.setObjectName("btnStop")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_translation)

        self.btn_dict = QPushButton("📖 Tra từ")
        self.btn_dict.setToolTip("Mở cửa sổ tra từ điển nhanh")
        self.btn_dict.clicked.connect(self.toggle_dictionary)

        self.btn_lock = QPushButton("👻 Xuyên chuột")
        self.btn_lock.setCheckable(True)
        self.btn_lock.toggled.connect(self.set_click_through)

        self.btn_minimize = QPushButton("🗕")
        self.btn_minimize.setFixedWidth(28)
        self.btn_minimize.setToolTip("Thu gọn xuống khay hệ thống (vẫn giữ bản dịch)")
        self.btn_minimize.clicked.connect(self.hide_to_tray)

        self.btn_quit = QPushButton("✕")
        self.btn_quit.setFixedWidth(28)
        self.btn_quit.setToolTip("Thoát hẳn ứng dụng")
        self.btn_quit.clicked.connect(self.close_app)

        layout.addWidget(self.btn_region)
        layout.addWidget(self.lang_combo)
        layout.addWidget(self.btn_start)
        layout.addWidget(self.btn_stop)
        layout.addWidget(self.btn_dict)
        layout.addWidget(self.btn_lock)
        layout.addWidget(self.btn_minimize)
        layout.addWidget(self.btn_quit)

        self.dict_window = DictionaryWindow(lambda: self.lang_combo.currentData())
        self.dict_window.move(120, 120)

        self._setup_tray()
        self.move(60, 60)

        self.check_for_updates(silent=True)

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip(f"Dịch màn hình tự động v{APP_VERSION}")

        menu = QMenu()

        self.act_toggle_bar = QAction("Hiện / Ẩn thanh điều khiển", self)
        self.act_toggle_bar.triggered.connect(self.toggle_control_bar)

        self.act_dict = QAction("📖 Tra từ điển nhanh", self)
        self.act_dict.triggered.connect(self.toggle_dictionary)

        self.act_region = QAction("🎯 Chọn vùng mới", self)
        self.act_region.triggered.connect(self.open_selector)

        self.act_start = QAction("▶ Bắt đầu dịch", self)
        self.act_start.triggered.connect(self.start_translation)

        self.act_stop = QAction("⏹ Dừng dịch", self)
        self.act_stop.setEnabled(False)
        self.act_stop.triggered.connect(self.stop_translation)

        self.act_lock = QAction("👻 Xuyên chuột", self)
        self.act_lock.setCheckable(True)
        self.act_lock.toggled.connect(self.set_click_through)

        self.act_toggle_overlay = QAction("👁 Ẩn / Hiện khung bản dịch", self)
        self.act_toggle_overlay.triggered.connect(self.toggle_overlay)

        self.act_update = QAction(f"🔄 Kiểm tra cập nhật (v{APP_VERSION})", self)
        self.act_update.triggered.connect(lambda: self.check_for_updates(silent=False))

        self.act_quit = QAction("✕ Thoát hẳn ứng dụng", self)
        self.act_quit.triggered.connect(self.close_app)

        menu.addAction(self.act_toggle_bar)
        menu.addAction(self.act_dict)
        menu.addSeparator()
        menu.addAction(self.act_region)
        menu.addAction(self.act_start)
        menu.addAction(self.act_stop)
        menu.addAction(self.act_lock)
        menu.addAction(self.act_toggle_overlay)
        menu.addSeparator()
        menu.addAction(self.act_update)
        menu.addAction(self.act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_tray_activated)
        self.tray.show()

    def toggle_dictionary(self):
        if self.dict_window.isVisible():
            self.dict_window.hide()
        else:
            self.dict_window.show()
            self.dict_window.raise_()
            self.dict_window.activateWindow()

    def check_for_updates(self, silent: bool = True):
        if self.updater and self.updater.isRunning():
            return
        self.updater = UpdateChecker(silent=silent)
        self.updater.update_available.connect(self.on_update_available)
        self.updater.up_to_date.connect(
            lambda msg: QMessageBox.information(self, "Cập nhật", msg)
        )
        self.updater.error_occurred.connect(
            lambda msg: QMessageBox.warning(self, "Cập nhật", msg)
        )
        self.updater.start()

    def on_update_available(self, new_ver: str, url: str, notes: str):
        reply = QMessageBox.question(
            self,
            "Có bản cập nhật mới",
            f"Đã có phiên bản mới v{new_ver} (hiện tại: v{APP_VERSION}).\n\n"
            f"Thay đổi:\n{notes}\n\n"
            "Bạn có muốn tải và tự động cập nhật ngay không?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        if getattr(sys, "frozen", False) and url.lower().endswith(".exe"):
            self.overlay.set_text(f"🔄 Đang tải bản cập nhật v{new_ver}...")
            self.downloader = UpdateDownloader(url)
            self.downloader.finished_download.connect(self.on_update_downloaded)
            self.downloader.failed.connect(
                lambda err: QMessageBox.warning(self, "Lỗi tải cập nhật", err)
            )
            self.downloader.start()
        else:
            webbrowser.open(url)

    def on_update_downloaded(self, temp_exe_path: str):
        launch_self_replace_bat(temp_exe_path)
        self.close_app()

    def on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_control_bar()

    def hide_to_tray(self):
        self.hide()
        if not self._notified_tray and QSystemTrayIcon.supportsMessages():
            self._notified_tray = True
            self.tray.showMessage(
                "Đã thu gọn thanh điều khiển",
                "Khung bản dịch vẫn giữ trên màn hình. Click icon chữ D ở khay hệ thống để mở lại.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )

    def show_control_bar(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_control_bar(self):
        if self.isVisible():
            self.hide()
        else:
            self.show_control_bar()

    def toggle_overlay(self):
        if self.overlay.isVisible():
            self.overlay.hide()
        else:
            self.overlay.show()
            exclude_from_capture(self.overlay)

    def set_click_through(self, enabled: bool):
        self.overlay.set_click_through(enabled)
        self.btn_lock.blockSignals(True)
        self.btn_lock.setChecked(enabled)
        self.btn_lock.blockSignals(False)
        self.act_lock.blockSignals(True)
        self.act_lock.setChecked(enabled)
        self.act_lock.blockSignals(False)

    def showEvent(self, event):
        super().showEvent(event)
        exclude_from_capture(self)

    def closeEvent(self, event):
        if not self._force_quit:
            event.ignore()
            self.hide_to_tray()
        else:
            event.accept()

    def open_selector(self):
        self.stop_worker(show_status=False)
        self.selector = RegionSelector()
        self.selector.region_selected.connect(self.on_region_selected)
        self.selector.show()

    def on_region_selected(self, region: dict):
        self.region = region
        if not self.overlay.isVisible():
            self.overlay.show()
        self.overlay.set_text("Đã chọn vùng! Đang tự động dịch...")
        self.start_worker()

    def on_language_changed(self):
        if self.worker is not None:
            self.start_worker()

    def start_translation(self):
        if not self.region:
            self.open_selector()
            return
        if not self.overlay.isVisible():
            self.overlay.show()
        self.overlay.set_text("Đang tự động dịch...")
        self.start_worker()

    def stop_translation(self):
        self.stop_worker(show_status=True)

    def start_worker(self):
        self.stop_worker(show_status=False)
        ocr_lang = self.lang_combo.currentData()
        self.worker = TranslationWorker(
            region=self.region,
            ocr_lang=ocr_lang,
            target_lang="vi",
            interval_ms=350,
        )
        self.worker.translated.connect(self.overlay.set_text)
        self.worker.status_changed.connect(self.overlay.set_text)
        self.worker.start()

        self.btn_start.setEnabled(False)
        self.btn_start.setText("● Đang dịch")
        self.btn_stop.setEnabled(True)
        self.act_start.setEnabled(False)
        self.act_stop.setEnabled(True)

    def stop_worker(self, show_status: bool = False):
        if self.worker:
            self.worker.stop()
            self.worker.wait(1500)
            self.worker = None

        self.btn_start.setEnabled(True)
        self.btn_start.setText("▶ Bắt đầu")
        self.btn_stop.setEnabled(False)
        self.act_start.setEnabled(True)
        self.act_stop.setEnabled(False)

        if show_status:
            self.overlay.set_text("⏹ Đã dừng dịch. Bấm '▶ Bắt đầu' để dịch tiếp.")

    def close_app(self):
        self._force_quit = True
        self.stop_worker(show_status=False)
        self.tray.hide()
        self.dict_window.close()
        self.overlay.close()
        self.close()
        QApplication.quit()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    bar = ControlBar()
    bar.show()
    sys.exit(app.exec())