import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from PyQt6.QtCore import QThread, pyqtSignal

from config import APP_VERSION

GITHUB_REPO = "thuantc4-ai/dichManHinh"
GITHUB_LATEST_RELEASE_URL = (
    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
)
USER_AGENT = f"DichManHinh-Updater/{APP_VERSION}"


def _parse_version(version_str: str) -> tuple[int, ...]:
    """Chuyển chuỗi phiên bản (vd 'v1.10.2') thành tuple số nguyên để so sánh chính xác."""
    cleaned = version_str.strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    return tuple(int(n) for n in nums) if nums else (0,)


class UpdateChecker(QThread):
    """Kiểm tra thẳng phiên bản mới nhất trên GitHub Releases."""

    update_available = pyqtSignal(str, str, str)  # latest_ver, download_url, notes
    up_to_date = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self, silent: bool = False):
        super().__init__()
        self.silent = silent

    def run(self):
        try:
            req = urllib.request.Request(
                GITHUB_LATEST_RELEASE_URL,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/vnd.github+json",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            tag_name = str(data.get("tag_name", "")).strip()
            latest_ver = tag_name.lstrip("vV")
            if not latest_ver:
                if not self.silent:
                    self.error_occurred.emit("Không đọc được số phiên bản mới từ GitHub.")
                return

            if _parse_version(latest_ver) > _parse_version(APP_VERSION):
                download_url = ""
                for asset in data.get("assets", []):
                    name = str(asset.get("name", "")).lower()
                    if name.endswith(".exe"):
                        download_url = str(asset.get("browser_download_url", ""))
                        break

                if not download_url:
                    download_url = str(data.get("html_url", ""))

                notes = str(data.get("body") or "Không có ghi chú cập nhật.").strip()
                self.update_available.emit(latest_ver, download_url, notes)
            else:
                if not self.silent:
                    self.up_to_date.emit(
                        f"Bạn đang dùng phiên bản mới nhất (v{APP_VERSION})."
                    )

        except urllib.error.HTTPError as e:
            if not self.silent:
                if e.code == 404:
                    self.up_to_date.emit(
                        f"Chưa có bản phát hành nào mới hơn (hiện tại: v{APP_VERSION})."
                    )
                else:
                    self.error_occurred.emit(f"Lỗi máy chủ GitHub (HTTP {e.code}).")
        except Exception as e:
            if not self.silent:
                self.error_occurred.emit(f"Không thể kiểm tra cập nhật:\n{e}")


class UpdateDownloader(QThread):
    """Tải file .exe phiên bản mới nhất về thư mục tạm."""

    finished_download = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, download_url: str):
        super().__init__()
        self.download_url = download_url

    def run(self):
        dest_path = os.path.join(
            tempfile.gettempdir(), f"DichManHinh_update_{os.getpid()}.exe"
        )
        try:
            req = urllib.request.Request(
                self.download_url,
                headers={"User-Agent": USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=60) as resp, open(
                dest_path, "wb"
            ) as out_file:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_file.write(chunk)

            self.finished_download.emit(dest_path)
        except Exception as e:
            try:
                if os.path.exists(dest_path):
                    os.remove(dest_path)
            except OSError:
                pass
            self.failed.emit(str(e))


def _resolve_launcher_exe() -> str | None:
    """Tìm đường dẫn file DichManHinh.exe gốc (fast-launcher) nếu đang chạy từ thư mục runtime cache."""
    env_path = os.environ.get("DICHMANHINH_LAUNCHER_EXE", "").strip()
    if env_path and os.path.isfile(env_path):
        return os.path.abspath(env_path)

    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    marker = os.path.join(exe_dir, "launcher_path.txt")
    if os.path.isfile(marker):
        try:
            saved = open(marker, "r", encoding="utf-8").read().strip()
            if saved and os.path.isfile(saved):
                return os.path.abspath(saved)
        except OSError:
            pass
    return None


def launch_self_replace_bat(new_exe_path: str):
    """Tạo script .bat đợi app cũ thoát hẳn, ghi đè .exe mới (hoặc chạy trực tiếp bản mới) và mở lại."""
    current_exe = os.path.abspath(sys.executable)
    exe_dir = os.path.dirname(current_exe)
    new_exe_abs = os.path.abspath(new_exe_path)
    pid = os.getpid()

    is_cached_runtime = os.path.isfile(os.path.join(exe_dir, ".ready"))
    launcher_exe = _resolve_launcher_exe() if is_cached_runtime else None

    bat_path = os.path.join(tempfile.gettempdir(), f"dichmanhinh_update_{pid}.bat")

    if is_cached_runtime and not launcher_exe:
        # Người dùng chạy từ shortcut và đã xóa file .exe gốc -> chạy thẳng file mới để tự giải nén runtime mới & cập nhật shortcut
        update_section = f"""
start "" "{new_exe_abs}"
"""
    else:
        target_exe = launcher_exe if launcher_exe else current_exe
        target_dir = os.path.dirname(target_exe)
        update_section = f"""
:: Ghi đè file mới (dùng copy /Y để chạy ổn cả khi khác ổ C:/D:, thử tối đa 15 lần)
set /a copy_tries=0
:copy_loop
copy /Y "{new_exe_abs}" "{target_exe}" >nul 2>&1
if errorlevel 1 (
    set /a copy_tries+=1
    if %copy_tries% LSS 15 (
        ping 127.0.0.1 -n 2 >nul
        goto copy_loop
    )
    goto end_script
)

:: Xóa file tải tạm sau khi đã ghi đè thành công
del /F /Q "{new_exe_abs}" >nul 2>&1

:: Mở lại bản mới trong thư mục gốc của app
cd /d "{target_dir}"
start "" "{target_exe}"
"""

    bat_content = f"""@echo off
chcp 65001 >nul
set "_MEIPASS="
set "_MEIPASS2="
set "PYI_APPLICATION_HOME_DIR="
set "PYTHONPATH="
set "PYTHONHOME="

:: Đợi tiến trình con thoát hẳn (tối đa ~15 giây, dùng ping thay timeout để chạy ngầm không lỗi)
set /a tries=0
:wait_loop
tasklist /FI "PID eq {pid}" 2>NUL | find /I "{pid}" >NUL
if "%ERRORLEVEL%"=="0" (
    set /a tries+=1
    if %tries% LSS 15 (
        ping 127.0.0.1 -n 2 >nul
        goto wait_loop
    )
    taskkill /PID {pid} /F >nul 2>&1
)

:: Đợi thêm ~1 giây để tiến trình cha nhả khóa file .exe
ping 127.0.0.1 -n 2 >nul
{update_section}
:end_script
:: Tự xóa file .bat tạm
del /F /Q "%~f0" >nul 2>&1
"""

    with open(bat_path, "w", encoding="utf-8") as f:
        f.write(bat_content)

    clean_env = os.environ.copy()
    for key in (
        "_MEIPASS",
        "_MEIPASS2",
        "PYI_APPLICATION_HOME_DIR",
        "PYTHONPATH",
        "PYTHONHOME",
    ):
        clean_env.pop(key, None)

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE

    subprocess.Popen(
        ["cmd.exe", "/c", bat_path],
        cwd=exe_dir,
        env=clean_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        startupinfo=startupinfo,
        close_fds=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )