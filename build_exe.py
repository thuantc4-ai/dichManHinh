"""
Build script tạo single-file `dist/DichManHinh.exe` khởi động siêu nhanh:
1. Build bản PyInstaller --onedir đã tối giản bloat vào `build/onedir_dist/DichManHinh/`.
2. Nén thư mục onedir thành payload ZIP tốc độ giải nén cực nhanh.
3. Biên dịch native Windows launcher stub (~12 KB) gắn icon `assets/app_icon.ico`.
4. Ghép stub + ZIP payload + footer 48-byte thành `dist/DichManHinh.exe` duy nhất.
"""

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
CSC_PATH = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
MAGIC = b"DMH_FAST_RT_V1\x00\x00"


def run_step(cmd: list[str], title: str):
    print(f"==> {title}")
    res = subprocess.run(cmd, cwd=ROOT)
    if res.returncode != 0:
        raise SystemExit(f"Bước '{title}' thất bại (exit code {res.returncode})")


def create_runtime_zip(onedir_path: str, zip_path: str) -> str:
    """Nén toàn bộ thư mục onedir và trả về mã build_id 16 ký tự hex (SHA-256)."""
    if os.path.exists(zip_path):
        os.remove(zip_path)

    file_list: list[tuple[str, str]] = []
    for dirpath, _dirnames, filenames in os.walk(onedir_path):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, onedir_path).replace("\\", "/")
            file_list.append((full, rel))
    file_list.sort(key=lambda x: x[1])

    # Compresslevel=1: giải nén cực nhanh trên lần mở đầu tiên, vẫn giảm ~55% dung lượng
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        for full, rel in file_list:
            # File .onnx đã nén sẵn hoặc gần như bất khả nén -> lưu STORED cho nhanh
            comp = zipfile.ZIP_STORED if rel.lower().endswith(".onnx") else zipfile.ZIP_DEFLATED
            zf.write(full, arcname=rel, compress_type=comp)

    h = hashlib.sha256()
    with open(zip_path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]


def build_stub(stub_exe: str):
    if not os.path.isfile(CSC_PATH):
        raise SystemExit(f"Không tìm thấy trình biên dịch C# tại: {CSC_PATH}")

    launcher_cs = os.path.join(ROOT, "launcher", "Launcher.cs")
    icon_ico = os.path.join(ROOT, "assets", "app_icon.ico")
    cmd = [
        CSC_PATH,
        "/nologo",
        "/optimize+",
        "/target:winexe",
        "/platform:x64",
        f"/win32icon:{icon_ico}",
        "/r:System.IO.Compression.dll",
        "/r:System.IO.Compression.FileSystem.dll",
        "/r:System.Windows.Forms.dll",
        f"/out:{stub_exe}",
        launcher_cs,
    ]
    run_step(cmd, "Biên dịch native Windows fast-launcher stub")


def assemble_single_exe(stub_exe: str, zip_path: str, build_id: str, out_exe: str):
    os.makedirs(os.path.dirname(out_exe), exist_ok=True)
    stub_size = os.path.getsize(stub_exe)
    zip_size = os.path.getsize(zip_path)

    footer = (
        build_id.encode("ascii").ljust(16, b"\x00")
        + struct.pack("<QQ", stub_size, zip_size)
        + MAGIC
    )
    assert len(footer) == 48

    tmp_out = out_exe + ".building"
    with open(tmp_out, "wb") as out:
        with open(stub_exe, "rb") as f:
            shutil.copyfileobj(f, out, length=1024 * 1024)
        with open(zip_path, "rb") as f:
            shutil.copyfileobj(f, out, length=1024 * 1024)
        out.write(footer)

    if os.path.exists(out_exe):
        os.remove(out_exe)
    os.replace(tmp_out, out_exe)
    print(
        f"==> Đã tạo {out_exe} ({os.path.getsize(out_exe) / 1048576:.2f} MB, build_id={build_id})"
    )


def main():
    pyinstaller = os.path.join(ROOT, ".venv_build", "Scripts", "pyinstaller.exe")
    if not os.path.isfile(pyinstaller):
        pyinstaller = shutil.which("pyinstaller") or "pyinstaller"

    onedir_dist = os.path.join(ROOT, "build", "onedir_dist")
    onedir_app = os.path.join(onedir_dist, "DichManHinh")
    os.makedirs(onedir_dist, exist_ok=True)

    run_step(
        [
            pyinstaller,
            "--noconfirm",
            "--distpath",
            onedir_dist,
            os.path.join(ROOT, "DichManHinh.spec"),
        ],
        "Đóng gói PyInstaller --onedir (đã lọc bỏ bloat)",
    )

    zip_path = os.path.join(ROOT, "build", "runtime_payload.zip")
    print("==> Nén runtime payload...")
    build_id = create_runtime_zip(onedir_app, zip_path)
    print(f"    ZIP size: {os.path.getsize(zip_path) / 1048576:.2f} MB | build_id: {build_id}")

    stub_exe = os.path.join(ROOT, "build", "launcher_stub.exe")
    build_stub(stub_exe)

    out_exe = os.path.join(ROOT, "dist", "DichManHinh.exe")
    assemble_single_exe(stub_exe, zip_path, build_id, out_exe)


if __name__ == "__main__":
    main()
