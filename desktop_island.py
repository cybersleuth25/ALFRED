"""
Alfred notch — a Coucou-style island that lives at the top-centre of your screen.

A frameless, always-on-top pywebview window (720x320, hidden from the taskbar). The page
reports the island's live shape every frame and we clip the window to it with a Win32
region, so only the island is visible and clickable — everything else passes through
to the apps underneath. While hidden, only an invisible 240px wake strip on the top
edge remains; hover it and the island peeks out.

When something needs you (an approval, a reminder, a sentry alert) the little butler can
step out of the notch onto the desktop and hop back after a few seconds or when the notch
opens. A second pywebview window (?mode=mascot) renders him off-screen and streams his frames
to a per-pixel-alpha layered window sized to him, so only the butler himself is visible.

Usage:
    python desktop_island.py                 # uses / starts the Alfred backend on :8000
    python desktop_island.py --url URL       # point at another server (e.g. Vite dev)
"""
import argparse
import base64
import ctypes
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import requests

BACKEND = "http://127.0.0.1:8000"
PANEL_W, PANEL_H = 720, 320
STRIP_W, STRIP_H = 240, 4
MASCOT_CSS = 150  # the desktop butler renderer, in CSS px; he stands about 135 tall in it
CHOICE = os.path.join(os.path.expanduser("~"), ".alfred", "notch.json")  # web/app.py reads it when he starts

user32 = ctypes.windll.user32 if sys.platform == "win32" else None
gdi32 = ctypes.windll.gdi32 if sys.platform == "win32" else None

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
LWA_ALPHA = 0x2
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
WS_EX_NOACTIVATE = 0x08000000

if user32:
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
    user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    gdi32.CreateRectRgn.restype = wintypes.HRGN
    gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    user32.GetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN]
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


MONITOR_DEFAULTTONEAREST = 2


def _log(msg):
    try:
        os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"), exist_ok=True)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "notch.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def ensure_backend():
    try:
        if requests.get(BACKEND, timeout=1.0).status_code == 200:
            return
    except Exception:
        pass
    print("[Notch] Starting Alfred backend...")
    root = os.path.dirname(os.path.abspath(__file__))
    subprocess.Popen([sys.executable, os.path.join(root, "web", "app.py")], cwd=root)
    for _ in range(30):
        time.sleep(0.5)
        try:
            if requests.get(BACKEND, timeout=0.5).status_code == 200:
                print("[Notch] Backend online.")
                return
        except Exception:
            pass
    print("[Notch] Backend did not come up in time; the notch will keep retrying.")


class NotchApi:
    """Exposed to the page as window.pywebview.api."""

    def __init__(self):
        self._window = None
        self._hwnd = None
        self._scale = 1.0
        self._alpha = None
        self._last_shape = None
        self._monitor = None
        self._away = False  # out of the way of something full-screen
        self._butler = None  # DesktopButler, the second window

    def close(self):
        """Put away by the user: he stays inside the app from now on, until they put him back on the desktop."""
        try:
            os.makedirs(os.path.dirname(CHOICE), exist_ok=True)
            with open(CHOICE, "w", encoding="utf-8") as f:
                json.dump({"on_desktop": False}, f)
        except OSError as e:
            _log(f"choice not saved: {e!r}")
        if self._butler:
            self._butler.destroy()
        if self._window:
            self._window.destroy()

    # ── desktop butler (called from the notch page) ──
    def butler_out(self, reason="", accent=""):
        if self._butler and self._hwnd and hasattr(self, "_mon_rect") and not self._away:
            self._butler.step_out(str(reason), str(accent))

    def butler_home(self):
        if self._butler:
            self._butler.go_home()


    # ── window setup (on "shown", and lazily from set_shape if that didn't happen) ──
    def _attach(self):
        if self._hwnd:
            return
        try:
            self._do_attach()
        except Exception as e:  # never leave a full black panel on screen
            self._hwnd = None
            _log(f"attach failed: {e!r}")

    def _do_attach(self):
        hwnd = 0
        try:
            hwnd = self._window.native.Handle.ToInt32()
        except Exception:
            hwnd = user32.FindWindowW(None, "Alfred")
        if not hwnd:
            raise RuntimeError("notch window handle not found")
        form = self._window.native
        self._hwnd = hwnd
        try:
            self._scale = user32.GetDpiForWindow(self._hwnd) / 96.0
        except Exception:
            self._scale = 1.0
        try:
            from System.Drawing import Color  # pythonnet, available with the WinForms backend
            form.BackColor = Color.Black
        except Exception:
            pass

        ex = user32.GetWindowLongW(self._hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(self._hwnd, GWL_EXSTYLE, ex)

        # Start as the invisible wake strip on the cursor's monitor
        self._place_on_cursor_monitor(force=True)
        threading.Thread(target=self._follow_cursor_monitor, daemon=True).start()
        threading.Thread(target=self._watch_pointer, daemon=True).start()

    # ── multi-monitor: the hidden notch moves to the top-centre of the screen you're on ──
    def _cursor_monitor(self):
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)

    def _place_on_cursor_monitor(self, force=False):
        mon = self._cursor_monitor()
        if not force and mon == self._monitor:
            return
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return
        self._monitor = mon
        m = info.rcMonitor
        self._mon_rect = (m.left, m.top, m.right)
        self._mon_box = (m.left, m.top, m.right, m.bottom)
        # Move onto that monitor first so Windows applies its DPI, then re-fit the window
        user32.SetWindowPos(self._hwnd, HWND_TOPMOST, (m.left + m.right) // 2, m.top, 1, 1, SWP_NOACTIVATE)
        try:
            self._scale = user32.GetDpiForWindow(self._hwnd) / 96.0
        except Exception:
            pass
        shape, self._last_shape = self._last_shape, None
        self.set_shape(*(shape or (0, 0, STRIP_W, STRIP_H, 0, True)))

    def _follow_cursor_monitor(self):
        """While hidden, keep the wake strip on the monitor the cursor is on."""
        while self._hwnd:
            time.sleep(0.5)
            try:
                away = self._full_screen()
                if away != self._away:
                    self._away = away
                    user32.ShowWindow(self._hwnd, SW_HIDE if away else SW_SHOWNOACTIVATE)
                if self._last_shape and self._last_shape[5]:  # only while hidden, never mid-use
                    self._place_on_cursor_monitor()
            except Exception as e:
                _log(f"monitor follow failed: {e!r}")

    # ── a film or a game fills the screen: he keeps out of it ──
    def _full_screen(self):
        front = user32.GetForegroundWindow()
        if not front or not hasattr(self, "_mon_rect"):
            return False
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(front, name, 64)
        if name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "XamlExplorerHostIslandWindow"):  # the desktop itself
            return False
        r = wintypes.RECT()
        user32.GetWindowRect(front, ctypes.byref(r))
        return (r.left, r.top, r.right, r.bottom) == self._mon_box

    # ── his eyes follow the pointer anywhere on the screen, not only over the notch ──
    def _watch_pointer(self):
        last = None
        while self._hwnd:
            time.sleep(0.12)
            try:
                b = self._butler
                out = b is not None and b._state == "out" and b._pos
                if not out and (self._away or not self._last_shape or self._last_shape[5]):
                    continue  # nobody can see him
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                if last and abs(pt.x - last[0]) + abs(pt.y - last[1]) < 12:
                    continue
                last = (pt.x, pt.y)
                if out:
                    page, x0, y0 = b._window, *b._pos
                else:
                    r = wintypes.RECT()
                    user32.GetWindowRect(self._hwnd, ctypes.byref(r))
                    page, x0, y0 = self._window, r.left, r.top
                x, y = round((pt.x - x0) / self._scale), round((pt.y - y0) / self._scale)
                page.evaluate_js(f"window.__alfredPointer && window.__alfredPointer({x}, {y})")
            except Exception as e:
                _log(f"pointer watch failed: {e!r}")
                time.sleep(5)

    def _set_alpha(self, alpha):
        if alpha != self._alpha:
            self._alpha = alpha
            user32.SetLayeredWindowAttributes(self._hwnd, 0, alpha, LWA_ALPHA)

    # ── called from the page every frame with the island's live size ──
    # The window is resized to exactly the island (WebView2 draws through a GPU layer that
    # Windows doesn't reliably clip to a window region, so there must be no spare window area).
    def set_shape(self, x, y, w, h, r, hidden=False):
        if not self._hwnd:
            self._attach()
            if not self._hwnd or not hasattr(self, "_mon_rect"):
                return
        shape = (round(x), round(y), round(w), round(h), round(r), bool(hidden))
        if shape == self._last_shape:
            return
        self._last_shape = shape
        s = self._scale
        left, top, right = self._mon_rect
        if hidden or h < 2:
            pw, ph = int(STRIP_W * s), max(1, int(STRIP_H * s))  # invisible wake strip
        else:
            pw, ph = max(1, int(round(w * s))), max(1, int(round(h * s)))
        user32.SetWindowPos(self._hwnd, HWND_TOPMOST, (left + right - pw) // 2, top, pw, ph, SWP_NOACTIVATE | (0 if self._away else SWP_SHOWWINDOW))
        if hidden or h < 2:
            user32.SetWindowRgn(self._hwnd, None, True)
            self._set_alpha(1)
            return
        # Rounded bottom corners (best effort; square black corners are the fallback)
        d = max(2, int(2 * r * s))
        user32.SetWindowRgn(self._hwnd, gdi32.CreateRoundRectRgn(0, -d, pw + 1, ph + 1, d, d), True)
        self._set_alpha(255)


def _ease_out(p):
    return 1 - (1 - p) ** 3


# ── a bare Win32 per-pixel-alpha window for the desktop butler ──
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WM_DESTROY = 0x0002
WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_LBUTTONUP = 0x0202
MA_NOACTIVATE = 3
IDC_HAND = 32649
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
SWP_NOSIZE = 0x0001
ULW_ALPHA = 0x2
WS_EX_TRANSPARENT = 0x00000020

if user32:
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte), ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPVOID]
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.SetCursor.argtypes = [wintypes.HANDLE]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_void_p, ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                           ctypes.POINTER(wintypes.POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    kernel32 = ctypes.windll.kernel32
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class SpriteWindow:
    """A topmost, never-activating window painted with UpdateLayeredWindow: truly per-pixel
    transparent, and clicks on fully transparent pixels fall through to whatever is below.
    (WebView2 can't do this — window regions and colour keys leave a dark fill.)"""

    def __init__(self, on_click):
        self.hwnd = None
        self._on_click = on_click
        self._ready = threading.Event()
        self._proc = WNDPROC(self._wndproc)  # keep a reference so it isn't collected
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(3)

    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if msg == WM_SETCURSOR:
            user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND)))
            return 1
        if msg == WM_LBUTTONUP:
            threading.Thread(target=self._on_click, daemon=True).start()
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _run(self):
        try:
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = "AlfredDesktopButler"
            user32.RegisterClassExW(ctypes.byref(wc))
            ex = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            self.hwnd = user32.CreateWindowExW(ex, wc.lpszClassName, "Alfred Butler", WS_POPUP, -4000, -4000, 1, 1, None, None, hinst, None)
        finally:
            self._ready.set()
        msg = wintypes.MSG()
        while self.hwnd and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def paint(self, bgra, w, h):
        """bgra: premultiplied, top-down rows."""
        screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        try:
            if not bmp or not bits.value:
                return
            ctypes.memmove(bits, bgra, min(len(bgra), w * h * 4))
            old = gdi32.SelectObject(mem, bmp)
            blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, per-pixel AC_SRC_ALPHA
            user32.UpdateLayeredWindow(self.hwnd, screen, None, ctypes.byref(wintypes.SIZE(w, h)), mem,
                                       ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(blend), ULW_ALPHA)
            gdi32.SelectObject(mem, old)
        finally:
            if bmp:
                gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, screen)

    def move(self, x, y):
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def hide(self):
        user32.ShowWindow(self.hwnd, SW_HIDE)

    def destroy(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, 0x0010, 0, 0)  # WM_CLOSE → DefWindowProc destroys it
            self.hwnd = None


class MascotApi:
    """Exposed to the mascot page as window.pywebview.api."""

    def __init__(self, butler):
        self._butler = butler

    def frame(self, bgra_b64, w, h):
        self._butler.frame(bgra_b64, w, h)


class DesktopButler:
    """The butler stepping out of the notch onto the desktop and hopping back.

    The ?mode=mascot pywebview window only renders him (parked off-screen, alpha 1 so WebView2
    keeps painting) and streams his frames here; they're shown in a SpriteWindow sized exactly
    to the canvas, so the desktop shows around him and clicks beside him fall through."""

    OUT_FOR = 6.0  # seconds on the desktop before he hops back on his own

    def __init__(self, notch):
        self._notch = notch
        self._window = None  # the renderer (pywebview)
        self._sprite = None
        self._hwnd = None  # the sprite's window
        self._px = MASCOT_CSS
        self._pos = None  # current top-left, physical px; None while parked
        self._state = "parked"  # parked | out | home
        self._gen = 0  # bumped by every new flight so a stale one stops
        self._lock = threading.Lock()
        self._frames = 0

    # ── window setup ──
    def attach(self):
        """Renderer window shown: park it off-screen, invisible and click-through; make the sprite."""
        if self._hwnd:
            return
        try:
            hwnd = self._window.native.Handle.ToInt32()
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT) & ~WS_EX_APPWINDOW
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
            # alpha 1, not 0: a fully transparent window counts as occluded and WebView2 stops painting
            user32.SetLayeredWindowAttributes(hwnd, 0, 1, LWA_ALPHA)
            self._sprite = SpriteWindow(self.clicked)
            self._hwnd = self._sprite.hwnd
        except Exception as e:
            self._hwnd = None
            _log(f"butler attach failed: {e!r}")

    def destroy(self):
        self._hwnd = None
        if self._sprite:
            self._sprite.destroy()
        try:
            if self._window:
                self._window.destroy()
        except Exception:
            pass

    def _park(self):
        self._sprite.hide()
        self._pos = None
        self._state = "parked"

    def _js(self, code):
        try:
            self._window.evaluate_js(code)
        except Exception as e:
            _log(f"butler js failed: {e!r}")

    def _notch_js(self, code):
        try:
            self._notch._window.evaluate_js(code)
        except Exception as e:
            _log(f"notch js failed: {e!r}")

    # ── a frame of him from the page: premultiplied BGRA, base64 ──
    def frame(self, bgra_b64, w, h):
        if not self._hwnd or self._state == "parked":
            return
        try:
            data = base64.b64decode(bgra_b64)
            w, h = int(w), int(h)
            if len(data) != w * h * 4:
                return
            with self._lock:
                self._px = w
                self._sprite.paint(data, w, h)
                self._frames += 1
        except Exception as e:
            _log(f"butler frame failed: {e!r}")

    # ── where the butler sits in the notch right now (centre, physical px) ──
    def _notch_spot(self):
        n = self._notch
        r = wintypes.RECT()
        user32.GetWindowRect(n._hwnd, ctypes.byref(r))
        s = n._scale
        if n._last_shape and n._last_shape[5]:  # hidden: the top-centre wake strip
            return (r.left + r.right) // 2, r.top
        if r.bottom - r.top > 60 * s:  # expanded: his big spot
            return r.left + int(88 * s), (r.top + r.bottom) // 2
        return r.left + int(24 * s), r.top + int(18 * s)

    def _fly(self, gen, start, end, dur, hop):
        """Hop between two window centres along an arc; False if a newer flight took over."""
        t0 = time.perf_counter()
        while True:
            k = min(1.0, (time.perf_counter() - t0) / dur)
            e = _ease_out(k)
            cx = start[0] + (end[0] - start[0]) * e
            cy = start[1] + (end[1] - start[1]) * e - hop * math.sin(math.pi * k)
            with self._lock:
                if gen != self._gen or not self._hwnd:
                    return False
                p = self._px
                self._pos = (int(cx - p / 2), int(cy - p / 2))
                self._sprite.move(*self._pos)
            if k >= 1.0:
                return True
            time.sleep(1 / 90)

    # ── step out onto the desktop ──
    def step_out(self, reason, accent):
        if not self._hwnd:
            return
        with self._lock:
            self._gen += 1
            gen = self._gen
            was = self._state
            self._state = "out"
        threading.Thread(target=self._step_out, args=(gen, reason, accent, was), daemon=True).start()

    def _step_out(self, gen, reason, accent, was):
        try:
            n = self._notch
            s = n._scale
            self._js(f"window.__butler && window.__butler.set({json.dumps(reason)}, {json.dumps(accent)})")
            if was == "parked" or not self._pos:
                # wait (briefly) for his first frame so he never appears blank
                seen = self._frames
                deadline = time.time() + 0.6
                while self._frames == seen and time.time() < deadline:
                    time.sleep(0.02)
                start = self._notch_spot()
            else:
                start = (self._pos[0] + self._px // 2, self._pos[1] + self._px // 2)
            left, top, right = n._mon_rect
            end = (min((left + right) // 2 + int(230 * s), right - self._px), top + int(118 * s))
            if not self._fly(gen, start, end, 0.62, 46 * s):
                return
            self._js("window.__butler && window.__butler.land()")
            # a second little hop once he's down, like stepping off a kerb
            if not self._fly(gen, end, end, 0.3, 12 * s):
                return
            self._js("window.__butler && window.__butler.land()")
            deadline = time.time() + self.OUT_FOR
            while time.time() < deadline:
                time.sleep(0.1)
                if gen != self._gen:
                    return
            self.go_home()
        except Exception as e:
            _log(f"butler step out failed: {e!r}")

    # ── hop back into the notch ──
    def go_home(self):
        with self._lock:
            if self._state != "out" or not self._hwnd:
                return
            self._gen += 1
            gen = self._gen
            self._state = "home"
        threading.Thread(target=self._go_home, args=(gen,), daemon=True).start()

    def _go_home(self, gen):
        try:
            if self._pos:
                self._js("window.__butler && window.__butler.home()")
                start = (self._pos[0] + self._px // 2, self._pos[1] + self._px // 2)
                if not self._fly(gen, start, self._notch_spot(), 0.5, 40 * self._notch._scale):
                    return
            with self._lock:
                if gen != self._gen:
                    return
                self._park()
            self._notch_js("window.__alfredNotch && window.__alfredNotch.butlerBack()")
        except Exception as e:
            _log(f"butler go home failed: {e!r}")

    def clicked(self):
        """Clicking him opens the notch; he hops back into it."""
        try:
            user32.SetForegroundWindow(self._notch._hwnd)
        except Exception:
            pass
        self._notch_js("window.__alfredNotch && window.__alfredNotch.open()")
        self.go_home()


def launch_with_pywebview(url):
    import webview

    api = NotchApi()
    window = webview.create_window(
        "Alfred",
        url,
        js_api=api,
        width=PANEL_W,
        height=PANEL_H,
        x=-4000,  # starts off-screen; _attach moves it into place once it's clipped
        y=-4000,
        min_size=(1, 1),
        frameless=True,
        easy_drag=False,
        on_top=True,
        resizable=False,
        background_color="#000000",
        shadow=False,
    )
    api._window = window
    window.events.shown += api._attach

    butler = DesktopButler(api)
    butler._window = webview.create_window(
        "Alfred Butler Renderer",
        url.replace("mode=island", "mode=mascot"),
        js_api=MascotApi(butler),
        width=MASCOT_CSS,
        height=MASCOT_CSS,
        x=-4000,
        y=-4000,
        min_size=(1, 1),
        frameless=True,
        easy_drag=False,
        on_top=True,
        resizable=False,
        focus=False,
        background_color="#000000",
        shadow=False,
    )
    butler._window.events.shown += butler.attach
    window.events.closed += butler.destroy
    api._butler = butler
    webview.start()


def launch_with_browser(url):
    """Fallback when pywebview isn't available: Edge/Chrome app window."""
    for browser in (
        shutil.which("msedge") or r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome") or r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ):
        if browser and os.path.exists(browser):
            subprocess.Popen([browser, f"--app={url}", f"--window-size={PANEL_W},{PANEL_H}"])
            return
    import webbrowser
    webbrowser.open(url)


def main():
    parser = argparse.ArgumentParser(description="Alfred notch")
    parser.add_argument("--url", help="Server to load (default: the Alfred backend)")
    args = parser.parse_args()

    base = args.url or BACKEND
    if not args.url:
        ensure_backend()
    url = base.rstrip("/") + "/?mode=island"

    if sys.platform != "win32":
        launch_with_browser(url)
        return
    try:
        import webview  # noqa: F401
    except ImportError:
        print("[Notch] pywebview not installed; falling back to a browser app window.")
        launch_with_browser(url)
        return
    launch_with_pywebview(url)


if __name__ == "__main__":
    main()
