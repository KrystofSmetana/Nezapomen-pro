"""Pure-ctypes Windows System Tray icon and context menu."""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Win32 constants
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

IDM_OPEN = 1001
IDM_NEW = 1002
IDM_TOGGLE_DND = 1003
IDM_EXIT = 1004


if sys.platform == "win32":
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(
        LRESULT,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]


class SystemTrayIcon:
    """Manages a Windows taskbar notification area icon on a dedicated thread."""

    def __init__(
        self,
        icon_path: Path,
        tooltip: str = "Nezapomen Reminders",
        on_open: Optional[Callable[[], None]] = None,
        on_new: Optional[Callable[[], None]] = None,
        on_toggle_dnd: Optional[Callable[[], None]] = None,
        on_exit: Optional[Callable[[], None]] = None,
        is_dnd: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._icon_path = Path(icon_path)
        self._tooltip = tooltip[:127]
        self._on_open = on_open
        self._on_new = on_new
        self._on_toggle_dnd = on_toggle_dnd
        self._on_exit = on_exit
        self._is_dnd = is_dnd

        self._hwnd: Optional[int] = None
        self._hicon: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._wndproc_ref = None
        self._class_name = f"NezapomenTrayWnd_{id(self)}"

    def start(self) -> None:
        """Start the Win32 message loop and register the tray icon."""
        if sys.platform != "win32":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._run_message_loop,
            name="NezapomenTray",
            daemon=True,
        )
        self._thread.start()
        self._ready_event.wait(timeout=2.0)

    def stop(self) -> None:
        """Remove the tray icon and stop the message loop."""
        if sys.platform != "win32":
            return
        if self._hwnd:
            try:
                ctypes.windll.user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                logger.exception("Failed posting WM_CLOSE to tray window")
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def update_tooltip(self, tooltip: str) -> None:
        """Update the hover tooltip text."""
        self._tooltip = tooltip[:127]
        if sys.platform != "win32" or not self._hwnd:
            return
        nid = self._base_nid()
        nid.uFlags = NIF_TIP
        nid.szTip = self._tooltip
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def show_balloon(self, title: str, message: str) -> None:
        """Display a native Windows tray balloon tip as a notification fallback."""
        if sys.platform != "win32" or not self._hwnd:
            return
        nid = self._base_nid()
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:63]
        nid.szInfo = message[:255]
        nid.dwInfoFlags = NIIF_INFO
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _base_nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        return nid

    def _load_icon(self, user32: ctypes.WinDLL) -> int:
        if self._icon_path.exists():
            hicon = user32.LoadImageW(
                None,
                str(self._icon_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            if hicon:
                return hicon
        return user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR))

    def _show_context_menu(self, user32: ctypes.WinDLL, hwnd: int) -> None:
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            dnd_active = self._is_dnd() if self._is_dnd else False
            dnd_label = "Resume Notifications" if dnd_active else "Pause Notifications (DND)"

            user32.AppendMenuW(menu, MF_STRING, IDM_OPEN, "Open Nezapomen")
            user32.AppendMenuW(menu, MF_STRING, IDM_NEW, "New Reminder...")
            user32.AppendMenuW(menu, MF_STRING, IDM_TOGGLE_DND, dnd_label)
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, IDM_EXIT, "Exit")

            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            user32.TrackPopupMenu(
                menu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            user32.PostMessageW(hwnd, 0, 0, 0)
        finally:
            user32.DestroyMenu(menu)

    def _run_message_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT

        def _wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    if self._on_open:
                        self._on_open()
                elif event == WM_RBUTTONUP:
                    self._show_context_menu(user32, hwnd)
                return 0
            if msg == WM_COMMAND:
                cmd_id = wparam & 0xFFFF
                if cmd_id == IDM_OPEN and self._on_open:
                    self._on_open()
                elif cmd_id == IDM_NEW and self._on_new:
                    self._on_new()
                elif cmd_id == IDM_TOGGLE_DND and self._on_toggle_dnd:
                    self._on_toggle_dnd()
                elif cmd_id == IDM_EXIT and self._on_exit:
                    self._on_exit()
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                nid = self._base_nid()
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)
        hinstance = kernel32.GetModuleHandleW(None)

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = self._class_name

        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            logger.warning("RegisterClassExW failed for tray icon")
            self._ready_event.set()
            return

        hwnd = user32.CreateWindowExW(
            0,
            self._class_name,
            "NezapomenTray",
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinstance,
            None,
        )
        self._hwnd = hwnd
        if not hwnd:
            logger.warning("CreateWindowExW failed for tray icon")
            self._ready_event.set()
            return

        self._hicon = self._load_icon(user32)
        nid = self._base_nid()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = self._tooltip
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        self._ready_event.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        self._hwnd = None
        if self._hicon:
            user32.DestroyIcon(self._hicon)
            self._hicon = None
        user32.UnregisterClassW(self._class_name, hinstance)
