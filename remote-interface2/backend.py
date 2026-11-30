# -*- coding: utf-8 -*-
"""
Tela e entrada do computador: screenshots PNG para o agente e as ações de
mouse/teclado que ele pede.

O caminho comum usa as MESMAS bibliotecas no Windows e no Linux:
  mss         captura de tela
  pyautogui   mouse, teclas e atalhos
  pyperclip   área de transferência (para o texto que o teclado não digita)

Há uma exceção: sessões GNOME/Wayland (o padrão do Ubuntu). No Wayland um
programa comum não vê a tela nem injeta entrada — o mss e o pyautogui, via
XWayland, só alcançam janelas X11. Lá o trabalho é feito pelo Mutter
(wayland.py + wayland_helper.py), que expõe os mesmos métodos; esses dois
módulos só são carregados no Linux.

Diferenças de plataforma resolvidas aqui dentro:
  - digitação: no Windows o texto é injetado como Unicode (SendInput), então
    não depende do layout do teclado; no X11 só vai por tecla o caractere que
    o layout atual realmente produz, e o resto é colado;
  - rolagem: o Windows mede em 1/120 de passo, os demais em passos;
  - tecla "super/win/cmd": Windows no Windows e no Linux, Command no macOS.

As coordenadas que o agente envia são pixels DO SCREENSHOT (que é reduzido
para caber em `shot_max_width`); aqui elas voltam para pixels da tela.
"""

import io
import os
import time
import ctypes
import ctypes.util
import threading

import numpy as np
from PIL import Image

import config

_META = "command" if config.IS_MAC else "winleft"
PASTE_KEYS = ("command", "v") if config.IS_MAC else ("ctrl", "v")

# nomes de tecla aceitos (estilo navegador / apelidos) -> nome do pyautogui
KEYMAP = {
    "enter": "enter", "return": "enter", "backspace": "backspace", "tab": "tab",
    "escape": "esc", "esc": "esc", "delete": "delete", "del": "delete",
    "insert": "insert", " ": "space", "space": "space", "spacebar": "space",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "home": "home", "end": "end", "pageup": "pageup", "pagedown": "pagedown",
    "pgup": "pageup", "pgdn": "pagedown",
    "shift": "shift", "control": "ctrl", "ctrl": "ctrl", "alt": "alt", "option": "alt",
    "altgr": "altright", "meta": _META, "super": _META, "win": _META,
    "windows": _META, "cmd": _META, "command": _META,
    "capslock": "capslock", "contextmenu": "apps", "menu": "apps",
    "printscreen": "printscreen", "pause": "pause",
    "volumeup": "volumeup", "volumedown": "volumedown", "volumemute": "volumemute",
    "playpause": "playpause", "nexttrack": "nexttrack", "prevtrack": "prevtrack",
}

# caracteres que em layouts como o ABNT2 só existem como tecla morta
DEAD_KEYS = {"~": 0xfe53, "^": 0xfe52, "`": 0xfe50, "´": 0xfe51, "¨": 0xfe57}

# Seta do cursor desenhada nos screenshots do mss (que não inclui o ponteiro)
_ARROW = ["X", "XX", "X.X", "X..X", "X...X", "X....X", "X.....X", "X......X",
          "X.......X", "X........X", "X.........X", "X......XXXXX", "X...X..X",
          "X..XX..X", "X.X  X..X", "XX   X..X", "X     X..X", "      X..X",
          "       XX"]

WAYLAND_HELP = ("No Ubuntu: `sudo apt install python3-gi gir1.2-gstreamer-1.0 "
                "gstreamer1.0-pipewire`, ou entre numa sessão \"Ubuntu on Xorg\" "
                "(engrenagem na tela de login).")


class ActionError(Exception):
    pass


def _wayland_session():
    return (os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
            or bool(os.environ.get("WAYLAND_DISPLAY")))


# =============================================================================
# Windows: digitação Unicode (SendInput + KEYEVENTF_UNICODE)
# =============================================================================
_win_send_unicode = None
if config.IS_WINDOWS:
    try:
        from ctypes import wintypes

        _ULONG_PTR = ctypes.c_size_t

        class _MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]

        class _KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", _ULONG_PTR)]

        class _HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                        ("wParamH", wintypes.WORD)]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

        class _INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
        _user32.SendInput.restype = wintypes.UINT

        def _send_unicode(text):
            """Injeta `text` como caracteres Unicode, sem passar pelo layout.

            Cada unidade UTF-16 vira um par tecla-desce/tecla-sobe "virtual"
            (VK_PACKET); caracteres fora do plano básico (emoji) vão como o
            par substituto, que os aplicativos recombinam.
            """
            raw = text.encode("utf-16-le", "surrogatepass")
            for i in range(0, len(raw), 2):
                unit = raw[i] | (raw[i + 1] << 8)
                pair = (_INPUT * 2)()
                for n, flags in enumerate((0x0004, 0x0004 | 0x0002)):   # UNICODE, +KEYUP
                    pair[n].type = 1                                    # INPUT_KEYBOARD
                    pair[n].ki = _KEYBDINPUT(0, unit, flags, 0, 0)
                if _user32.SendInput(2, pair, ctypes.sizeof(_INPUT)) != 2:
                    raise OSError(ctypes.get_last_error(), "SendInput recusou a tecla")

        _win_send_unicode = _send_unicode
    except Exception:
        _win_send_unicode = None


class Backend:
    def __init__(self):
        self.kind = "none"            # wayland | native | none
        self.input_ok = False
        self.problem = ""             # motivo, se tela/entrada indisponíveis ou limitadas
        self._lock = threading.Lock() # uma ação por vez
        self._wl = None
        self._inp = None
        self._mss = None
        self._xlib = None
        self._xdpy = None
        self._keysym_cache = {}
        self._x11_cache = {}

        forced = os.environ.get("RI_BACKEND", "auto").strip().lower()
        note = ""
        if config.IS_LINUX and forced not in ("x11", "native") and _wayland_session():
            note = self._init_wayland()
        if self.kind == "none":
            self._init_native()
            if note and not self.problem:
                self.problem = note

    def _init_wayland(self):
        """Tenta a ponte com o Mutter. Retorna "" se deu certo, ou o aviso."""
        try:
            import wayland
            if wayland.BRIDGE.ensure():
                self._wl = wayland
                self._inp = wayland.WaylandInput()
                self.kind, self.input_ok = "wayland", True
                self._open_x()
                return ""
            detail = "a ponte com o Mutter não iniciou"
        except Exception as e:
            detail = "a ponte com o Mutter falhou: %s" % e
        return ("Sessão Wayland, mas %s. Pelo XWayland a captura e o controle só "
                "alcançam janelas X11. %s" % (detail, WAYLAND_HELP))

    def _init_native(self):
        try:
            import mss
            with mss.mss() as s:
                s.monitors                    # confirma o acesso à tela
            self._mss = mss
            self.kind = "native"
        except Exception as e:
            self.problem = "captura de tela indisponível (pip install mss): %s" % e
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.PAUSE = 0
            self._inp = pyautogui
            self.input_ok = True
        except Exception as e:
            self.problem = "mouse/teclado indisponíveis (pip install pyautogui): %s" % e

    def describe(self):
        return {"wayland": "GNOME/Wayland (Mutter)", "native": "mss + pyautogui",
                "none": "indisponível"}[self.kind]

    # ------------------------------------------------------------- monitores
    def monitors(self):
        """Lista no estilo do mss: índice 0 = todos juntos, 1.. = cada monitor."""
        if self.kind == "wayland":
            return self._wl.WaylandScreen().monitors
        if self.kind == "native":
            with self._mss.mss() as s:
                return [dict(m) for m in s.monitors]
        return [{"left": 0, "top": 0, "width": 1920, "height": 1080}]

    def monitor(self, index):
        mons = self.monitors()
        if not 0 <= index < len(mons):
            index = 1 if len(mons) > 1 else 0
        m = mons[index]
        return {k: m[k] for k in ("left", "top", "width", "height")}

    # ------------------------------------------------------------ screenshot
    def grab_png(self, index, max_w, max_side=None):
        """Retorna (png, largura, altura, geometria_do_monitor).

        `max_w` limita a largura; `max_side`, se dado, limita o maior lado
        (para agentes que reduzem por conta própria imagens maiores).
        """
        if self.kind == "none":
            raise ActionError(self.problem or "captura de tela indisponível")
        try:
            mon = self.monitor(index)
            if self.kind == "wayland":
                scr = self._wl.WaylandScreen()
                for _ in range(15):               # o 1º quadro pode demorar a chegar
                    bgra = scr.grab(mon)
                    if bgra[::40, ::40, :3].any():
                        break
                    time.sleep(0.1)
                pos = None                        # o Mutter já embute o cursor
            else:
                with self._mss.mss() as s:
                    bgra = np.asarray(s.grab(mon))
                try:
                    pos = tuple(self._inp.position()) if self.input_ok else None
                except Exception:
                    pos = None
        except ActionError:
            raise
        except Exception as e:
            raise ActionError("falha ao capturar a tela: %s" % e)

        img = Image.fromarray(np.ascontiguousarray(bgra[:, :, 2::-1]))   # BGRA -> RGB
        k = min(1.0, float(max_w) / img.width)
        if max_side:
            k = min(k, float(max_side) / max(img.width, img.height))
        w, h = max(1, int(img.width * k)), max(1, int(img.height * k))
        if (w, h) != img.size:
            img = img.resize((w, h), Image.LANCZOS)
        if pos is not None:
            arr = np.array(img)
            _draw_cursor(arr, int((pos[0] - mon["left"]) * w / mon["width"]),
                         int((pos[1] - mon["top"]) * h / mon["height"]))
            img = Image.fromarray(arr)
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=3)
        return buf.getvalue(), w, h, mon

    # ----------------------------------------------------------------- ações
    def act(self, data, mon, shot_size, abort=lambda: False, on_keys=lambda s: None):
        """Executa uma ação {type: ...} com coordenadas em pixels do screenshot.

        `abort()` é consultado durante ações longas (digitação, arrasto);
        `on_keys(segundos)` avisa que teclas serão injetadas nesse intervalo.
        """
        if not self.input_ok:
            raise ActionError(self.problem or "mouse/teclado indisponíveis")
        sw, sh = shot_size
        inp = self._inp

        def pt(kx="x", ky="y"):
            try:
                x, y = float(data[kx]), float(data[ky])
            except (KeyError, TypeError, ValueError):
                raise ActionError("coordenadas ausentes ou inválidas")
            if not (0 <= x <= sw and 0 <= y <= sh):
                raise ActionError("ponto (%g, %g) fora do screenshot %dx%d" % (x, y, sw, sh))
            x = min(sw - 1, x)
            y = min(sh - 1, y)
            return (int(mon["left"] + (x + 0.5) * mon["width"] / sw),
                    int(mon["top"] + (y + 0.5) * mon["height"] / sh))

        def integer(key, default, low, high):
            try:
                return max(low, min(high, int(float(data.get(key, default)))))
            except (TypeError, ValueError):
                return default

        t = data.get("type")
        button = data.get("button", "left")
        if button not in ("left", "middle", "right"):
            raise ActionError("botão inválido: %r" % (button,))

        with self._lock:
            if abort():
                raise ActionError("execução interrompida")
            try:
                if t == "move":
                    inp.moveTo(*pt())
                elif t == "click":
                    x, y = pt()
                    inp.moveTo(x, y)
                    time.sleep(0.04)
                    inp.click(x=x, y=y, clicks=integer("clicks", 1, 1, 3),
                              interval=0.08, button=button)
                elif t == "drag":
                    x, y = pt()
                    x2, y2 = pt("x2", "y2")
                    inp.moveTo(x, y)
                    inp.mouseDown(x=x, y=y, button=button)
                    try:
                        time.sleep(0.08)
                        inp.moveTo(x2, y2, duration=0.4)
                        time.sleep(0.08)
                    finally:
                        inp.mouseUp(x=x2, y=y2, button=button)
                elif t == "scroll":
                    inp.moveTo(*pt())
                    steps = integer("dy", 0, -60, 60)
                    if self.kind == "native" and config.IS_WINDOWS:
                        steps *= 120              # WHEEL_DELTA: 120 = um passo da roda
                    inp.scroll(steps)
                elif t == "type":
                    text = str(data.get("text", ""))
                    on_keys(len(text) * 0.03 + 0.6)
                    self._type(text, abort)
                elif t == "hotkey":
                    names = [str(k) for k in data.get("keys") or []]
                    keys = [self._key_name(k) for k in names]
                    bad = [n for n, k in zip(names, keys) if not k]
                    if bad or not keys:
                        raise ActionError("tecla desconhecida: %s"
                                          % (", ".join(bad) or "(nenhuma)"))
                    on_keys(0.6)
                    if self.kind == "native":
                        inp.hotkey(*keys, interval=0.03)
                    else:
                        inp.hotkey(*keys)
                else:
                    raise ActionError("ação desconhecida: %r" % (t,))
            except ActionError:
                raise
            except Exception as e:                # erro da biblioteca de entrada
                raise ActionError("falha ao executar %s: %s" % (t, e))

    def release_all(self):
        """Solta botões e modificadores (após interromper no meio de uma ação)."""
        if not self.input_ok:
            return
        for b in ("left", "right", "middle"):
            try:
                self._inp.mouseUp(button=b)
            except Exception:
                pass
        for k in ("shift", "ctrl", "alt", _META):
            try:
                self._inp.keyUp(k)
            except Exception:
                pass

    def close(self):
        if self._wl:
            self._wl.BRIDGE.stop()

    # --------------------------------------------------------------- teclado
    def _key_name(self, name):
        low = name.lower()
        if low in KEYMAP:
            return KEYMAP[low]
        if len(name) == 1:
            return low
        if low.startswith("f") and low[1:].isdigit():
            return low
        return low if low in getattr(self._inp, "KEYBOARD_KEYS", ()) else None

    def _type(self, text, abort):
        """Digita `text`. O que o teclado não tem como tecla vai por colagem."""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if self.kind == "native" and _win_send_unicode is not None \
                and self._type_unicode(text, abort):
            return
        pending = ""                       # trecho aguardando colagem
        for c in text:
            if abort():
                raise ActionError("execução interrompida")
            how = self._how_to_type(c)
            if how == "paste":
                pending += c
                continue
            if pending:
                self._paste(pending)
                pending = ""
            if how == "dead":              # tecla morta + espaço = o próprio caractere
                self._wl.BRIDGE.send(op="key", keysym=DEAD_KEYS[c], down=True)
                self._wl.BRIDGE.send(op="key", keysym=DEAD_KEYS[c], down=False)
                self._inp.press("space")
            elif c == "\n":
                self._inp.press("enter")
            elif c == "\t":
                self._inp.press("tab")
            else:
                self._inp.press(c)
            time.sleep(0.012)
        if pending:
            self._paste(pending)

    def _type_unicode(self, text, abort):
        """Windows: cada caractere é injetado como Unicode. Retorna False (sem
        ter digitado nada) se o sistema recusar, para cair no caminho comum."""
        typed = False
        for c in text:
            if abort():
                raise ActionError("execução interrompida")
            if c == "\n":
                self._inp.press("enter")
            elif c == "\t":
                self._inp.press("tab")
            else:
                try:
                    _win_send_unicode(c)
                except OSError as e:
                    if typed:
                        raise ActionError("a digitação foi recusada pelo Windows: %s" % e)
                    return False
            typed = True
            time.sleep(0.012)
        return True

    def _how_to_type(self, c):
        if c in "\n\t":
            return "key"
        o = ord(c)
        if o < 0x20:
            return "paste"
        if self.kind != "wayland":
            if o >= 0x7f:
                return "paste"
            if config.IS_LINUX and not self._x11_types(c):
                return "paste"             # o layout atual não produz esse caractere
            return "key"
        keysym = o if o <= 0xff else 0x01000000 + o
        if self._has_keysym(keysym, default=o < 0x7f):
            return "key"
        if c in DEAD_KEYS and self._has_keysym(DEAD_KEYS[c], default=False):
            return "dead"
        return "paste"

    def _x11_types(self, c):
        """X11: `pyautogui.press(c)` produz mesmo `c` no layout atual?

        O pyautogui decide o Shift como num teclado americano. Aqui se confere,
        no mapa de teclado do servidor X, se a tecla que ele vai apertar tem
        `c` exatamente no nível que ele vai usar; se não tiver (tecla morta no
        ABNT2, símbolo em outra posição), o caractere é colado.
        """
        if c not in self._x11_cache:
            ok = True
            try:
                from pyautogui import _pyautogui_x11 as px
                code = px.keyboardMapping.get(c)
                level = 1 if self._inp.isShiftCharacter(c) else 0
                ok = bool(code) and (code, level) in [
                    (kc, idx) for kc, idx in px._display.keysym_to_keycodes(ord(c))]
            except Exception:
                ok = True                  # sem como conferir: digita por tecla
            self._x11_cache[c] = ok
        return self._x11_cache[c]

    def _paste(self, text):
        prev = _clip_get()
        if not _clip_set(text):
            raise ActionError("não foi possível digitar %r: caractere fora do layout do "
                              "teclado e sem área de transferência (instale pyperclip; "
                              "no Linux também xclip ou wl-clipboard)" % text)
        time.sleep(0.08)
        self._inp.hotkey(*PASTE_KEYS)
        time.sleep(0.3)
        if prev is not None:
            _clip_set(prev)

    # No Wayland o Mutter descarta em silêncio um keysym que o layout atual não
    # tem. O Xwayland espelha o mesmo mapa de teclado, então dá para consultar.
    def _open_x(self):
        try:
            lib = ctypes.CDLL(ctypes.util.find_library("X11"))
            lib.XOpenDisplay.restype = ctypes.c_void_p
            lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
            lib.XKeysymToKeycode.restype = ctypes.c_ubyte
            lib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            dpy = lib.XOpenDisplay(None)
            if dpy:
                self._xlib, self._xdpy = lib, dpy
        except Exception:
            self._xdpy = None

    def _has_keysym(self, keysym, default):
        if not self._xdpy:
            return default
        if keysym not in self._keysym_cache:
            self._keysym_cache[keysym] = self._xlib.XKeysymToKeycode(self._xdpy, keysym) != 0
        return self._keysym_cache[keysym]


# ------------------------------------------------------- área de transferência
def _clip_get():
    try:
        import pyperclip
        return pyperclip.paste()
    except Exception:
        return None


def _clip_set(text):
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        return False


def _draw_cursor(arr, x, y):
    h, w = arr.shape[:2]
    mult = max(1, round(h / 900))
    for dy, row in enumerate(_ARROW):
        for dx, c in enumerate(row):
            if c == " ":
                continue
            y0, x0 = y + dy * mult, x + dx * mult
            if 0 <= y0 < h - mult and 0 <= x0 < w - mult:
                arr[y0:y0 + mult, x0:x0 + mult, :3] = 0 if c == "X" else 255
