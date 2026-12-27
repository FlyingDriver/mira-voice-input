#!/usr/bin/env python3
import os
import sys
import time
import json
import array
import queue
import tempfile
import threading
import subprocess
import ctypes
from ctypes import wintypes
import tkinter as tk

import common

W = 32
H = 32
BASE_SIZE = 32
ANCHOR_GAP = 4
SAMPLE_RATE = 16000

try:
    from PIL import Image, ImageDraw, ImageTk
    HAVE_PIL = True
except Exception:
    HAVE_PIL = False

try:
    import uiautomation as _uia
    HAVE_UIA = True
except Exception:
    _uia = None
    HAVE_UIA = False

user32 = ctypes.WinDLL('user32', use_last_error=True)
gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
try:
    dwmapi = ctypes.WinDLL('dwmapi')
except OSError:
    dwmapi = None
try:
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.GetDpiForWindow.restype = wintypes.UINT
except Exception:
    pass

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080


class RECT(ctypes.Structure):
    _fields_ = [('left', wintypes.LONG), ('top', wintypes.LONG),
                ('right', wintypes.LONG), ('bottom', wintypes.LONG)]


if hasattr(user32, 'GetWindowLongPtrW'):
    _GetWindowLong = user32.GetWindowLongPtrW
    _SetWindowLong = user32.SetWindowLongPtrW
    _GetWindowLong.argtypes = [wintypes.HWND, ctypes.c_int]
    _GetWindowLong.restype = ctypes.c_ssize_t
    _SetWindowLong.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _SetWindowLong.restype = ctypes.c_ssize_t
else:
    _GetWindowLong = user32.GetWindowLongW
    _SetWindowLong = user32.SetWindowLongW
    _GetWindowLong.argtypes = [wintypes.HWND, ctypes.c_int]
    _GetWindowLong.restype = ctypes.c_long
    _SetWindowLong.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _SetWindowLong.restype = ctypes.c_long

gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
gdi32.CreateDCW.restype = wintypes.HDC
gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.GetPixel.restype = wintypes.DWORD
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL


def find_mira_hwnd():
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value == 'Mira':
                rect = content_rect(hwnd)
                if rect:
                    found.append((rect[2] * rect[3], hwnd))
        except Exception:
            pass
        return True

    user32.EnumWindows(callback, 0)
    if not found:
        return None
    found.sort(reverse=True)
    return found[0][1]


def content_rect(hwnd):
    try:
        if user32.IsIconic(hwnd):
            return None
        cr = RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(cr)):
            return None
        pt = wintypes.POINT(0, 0)
        if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
            return None
        cw = cr.right - cr.left
        ch = cr.bottom - cr.top
        if cw <= 0 or ch <= 0:
            return None
        return (pt.x, pt.y, cw, ch)
    except Exception:
        return None


def sample_bg(x, y):
    points = [
        (x - 24, y + 16),
        (x + W + 10, y - 12),
        (x + 16, y - 14),
        (x - 12, y - 8),
        (x + W + 24, y + 16),
        (x - 8, y + H + 10),
    ]
    colors = []
    hdc = None
    try:
        hdc = gdi32.CreateDCW('DISPLAY', None, None, None)
        if not hdc:
            return None
        for px, py in points:
            if px < 0 or py < 0:
                continue
            c = gdi32.GetPixel(hdc, px, py)
            if c == 0xFFFFFFFF:
                continue
            colors.append(((c & 0xff), ((c >> 8) & 0xff), ((c >> 16) & 0xff)))
    except Exception:
        colors = []
    finally:
        if hdc:
            try:
                gdi32.DeleteDC(hdc)
            except Exception:
                pass
    if not colors:
        return None
    best = max(set(colors), key=colors.count)
    return best


def resample_16k(raw_bytes, sr):
    if abs(sr - SAMPLE_RATE) < 1:
        return raw_bytes
    src = array.array('h')
    try:
        src.frombytes(raw_bytes[:len(raw_bytes) // 2 * 2])
    except Exception:
        return b''
    n_src = len(src)
    n_dst = int(n_src * SAMPLE_RATE / sr)
    if n_dst <= 0:
        return b''
    out = array.array('h', [0]) * n_dst
    ratio = sr / float(SAMPLE_RATE)
    for i in range(n_dst):
        pos = i * ratio
        i0 = int(pos)
        frac = pos - i0
        i1 = i0 + 1 if i0 + 1 < n_src else i0
        out[i] = int(src[i0] * (1.0 - frac) + src[i1] * frac)
    return out.tobytes()


class VoiceMic:
    def __init__(self):
        self.cfg = common.load_cfg()
        self.state = 'idle'
        self.hover = False
        self.press_root = None
        self.drag_pos = None
        self.dragging = False
        self.pos = (100, 100)
        self.visible = True
        self.missing_since = None
        self.hwnd_mira = None
        self.bg = (255, 255, 255)
        self.last_bg_sample = 0.0
        self.spin_angle = 0
        self.spin_job = None
        self.rec_stream = None
        self.rec_buf = bytearray()
        self.rec_rate = SAMPLE_RATE
        self.result_queue = queue.Queue()
        self.toast_win = None
        self.toast_job = None
        self.anchor_rel = None
        self._stop = threading.Event()
        self._icon_cache = {}
        self._photo = None
        self._build()
        self._place()
        self._start_anchor_watch()
        self.root.after(200, self._follow)
        self.root.after(120, self._make_noactivate)
        self.root.after(80, self._poll_results)

    # ---------- relative anchor (UIA) ----------
    def _start_anchor_watch(self):
        if not HAVE_UIA:
            common.log('未安装 uiautomation，使用固定偏移定位')
            return
        t = threading.Thread(target=self._anchor_loop, daemon=True)
        t.start()

    @staticmethod
    def _elem_rect(elem):
        try:
            r = elem.BoundingRectangle
            w = int(r.right - r.left)
            h = int(r.bottom - r.top)
            if w <= 0 or h <= 0:
                return None
            return (int(r.left), int(r.top), w, h)
        except Exception:
            return None

    def _find_composer_edit(self, win):
        wr = win.BoundingRectangle
        win_h = wr.bottom - wr.top
        best = None
        best_top = None
        stack = [win]
        while stack:
            parent = stack.pop()
            try:
                ch = parent.GetFirstChildControl()
            except Exception:
                ch = None
            while ch:
                try:
                    if ch.ControlTypeName == 'EditControl':
                        r = ch.BoundingRectangle
                        if (r.right - r.left) > 200 and (r.bottom - r.top) > 0 and r.top > wr.top + win_h * 0.55:
                            if best_top is None or r.top > best_top:
                                best = ch
                                best_top = r.top
                    stack.append(ch)
                    ch = ch.GetNextSiblingControl()
                except Exception:
                    try:
                        ch = ch.GetNextSiblingControl()
                    except Exception:
                        break
        return best

    def _find_anchor_elem(self):
        if not HAVE_UIA:
            return None
        win = _uia.WindowControl(searchDepth=1, Name='Mira')
        if not win.Exists(0.3):
            return None
        for nm in ('展开', 'Expand', '最大化', 'Maximize'):
            try:
                b = _uia.ButtonControl(Name=nm, searchFromControl=win, searchDepth=40)
                if b.Exists(0.2) and self._elem_rect(b):
                    return b
            except Exception:
                pass
        edit = self._find_composer_edit(win)
        if edit is not None:
            try:
                p = edit.GetParentControl()
                if p:
                    pr = p.BoundingRectangle
                    mid = (pr.left + pr.right) / 2.0
                    best = None
                    best_left = None
                    c = p.GetFirstChildControl()
                    while c:
                        try:
                            if c.ControlTypeName == 'ButtonControl':
                                cr = c.BoundingRectangle
                                if (cr.right - cr.left) > 0 and (cr.bottom - cr.top) > 0 and (cr.left + cr.right) / 2.0 > mid:
                                    if best_left is None or cr.left < best_left:
                                        best = c
                                        best_left = cr.left
                        except Exception:
                            pass
                        c = c.GetNextSiblingControl()
                    if best is not None:
                        return best
            except Exception:
                pass
        return None

    def _anchor_loop(self):
        try:
            initer = getattr(_uia, 'UIAutomationInitializerInThread', None)
            cm = initer() if initer else None
            if cm is not None:
                cm.__enter__()
            elem = None
            last_full = 0.0
            while not self._stop.is_set():
                now = time.time()
                rect = self._elem_rect(elem) if elem is not None else None
                if rect is None or now - last_full >= 10.0:
                    elem = self._find_anchor_elem()
                    last_full = now
                    rect = self._elem_rect(elem) if elem is not None else None
                self.anchor_rel = self._rel_anchor(rect) if rect else None
                self._stop.wait(0.25)
        except Exception as exc:
            common.log('相对定位线程异常: ' + str(exc))

    def _rel_anchor(self, rect):
        hwnd = self.hwnd_mira
        if not hwnd or not user32.IsWindow(hwnd):
            hwnd = find_mira_hwnd()
        mr = content_rect(hwnd) if hwnd else None
        if not mr:
            return None
        x0, y0, cw, ch = mr
        ax, ay, aw, ah = rect
        if ax < x0 - 5 or ay < y0 - 5 or ax > x0 + cw + 5 or ay > y0 + ch + 5:
            return None
        return (ax - x0, ay - y0, aw, ah)

    # ---------- window ----------
    def _build(self):
        self.root = tk.Tk()
        self.root.title('Mira Voice Input')
        self.root.overrideredirect(True)
        try:
            self.root.attributes('-topmost', True)
        except tk.TclError:
            pass
        self.root.geometry('%dx%d+%d+%d' % (W, H, self.pos[0], self.pos[1]))
        self.cv = tk.Canvas(self.root, width=W, height=H, highlightthickness=0, bd=0)
        self.cv.pack()
        self.cv.bind('<ButtonPress-1>', self._press)
        self.cv.bind('<B1-Motion>', self._motion)
        self.cv.bind('<ButtonRelease-1>', self._release)
        self.cv.bind('<Button-3>', self._menu)
        self.cv.bind('<Enter>', self._enter)
        self.cv.bind('<Leave>', self._leave)

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label='退出语音输入', command=self._quit)
        self._apply_bg()
        self._draw()

    def _make_noactivate(self):
        try:
            self.root.update_idletasks()
            hwnd = user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            ex = _GetWindowLong(hwnd, GWL_EXSTYLE)
            _SetWindowLong(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        except Exception:
            pass

    def _apply_bg(self):
        color = '#%02x%02x%02x' % self.bg
        try:
            self.root.configure(bg=color)
            self.cv.configure(bg=color)
        except tk.TclError:
            pass

    def _is_dark_bg(self):
        r, g, b = self.bg
        return (0.299 * r + 0.587 * g + 0.114 * b) < 128

    # ---------- positioning ----------
    def _mira_rect(self):
        hwnd = self.hwnd_mira
        if not hwnd or not user32.IsWindow(hwnd):
            hwnd = find_mira_hwnd()
            self.hwnd_mira = hwnd
        if not hwnd:
            return None
        return content_rect(hwnd)

    def _show(self):
        if not self.visible:
            self.visible = True
            self.root.deiconify()
            self._make_noactivate()

    def _hide(self):
        if self.visible:
            self.visible = False
            self.root.withdraw()

    def _base_pos(self, rect):
        x0, y0, cw, ch = rect
        anchor = self.anchor_rel
        if anchor:
            ax, ay, aw, ah = anchor
            left = x0 + ax - ANCHOR_GAP - W
            top = y0 + ay + (ah - H) / 2.0
            return (int(round(left)), int(round(top)))
        x = int(x0 + cw - self.cfg['right'] - W)
        y = int(y0 + ch - self.cfg['bottom'] - H)
        return (x, y)

    def _place(self, rect=None):
        if rect is None:
            rect = self._mira_rect()
        if not rect:
            self._hide()
            return False
        self._show()
        bx, by = self._base_pos(rect)
        x = bx + int(self.cfg.get('dx', 0))
        y = by + int(self.cfg.get('dy', 0))
        if (x, y) == self.pos:
            return True
        self.pos = (x, y)
        try:
            self.root.geometry('%dx%d+%d+%d' % (W, H, x, y))
        except tk.TclError:
            pass
        return True

    def _sample_bg(self, force=False):
        now = time.time()
        if not force and now - self.last_bg_sample < 2.0:
            return
        self.last_bg_sample = now
        hwnd = self.hwnd_mira
        if hwnd:
            try:
                if user32.GetForegroundWindow() != hwnd and user32.GetForegroundWindow() != self.root.winfo_id():
                    return
            except Exception:
                pass
        color = sample_bg(self.pos[0], self.pos[1])
        if color and color != self.bg:
            self.bg = color
            self._apply_bg()
            self._draw()

    def _mira_in_front(self, hwnd):
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        if user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
            return False
        fg = user32.GetForegroundWindow()
        if not fg:
            return False
        if fg == hwnd:
            return True
        try:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            if pid.value == os.getpid():
                return True
            mpid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(mpid))
            if pid.value == mpid.value:
                return True
            cur = fg
            for _ in range(4):
                cur = user32.GetWindow(cur, 4)
                if not cur:
                    break
                if cur == hwnd:
                    return True
        except Exception:
            pass
        return False

    def _follow(self):
        try:
            if not self.dragging:
                rect = self._mira_rect()
                if rect and self._mira_in_front(self.hwnd_mira):
                    self.missing_since = None
                    self._place(rect)
                    self._sample_bg()
                else:
                    self._hide()
                    if rect is None:
                        if common.mira_runtime_running():
                            self.missing_since = None
                        else:
                            now = time.time()
                            if self.missing_since is None:
                                self.missing_since = now
                            elif now - self.missing_since >= 5.0:
                                common.log('Mira 已退出，结束')
                                self._stop.set()
                                self.root.destroy()
                                return
        except Exception:
            pass
        self.root.after(200, self._follow)

    # ---------- drawing ----------
    def _clear(self):
        self.cv.delete('all')

    def _icon_image(self, state, hover, dark, bg, angle):
        key = (state, hover, dark, bg, angle)
        img = self._icon_cache.get(key)
        if img is not None:
            return img
        if len(self._icon_cache) > 180:
            self._icon_cache.clear()
        ss = 4
        S = max(64, int(round(W * ss)))
        k = S / float(BASE_SIZE)
        img = Image.new('RGB', (S, S), bg)
        d = ImageDraw.Draw(img)
        cx = cy = BASE_SIZE / 2.0
        if state == 'recording':
            r = 14.5 * k
            d.ellipse([cx * k - r, cy * k - r, cx * k + r, cy * k + r], fill=(229, 72, 77))
            x0, y0, x1, y1 = (cx - 4.5) * k, (cy - 4.5) * k, (cx + 4.5) * k, (cy + 4.5) * k
            d.rounded_rectangle([x0, y0, x1, y1], radius=2.2 * k, fill=(255, 255, 255))
        elif state == 'busy':
            track = (58, 61, 66) if dark else (227, 230, 235)
            spin = (124, 151, 255) if dark else (79, 110, 247)
            r = 9.5 * k
            w = max(2, int(round(2.0 * k)))
            box = [cx * k - r, cy * k - r, cx * k + r, cy * k + r]
            d.arc(box, start=0, end=359, fill=track, width=w)
            a = angle % 360
            d.arc(box, start=a, end=a + 243, fill=spin, width=w)
        else:
            if dark:
                color = (255, 255, 255) if hover else (201, 205, 212)
            else:
                color = (46, 51, 59) if hover else (79, 84, 94)
            w = max(1, int(round(1.6 * k)))
            d.rounded_rectangle([(cx - 2.7) * k, (cy - 7.5) * k, (cx + 2.7) * k, (cy + 2.0) * k],
                                radius=2.7 * k, outline=color, width=w)
            d.arc([(cx - 6.4) * k, (cy - 5.9) * k, (cx + 6.4) * k, (cy + 6.9) * k],
                  start=0, end=180, fill=color, width=w)
            rw = w / 2.0
            d.line([(cx * k, (cy + 6.9) * k), (cx * k, (cy + 10.0) * k)], fill=color, width=w)
            d.ellipse([cx * k - rw, (cy + 6.9) * k - rw, cx * k + rw, (cy + 6.9) * k + rw], fill=color)
            d.ellipse([cx * k - rw, (cy + 10.0) * k - rw, cx * k + rw, (cy + 10.0) * k + rw], fill=color)
            d.line([((cx - 3.4) * k, (cy + 10.0) * k), ((cx + 3.4) * k, (cy + 10.0) * k)], fill=color, width=w)
            for px in (cx - 3.4, cx + 3.4):
                d.ellipse([px * k - rw, (cy + 10.0) * k - rw, px * k + rw, (cy + 10.0) * k + rw], fill=color)
        img = img.resize((W, H), Image.LANCZOS)
        self._icon_cache[key] = img
        return img

    def _draw(self):
        self._clear()
        if HAVE_PIL:
            try:
                angle = 0
                if self.state == 'busy':
                    angle = int(round(self.spin_angle / 12.0)) * 12 % 360
                img = self._icon_image(self.state, self.hover, self._is_dark_bg(), self.bg, angle)
                self._photo = ImageTk.PhotoImage(img)
                self.cv.create_image(0, 0, anchor='nw', image=self._photo)
                return
            except Exception as exc:
                common.log('图标渲染失败: ' + str(exc))
        self._draw_canvas()

    def _draw_canvas(self):
        self._clear()
        cx = cy = W / 2.0
        dark = self._is_dark_bg()

        if self.state == 'recording':
            self.cv.create_oval(1.5, 1.5, W - 1.5, H - 1.5, fill='#e5484d', outline='')
            self._rounded_poly(cx - 4.5, cy - 4.5, cx + 4.5, cy + 4.5, 2.2, fill='white')
            return

        if self.state == 'busy':
            track = '#3a3d42' if dark else '#e3e6eb'
            spin = '#7c97ff' if dark else '#4f6ef7'
            self.cv.create_arc(cx - 9.5, cy - 9.5, cx + 9.5, cy + 9.5,
                               start=0, extent=359, style=tk.ARC, outline=track, width=2)
            self.cv.create_arc(cx - 9.5, cy - 9.5, cx + 9.5, cy + 9.5,
                               start=self.spin_angle, extent=243, style=tk.ARC, outline=spin, width=2)
            return

        if dark:
            color = '#ffffff' if self.hover else '#c9cdd4'
        else:
            color = '#2e333b' if self.hover else '#4f545e'
        lw = 1.7

        # microphone capsule: top arc + bottom arc + two sides
        self.cv.create_arc(cx - 2.7, cy - 7.5, cx + 2.7, cy - 2.1, start=0, extent=180,
                           style=tk.ARC, outline=color, width=lw)
        self.cv.create_arc(cx - 2.7, cy - 3.4, cx + 2.7, cy + 2.0, start=180, extent=180,
                           style=tk.ARC, outline=color, width=lw)
        self.cv.create_line(cx - 2.7, cy - 4.8, cx - 2.7, cy - 0.7, fill=color, width=lw, capstyle=tk.ROUND)
        self.cv.create_line(cx + 2.7, cy - 4.8, cx + 2.7, cy - 0.7, fill=color, width=lw, capstyle=tk.ROUND)

        # cradle (lower half circle)
        self.cv.create_arc(cx - 6.4, cy - 5.9, cx + 6.4, cy + 6.9, start=180, extent=180,
                           style=tk.ARC, outline=color, width=1.6)
        # stem
        self.cv.create_line(cx, cy + 6.9, cx, cy + 10, fill=color, width=1.6, capstyle=tk.ROUND)
        # base
        self.cv.create_line(cx - 3.4, cy + 10, cx + 3.4, cy + 10, fill=color, width=1.6, capstyle=tk.ROUND)

    def _rounded_poly(self, x0, y0, x1, y1, r, **kw):
        pts = [
            x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
            x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
            x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
        ]
        self.cv.create_polygon(pts, smooth=True, splinesteps=10, outline='', **kw)

    def _enter(self, _):
        self.hover = True
        self._draw()

    def _leave(self, _):
        self.hover = False
        self._draw()

    # ---------- pointer ----------
    def _press(self, event):
        if event.num == 3:
            return 'break'
        self.press_root = (event.x_root, event.y_root)
        self.drag_pos = self.pos
        self.dragging = False

    def _motion(self, event):
        if not self.press_root or not self.drag_pos:
            return
        dx = event.x_root - self.press_root[0]
        dy = event.y_root - self.press_root[1]
        if not self.dragging and (abs(dx) > 4 or abs(dy) > 4):
            self.dragging = True
        if self.dragging:
            x = int(self.drag_pos[0] + dx)
            y = int(self.drag_pos[1] + dy)
            self.pos = (x, y)
            self.root.geometry('%dx%d+%d+%d' % (W, H, x, y))

    def _release(self, _):
        if not self.press_root:
            return
        moved = self.dragging
        self.press_root = None
        self.drag_pos = None
        self.dragging = False
        if moved:
            self._remember_offset()
            self.last_bg_sample = 0.0
        else:
            self._toggle()

    def _menu(self, event):
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                self.menu.grab_release()
            except Exception:
                pass

    def _remember_offset(self):
        rect = self._mira_rect()
        if not rect:
            return
        bx, by = self._base_pos(rect)
        self.cfg['dx'] = int(self.pos[0] - bx)
        self.cfg['dy'] = int(self.pos[1] - by)
        common.save_cfg(self.cfg)

    # ---------- state / recording ----------
    def _set_state(self, state):
        self.state = state
        self._draw()
        if state == 'busy' and self.spin_job is None:
            self._tick_spin()

    def _tick_spin(self):
        if self.state != 'busy':
            self.spin_job = None
            return
        self.spin_angle = (self.spin_angle - 12) % 360
        self._draw()
        self.spin_job = self.root.after(60, self._tick_spin)

    def _toggle(self):
        if self.state == 'idle':
            self._start_recording()
        elif self.state == 'recording':
            self._stop_recording()

    def _start_recording(self):
        try:
            import sounddevice as sd
        except Exception:
            self._toast('缺少录音组件 sounddevice，请重新运行 install.ps1')
            return
        self.rec_buf = bytearray()
        try:
            dev = sd.query_devices(kind='input')
            rate = int(round(float(dev.get('default_samplerate', SAMPLE_RATE))))
            if rate <= 0:
                rate = SAMPLE_RATE
            self.rec_rate = rate

            def callback(indata, frames, time_info, status):
                self.rec_buf.extend(bytes(indata))

            self.rec_stream = sd.RawInputStream(samplerate=rate, channels=1, dtype='int16', callback=callback)
            self.rec_stream.start()
        except Exception as exc:
            self.rec_stream = None
            self._toast('无法开始录音：' + str(exc)[:60])
            return
        common.log('开始录音 rate=' + str(self.rec_rate))
        self._set_state('recording')

    def _stop_recording(self):
        stream = self.rec_stream
        self.rec_stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        raw = bytes(self.rec_buf)
        self.rec_buf = bytearray()
        fd, path = tempfile.mkstemp(prefix='mira-voice-', suffix='.raw')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(resample_16k(raw, self.rec_rate))
        except Exception:
            self._toast('保存录音失败')
            self._set_state('idle')
            return
        common.log('结束录音 ' + str(len(raw)) + ' bytes')
        self.spin_angle = 0
        self._set_state('busy')
        threading.Thread(target=self._worker, args=(path,), daemon=True).start()

    def _worker(self, path):
        data = common.transcribe(path)
        try:
            os.unlink(path)
        except Exception:
            pass
        self.result_queue.put(data)

    def _poll_results(self):
        try:
            while True:
                data = self.result_queue.get_nowait()
                self._done(data)
        except queue.Empty:
            pass
        self.root.after(80, self._poll_results)

    def _done(self, data):
        self._set_state('idle')
        common.log('识别结果 ' + json.dumps(data, ensure_ascii=False))
        if data.get('ok') and data.get('text'):
            self._paste_text(data['text'])
        else:
            self._toast(data.get('error') or '没有识别到语音')

    # ---------- paste ----------
    def _paste_text(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
        except Exception:
            pass
        self.root.after(180, self._send_ctrl_v)

    def _send_ctrl_v(self):
        try:
            user32.keybd_event(0x11, 0, 0, 0)
            time.sleep(0.01)
            user32.keybd_event(0x56, 0, 0, 0)
            time.sleep(0.01)
            user32.keybd_event(0x56, 0, 2, 0)
            user32.keybd_event(0x11, 0, 2, 0)
        except Exception as exc:
            self._toast('粘贴失败：' + str(exc)[:60])

    # ---------- toast ----------
    def _toast(self, text):
        self._close_toast()
        try:
            t = tk.Toplevel(self.root)
            t.overrideredirect(True)
            t.attributes('-topmost', True)
            lbl = tk.Label(t, text=text, bg='#1f2329', fg='white', padx=10, pady=5,
                           font=('Microsoft YaHei UI', 9))
            lbl.pack()
            t.update_idletasks()
            tw = t.winfo_reqwidth()
            tx = max(0, self.pos[0] + W - tw)
            ty = max(0, self.pos[1] - 42)
            t.geometry('+%d+%d' % (tx, ty))
            self.toast_win = t
            self.toast_job = self.root.after(2800, self._close_toast)
        except Exception:
            pass

    def _close_toast(self):
        if self.toast_job is not None:
            try:
                self.root.after_cancel(self.toast_job)
            except Exception:
                pass
            self.toast_job = None
        if self.toast_win is not None:
            try:
                self.toast_win.destroy()
            except Exception:
                pass
            self.toast_win = None

    def _quit(self):
        try:
            self._stop.set()
            self.root.destroy()
        except Exception:
            pass


def main():
    global W, H
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    scale = 1.0
    try:
        hwnd = find_mira_hwnd()
        if hwnd:
            dpi = int(user32.GetDpiForWindow(hwnd))
            if dpi > 0:
                scale = dpi / 96.0
    except Exception:
        pass
    if abs(scale - 1.0) > 0.01:
        W = max(16, int(round(BASE_SIZE * scale)))
        H = W
    common.log('启动 scale=%.2f size=%dx%d pil=%s uia=%s' % (scale, W, H, HAVE_PIL, HAVE_UIA))
    VoiceMic()
    tk.mainloop()


if __name__ == '__main__':
    main()
