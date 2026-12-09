"""Windows notification area for Relay. No extra process or owner IPC."""
import ctypes as c
from ctypes import wintypes as w
from importlib.resources import files
import sys
import threading

# A hidden top-level window receives Explorer's TaskbarCreated broadcast.
user = c.WinDLL("user32", use_last_error=True)
shell = c.WinDLL("shell32", use_last_error=True)
CALLBACK = 0x8001
QUIT = 1
WM_RBUTTONUP = 0x205
WM_CANCELMODE = 0x1F
NIM_ADD, NIM_DELETE = 0, 2
Proc = c.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WindowClass(c.Structure):
    _fields_ = [("style", w.UINT), ("proc", Proc), ("clsExtra", c.c_int),
                ("wndExtra", c.c_int), ("instance", w.HINSTANCE), ("icon", w.HICON),
                ("cursor", w.HANDLE), ("brush", w.HBRUSH), ("menu", w.LPCWSTR),
                ("name", w.LPCWSTR)]


class IconData(c.Structure):
    # NOTIFYICONDATAW through the V2 fields.
    _fields_ = [("size", w.DWORD), ("window", w.HWND), ("id", w.UINT),
                ("flags", w.UINT), ("callback", w.UINT), ("icon", w.HICON),
                ("tip", w.WCHAR * 128), ("state", w.DWORD), ("mask", w.DWORD),
                ("info", w.WCHAR * 256), ("version", w.UINT),
                ("title", w.WCHAR * 64), ("infoFlags", w.DWORD)]


def _api(name, result, *args):
    fn = getattr(user, name)
    fn.restype, fn.argtypes = result, args
    return fn


_create = _api("CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
               c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
_default = _api("DefWindowProcW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_load = _api("CreateIconFromResourceEx", w.HICON, c.c_char_p, w.DWORD, w.BOOL,
             w.DWORD, c.c_int, c.c_int, w.UINT)
_menu = _api("CreatePopupMenu", w.HMENU)
_track = _api("TrackPopupMenu", w.UINT, w.HMENU, w.UINT, c.c_int, c.c_int,
              c.c_int, w.HWND, w.LPVOID)
_notify = shell.Shell_NotifyIconW
_notify.argtypes = [w.DWORD, c.POINTER(IconData)]


class RelayTray:
    def __init__(self, quit_relay):
        self.quit_relay = quit_relay
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="Relay tray", daemon=True)
        self.data = IconData(c.sizeof(IconData), None, 1, 7, CALLBACK, None,
                             "Charis Relay — running")

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        hwnd = self.data.window
        if hwnd:
            user.PostMessageW(w.HWND(hwnd), WM_CANCELMODE, 0, 0)
        self.thread.join(timeout=2)

    def _popup(self, hwnd):
        point = w.POINT()
        if not user.GetCursorPos(c.byref(point)):
            return
        menu = w.HMENU(_menu())
        if not menu:
            return
        try:
            if not user.AppendMenuW(menu, 0, QUIT, "Quit Charis Relay"):
                return
            user.SetForegroundWindow(w.HWND(hwnd))
            # TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON. Never accept
            # a posted WM_COMMAND as an instruction to stop the Relay.
            if _track(menu, 0x182, point.x, point.y, 0, hwnd, None) == QUIT:
                self.quit_relay()
            user.PostMessageW(w.HWND(hwnd), 0, 0, 0)
        finally:
            user.DestroyMenu(menu)

    def _run(self):
        restart = user.RegisterWindowMessageW("TaskbarCreated")
        menu_open = False

        @Proc
        def procedure(hwnd, msg, wp, lp):
            nonlocal menu_open
            if msg == CALLBACK and wp == self.data.id and lp == WM_RBUTTONUP:
                if not menu_open and not self.done.is_set():
                    menu_open = True
                    try:
                        self._popup(hwnd)
                    finally:
                        menu_open = False
                return 0
            if restart and msg == restart and self.data.window:
                _notify(NIM_ADD, c.byref(self.data))
                return 0
            if msg == 0x10:  # WM_CLOSE is not a tray selection.
                return 0
            return _default(hwnd, msg, wp, lp)

        cls = WindowClass(proc=procedure, name=f"CharisRelayTray{id(self)}")
        if not user.RegisterClassW(c.byref(cls)):
            self._unavailable()
            return
        try:
            png = files("charis").joinpath("relay.png").read_bytes()
            self.data.icon = _load(png, len(png), True, 0x30000, 0, 0, 0x40)
            self.data.window = _create(0, cls.name, "Charis Relay", 0, 0, 0, 0, 0,
                                       None, None, None, None)
            if not self.data.icon or not self.data.window:
                self._unavailable()
                return
            if not _notify(NIM_ADD, c.byref(self.data)):
                # Explorer may still be starting. Keep listening for TaskbarCreated.
                self._unavailable()
            msg = w.MSG()
            while not self.done.is_set():
                if user.PeekMessageW(c.byref(msg), None, 0, 0, 1):
                    user.DispatchMessageW(c.byref(msg))
                else:
                    user.MsgWaitForMultipleObjects(0, None, False, 500, 0x04FF)
        finally:
            if self.data.window:
                _notify(NIM_DELETE, c.byref(self.data))
                user.DestroyWindow(w.HWND(self.data.window))
                self.data.window = None
            if self.data.icon:
                user.DestroyIcon(w.HICON(self.data.icon))
            user.UnregisterClassW(cls.name, None)

    @staticmethod
    def _unavailable():
        print("Charis Relay is running without a Windows tray. Press Ctrl+C to quit.", file=sys.stderr)
