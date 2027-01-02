import ctypes
from ctypes import wintypes
import os
import sys

SHORTCUT_NAME = "Dịch Màn Hình"
SHORTCUT_DESCRIPTION = "Dịch Màn Hình - Dịch nhanh vùng văn bản trên màn hình"

CSIDL_PROGRAMS = 0x0002
CSIDL_DESKTOPDIRECTORY = 0x0010
SHGFP_TYPE_CURRENT = 0

CLSCTX_INPROC_SERVER = 0x1
COINIT_APARTMENTTHREADED = 0x2
S_OK = 0x00000000
S_FALSE = 0x00000001
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106 signed 32-bit
SW_SHOWNORMAL = 1


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, guid_str: str) -> "_GUID":
        cleaned = guid_str.strip("{}").split("-")
        d1 = int(cleaned[0], 16)
        d2 = int(cleaned[1], 16)
        d3 = int(cleaned[2], 16)
        tail = bytes.fromhex(cleaned[3] + cleaned[4])
        arr = (ctypes.c_ubyte * 8)(*tail)
        return cls(d1, d2, d3, arr)


CLSID_ShellLink = _GUID.from_str("{00021401-0000-0000-C000-000000000046}")
IID_IShellLinkW = _GUID.from_str("{000214F9-0000-0000-C000-000000000046}")
IID_IPersistFile = _GUID.from_str("{0000010B-0000-0000-C000-000000000046}")


def _get_special_folder(csidl: int, fallback: str) -> str:
    if sys.platform == "win32":
        try:
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            hr = ctypes.windll.shell32.SHGetFolderPathW(
                None, csidl, None, SHGFP_TYPE_CURRENT, buf
            )
            if hr == 0 and buf.value:
                return buf.value
        except Exception:
            pass
    return fallback


def get_desktop_dir() -> str:
    return _get_special_folder(
        CSIDL_DESKTOPDIRECTORY,
        os.path.join(os.path.expanduser("~"), "Desktop"),
    )


def get_start_menu_dir() -> str:
    appdata = os.environ.get(
        "APPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    )
    return _get_special_folder(
        CSIDL_PROGRAMS,
        os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs"),
    )


def get_shortcut_path(location: str) -> str:
    if location == "desktop":
        folder = get_desktop_dir()
    elif location == "start_menu":
        folder = get_start_menu_dir()
    else:
        raise ValueError(f"Unsupported shortcut location: {location}")
    return os.path.join(folder, f"{SHORTCUT_NAME}.lnk")


def shortcut_exists(location: str) -> bool:
    return os.path.isfile(get_shortcut_path(location))


def get_launch_spec() -> tuple[str, str, str, str, int]:
    """Trả về (target_path, arguments, working_dir, icon_path, icon_index)."""
    if getattr(sys, "frozen", False):
        exe_path = os.path.abspath(sys.executable)
        return exe_path, "", os.path.dirname(exe_path), exe_path, 0

    src_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(src_dir, ".."))
    main_py = os.path.join(src_dir, "main.py")

    python_exe = os.path.abspath(sys.executable)
    pythonw_exe = os.path.join(os.path.dirname(python_exe), "pythonw.exe")
    target = pythonw_exe if os.path.isfile(pythonw_exe) else python_exe

    icon_ico = os.path.join(project_root, "assets", "app_icon.ico")
    icon_path = icon_ico if os.path.isfile(icon_ico) else target

    return target, f'"{main_py}"', project_root, icon_path, 0


def _vtable_entry(com_ptr: ctypes.c_void_p, index: int):
    vtable_ptr = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.c_void_p)).contents.value
    fn_ptr_addr = vtable_ptr + index * ctypes.sizeof(ctypes.c_void_p)
    return ctypes.cast(fn_ptr_addr, ctypes.POINTER(ctypes.c_void_p)).contents.value


def _call_com(com_ptr: ctypes.c_void_p, index: int, restype, argtypes, *args):
    fn_addr = _vtable_entry(com_ptr, index)
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(fn_addr)(com_ptr, *args)


def _release_com(com_ptr: ctypes.c_void_p):
    if com_ptr and com_ptr.value:
        try:
            _call_com(com_ptr, 2, wintypes.ULONG, ())
        except Exception:
            pass


def _notify_shell_dir(folder_path: str):
    if sys.platform != "win32":
        return
    try:
        shell32 = ctypes.windll.shell32
        shell32.SHChangeNotify.argtypes = [
            ctypes.c_long,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        shell32.SHChangeNotify.restype = None
        shell32.SHChangeNotify(
            0x00001000,  # SHCNE_UPDATEDIR
            0x0005,      # SHCNF_PATHW
            ctypes.c_wchar_p(folder_path),
            None,
        )
    except Exception:
        pass


def create_windows_shortcut(
    lnk_path: str,
    target_path: str,
    arguments: str = "",
    working_dir: str = "",
    description: str = SHORTCUT_DESCRIPTION,
    icon_path: str = "",
    icon_index: int = 0,
) -> str:
    """Tạo file shortcut .lnk chuẩn Windows bằng COM IShellLinkW + IPersistFile."""
    if sys.platform != "win32":
        raise OSError("Tạo shortcut chỉ hỗ trợ trên Windows.")

    os.makedirs(os.path.dirname(os.path.abspath(lnk_path)), exist_ok=True)

    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    hr_init = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    need_uninit = hr_init in (S_OK, S_FALSE)
    if hr_init < 0 and hr_init != RPC_E_CHANGED_MODE:
        raise OSError(f"CoInitializeEx thất bại (HRESULT=0x{hr_init & 0xFFFFFFFF:08X})")

    shell_link = ctypes.c_void_p()
    persist_file = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_ShellLink),
            None,
            CLSCTX_INPROC_SERVER,
            ctypes.byref(IID_IShellLinkW),
            ctypes.byref(shell_link),
        )
        if hr < 0 or not shell_link.value:
            raise OSError(f"CoCreateInstance(ShellLink) thất bại (HRESULT=0x{hr & 0xFFFFFFFF:08X})")

        # IShellLinkW::SetPath (index 20)
        hr = _call_com(shell_link, 20, ctypes.c_long, (wintypes.LPCWSTR,), target_path)
        if hr < 0:
            raise OSError(f"SetPath thất bại (HRESULT=0x{hr & 0xFFFFFFFF:08X})")

        # IShellLinkW::SetArguments (index 11)
        if arguments:
            hr = _call_com(shell_link, 11, ctypes.c_long, (wintypes.LPCWSTR,), arguments)
            if hr < 0:
                raise OSError(f"SetArguments thất bại (HRESULT=0x{hr & 0xFFFFFFFF:08X})")

        # IShellLinkW::SetWorkingDirectory (index 9)
        if working_dir:
            hr = _call_com(shell_link, 9, ctypes.c_long, (wintypes.LPCWSTR,), working_dir)
            if hr < 0:
                raise OSError(f"SetWorkingDirectory thất bại (HRESULT=0x{hr & 0xFFFFFFFF:08X})")

        # IShellLinkW::SetDescription (index 7)
        if description:
            _call_com(shell_link, 7, ctypes.c_long, (wintypes.LPCWSTR,), description)

        # IShellLinkW::SetShowCmd (index 15)
        _call_com(shell_link, 15, ctypes.c_long, (ctypes.c_int,), SW_SHOWNORMAL)

        # IShellLinkW::SetIconLocation (index 17)
        if icon_path:
            _call_com(
                shell_link,
                17,
                ctypes.c_long,
                (wintypes.LPCWSTR, ctypes.c_int),
                icon_path,
                int(icon_index),
            )

        # IUnknown::QueryInterface -> IPersistFile (index 0)
        hr = _call_com(
            shell_link,
            0,
            ctypes.c_long,
            (ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)),
            ctypes.byref(IID_IPersistFile),
            ctypes.byref(persist_file),
        )
        if hr < 0 or not persist_file.value:
            raise OSError(f"QueryInterface(IPersistFile) thất bại (HRESULT=0x{hr & 0xFFFFFFFF:08X})")

        # IPersistFile::Save (index 6)
        abs_lnk = os.path.abspath(lnk_path)
        hr = _call_com(
            persist_file,
            6,
            ctypes.c_long,
            (wintypes.LPCWSTR, wintypes.BOOL),
            abs_lnk,
            1,
        )
        if hr < 0:
            raise OSError(f"IPersistFile::Save thất bại (HRESULT=0x{hr & 0xFFFFFFFF:08X})")

        # Thông báo Shell cập nhật biểu tượng shortcut mới
        _notify_shell_dir(os.path.dirname(abs_lnk))

        return abs_lnk
    finally:
        _release_com(persist_file)
        _release_com(shell_link)
        if need_uninit:
            ole32.CoUninitialize()


def _read_windows_shortcut_target(lnk_path: str) -> str | None:
    """Đọc TargetPath hiện tại của file .lnk bằng COM IShellLinkW + IPersistFile."""
    if sys.platform != "win32" or not os.path.isfile(lnk_path):
        return None

    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    hr_init = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    need_uninit = hr_init in (S_OK, S_FALSE)
    if hr_init < 0 and hr_init != RPC_E_CHANGED_MODE:
        return None

    shell_link = ctypes.c_void_p()
    persist_file = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_ShellLink),
            None,
            CLSCTX_INPROC_SERVER,
            ctypes.byref(IID_IShellLinkW),
            ctypes.byref(shell_link),
        )
        if hr < 0 or not shell_link.value:
            return None

        hr = _call_com(
            shell_link,
            0,
            ctypes.c_long,
            (ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)),
            ctypes.byref(IID_IPersistFile),
            ctypes.byref(persist_file),
        )
        if hr < 0 or not persist_file.value:
            return None

        # IPersistFile::Load (index 5), STGM_READ = 0
        hr = _call_com(
            persist_file,
            5,
            ctypes.c_long,
            (wintypes.LPCWSTR, wintypes.DWORD),
            os.path.abspath(lnk_path),
            0,
        )
        if hr < 0:
            return None

        # IShellLinkW::GetPath (index 3)
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        hr = _call_com(
            shell_link,
            3,
            ctypes.c_long,
            (wintypes.LPWSTR, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD),
            buf,
            wintypes.MAX_PATH,
            None,
            0,
        )
        if hr < 0:
            return None
        return buf.value or None
    except Exception:
        return None
    finally:
        _release_com(persist_file)
        _release_com(shell_link)
        if need_uninit:
            ole32.CoUninitialize()


def ensure_default_shortcuts(locations: tuple[str, ...] = ("desktop", "start_menu")) -> list[str]:
    """Tự động đảm bảo shortcut mặc định của file .exe tồn tại và trỏ đúng đường dẫn hiện tại."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return []

    current_exe = os.path.normcase(os.path.abspath(sys.executable))
    updated: list[str] = []

    for loc in locations:
        try:
            lnk_path = get_shortcut_path(loc)
            existing_target = _read_windows_shortcut_target(lnk_path)
            if existing_target and os.path.normcase(os.path.abspath(existing_target)) == current_exe:
                continue
            updated.append(create_app_shortcut(loc))
        except Exception:
            pass

    return updated


def create_app_shortcut(location: str) -> str:
    """Tạo hoặc cập nhật shortcut cho ứng dụng tại 'desktop' hoặc 'start_menu'."""
    lnk_path = get_shortcut_path(location)
    target, args, work_dir, icon_path, icon_index = get_launch_spec()
    return create_windows_shortcut(
        lnk_path=lnk_path,
        target_path=target,
        arguments=args,
        working_dir=work_dir,
        description=SHORTCUT_DESCRIPTION,
        icon_path=icon_path,
        icon_index=icon_index,
    )


def remove_app_shortcut(location: str) -> bool:
    """Xóa shortcut tại 'desktop' hoặc 'start_menu' nếu đang tồn tại."""
    lnk_path = get_shortcut_path(location)
    if os.path.isfile(lnk_path):
        os.remove(lnk_path)
        _notify_shell_dir(os.path.dirname(lnk_path))
        return True
    return False
