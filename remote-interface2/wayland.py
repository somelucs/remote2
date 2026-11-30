# -*- coding: utf-8 -*-
"""
Backend GNOME/Wayland (SÓ LINUX): captura de tela e entrada pelo Mutter.

É a exceção ao caminho comum (mss + pyautogui) do backend.py, e só é
importado quando a sessão é Wayland — o padrão do Ubuntu. Em Wayland o mss
(via XWayland) só enxerga janelas X -> imagem preta, e o pyautogui só
controla janelas X. Aqui o trabalho real é feito pelo wayland_helper.py
(subprocesso no Python do sistema, com GStreamer/PipeWire); este módulo expõe
objetos com a MESMA interface usada pelo resto do código:

  WaylandScreen  ~ mss.mss()   (.monitors, .grab(mon) -> array BGRA)
  WaylandInput   ~ pyautogui   (moveTo, click, hotkey, typewrite, ...)

O cursor vem embutido nos quadros (o Mutter o desenha), então não é
desenhado de novo pelo backend.

Pacotes do sistema (Ubuntu): python3-gi gir1.2-gstreamer-1.0
gstreamer1.0-pipewire. Funciona com o GNOME (Mutter); em outros compositores
Wayland a ponte não inicia e o backend.py avisa o que fazer.
"""

import os
import json
import mmap
import time
import atexit
import struct
import threading
import subprocess

import numpy as np

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wayland_helper.py")
SYSTEM_PY = os.environ.get("RI_SYSTEM_PYTHON", "/usr/bin/python3")
HDR = struct.Struct("<5I")
MAGIC = 0x574C4652


def wayland_session():
    return (os.environ.get("XDG_SESSION_TYPE") == "wayland"
            or bool(os.environ.get("WAYLAND_DISPLAY")))


class _Bridge:
    """Processo wayland_helper.py + leitura dos quadros em /dev/shm."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._maps = {}             # caminho shm -> (fd, mmap, tamanho)
        self._last_try = 0.0
        self.monitors = []          # [{left, top, width, height, shm, connector}]
        atexit.register(self.stop)

    def ensure(self, timeout=10.0):
        """Garante o helper rodando (reinicia se morreu). Retorna True se ok."""
        with self._lock:
            if self._proc and self._proc.poll() is None and self.monitors:
                return True
            if time.time() - self._last_try < 3:      # evita loop de respawn
                return False
            self._last_try = time.time()
            self._close_maps()
            self.monitors = []
            prefix = "/dev/shm/remote-interface-%d" % os.getpid()
            self._proc = subprocess.Popen(
                [SYSTEM_PY, HELPER, prefix],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
            line = self._read_line(timeout)
            if not line:
                print("[wayland] helper não iniciou; veja as mensagens acima")
                self._kill()
                return False
            self.monitors = json.loads(line)["monitors"]
            return True

    def _read_line(self, timeout):
        out = []
        t = threading.Thread(target=lambda: out.append(self._proc.stdout.readline()),
                             daemon=True)
        t.start()
        t.join(timeout)
        return out[0].strip() if out else ""

    def _kill(self):
        if self._proc:
            try:
                self._proc.kill()
            except Exception:
                pass
        self._proc = None

    def stop(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.stdin.close()      # helper encerra a sessão sozinho
                    self._proc.wait(3)
                except Exception:
                    self._kill()
            self._close_maps()

    def send(self, **cmd):
        if not self.ensure():
            return
        try:
            with self._lock:
                self._proc.stdin.write(json.dumps(cmd) + "\n")
                self._proc.stdin.flush()
        except Exception as e:
            print("[wayland] falha ao enviar comando:", e)

    # ---- quadros ----------------------------------------------------------
    def _close_maps(self):
        for fd, mm, _ in self._maps.values():
            try:
                mm.close()
                os.close(fd)
            except Exception:
                pass
        self._maps = {}

    def _map(self, path):
        size = os.stat(path).st_size
        cur = self._maps.get(path)
        if cur and cur[2] == size:
            return cur[1]
        if cur:
            cur[1].close()
            os.close(cur[0])
        fd = os.open(path, os.O_RDONLY)
        mm = mmap.mmap(fd, size, prot=mmap.PROT_READ)
        self._maps[path] = (fd, mm, size)
        return mm

    def frame(self, mon):
        """Último quadro do monitor como array BGRA (h, w, 4), ou None."""
        for _ in range(50):
            try:
                mm = self._map(mon["shm"])
            except (OSError, ValueError):
                return None
            if len(mm) < HDR.size:
                return None
            magic, seq, w, h, stride = HDR.unpack_from(mm, 0)
            if magic != MAGIC or seq == 0 or HDR.size + stride * h > len(mm):
                time.sleep(0.01)        # ainda sem quadro / sendo redimensionado
                continue
            if seq % 2:
                time.sleep(0.001)       # escrita em andamento
                continue
            data = mm[HDR.size:HDR.size + stride * h]
            if HDR.unpack_from(mm, 0)[1] != seq:
                continue                # mudou durante a cópia
            arr = np.frombuffer(data, np.uint8).reshape(h, stride // 4, 4)
            return arr[:, :w, :]
        return None


BRIDGE = _Bridge()


# =============================================================================
# Substituto do mss.mss()
# =============================================================================
class WaylandScreen:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def monitors(self):
        BRIDGE.ensure()
        mons = [{k: m[k] for k in ("left", "top", "width", "height")}
                for m in BRIDGE.monitors]
        if not mons:
            return [{"left": 0, "top": 0, "width": 1920, "height": 1080}]
        # índice 0 = todos juntos (como no mss); com 1 monitor é o próprio
        left = min(m["left"] for m in mons)
        top = min(m["top"] for m in mons)
        right = max(m["left"] + m["width"] for m in mons)
        bottom = max(m["top"] + m["height"] for m in mons)
        allm = {"left": left, "top": top, "width": right - left, "height": bottom - top}
        return [allm] + mons

    def grab(self, mon):
        """Quadro do monitor `mon` (geometria lógica) como array BGRA.

        O índice 0 ("todos") com vários monitores é composto aqui.
        """
        srcs = [m for m in BRIDGE.monitors
                if m["left"] < mon["left"] + mon["width"] and mon["left"] < m["left"] + m["width"]
                and m["top"] < mon["top"] + mon["height"] and mon["top"] < m["top"] + m["height"]]
        if len(srcs) == 1 and (srcs[0]["left"], srcs[0]["top"], srcs[0]["width"],
                               srcs[0]["height"]) == (mon["left"], mon["top"],
                                                      mon["width"], mon["height"]):
            f = BRIDGE.frame(srcs[0])
            if f is not None:
                return f
        out = np.zeros((mon["height"], mon["width"], 4), np.uint8)
        for m in srcs:
            f = BRIDGE.frame(m)
            if f is None:
                continue
            if f.shape[1] != m["width"] or f.shape[0] != m["height"]:   # escala HiDPI
                ys = np.linspace(0, f.shape[0] - 1, m["height"]).astype(int)
                xs = np.linspace(0, f.shape[1] - 1, m["width"]).astype(int)
                f = f[ys][:, xs]
            x0, y0 = m["left"] - mon["left"], m["top"] - mon["top"]
            out[y0:y0 + m["height"], x0:x0 + m["width"]] = f
        return out


# =============================================================================
# Substituto do pyautogui (mesmos nomes/assinaturas usados no projeto)
# =============================================================================
_NAMED = {
    "enter": 0xff0d, "return": 0xff0d, "backspace": 0xff08, "tab": 0xff09,
    "esc": 0xff1b, "escape": 0xff1b, "delete": 0xffff, "del": 0xffff,
    "insert": 0xff63, "space": 0x20,
    "up": 0xff52, "down": 0xff54, "left": 0xff51, "right": 0xff53,
    "home": 0xff50, "end": 0xff57, "pageup": 0xff55, "pagedown": 0xff56,
    "pgup": 0xff55, "pgdn": 0xff56,
    "shift": 0xffe1, "shiftleft": 0xffe1, "shiftright": 0xffe2,
    "ctrl": 0xffe3, "ctrlleft": 0xffe3, "ctrlright": 0xffe4,
    "alt": 0xffe9, "altleft": 0xffe9, "altright": 0xfe03,       # AltGr
    "win": 0xffeb, "winleft": 0xffeb, "winright": 0xffec, "command": 0xffeb,
    "capslock": 0xffe5, "apps": 0xff67, "printscreen": 0xff61, "prntscrn": 0xff61,
    "pause": 0xff13, "num lock": 0xff7f, "numlock": 0xff7f, "scrolllock": 0xff14,
    "volumeup": 0x1008ff13, "volumedown": 0x1008ff11, "volumemute": 0x1008ff12,
    "playpause": 0x1008ff14, "nexttrack": 0x1008ff17, "prevtrack": 0x1008ff16,
}
_NAMED.update({"f%d" % n: 0xffbe + n - 1 for n in range(1, 25)})


def _keysym(key):
    if key in _NAMED:
        return _NAMED[key]
    if len(key) == 1:
        o = ord(key)
        if o == 0x0a:
            return 0xff0d
        return o if 0x20 <= o <= 0xff else 0x01000000 + o
    return None


class WaylandInput:
    KEYBOARD_KEYS = list(_NAMED) + [chr(c) for c in range(0x20, 0x7f)]
    FAILSAFE = False
    PAUSE = 0

    def __init__(self):
        self._pos = (0, 0)

    def size(self):
        BRIDGE.ensure()
        mons = WaylandScreen().monitors
        return mons[0]["width"], mons[0]["height"]

    def position(self):
        return self._pos            # último ponto para onde o servidor moveu

    def moveTo(self, x=None, y=None, duration=0.0, _pause=True, **kw):
        if x is None or y is None:
            return
        x0, y0 = self._pos
        n = max(1, int(duration * 60)) if duration else 1
        for i in range(1, n + 1):
            px, py = x0 + (x - x0) * i / n, y0 + (y - y0) * i / n
            BRIDGE.send(op="motion", x=px, y=py)
            if n > 1:
                time.sleep(duration / n)
        self._pos = (int(x), int(y))

    def mouseDown(self, x=None, y=None, button="left", **kw):
        self.moveTo(x, y)
        BRIDGE.send(op="button", button=button, down=True)

    def mouseUp(self, x=None, y=None, button="left", **kw):
        self.moveTo(x, y)
        BRIDGE.send(op="button", button=button, down=False)

    def click(self, x=None, y=None, clicks=1, interval=0.0, button="left", **kw):
        self.moveTo(x, y)
        for i in range(clicks):
            BRIDGE.send(op="button", button=button, down=True)
            BRIDGE.send(op="button", button=button, down=False)
            if interval and i < clicks - 1:
                time.sleep(interval)

    def scroll(self, clicks, x=None, y=None, **kw):
        self.moveTo(x, y)
        BRIDGE.send(op="scroll", steps=-int(clicks))   # pyautogui: positivo = cima

    def keyDown(self, key, **kw):
        k = _keysym(key)
        if k is not None:
            BRIDGE.send(op="key", keysym=k, down=True)

    def keyUp(self, key, **kw):
        k = _keysym(key)
        if k is not None:
            BRIDGE.send(op="key", keysym=k, down=False)

    def press(self, key, **kw):
        self.keyDown(key)
        self.keyUp(key)

    def hotkey(self, *keys, **kw):
        for k in keys:
            self.keyDown(k)
        for k in reversed(keys):
            self.keyUp(k)

    def typewrite(self, text, interval=0.0, **kw):
        for c in text:
            if not (c == "\n" or 0x20 <= ord(c) < 0x7f):
                # fora do ASCII o keysym pode não existir no layout (acentos via
                # tecla morta); o type_char cai no fallback do clipboard
                raise ValueError("caractere fora do ASCII: %r" % c)
            self.press(c)
            if interval:
                time.sleep(interval)

    write = typewrite
