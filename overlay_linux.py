#!/usr/bin/env python3
import os
import json
import math
import time
import threading
import tempfile
import subprocess
from array import array

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, Gdk, GLib

from Xlib import display as xdisplay, X, XK
from Xlib.ext import xtest

import common

W = 32
H = 32
ANCHOR_SIZE = 28
ANCHOR_FROM_RIGHT = 67
ANCHOR_FROM_BOTTOM = 27
ANCHOR_GAP = 4


class VoiceMic:
    def __init__(self):
        self.cfg = common.load_cfg()
        self.xd = xdisplay.Display()
        self.press_root = None
        self.win_pos = None
        self.dragging = False
        self.hover = False
        self.spin_angle = 0.0
        self.spin_timer = None
        self.rec_proc = None
        self.rec_file = None
        self.rec_path = None
        self.state = 'idle'
        self.visible = True
        self.missing_since = None
        self.mira_xid = None
        self._build_ui()
        GLib.timeout_add(120, self.initial_position)
        GLib.timeout_add(1000, self.follow_timer)

    # ---------- window / positioning ----------
    def _build_ui(self):
        self.win = Gtk.Window()
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.set_accept_focus(False)
        self.win.set_focus_on_map(False)
        self.win.set_keep_above(True)
        self.win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.win.set_default_size(W, H)
        self.win.set_app_paintable(True)
        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.win.set_visual(visual)
        self.win.connect('destroy', lambda *a: Gtk.main_quit())

        self.area = Gtk.DrawingArea()
        self.area.set_size_request(W, H)
        events = (
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.area.add_events(events)
        self.win.add_events(events)
        self.area.connect('draw', self.on_draw)
        self.area.connect('button-press-event', self.on_press)
        self.area.connect('motion-notify-event', self.on_motion)
        self.area.connect('button-release-event', self.on_release)
        self.area.connect('enter-notify-event', self.on_enter)
        self.area.connect('leave-notify-event', self.on_leave)

        self.menu = Gtk.Menu()
        quit_item = Gtk.MenuItem(label='退出语音输入')
        quit_item.connect('activate', lambda *a: Gtk.main_quit())
        self.menu.append(quit_item)
        self.menu.show_all()

        self.win.add(self.area)
        self.win.show_all()

    def find_mira(self):
        self.mira_xid = None
        try:
            root = self.xd.screen().root
            atom = self.xd.intern_atom('_NET_WM_NAME')
            for w in root.query_tree().children:
                try:
                    title = ''
                    prop = w.get_full_property(atom, 0)
                    if prop and prop.value:
                        title = prop.value.decode('utf-8', 'ignore')
                    if not title:
                        nm = w.get_wm_name()
                        if isinstance(nm, bytes):
                            title = nm.decode('utf-8', 'ignore')
                        elif nm:
                            title = str(nm)
                    if title != 'Mira':
                        continue
                    g = w.get_geometry()
                    a = w.get_attributes()
                    if a.map_state != X.IsViewable:
                        continue
                    self.mira_xid = w.id
                    return (g.x + 16, g.y + 10, g.width - 32, g.height - 42)
                except Exception:
                    continue
        except Exception:
            pass
        return None

    def _window_pid(self, wid):
        try:
            w = self.xd.create_resource_object('window', wid)
            prop = w.get_full_property(self.xd.intern_atom('_NET_WM_PID'), X.AnyPropertyType)
            if prop is not None and prop.value is not None and len(prop.value):
                return int(prop.value[0])
        except Exception:
            pass
        return None

    def _window_in_hierarchy(self, wid, target):
        try:
            cur = wid
            for _ in range(8):
                if not cur:
                    return False
                if cur == target:
                    return True
                w = self.xd.create_resource_object('window', cur)
                parent = w.query_tree().parent
                cur = parent.id if parent else 0
        except Exception:
            pass
        return False

    def _active_window(self):
        try:
            root = self.xd.screen().root
            atom = self.xd.intern_atom('_NET_ACTIVE_WINDOW')
            prop = root.get_full_property(atom, X.AnyPropertyType)
            if prop is not None and prop.value is not None and len(prop.value):
                return int(prop.value[0])
        except Exception:
            pass
        try:
            f = self.xd.get_input_focus().focus
            fid = getattr(f, 'id', None)
            if fid and fid > 1:
                return fid
        except Exception:
            pass
        return None

    def _window_minimized(self, wid):
        try:
            w = self.xd.create_resource_object('window', wid)
            prop = w.get_full_property(self.xd.intern_atom('WM_STATE'), X.AnyPropertyType)
            if prop is not None and prop.value is not None and len(prop.value):
                if int(prop.value[0]) == 3:
                    return True
            prop = w.get_full_property(self.xd.intern_atom('_NET_WM_STATE'), X.AnyPropertyType)
            if prop is not None and prop.value is not None:
                if self.xd.intern_atom('_NET_WM_STATE_HIDDEN') in prop.value:
                    return True
        except Exception:
            pass
        return False

    def _window_on_current_desktop(self, wid):
        try:
            w = self.xd.create_resource_object('window', wid)
            prop = w.get_full_property(self.xd.intern_atom('_NET_WM_DESKTOP'), X.AnyPropertyType)
            if prop is not None and prop.value is not None and len(prop.value):
                desk = int(prop.value[0])
                if desk != 0xFFFFFFFF:
                    cur = self.xd.screen().root.get_full_property(self.xd.intern_atom('_NET_CURRENT_DESKTOP'), X.AnyPropertyType)
                    if cur is not None and cur.value is not None and len(cur.value):
                        if int(cur.value[0]) != desk:
                            return False
        except Exception:
            pass
        return True

    def mira_in_front(self):
        xid = self.mira_xid
        if not xid:
            return False
        if self._window_minimized(xid) or not self._window_on_current_desktop(xid):
            return False
        active = self._active_window()
        if active is None:
            return True
        if active == 0:
            return False
        if active == xid or self._window_in_hierarchy(active, xid) or self._window_in_hierarchy(xid, active):
            return True
        try:
            self_xid = self.win.get_window().get_xid()
            if active == self_xid or self._window_in_hierarchy(active, self_xid):
                return True
        except Exception:
            pass
        apid = self._window_pid(active)
        if apid is not None and apid == os.getpid():
            return True
        mpid = self._window_pid(xid)
        if apid is not None and mpid is not None and apid == mpid:
            return True
        return False

    def self_rect(self):
        try:
            xid = self.win.get_window().get_xid()
            w = self.xd.create_resource_object('window', xid)
            g = w.get_geometry()
            return (g.x, g.y)
        except Exception:
            return self.win.get_position()

    def _show(self):
        if not self.visible:
            self.visible = True
            self.win.show_all()

    def _hide(self):
        if self.visible:
            self.visible = False
            self.win.hide()

    def _mira_window_rect(self, geom):
        cx, cy, cw, ch = geom
        return (cx - 16, cy - 10, cw + 32, ch + 42)

    def find_anchor(self, geom):
        wx, wy, ww, wh = self._mira_window_rect(geom)
        scr = self.xd.screen()
        sx_w, sx_h = scr.width_in_pixels, scr.height_in_pixels
        x0 = max(wx + 8, 0)
        x1 = min(wx + ww - 8, sx_w)
        y1 = min(wy + wh - 4, sx_h - 4)
        y0 = max(wy + int(wh * 0.4), y1 - 260)
        if x1 - x0 < 300 or y1 - y0 < 20:
            return None
        w = x1 - x0
        h = y1 - y0
        try:
            img = scr.root.get_image(x0, y0, w, h, X.ZPixmap, 0xffffffff)
        except Exception:
            return None
        if len(img.data) != w * h * 4:
            return None
        data = array('I')
        data.frombytes(img.data)
        T = 8

        def lum(x, y):
            return (data[y * w + x] >> 8) & 255

        def is_line(x, y, dx, dy):
            v = lum(x, y)
            a = lum(x - dx, y - dy)
            b = lum(x + dx, y + dy)
            return (v < a - T and v < b - T) or (v > a + T and v > b + T)

        rows = []
        for y in range(2, h - 2):
            hits = 0
            for x in range(20, w - 20, 8):
                if is_line(x, y, 0, 2):
                    hits += 1
            if hits < 20:
                continue
            xs = [x for x in range(4, w - 4) if is_line(x, y, 0, 2)]
            if not xs:
                continue
            st = prev = xs[0]
            for x in xs[1:] + [None]:
                if x is not None and x - prev <= 6:
                    prev = x
                else:
                    if prev - st >= 220:
                        rows.append((y, st, prev))
                    if x is not None:
                        st = prev = x
        merged = []
        for r in rows:
            dup = False
            for i, m in enumerate(merged):
                if r[0] - m[0] <= 2 and abs(r[1] - m[1]) < 40 and abs(r[2] - m[2]) < 40:
                    if lum((r[1] + r[2]) // 2, r[0]) < lum((m[1] + m[2]) // 2, m[0]):
                        merged[i] = r
                    dup = True
                    break
            if not dup:
                merged.append(r)
        cands = []
        for yb, xa, xb in merged:
            xr = None
            for x in range(xb + 4, min(xb + 32, w - 3)):
                run = bestrun = 0
                for yy in range(yb - 6, max(yb - 80, 3), -1):
                    if is_line(x, yy, 2, 0):
                        run += 1
                        if run > bestrun:
                            bestrun = run
                    else:
                        run = 0
                if bestrun >= 25:
                    xr = x
                    break
            if xr is None:
                continue
            icx = xr - ANCHOR_FROM_RIGHT
            icy = yb - ANCHOR_FROM_BOTTOM
            if icy - 10 < 3 or icy + 10 >= h or icx - 8 < 3 or icx + 8 >= w:
                continue
            vals = []
            for yy in range(icy - 10, icy + 10):
                base = yy * w
                for xx in range(icx - 8, icx + 8):
                    vals.append((data[base + xx] >> 8) & 255)
            vals.sort()
            bg = vals[len(vals) // 2]
            icon_px = 0
            for v in vals:
                if abs(v - bg) > 30:
                    icon_px += 1
            if icon_px < 30:
                continue
            if yb < 4 or yb >= h - 4:
                continue
            mid = (xa + xb) // 2
            contrast = abs((lum(mid, yb - 4) + lum(mid, yb + 4)) / 2.0 - lum(mid, yb))
            cands.append((contrast, -(x0 + xr), x0 + xr, y0 + yb))
        if not cands:
            return None
        cands.sort(reverse=True)
        _, _, xr, yb = cands[0]
        ax = xr - ANCHOR_FROM_RIGHT - ANCHOR_SIZE // 2
        ay = yb - ANCHOR_FROM_BOTTOM - ANCHOR_SIZE // 2
        return (ax, ay, ANCHOR_SIZE, ANCHOR_SIZE)

    def base_pos(self, geom, anchor):
        cx, cy, cw, ch = geom
        if anchor:
            ax, ay, aw, ah = anchor
            return (ax - ANCHOR_GAP - W, ay + (ah - H) // 2)
        return (cx + cw - self.cfg['right'] - W, cy + ch - self.cfg['bottom'] - H)

    def place(self, geom=None):
        if geom is None:
            geom = self.find_mira()
        if not geom or not self.mira_in_front():
            self._hide()
            return False
        self._show()
        bx, by = self.base_pos(geom, self.find_anchor(geom))
        x = bx + int(self.cfg.get('dx', 0))
        y = by + int(self.cfg.get('dy', 0))
        sx, sy = self.self_rect()
        if abs(sx - x) > 1 or abs(sy - y) > 1:
            self.win.move(int(x), int(y))
        return True

    def initial_position(self):
        self.follow_timer()
        return False

    def follow_timer(self):
        try:
            return self._follow()
        except Exception as exc:
            common.log('跟随出错: ' + repr(exc))
            return True

    def _follow(self):
        if self.dragging:
            return True
        geom = self.find_mira()
        if geom and self.mira_in_front():
            self.missing_since = None
            self.place(geom)
            return True
        self._hide()
        if geom is None:
            if common.mira_runtime_running():
                self.missing_since = None
            else:
                now = time.time()
                if self.missing_since is None:
                    self.missing_since = now
                elif now - self.missing_since >= 5.0:
                    common.log('Mira 已退出，结束')
                    if self.rec_proc is not None:
                        try:
                            self.rec_proc.terminate()
                        except Exception:
                            pass
                    Gtk.main_quit()
                    return False
        return True

    def remember_offset(self):
        geom = self.find_mira()
        if not geom:
            return False
        sx, sy = self.self_rect()
        bx, by = self.base_pos(geom, self.find_anchor(geom))
        self.cfg['dx'] = int(sx - bx)
        self.cfg['dy'] = int(sy - by)
        common.save_cfg(self.cfg)
        return False

    # ---------- drawing ----------
    def rounded_rect(self, cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    def on_draw(self, widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        cx, cy = w / 2.0, h / 2.0
        cr.set_operator(1)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(2)

        if self.state == 'recording':
            cr.set_source_rgba(0.898, 0.282, 0.302, 1)
            cr.arc(cx, cy, 14.5, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgba(1, 1, 1, 1)
            self.rounded_rect(cr, cx - 4.5, cy - 4.5, 9, 9, 2.2)
            cr.fill()
            return False

        if self.state == 'busy':
            cr.set_line_cap(1)
            cr.set_line_width(2.0)
            cr.set_source_rgba(0, 0, 0, 0.08)
            cr.arc(cx, cy, 9.5, 0, 2 * math.pi)
            cr.stroke()
            cr.set_source_rgba(0.31, 0.43, 0.97, 1)
            cr.arc(cx, cy, 9.5, self.spin_angle, self.spin_angle + 1.35 * math.pi)
            cr.stroke()
            return False

        if self.hover:
            cr.set_source_rgba(0.18, 0.20, 0.24, 1)
        else:
            cr.set_source_rgba(0.31, 0.33, 0.37, 1)
        cr.set_line_width(1.6)
        cr.set_line_cap(1)
        cr.set_line_join(1)

        self.rounded_rect(cr, cx - 2.7, cy - 7.5, 5.4, 9.5, 2.7)
        cr.stroke()

        cr.arc(cx, cy + 0.5, 6.4, 0, math.pi)
        cr.stroke()

        cr.move_to(cx, cy + 6.9)
        cr.line_to(cx, cy + 10)
        cr.stroke()

        cr.move_to(cx - 3.4, cy + 10)
        cr.line_to(cx + 3.4, cy + 10)
        cr.stroke()
        return False

    def on_enter(self, widget, event):
        self.hover = True
        widget.queue_draw()
        return False

    def on_leave(self, widget, event):
        self.hover = False
        widget.queue_draw()
        return False

    # ---------- pointer / click handling ----------
    def on_press(self, widget, event):
        if event.button == 3:
            self.menu.popup_at_pointer(event)
            return True
        if event.button != 1:
            return True
        self.press_root = (event.x_root, event.y_root)
        self.win_pos = self.self_rect()
        self.dragging = False
        return True

    def on_motion(self, widget, event):
        if not self.press_root:
            return False
        if not (event.state & Gdk.ModifierType.BUTTON1_MASK):
            return False
        dx = event.x_root - self.press_root[0]
        dy = event.y_root - self.press_root[1]
        if not self.dragging and (abs(dx) > 4 or abs(dy) > 4):
            self.dragging = True
        if self.dragging:
            x = int(self.win_pos[0] + dx)
            y = int(self.win_pos[1] + dy)
            self.win.move(x, y)
        return True

    def on_release(self, widget, event):
        if event.button != 1 or not self.press_root:
            return True
        moved = self.dragging
        self.press_root = None
        self.dragging = False
        if moved:
            GLib.timeout_add(120, self.remember_offset)
        else:
            self.toggle()
        return True

    # ---------- state / recording ----------
    def set_state(self, state):
        self.state = state
        self.area.queue_draw()

    def tick_spin(self):
        if self.state != 'busy':
            self.spin_timer = None
            return False
        self.spin_angle = (self.spin_angle + 0.28) % (2 * math.pi)
        self.area.queue_draw()
        return True

    def notify(self, text):
        try:
            subprocess.Popen(['notify-send', '语音输入', text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def toggle(self):
        if self.state == 'idle':
            self.start_recording()
        elif self.state == 'recording':
            self.stop_recording()

    def start_recording(self):
        fd, path = tempfile.mkstemp(prefix='mira-voice-', suffix='.raw', dir='/tmp')
        os.close(fd)
        f = open(path, 'wb')
        try:
            proc = subprocess.Popen(
                ['arecord', '-q', '-f', 'S16_LE', '-r', '16000', '-c', '1', '-t', 'raw'],
                stdout=f,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            f.close()
            try:
                os.unlink(path)
            except Exception:
                pass
            self.notify('无法开始录音：' + str(exc))
            return
        self.rec_proc = proc
        self.rec_file = f
        self.rec_path = path
        common.log('开始录音 ' + path)
        self.set_state('recording')

    def stop_recording(self):
        proc = self.rec_proc
        f = self.rec_file
        path = self.rec_path
        self.rec_proc = None
        self.rec_file = None
        self.rec_path = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if f is not None:
            try:
                f.close()
            except Exception:
                pass
        size = 0
        if path:
            try:
                size = os.path.getsize(path)
            except Exception:
                pass
        common.log('结束录音 ' + str(size) + ' bytes')
        self.set_state('busy')
        self.spin_angle = 0.0
        if self.spin_timer is None:
            self.spin_timer = GLib.timeout_add(60, self.tick_spin)
        if path:
            threading.Thread(target=self.transcribe_worker, args=(path,), daemon=True).start()
        else:
            self.set_state('idle')

    def transcribe_worker(self, path):
        data = common.transcribe(path)
        GLib.idle_add(self.transcribe_done, data, path)

    def transcribe_done(self, data, path):
        try:
            os.unlink(path)
        except Exception:
            pass
        if self.spin_timer is not None:
            GLib.source_remove(self.spin_timer)
            self.spin_timer = None
        self.set_state('idle')
        common.log('识别结果 ' + json.dumps(data, ensure_ascii=False))
        if data.get('ok') and data.get('text'):
            self.paste_text(data['text'])
        else:
            self.notify(data.get('error') or '没有识别到语音')
        return False

    # ---------- paste into the focused input ----------
    def paste_text(self, text):
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(text, -1)
        GLib.timeout_add(180, self.send_paste)

    def send_paste(self):
        try:
            kc_ctrl = self.xd.keysym_to_keycode(XK.string_to_keysym('Control_L'))
            kc_v = self.xd.keysym_to_keycode(XK.string_to_keysym('v'))
            xtest.fake_input(self.xd, X.KeyPress, kc_ctrl)
            xtest.fake_input(self.xd, X.KeyPress, kc_v)
            xtest.fake_input(self.xd, X.KeyRelease, kc_v)
            xtest.fake_input(self.xd, X.KeyRelease, kc_ctrl)
            self.xd.sync()
        except Exception as exc:
            self.notify('粘贴失败：' + str(exc))
        return False


def main():
    common.log('启动')
    VoiceMic()
    Gtk.main()


if __name__ == '__main__':
    main()
