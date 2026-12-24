def launch_self_replace_bat(new_exe_path: str):
    """Tạo file .bat tạm để ghi đè file .exe đang chạy và mở lại trong môi trường sạch."""
    current_exe = sys.executable
    bat_path = os.path.join(tempfile.gettempdir(), "dichman_self_update.bat")
    bat_content = (
        "@echo off\r\n"
        "chcp 65001 > nul\r\n"
        'set "_MEIPASS2="\r\n'
        'set "_PYI_APPLICATION_HOME_DIR="\r\n'
        'set "_PYI_ARCHIVE_FILE="\r\n'
        'set "_PYI_PARENT_PROCESS_LEVEL="\r\n'
        'set "_PYI_SPLASH_IPC="\r\n'
        'set "PYINSTALLER_RESET_ENVIRONMENT=1"\r\n'
        "set /a RETRY=0\r\n"
        ":WAIT_MOVE\r\n"
        "timeout /t 1 /nobreak > nul\r\n"
        f'move /y "{new_exe_path}" "{current_exe}" > nul 2>&1\r\n'
        "if not errorlevel 1 goto LAUNCH\r\n"
        "set /a RETRY+=1\r\n"
        "if %RETRY% LSS 15 goto WAIT_MOVE\r\n"
        ":LAUNCH\r\n"
        f'start "" "{current_exe}"\r\n'
        'del "%~f0"\r\n'
    )
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write(bat_content)

    # Xóa sạch biến môi trường tạm của bản cũ để PyInstaller giải nén bản mới bình thường
    clean_env = {
        k: v for k, v in os.environ.items()
        if not k.startswith(("_PYI_", "_MEIPASS"))
    }
    if "PATH" in clean_env:
        clean_env["PATH"] = os.pathsep.join(
            p for p in clean_env["PATH"].split(os.pathsep) if "_MEI" not in p
        )
    clean_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

    subprocess.Popen(
        ["cmd", "/c", bat_path],
        env=clean_env,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
    )