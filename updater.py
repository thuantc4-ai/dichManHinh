import sys
import os
import json
import tempfile
import subprocess
import urllib.request
from PyQt6.QtCore import QThread, pyqtSignal

from config import APP_VERSION, GITHUB_REPO, USER_AGENT
from utils import parse_version


class UpdateChecker(QThread):
    update_available = pyqtSignal(str, str, str)
    up_to_date = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self, silent: bool = True):
        super().__init__()
        self.silent = silent

    def run(self):
        self.setPriority(QThread.Priority.LowPriority)
        if not GITHUB_REPO or "TEN_GITHUB" in GITHUB_REPO:
            if not self.silent:
                self.error_occurred.emit(
                    "Chưa cấu hình GITHUB_REPO trong file config.py.\n"
                    "Hãy thay 'TEN_GITHUB/DichManHinh' bằng repo GitHub của bạn."
                )
            return

        try:
            api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
            req = urllib.request.Request(
                api_url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/vnd.github+json",
                },
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            latest_ver = data.get("tag_name", "").lstrip("vV").strip()
            if not latest_ver:
                return

            if parse_version(latest_ver) > parse_version(APP_VERSION):
                download_url = data.get("html_url", "")
                for asset in data.get("assets", []):
                    name = asset.get("name", "").lower()
                    if name.endswith(".exe"):
                        download_url = asset.get("browser_download_url", download_url)
                        break
                notes = (data.get("body") or "Bản cập nhật mới đã sẵn sàng.").strip()
                self.update_available.emit(latest_ver, download_url, notes[:400])
            elif not self.silent:
                self.up_to_date.emit(f"Bạn đang dùng phiên bản mới nhất (v{APP_VERSION}).")

        except Exception as e:
            if not self.silent:
                self.error_occurred.emit(f"Không kiểm tra được cập nhật: {e}")


class UpdateDownloader(QThread):
    finished_download = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, url: str):
        super().__init__()
        self.url = url

    def run(self):
        try:
            temp_exe = os.path.join(tempfile.gettempdir(), "DichManHinh_update.exe")
            req = urllib.request.Request(self.url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp, open(temp_exe, "wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
            self.finished_download.emit(temp_exe)
        except Exception as e:
            self.failed.emit(str(e))


def launch_self_replace_bat(new_exe_path: str):
    """Tạo file .bat tạm để ghi đè file .exe đang chạy rồi khởi động lại."""
    current_exe = sys.executable
    bat_path = os.path.join(tempfile.gettempdir(), "dichman_self_update.bat")
    bat_content = (
        "@echo off\r\n"
        "chcp 65001 > nul\r\n"
        "timeout /t 2 /nobreak > nul\r\n"
        f'move /y "{new_exe_path}" "{current_exe}" > nul\r\n'
        f'start "" "{current_exe}"\r\n'
        'del "%~f0"\r\n'
    )
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write(bat_content)

    subprocess.Popen(
        ["cmd", "/c", bat_path],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )