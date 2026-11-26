# -*- coding: utf-8 -*-
"""
Entrada no host: tradução de teclas, mouse/teclado via pyautogui e os
comandos recebidos pelo DataChannel de controle (ou pelo agente Claude).
"""

from config import *

# =============================================================================
# Tradução de teclas do navegador (event.key) -> nomes do pyautogui
# =============================================================================
KEYMAP = {
    "Enter": "enter", "Backspace": "backspace", "Tab": "tab", "Escape": "esc",
    "Delete": "delete", "Insert": "insert", " ": "space",
    "ArrowUp": "up", "ArrowDown": "down", "ArrowLeft": "left", "ArrowRight": "right",
    "Home": "home", "End": "end", "PageUp": "pageup", "PageDown": "pagedown",
    "Shift": "shift", "Control": "ctrl", "Alt": "alt", "Meta": "winleft",
    "CapsLock": "capslock", "ContextMenu": "apps", "PrintScreen": "printscreen",
    "Pause": "pause", "NumLock": "num lock", "ScrollLock": "scrolllock",
    "AudioVolumeUp": "volumeup", "AudioVolumeDown": "volumedown",
    "AudioVolumeMute": "volumemute", "MediaPlayPause": "playpause",
    "MediaTrackNext": "nexttrack", "MediaTrackPrevious": "prevtrack",
}

# apelidos aceitos além dos nomes do navegador (usados pelo agente)
KEY_ALIASES = {
    "control": "ctrl", "meta": "winleft", "super": "winleft", "win": "winleft",
    "cmd": "command", "return": "enter", "escape": "esc", "del": "delete",
    "pgup": "pageup", "pgdn": "pagedown", "spacebar": "space",
}


def map_key(name: str):
    if name in KEYMAP:
        return KEYMAP[name]
    if isinstance(name, str) and len(name) == 1:
        return name.lower()
    if isinstance(name, str) and name.startswith("F") and name[1:].isdigit():
        return name.lower()      # F1..F12
    if isinstance(name, str):
        low = name.lower()
        low = KEY_ALIASES.get(low, low)
        if INPUT_OK and low in pyautogui.KEYBOARD_KEYS:
            return low
    return None


def type_char(c: str, interval: float = 0.0):
    """Digita um único caractere; usa o clipboard como fallback p/ acentos."""
    if not INPUT_OK or not c:
        return
    try:
        pyautogui.typewrite(c)
    except Exception:
        if CLIP_OK:
            prev = ""
            try:
                prev = pyperclip.paste()
            except Exception:
                pass
            try:
                pyperclip.copy(c)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.02)
            finally:
                try:
                    pyperclip.copy(prev)   # restaura o clipboard anterior
                except Exception:
                    pass
    if interval:
        time.sleep(interval)


def _button(b):
    if isinstance(b, str):
        return b if b in ("left", "middle", "right") else "left"
    return {0: "left", 1: "middle", 2: "right"}.get(int(b), "left")


def to_screen(nx, ny):
    """Coordenada normalizada (0..1) do monitor exibido -> pixel absoluto."""
    mon = state.get("monitor") or {
        "left": 0, "top": 0,
        "width": (pyautogui.size()[0] if INPUT_OK else 1920),
        "height": (pyautogui.size()[1] if INPUT_OK else 1080),
    }
    # garante 0..1 e evita encostar no 1º pixel do monitor vizinho
    nx = min(1.0, max(0.0, float(nx)))
    ny = min(1.0, max(0.0, float(ny)))
    return (int(mon["left"] + nx * (mon["width"] - 1)),
            int(mon["top"]  + ny * (mon["height"] - 1)))


# =============================================================================
# Ações de entrada (compartilhadas pelo site e pelo agente)
# =============================================================================
def apply_action(data, audio_track=None):
    """Executa uma ação {type: ...}. Retorna um dict de resposta ou None."""
    t = data.get("type")

    if t == "mouse_move":
        if INPUT_OK:
            x, y = to_screen(data["x"], data["y"])
            pyautogui.moveTo(x, y, _pause=False)

    elif t == "mouse_down":
        if INPUT_OK:
            x, y = to_screen(data["x"], data["y"])
            pyautogui.mouseDown(x=x, y=y, button=_button(data.get("button", 0)))

    elif t == "mouse_up":
        if INPUT_OK:
            if "x" in data and "y" in data:
                x, y = to_screen(data["x"], data["y"])
                pyautogui.moveTo(x, y, _pause=False)
            pyautogui.mouseUp(button=_button(data.get("button", 0)))

    elif t == "click":
        if INPUT_OK:
            x, y = to_screen(data["x"], data["y"])
            pyautogui.moveTo(x, y, _pause=False)
            pyautogui.click(x=x, y=y, clicks=max(1, int(data.get("clicks", 1))),
                            interval=0.08, button=_button(data.get("button", 0)))

    elif t == "drag":
        if INPUT_OK:
            x, y = to_screen(data["x"], data["y"])
            x2, y2 = to_screen(data["x2"], data["y2"])
            b = _button(data.get("button", 0))
            pyautogui.moveTo(x, y, _pause=False)
            pyautogui.mouseDown(x=x, y=y, button=b)
            pyautogui.moveTo(x2, y2, duration=0.3)
            pyautogui.mouseUp(x=x2, y=y2, button=b)

    elif t == "scroll":
        if INPUT_OK:
            if "x" in data and "y" in data:
                x, y = to_screen(data["x"], data["y"])
                pyautogui.moveTo(x, y, _pause=False)
            pyautogui.scroll(int(data.get("dy", 0)))

    elif t == "type_char":
        type_char(data.get("char", ""))

    elif t == "type":
        interval = float(data.get("interval", 0) or 0)
        for ch in data.get("text", ""):
            type_char(ch, interval)

    elif t == "key_down":
        k = map_key(data.get("key", ""))
        if INPUT_OK and k:
            pyautogui.keyDown(k)

    elif t == "key_up":
        k = map_key(data.get("key", ""))
        if INPUT_OK and k:
            pyautogui.keyUp(k)

    elif t == "hotkey":
        names = data.get("keys", [])
        keys = [map_key(k) for k in names]
        bad = [n for n, k in zip(names, keys) if not k]
        if bad:
            return {"type": "error", "error": "tecla desconhecida: %s" % ", ".join(bad)}
        if INPUT_OK and keys:
            pyautogui.hotkey(*keys)

    elif t == "clipboard_set":
        if CLIP_OK:
            pyperclip.copy(data.get("text", ""))

    elif t == "clipboard_get":
        txt = ""
        if CLIP_OK:
            try:
                txt = pyperclip.paste()
            except Exception:
                txt = ""
        return {"type": "clipboard", "text": txt}

    elif t == "set_monitor":
        state["monitor_index"] = int(data.get("index", 1))

    elif t == "set_scale":
        state["scale"] = max(1, int(data.get("scale", 1)))

    elif t == "set_cursor":
        state["show_cursor"] = bool(data.get("on"))

    elif t == "command":
        do_command(data.get("name"), audio_track)

    else:
        return {"type": "error", "error": "ação desconhecida: %s" % t}

    return None


# ações do usuário ignoradas enquanto o agente Claude está no controle
USER_INPUT_TYPES = {"mouse_move", "mouse_down", "mouse_up", "click", "drag", "scroll",
                    "type_char", "type", "key_down", "key_up", "hotkey"}


def handle_control(message, channel, audio_track):
    """Mensagens do DataChannel 'control' (mouse/teclado/comandos do site)."""
    try:
        data = json.loads(message)
    except Exception:
        return
    if state.get("agent_busy") and data.get("type") in USER_INPUT_TYPES:
        return
    try:
        reply = apply_action(data, audio_track)
        if reply and reply.get("type") == "clipboard":
            try:
                channel.send(json.dumps(reply))
            except Exception:
                pass
    except Exception as e:
        print("[controle] erro ao processar", data.get("type"), ":", e)


def do_command(name, audio_track):
    if name == "lock":
        s = platform.system()
        if s == "Windows":
            os.system("rundll32.exe user32.dll,LockWorkStation")
        elif s == "Darwin":
            os.system("pmset displaysleepnow")
        else:
            os.system("xdg-screensaver lock 2>/dev/null || loginctl lock-session 2>/dev/null")
    elif name == "audio_on" and audio_track:
        audio_track.set_enabled(True)
    elif name == "audio_off" and audio_track:
        audio_track.set_enabled(False)
