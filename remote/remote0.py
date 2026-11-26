#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=====================================================================
 Controle Remoto via Navegador  -  versão WebRTC (UDP) + aiohttp
=====================================================================

O que mudou em relação à versão original (Flask + MJPEG):

  * O VÍDEO e o ÁUDIO agora trafegam por WebRTC, que usa UDP/SRTP por
    baixo dos panos. Isso reduz MUITO a latência em comparação ao MJPEG
    sobre TCP (sem retransmissão de quadros antigos, sem head-of-line
    blocking). O navegador NÃO consegue abrir socket UDP "cru", então
    WebRTC é o caminho correto para colocar mídia em UDP no browser.

  * O CONTROLE (mouse, teclado, comandos) vai por um DataChannel do
    WebRTC (SCTP sobre DTLS sobre UDP) — confiável e ordenado, mas ainda
    em cima de UDP. Substitui o "fetch por tecla" original, que era lento.

  * Apenas a SINALIZAÇÃO, o LOGIN e a TRANSFERÊNCIA DE ARQUIVOS continuam
    em HTTP/TCP (onde confiabilidade importa mais que latência).

Funcionalidades adicionadas:
  - Mouse completo: mover (hover), arrastar, clique esq/meio/dir, scroll
  - Teclado físico capturado no navegador (com atalhos: Ctrl+C, Alt+Tab...)
  - Teclado VIRTUAL na tela (clicável, com modificadores fixáveis)
  - Caixa "digitar texto" (envia uma string inteira, com suporte a acentos)
  - Sincronização de área de transferência (clipboard) host <-> navegador
  - Áudio do sistema (loopback) que pode ser LIGADO/DESLIGADO ao vivo
  - Seleção de monitor (multi-monitor) e ajuste de qualidade/escala
  - Gerenciador de arquivos: navegar, baixar e enviar arquivos
  - Terminal/shell DEDICADO (PTY) em canal próprio: roda tudo o que o
    terminal padrão roda, incluindo programas interativos (vim, htop, top,
    sudo, REPLs...). POSIX usa pty (stdlib); Windows usa pywinpty se houver.
  - Bloquear estação, tela cheia
  - Autenticação por senha (proteção básica de acesso)

---------------------------------------------------------------------
INSTALAÇÃO
---------------------------------------------------------------------
    pip install aiohttp aiortc av numpy mss pyautogui soundcard pyperclip

(Opcional, no Windows, para o TERMINAL com suporte total a programas
 interativos:  pip install pywinpty)

(No Windows o áudio loopback funciona via WASAPI. No Linux via PulseAudio
 monitor. No macOS o "soundcard" não captura loopback sem BlackHole.)

---------------------------------------------------------------------
COMO RODAR
---------------------------------------------------------------------
    set REMOTE_PASSWORD=suaSenhaForte        (Windows)
    export REMOTE_PASSWORD=suaSenhaForte     (Linux/macOS)
    python app.py

Depois acesse de outro dispositivo:  http://IP_DO_HOST:7000

---------------------------------------------------------------------
!!! AVISO DE SEGURANÇA !!!
---------------------------------------------------------------------
Este programa dá CONTROLE TOTAL da máquina a quem souber a senha.
  - TROQUE a senha padrão (variável REMOTE_PASSWORD).
  - NÃO exponha isto diretamente na internet sem TLS/HTTPS. O ideal é
    usar dentro de uma VPN (ex.: Tailscale/WireGuard) ou atrás de um
    proxy reverso com HTTPS. Em HTTP puro a senha trafega sem criptografia.
  - Use apenas em máquinas e redes que você controla.
=====================================================================
"""

import os
import sys
import ssl
import json
import time
import queue
import secrets
import asyncio
import fractions
import platform
import threading
import subprocess

# ---- Dependências principais -----------------------------------------------
try:
    import numpy as np
    from aiohttp import web
    from aiortc import (
        RTCPeerConnection, RTCSessionDescription,
        VideoStreamTrack, RTCConfiguration, RTCIceServer,
    )
    from aiortc.contrib.media import MediaStreamTrack
    import av
    import mss
except Exception as e:  # pragma: no cover
    print("Dependências faltando. Instale com:")
    print("  pip install aiohttp aiortc av numpy mss pyautogui soundcard pyperclip")
    print("Erro:", e)
    raise SystemExit(1)

# ---- DPI awareness (Windows) -----------------------------------------------
# CORREÇÃO DE MAPEAMENTO DE CLIQUE:
# O mss captura a tela em pixels FÍSICOS (resolução real do painel). Já o
# pyautogui, num processo "DPI-unaware", trabalha em pixels LÓGICOS (afetados
# pela escala do Windows, ex.: 150%). Isso fazia o clique cair deslocado,
# comprimido para o canto superior-esquerdo. Tornar o processo DPI-aware faz
# ambos usarem pixels físicos -> o clique cai exatamente onde você clicou.
if platform.system() == "Windows":
    try:
        import ctypes
        try:
            # PER_MONITOR_AWARE_V2 (melhor p/ múltiplos monitores com DPIs diferentes)
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PER_MONITOR_AWARE
            except Exception:
                ctypes.windll.user32.SetProcessDPIAware()         # system-aware (legado)
    except Exception as _e:
        print("[aviso] não foi possível definir DPI awareness:", _e)

# ---- Dependências opcionais (degradam com elegância se faltarem) ------------
try:
    import pyautogui
    pyautogui.FAILSAFE = False   # não levanta exceção ao ir pro canto da tela
    pyautogui.PAUSE = 0          # sem pausa entre ações -> mais responsivo
    INPUT_OK = True
except Exception as e:
    print("[aviso] pyautogui indisponível, controle de entrada desativado:", e)
    INPUT_OK = False

try:
    import pyperclip
    CLIP_OK = True
except Exception:
    CLIP_OK = False

try:
    import soundcard as sc
    AUDIO_LIB = True
except Exception:
    AUDIO_LIB = False


# =============================================================================
# Configuração / estado global
# =============================================================================
PASSWORD = os.environ.get("REMOTE_PASSWORD", "admin")
HOST     = "0.0.0.0" # "100.70.220.29"
PORT     = int(os.environ.get("REMOTE_PORT", "5000"))

# STUN público ajuda quando host e cliente estão em redes diferentes (NAT).
# Em LAN pura é desnecessário; se o host não tiver internet, é ignorado.
ICE = RTCConfiguration(iceServers=[RTCIceServer(urls="stun:stun.l.google.com:19302")])

SESSIONS = set()          # tokens de sessão válidos
pcs = set()               # PeerConnections ativos (para encerrar no shutdown)

# Configurações compartilhadas lidas pela captura de tela a cada quadro
state = {
    "monitor_index": 1,   # índice em mss.monitors (0 = todos juntos)
    "scale": 1,           # 1 = 100%, 2 = 50%, 3 = ~33% (downscale por slicing)
    "monitor": None,      # geometria do monitor atual {left,top,width,height}
}

# Constantes de áudio
SAMPLE_RATE = 48000
AUDIO_CH = 2
FRAME_SAMPLES = 960       # 20 ms @ 48 kHz


# =============================================================================
# Track de VÍDEO: captura a tela com mss e entrega quadros ao WebRTC
# =============================================================================
class ScreenTrack(VideoStreamTrack):
    def __init__(self):
        super().__init__()
        self._sct = mss.mss()

    def _current_monitor(self):
        mons = self._sct.monitors
        idx = state.get("monitor_index", 1)
        if idx < 0 or idx >= len(mons):
            idx = 1 if len(mons) > 1 else 0
        return mons[idx]

    async def recv(self):
        pts, time_base = await self.next_timestamp()   # paceia ~30 fps

        mon = self._current_monitor()
        # publica a geometria atual para o mapeamento de cliques
        state["monitor"] = {
            "left": mon["left"], "top": mon["top"],
            "width": mon["width"], "height": mon["height"],
        }

        shot = self._sct.grab(mon)
        arr = np.asarray(shot)              # BGRA, shape (h, w, 4)

        scale = max(1, int(state.get("scale", 1)))
        if scale > 1:
            arr = arr[::scale, ::scale, :]  # downscale rápido por slicing

        arr = arr[:, :, :3]                 # descarta alfa -> BGR
        h, w = arr.shape[0], arr.shape[1]
        h -= h % 2
        w -= w % 2                          # encoders preferem dimensões pares
        arr = np.ascontiguousarray(arr[:h, :w, :])

        frame = av.VideoFrame.from_ndarray(arr, format="bgr24")
        frame.pts = pts
        frame.time_base = time_base
        return frame


# =============================================================================
# Track de ÁUDIO: captura o som do sistema (loopback) em thread separada
# =============================================================================
class SystemAudioTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self):
        super().__init__()
        self._q = queue.Queue(maxsize=60)
        self._enabled = False     # começa desligado (ativável pelo usuário)
        self._pts = 0
        self._alive = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()

    def set_enabled(self, value: bool):
        self._enabled = bool(value)

    def stop(self):
        self._alive = False
        super().stop()

    def _capture_loop(self):
        try:
            spk = sc.default_speaker()
            loop_mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
        except Exception as e:
            print("[aviso] não foi possível iniciar o loopback de áudio:", e)
            return
        try:
            with loop_mic.recorder(samplerate=SAMPLE_RATE, channels=AUDIO_CH) as rec:
                while self._alive:
                    data = rec.record(numframes=FRAME_SAMPLES)  # float32 [n, ch]
                    if not self._enabled:
                        data = np.zeros_like(data)              # silêncio
                    try:
                        self._q.put_nowait(data)
                    except queue.Full:
                        pass
        except Exception as e:
            print("[aviso] captura de áudio interrompida:", e)

    def _get_chunk(self):
        return self._q.get(timeout=0.5)

    async def recv(self):
        loop = asyncio.get_event_loop()
        try:
            data = await loop.run_in_executor(None, self._get_chunk)
        except Exception:
            data = None

        if data is None or not self._enabled:
            samples = np.zeros((1, FRAME_SAMPLES * AUDIO_CH), dtype=np.int16)
        else:
            samples = (np.clip(data, -1.0, 1.0) * 32767.0).astype(np.int16).reshape(1, -1)

        frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="stereo")
        frame.sample_rate = SAMPLE_RATE
        frame.pts = self._pts
        frame.time_base = fractions.Fraction(1, SAMPLE_RATE)
        self._pts += FRAME_SAMPLES
        return frame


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


def map_key(name: str):
    if name in KEYMAP:
        return KEYMAP[name]
    if isinstance(name, str) and len(name) == 1:
        return name.lower()
    if isinstance(name, str) and name.startswith("F") and name[1:].isdigit():
        return name.lower()      # F1..F12
    return None


def type_char(c: str):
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


def _button(b):
    return {0: "left", 1: "middle", 2: "right"}.get(int(b), "left")


# =============================================================================
# Manipulação das mensagens de controle vindas pelo DataChannel
# =============================================================================
def handle_control(message, channel, audio_track):
    try:
        data = json.loads(message)
    except Exception:
        return
    t = data.get("type")

    mon = state.get("monitor") or {
        "left": 0, "top": 0,
        "width": (pyautogui.size()[0] if INPUT_OK else 1920),
        "height": (pyautogui.size()[1] if INPUT_OK else 1080),
    }

    def to_screen(nx, ny):
        # garante 0..1 e evita encostar no 1º pixel do monitor vizinho
        nx = min(1.0, max(0.0, float(nx)))
        ny = min(1.0, max(0.0, float(ny)))
        return (int(mon["left"] + nx * (mon["width"] - 1)),
                int(mon["top"]  + ny * (mon["height"] - 1)))

    try:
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

        elif t == "scroll":
            if INPUT_OK:
                pyautogui.scroll(int(data.get("dy", 0)))

        elif t == "type_char":
            type_char(data.get("char", ""))

        elif t == "type":
            for ch in data.get("text", ""):
                type_char(ch)

        elif t == "key_down":
            k = map_key(data.get("key", ""))
            if INPUT_OK and k:
                pyautogui.keyDown(k)

        elif t == "key_up":
            k = map_key(data.get("key", ""))
            if INPUT_OK and k:
                pyautogui.keyUp(k)

        elif t == "hotkey":
            keys = [map_key(k) for k in data.get("keys", [])]
            keys = [k for k in keys if k]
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
            try:
                channel.send(json.dumps({"type": "clipboard", "text": txt}))
            except Exception:
                pass

        elif t == "set_monitor":
            state["monitor_index"] = int(data.get("index", 1))

        elif t == "set_scale":
            state["scale"] = max(1, int(data.get("scale", 1)))

        elif t == "command":
            do_command(data.get("name"), audio_track)

    except Exception as e:
        print("[controle] erro ao processar", t, ":", e)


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


# =============================================================================
# TERMINAL: shell real (PTY) entregue por um DataChannel DEDICADO ("terminal")
# =============================================================================
# A entrada (teclas/linhas) chega como TEXTO (JSON); a saída do shell é enviada
# como BINÁRIO (bytes crus), para não quebrar sequências UTF-8/ANSI no meio.
#
#   * Linux/macOS: usa o módulo 'pty' da stdlib -> suporte COMPLETO a programas
#     interativos (vim, htop, top, sudo, less, REPLs, etc.).
#   * Windows: usa pywinpty (ConPTY) se instalado -> também com suporte total.
#     Sem pywinpty, cai para cmd.exe via pipes: roda a maioria dos comandos,
#     mas TUIs interativas podem não funcionar (instale 'pip install pywinpty').
#
# AVISO: isto concede acesso de shell COMPLETO ao host (mesmo nível de confiança
# do restante do app). Já está protegido por login, mas use com responsabilidade.
class TerminalSession:
    def __init__(self, send_bytes, send_json, cols=80, rows=24):
        self.send_bytes = send_bytes       # callable(bytes) -> envia ao navegador
        self.send_json = send_json         # callable(dict)  -> envia controle
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        self.alive = True
        self.backend = None                # 'pty' | 'winpty' | 'pipe'
        self.proc = None
        self.master_fd = None
        self.pty = None
        try:
            if platform.system() == "Windows":
                self._start_windows()
            else:
                self._start_posix()
        except Exception as e:
            self.alive = False
            self._safe_json({"t": "info", "msg": "Falha ao iniciar terminal: %s" % e})
            self._safe_json({"t": "exit"})

    # ---------------------------- POSIX (pty) --------------------------------
    def _start_posix(self):
        import pty
        shell = os.environ.get("SHELL") or "/bin/bash"
        if not os.path.exists(shell):
            shell = "/bin/sh"
        self.master_fd, slave_fd = pty.openpty()
        self._winsize_posix(self.rows, self.cols)
        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        def _preexec():
            os.setsid()                       # nova sessão; o filho vira líder
            try:                              # torna o PTY a tty CONTROLADORA
                import fcntl as _f, termios as _t
                _f.ioctl(0, _t.TIOCSCTTY, 0)  # fd 0 já é o slave (via dup2)
            except Exception:
                pass
        self.proc = subprocess.Popen(
            [shell],
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            preexec_fn=_preexec, env=env,
            cwd=os.path.expanduser("~"), close_fds=True,
        )
        os.close(slave_fd)
        self.backend = "pty"
        threading.Thread(target=self._read_posix, daemon=True).start()
        threading.Thread(target=self._wait_proc, daemon=True).start()

    def _winsize_posix(self, rows, cols):
        import fcntl, termios, struct
        try:
            fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))
        except Exception:
            pass

    def _read_posix(self):
        import select
        while self.alive:
            try:
                r, _, _ = select.select([self.master_fd], [], [], 0.2)
            except Exception:
                break
            if self.master_fd in r:
                try:
                    data = os.read(self.master_fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                self.send_bytes(data)
        self._exit()

    # --------------------------- Windows -------------------------------------
    def _start_windows(self):
        try:
            import winpty  # pywinpty (ConPTY)
            self.pty = winpty.PtyProcess.spawn(
                os.environ.get("COMSPEC", "cmd.exe"),
                dimensions=(self.rows, self.cols),
            )
            self.backend = "winpty"
            threading.Thread(target=self._read_winpty, daemon=True).start()
        except Exception:
            self._safe_json({"t": "info", "msg":
                "pywinpty ausente: terminal básico (sem TUIs interativas). "
                "Para suporte total: pip install pywinpty"})
            self.proc = subprocess.Popen(
                os.environ.get("COMSPEC", "cmd.exe"),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, bufsize=0,
                cwd=os.path.expanduser("~"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.backend = "pipe"
            threading.Thread(target=self._read_pipe, daemon=True).start()
            threading.Thread(target=self._wait_proc, daemon=True).start()

    def _read_winpty(self):
        while self.alive:
            try:
                data = self.pty.read(65536)         # str
            except EOFError:
                break
            except Exception:
                break
            if data:
                self.send_bytes(data.encode("utf-8", "ignore"))
            else:
                if not self.pty.isalive():
                    break
                time.sleep(0.005)
        self._exit()

    def _read_pipe(self):
        try:
            fd = self.proc.stdout.fileno()
        except Exception:
            self._exit(); return
        while self.alive:
            try:
                data = os.read(fd, 65536)
            except Exception:
                break
            if not data:
                break
            self.send_bytes(data)
        self._exit()

    # ---------------------------- comum --------------------------------------
    def _wait_proc(self):
        try:
            if self.proc:
                self.proc.wait()
        except Exception:
            pass
        self._exit()

    def write(self, data: bytes):
        if not self.alive:
            return
        try:
            if self.backend == "pty":
                os.write(self.master_fd, data)
            elif self.backend == "winpty":
                self.pty.write(data.decode("utf-8", "ignore"))
            elif self.backend == "pipe":
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
        except Exception:
            pass

    def resize(self, cols, rows):
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        if self.backend == "pty":
            self._winsize_posix(self.rows, self.cols)
        elif self.backend == "winpty":
            try:
                self.pty.setwinsize(self.rows, self.cols)
            except Exception:
                pass

    def _safe_json(self, obj):
        try:
            self.send_json(obj)
        except Exception:
            pass

    def _exit(self):
        if not self.alive:
            return
        self.alive = False
        self._safe_json({"t": "exit"})

    def close(self):
        self.alive = False
        try:
            if self.backend == "pty":
                try:
                    os.close(self.master_fd)
                except Exception:
                    pass
                try:
                    import signal
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                except Exception:
                    try:
                        self.proc.terminate()
                    except Exception:
                        pass
            elif self.backend == "winpty":
                try:
                    self.pty.terminate(force=True)
                except Exception:
                    pass
            elif self.backend == "pipe":
                try:
                    self.proc.terminate()
                except Exception:
                    pass
        except Exception:
            pass


def handle_terminal(message, term_state, send_bytes, send_json):
    """Mensagens vindas do navegador pelo canal 'terminal'.

    Texto (JSON):  {"t":"start"|"in"|"resize"|"restart", ...}
    Binário:       tratado como entrada crua (raramente usado pelo cliente).
    """
    if isinstance(message, (bytes, bytearray)):
        sess = term_state.get("session")
        if sess:
            sess.write(bytes(message))
        return
    try:
        m = json.loads(message)
    except Exception:
        return
    t = m.get("t")
    cols = int(m.get("cols", 80) or 80)
    rows = int(m.get("rows", 24) or 24)

    if t == "start":
        if term_state.get("session") is None:
            term_state["session"] = TerminalSession(send_bytes, send_json, cols, rows)
    elif t == "in":
        sess = term_state.get("session")
        if sess:
            sess.write(m.get("d", "").encode("utf-8", "ignore"))
    elif t == "resize":
        sess = term_state.get("session")
        if sess:
            sess.resize(cols, rows)
    elif t == "restart":
        sess = term_state.get("session")
        if sess:
            sess.close()
        term_state["session"] = TerminalSession(send_bytes, send_json, cols, rows)


# =============================================================================
# Autenticação
# =============================================================================
def is_authed(request):
    return request.cookies.get("session") in SESSIONS


def require_auth(request):
    if not is_authed(request):
        raise web.HTTPUnauthorized(text="autenticação necessária")


# =============================================================================
# Rotas HTTP
# =============================================================================
async def index(request):
    if not is_authed(request):
        return web.Response(text=LOGIN_HTML, content_type="text/html")
    return web.Response(text=APP_HTML, content_type="text/html")


async def login(request):
    data = await request.post()
    if data.get("password") == PASSWORD:
        token = secrets.token_urlsafe(24)
        SESSIONS.add(token)
        resp = web.HTTPFound("/")
        resp.set_cookie("session", token, httponly=True, samesite="Strict")
        return resp
    html = LOGIN_HTML.replace("<!--ERR-->",
                              '<p class="err">Senha incorreta.</p>')
    return web.Response(text=html, content_type="text/html", status=401)


async def info(request):
    require_auth(request)
    try:
        with mss.mss() as s:
            n = len(s.monitors)
    except Exception:
        n = 2
    return web.json_response({
        "monitors": n,
        "audio": AUDIO_LIB,
        "clipboard": CLIP_OK,
        "input": INPUT_OK,
        "platform": platform.system(),
        "terminal": True,
    })


async def offer(request):
    require_auth(request)
    params = await request.json()
    desc = RTCSessionDescription(sdp=params["sdp"], type=params["type"])

    pc = RTCPeerConnection(configuration=ICE)
    pcs.add(pc)

    # Adiciona os tracks de saída (servidor -> navegador)
    pc.addTrack(ScreenTrack())
    audio_track = None
    if AUDIO_LIB:
        try:
            audio_track = SystemAudioTrack()
            pc.addTrack(audio_track)
        except Exception as e:
            print("[aviso] áudio não adicionado:", e)
            audio_track = None

    # estado do terminal desta conexão (1 shell por conexão, sob demanda)
    term_state = {"session": None}

    @pc.on("datachannel")
    def on_datachannel(channel):
        if channel.label == "terminal":
            loop = asyncio.get_event_loop()

            # aiortc não é thread-safe: as threads de leitura do PTY agendam
            # os envios no event loop com call_soon_threadsafe.
            def _emit(payload):
                def _do():
                    try:
                        if channel.readyState == "open":
                            channel.send(payload)
                    except Exception:
                        pass
                try:
                    loop.call_soon_threadsafe(_do)
                except Exception:
                    pass

            def send_bytes(data):
                _emit(data)

            def send_json(obj):
                _emit(json.dumps(obj))

            @channel.on("message")
            def on_term_message(message):
                handle_terminal(message, term_state, send_bytes, send_json)

            @channel.on("close")
            def on_term_close():
                sess = term_state.get("session")
                if sess:
                    sess.close()
                term_state["session"] = None
            return

        # canal de CONTROLE (mouse/teclado/comandos) — padrão
        @channel.on("message")
        def on_message(message):
            handle_control(message, channel, audio_track)

    @pc.on("connectionstatechange")
    async def on_state():
        if pc.connectionState in ("failed", "closed"):
            sess = term_state.get("session")
            if sess:
                sess.close()
            term_state["session"] = None
            await pc.close()
            pcs.discard(pc)

    await pc.setRemoteDescription(desc)
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)

    return web.json_response({
        "sdp": pc.localDescription.sdp,
        "type": pc.localDescription.type,
    })


async def files_list(request):
    require_auth(request)
    path = request.query.get("path") or os.path.expanduser("~")
    path = os.path.abspath(path)
    entries = []
    error = None
    try:
        for name in sorted(os.listdir(path), key=str.lower):
            full = os.path.join(path, name)
            try:
                is_dir = os.path.isdir(full)
                size = 0 if is_dir else os.path.getsize(full)
            except Exception:
                is_dir, size = False, 0
            entries.append({"name": name, "is_dir": is_dir, "size": size})
    except Exception as e:
        error = str(e)
    return web.json_response({
        "path": path,
        "parent": os.path.dirname(path),
        "entries": entries,
        "error": error,
    })


async def download(request):
    require_auth(request)
    path = request.query.get("path")
    if not path or not os.path.isfile(path):
        raise web.HTTPNotFound()
    fname = os.path.basename(path)
    return web.FileResponse(
        path,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


async def upload(request):
    require_auth(request)
    target = request.query.get("target") or os.path.expanduser("~")
    os.makedirs(target, exist_ok=True)
    reader = await request.multipart()
    saved = None
    async for field in reader:
        if field.name == "file":
            saved = field.filename
            dest = os.path.join(target, os.path.basename(saved))
            with open(dest, "wb") as f:
                while True:
                    chunk = await field.read_chunk()
                    if not chunk:
                        break
                    f.write(chunk)
    return web.json_response({"ok": saved is not None, "saved": saved})


async def on_shutdown(app):
    await asyncio.gather(*[pc.close() for pc in list(pcs)], return_exceptions=True)
    pcs.clear()


# =============================================================================
# Página de LOGIN
# =============================================================================
LOGIN_HTML = """<!DOCTYPE html>
<html lang="pt-br"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Acesso Remoto</title>
<style>
  :root{ --bg:#0a0e14; --panel:#111722; --line:#1f2937; --txt:#d6deeb;
         --muted:#5f7e97; --accent:#ffcb6b; --danger:#f87171; }
  *{box-sizing:border-box}
  body{margin:0;height:100vh;display:grid;place-items:center;background:
       radial-gradient(1200px 600px at 50% -10%, #142033 0%, var(--bg) 60%);
       color:var(--txt);font-family:ui-sans-serif,"Segoe UI",system-ui,sans-serif}
  .card{width:min(360px,92vw);background:var(--panel);border:1px solid var(--line);
        border-radius:14px;padding:28px 26px;box-shadow:0 30px 80px rgba(0,0,0,.5)}
  h1{margin:0 0 4px;font-size:18px;letter-spacing:.5px}
  p.sub{margin:0 0 20px;color:var(--muted);font-size:13px}
  label{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:1px}
  input{width:100%;margin-top:6px;padding:12px 14px;background:#0c121c;color:var(--txt);
        border:1px solid var(--line);border-radius:9px;font-size:15px;outline:none}
  input:focus{border-color:var(--accent)}
  button{width:100%;margin-top:18px;padding:12px;border:none;border-radius:9px;
          background:var(--accent);color:#1a1300;font-weight:700;font-size:15px;
          cursor:pointer;letter-spacing:.3px}
  button:hover{filter:brightness(1.06)}
  .err{color:var(--danger);font-size:13px;margin:14px 0 0}
  .dot{font-family:ui-monospace,Consolas,monospace;color:var(--accent)}
</style></head>
<body>
  <form class="card" method="POST" action="/login">
    <h1><span class="dot">&gt;_</span> Controle Remoto</h1>
    <p class="sub">Sessão protegida por senha</p>
    <label for="pw">Senha</label>
    <input id="pw" name="password" type="password" autofocus autocomplete="current-password">
    <button type="submit">Entrar</button>
    <!--ERR-->
  </form>
</body></html>
"""


# =============================================================================
# Página principal do APP (vídeo + controles + teclado virtual + arquivos)
# =============================================================================
APP_HTML = """<!DOCTYPE html>
<html lang="pt-br"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Controle Remoto</title>
<!-- Terminal (xterm.js). Se o navegador estiver offline e falhar o load,
     o código cai para um terminal simples embutido automaticamente. -->
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/xterm@5.3.0/css/xterm.min.css">
<script src="https://cdn.jsdelivr.net/npm/xterm@5.3.0/lib/xterm.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/xterm-addon-fit@0.8.0/lib/xterm-addon-fit.min.js"></script>
<style>
  :root{ --bg:#0a0e14; --panel:#0e141e; --panel2:#111a26; --line:#1f2c3b;
         --txt:#d6deeb; --muted:#6b86a0; --accent:#ffcb6b; --ok:#7ee787;
         --danger:#f87171; --mono:ui-monospace,"Cascadia Code",Consolas,monospace; }
  *{box-sizing:border-box}
  html,body{margin:0;height:100%}
  body{background:var(--bg);color:var(--txt);
       font-family:ui-sans-serif,"Segoe UI",system-ui,sans-serif;
       display:flex;flex-direction:column;overflow:hidden}

  /* Barra de ferramentas */
  #bar{display:flex;align-items:center;gap:8px;padding:8px 10px;flex-wrap:wrap;
       background:linear-gradient(#0f1622,#0b1018);border-bottom:1px solid var(--line);
       z-index:10}
  #bar .brand{font-family:var(--mono);color:var(--accent);font-weight:700;margin-right:6px}
  .btn{display:inline-flex;align-items:center;gap:6px;padding:7px 11px;font-size:13px;
       background:var(--panel2);color:var(--txt);border:1px solid var(--line);
       border-radius:8px;cursor:pointer;user-select:none;white-space:nowrap}
  .btn:hover{border-color:var(--accent)}
  .btn.on{background:var(--accent);color:#1a1300;border-color:var(--accent);font-weight:700}
  .btn.danger:hover{border-color:var(--danger);color:var(--danger)}
  select{background:var(--panel2);color:var(--txt);border:1px solid var(--line);
         border-radius:8px;padding:7px 8px;font-size:13px}
  .spacer{flex:1}
  #status{font-family:var(--mono);font-size:12px;color:var(--muted)}
  #status b{color:var(--danger)}
  #status.live b{color:var(--ok)}

  /* Área do vídeo */
  #stage{flex:1;position:relative;display:grid;place-items:center;background:#05080d;
         overflow:hidden}
  #screen{max-width:100%;max-height:100%;width:auto;height:auto;display:block;
          background:#000;cursor:crosshair;touch-action:none;object-fit:contain}

  /* Painéis flutuantes */
  .panel{position:absolute;background:var(--panel);border:1px solid var(--line);
         border-radius:12px;padding:12px;box-shadow:0 20px 60px rgba(0,0,0,.55);
         display:none;z-index:20}
  .panel h3{margin:0 0 8px;font-size:12px;letter-spacing:1px;text-transform:uppercase;
            color:var(--muted)}
  .panel textarea,.panel input[type=text]{width:100%;background:#0a121c;color:var(--txt);
            border:1px solid var(--line);border-radius:8px;padding:8px;font-size:13px;
            font-family:var(--mono);resize:vertical}
  .row{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}

  /* Painel de arquivos */
  #files{right:14px;top:60px;width:min(440px,94vw);max-height:70vh;overflow:auto}
  #fpath{font-family:var(--mono);font-size:12px}
  .flist{margin-top:8px;border:1px solid var(--line);border-radius:8px;overflow:hidden}
  .fitem{display:flex;align-items:center;gap:8px;padding:7px 10px;font-size:13px;
         border-bottom:1px solid #131d29;cursor:default}
  .fitem:last-child{border-bottom:none}
  .fitem:hover{background:var(--panel2)}
  .fitem .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .fitem.dir .nm{color:var(--accent);cursor:pointer}
  .fitem .sz{color:var(--muted);font-size:11px;font-family:var(--mono)}
  .fitem a{color:var(--ok);text-decoration:none;font-size:12px}

  /* Clipboard */
  #clip{left:14px;top:60px;width:min(360px,92vw)}

  /* Teclado virtual */
  #kbd{left:50%;bottom:14px;transform:translateX(-50%);width:min(900px,98vw)}
  .krow{display:flex;gap:5px;margin-bottom:5px;justify-content:center}
  .key{flex:1 1 0;min-width:30px;padding:9px 4px;text-align:center;font-size:12px;
       background:var(--panel2);border:1px solid var(--line);border-radius:7px;
       cursor:pointer;user-select:none;font-family:var(--mono)}
  .key:hover{border-color:var(--accent)}
  .key:active{background:var(--accent);color:#1a1300}
  .key.mod.active{background:var(--accent);color:#1a1300;border-color:var(--accent)}
  .key.w15{flex-grow:1.5}.key.w2{flex-grow:2}.key.w6{flex-grow:6}
  .khint{font-size:11px;color:var(--muted);text-align:center;margin-top:4px}

  /* Controle de volume na barra */
  #vol{width:96px;accent-color:var(--accent);vertical-align:middle;cursor:pointer}

  /* Notificações (toasts) */
  #toasts{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);display:flex;
          flex-direction:column;gap:8px;z-index:50;pointer-events:none;align-items:center}
  .toast{background:var(--panel);border:1px solid var(--line);color:var(--txt);
         padding:9px 14px;border-radius:9px;font-size:13px;opacity:0;
         transform:translateY(8px);transition:opacity .25s,transform .25s;
         box-shadow:0 12px 30px rgba(0,0,0,.5);max-width:80vw}
  .toast.show{opacity:1;transform:none}

  /* Terminal dedicado */
  #term{left:50%;top:60px;transform:translateX(-50%);width:min(860px,96vw)}
  #term .thead{display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap}
  #term .thead h3{margin:0;flex:1}
  #termBody{height:min(58vh,480px);border:1px solid var(--line);border-radius:8px;
            overflow:hidden;background:#05080d}
  #termBody .xterm{height:100%;padding:6px}
  /* terminal de fallback (sem xterm) */
  .tout{height:calc(min(58vh,480px) - 40px);overflow:auto;padding:8px;white-space:pre-wrap;
        word-break:break-all;font-family:var(--mono);font-size:12px;color:#bfe;line-height:1.35}
  .tin{display:flex;border-top:1px solid var(--line)}
  .tin input{flex:1;background:#0a121c;color:var(--txt);border:none;padding:8px;
             font-family:var(--mono);font-size:13px;outline:none}
</style></head>
<body>

  <div id="bar">
    <span class="brand">&gt;_ remoto</span>
    <span class="btn" id="btnAudio">&#128264; Ativar som</span>
    <input id="vol" type="range" min="0" max="100" value="100" title="Volume" style="display:none">
    <span class="btn on" id="btnKb">&#9000; Teclado fisico</span>
    <span class="btn" id="btnVkb">&#9000; Teclado na tela</span>
    <span class="btn" id="btnClip">&#128203; Clipboard</span>
    <span class="btn" id="btnFiles">&#128193; Arquivos</span>
    <span class="btn" id="btnTerm">&gt;_ Terminal</span>
    <select id="selMon" title="Monitor"></select>
    <select id="selQ" title="Qualidade">
      <option value="1">100%</option>
      <option value="2">50%</option>
      <option value="3">33%</option>
    </select>
    <span class="btn" id="btnFs">&#9974; Tela cheia</span>
    <span class="btn danger" id="btnLock">&#128274; Bloquear</span>
    <span class="spacer"></span>
    <span id="status">conectando <b>&#9679;</b></span>
  </div>

  <div id="stage">
    <video id="screen" autoplay playsinline muted></video>

    <!-- Painel: Clipboard -->
    <div class="panel" id="clip">
      <h3>Area de transferencia</h3>
      <textarea id="clipText" rows="4" placeholder="Texto..."></textarea>
      <div class="row">
        <span class="btn" id="clipSend">Enviar p/ host</span>
        <span class="btn" id="clipGet">Obter do host</span>
      </div>
      <h3 style="margin-top:14px">Digitar texto no host</h3>
      <textarea id="typeText" rows="2" placeholder="Digite e clique em Enviar"></textarea>
      <div class="row"><span class="btn" id="typeSend">Digitar no host</span></div>
    </div>

    <!-- Painel: Arquivos -->
    <div class="panel" id="files">
      <h3>Arquivos do host</h3>
      <div class="row" style="margin-top:0">
        <span class="btn" id="fUp">&#11014; Pasta acima</span>
        <span class="btn" id="fReload">&#8635; Atualizar</span>
        <label class="btn">&#11015; Enviar arquivo
          <input type="file" id="fInput" style="display:none">
        </label>
      </div>
      <div id="fpath" style="margin-top:8px"></div>
      <div class="flist" id="flist"></div>
    </div>

    <!-- Teclado virtual -->
    <div class="panel" id="kbd"></div>

    <!-- Painel: Terminal -->
    <div class="panel" id="term">
      <div class="thead">
        <h3>Terminal do host</h3>
        <span class="btn" id="termClear">Limpar</span>
        <span class="btn" id="termRestart">&#8635; Reiniciar shell</span>
      </div>
      <div id="termBody"></div>
    </div>
  </div>

<script>
"use strict";
let pc, dc;
let audioOn = false, kbCapture = true;
let retryTimer = null;
// terminal dedicado
let termDc = null, term = null, fitAddon = null;
let termBoot = false, termStarted = false, termFallback = null;
const termDec = new TextDecoder();
const video  = document.getElementById('screen');
const statusEl = document.getElementById('status');
let remoteStream = new MediaStream();

const STMAP = { new:'iniciando', connecting:'conectando', connected:'conectado',
                disconnected:'desconectado', failed:'falhou', closed:'encerrado' };

/* ---------------- Notificações ---------------- */
function toast(msg){
  let host = document.getElementById('toasts');
  if (!host){ host = document.createElement('div'); host.id = 'toasts'; document.body.appendChild(host); }
  const t = document.createElement('div'); t.className = 'toast'; t.textContent = msg;
  host.appendChild(t);
  requestAnimationFrame(() => t.classList.add('show'));
  setTimeout(() => { t.classList.remove('show'); setTimeout(() => t.remove(), 300); }, 2200);
}

/* ---------------- WebRTC ---------------- */
async function start(){
  remoteStream = new MediaStream();
  pc = new RTCPeerConnection({ iceServers:[{urls:'stun:stun.l.google.com:19302'}] });
  pc.addTransceiver('video', {direction:'recvonly'});
  pc.addTransceiver('audio', {direction:'recvonly'});
  pc.ontrack = (e) => { remoteStream.addTrack(e.track); video.srcObject = remoteStream; };
  pc.onconnectionstatechange = () => {
    const st = pc.connectionState;
    statusEl.innerHTML = (STMAP[st] || st) + ' <b>&#9679;</b>';
    statusEl.classList.toggle('live', st === 'connected');
    if (st === 'connected' && audioOn) { video.muted = false; video.play().catch(()=>{}); }
    if (st === 'failed' || st === 'disconnected' || st === 'closed') scheduleReconnect();
  };
  dc = pc.createDataChannel('control', {ordered:true});
  dc.onmessage = onControlMessage;

  // canal DEDICADO para o terminal (separado do controle de mouse/teclado)
  termStarted = false;
  termDc = pc.createDataChannel('terminal', {ordered:true});
  termDc.binaryType = 'arraybuffer';            // saída do shell chega como bytes
  termDc.onmessage = onTermMessage;
  termDc.onopen = () => {
    const p = document.getElementById('term');
    if (p && p.style.display === 'block') startTerminal();
  };

  const off = await pc.createOffer();
  await pc.setLocalDescription(off);
  const r = await fetch('/offer', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({sdp: pc.localDescription.sdp, type: pc.localDescription.type})
  });
  await pc.setRemoteDescription(await r.json());
}

function scheduleReconnect(){
  if (retryTimer) return;
  toast('Conexão perdida — tentando reconectar...');
  retryTimer = setTimeout(async () => {
    retryTimer = null;
    try { pc && pc.close(); } catch(_){}
    try { await start(); } catch(_){ scheduleReconnect(); }
  }, 1500);
}

function send(obj){
  if (dc && dc.readyState === 'open') dc.send(JSON.stringify(obj));
}

function onControlMessage(e){
  let m; try { m = JSON.parse(e.data); } catch(_) { return; }
  if (m.type === 'clipboard') document.getElementById('clipText').value = m.text || '';
}

/* ---------------- Mouse / toque (Pointer Events) ---------------- */
/* Mapeia o ponto do navegador para a coordenada normalizada (0..1) do host,
   levando em conta as faixas pretas do object-fit:contain (letterbox). */
function norm(e){
  const r  = video.getBoundingClientRect();
  const vw = video.videoWidth  || r.width;
  const vh = video.videoHeight || r.height;
  if (!r.width || !r.height) return {x:0, y:0};
  const elAR = r.width / r.height;
  const vAR  = vw / vh;
  let cw, ch, ox, oy;            // dimensões e offset do conteúdo real
  if (vAR > elAR){               // limitado pela largura -> faixas em cima/baixo
    cw = r.width;  ch = r.width / vAR;  ox = 0;                 oy = (r.height - ch) / 2;
  } else {                       // limitado pela altura -> faixas nas laterais
    ch = r.height; cw = r.height * vAR; oy = 0;                 ox = (r.width  - cw) / 2;
  }
  let x = (e.clientX - r.left - ox) / cw;
  let y = (e.clientY - r.top  - oy) / ch;
  return { x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)) };
}

let lastMove = 0, pendingMove = null;
function flushMove(){
  if (pendingMove){ send({type:'mouse_move', x:pendingMove.x, y:pendingMove.y}); pendingMove = null; }
}
video.addEventListener('pointermove', (e) => {
  pendingMove = norm(e);
  const now = performance.now();
  if (now - lastMove < 16) return;          // ~60 Hz
  lastMove = now; flushMove();
});
video.addEventListener('pointerdown', (e) => {
  e.preventDefault();
  // captura o ponteiro: arrastar para fora do vídeo continua sendo rastreado
  try { video.setPointerCapture(e.pointerId); } catch(_){}
  const p = norm(e);
  send({type:'mouse_down', button:e.button, x:p.x, y:p.y});
});
video.addEventListener('pointerup', (e) => {
  e.preventDefault();
  flushMove();                              // garante a última posição antes de soltar
  const p = norm(e);
  send({type:'mouse_up', button:e.button, x:p.x, y:p.y});
  try { video.releasePointerCapture(e.pointerId); } catch(_){}
});
video.addEventListener('contextmenu', (e) => e.preventDefault());
video.addEventListener('wheel', (e) => {
  e.preventDefault(); send({type:'scroll', dy:(e.deltaY > 0 ? -3 : 3)});
}, {passive:false});

/* ---------------- Teclado físico ---------------- */
function typingInUI(){
  const a = document.activeElement;
  if (!a) return false;
  if (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA') return true;
  if (a.closest && a.closest('#term')) return true;   // foco dentro do terminal
  return false;
}
document.addEventListener('keydown', (e) => {
  if (!kbCapture || typingInUI()) return;
  e.preventDefault();
  const mod = e.ctrlKey || e.altKey || e.metaKey;
  if (e.key.length === 1 && !mod) send({type:'type_char', char:e.key});
  else send({type:'key_down', key:e.key});
});
document.addEventListener('keyup', (e) => {
  if (!kbCapture || typingInUI()) return;
  e.preventDefault();
  const mod = e.ctrlKey || e.altKey || e.metaKey;
  if (!(e.key.length === 1 && !mod)) send({type:'key_up', key:e.key});
});

/* ---------------- Terminal dedicado ---------------- */
function termSend(obj){
  if (termDc && termDc.readyState === 'open') termDc.send(JSON.stringify(obj));
}
function ensureTerminal(){
  if (termBoot) return;
  termBoot = true;
  const mount = document.getElementById('termBody');
  if (window.Terminal){                      // xterm.js disponível
    term = new Terminal({
      cursorBlink:true, fontSize:13, scrollback:5000, convertEol:false,
      fontFamily:'ui-monospace,"Cascadia Code",Consolas,monospace',
      theme:{ background:'#05080d', foreground:'#d6deeb', cursor:'#ffcb6b' },
    });
    try {
      if (window.FitAddon){ fitAddon = new FitAddon.FitAddon(); term.loadAddon(fitAddon); }
    } catch(_){}
    term.open(mount);
    fitTerm();
    term.onData(d => termSend({t:'in', d}));
    term.onResize(({cols, rows}) => termSend({t:'resize', cols, rows}));
  } else {                                    // fallback simples (offline)
    buildFallbackTerminal(mount);
    toast('xterm.js indisponível — usando terminal básico');
  }
}
function fitTerm(){
  if (fitAddon){ try { fitAddon.fit(); } catch(_){} }
}
function termCols(){ return term ? term.cols : 80; }
function termRows(){ return term ? term.rows : 24; }
function startTerminal(){
  ensureTerminal();
  fitTerm();
  if (!termStarted && termDc && termDc.readyState === 'open'){
    termStarted = true;
    termSend({t:'start', cols:termCols(), rows:termRows()});
  }
  if (term) term.focus();
  else if (termFallback) termFallback.inp.focus();
}
function writeTerm(data){            // data: string ou Uint8Array
  if (term){ term.write(data); return; }
  if (termFallback){
    const s = (typeof data === 'string') ? data : termDec.decode(data);
    termFallback.out.textContent += s;
    termFallback.out.scrollTop = termFallback.out.scrollHeight;
  }
}
function onTermMessage(e){
  const data = e.data;
  if (typeof data === 'string'){             // controle (JSON) vindo do host
    let m; try { m = JSON.parse(data); } catch(_){ writeTerm(data); return; }
    if (m.t === 'info') toast(m.msg);
    else if (m.t === 'exit'){ writeTerm('\\r\\n\\x1b[90m[sessão encerrada]\\x1b[0m\\r\\n'); termStarted = false; }
    return;
  }
  writeTerm(new Uint8Array(data));           // saída do shell (binário)
}
function buildFallbackTerminal(mount){
  mount.innerHTML = '';
  const out = document.createElement('div'); out.className = 'tout';
  const bar = document.createElement('div'); bar.className = 'tin';
  const inp = document.createElement('input');
  inp.type = 'text'; inp.placeholder = 'comando + Enter  (Ctrl+C interrompe)';
  inp.autocomplete = 'off'; inp.spellcheck = false;
  bar.appendChild(inp); mount.appendChild(out); mount.appendChild(bar);
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();                     // não vaza para a captura global
    if (e.key === 'Enter'){
      termSend({t:'in', d: inp.value + '\\n'}); inp.value = '';
    } else if (e.ctrlKey && (e.key === 'c' || e.key === 'C')){
      termSend({t:'in', d: '\\x03'});
    } else if (e.ctrlKey && (e.key === 'd' || e.key === 'D')){
      termSend({t:'in', d: '\\x04'});
    }
  });
  termFallback = { out, inp };
}

document.getElementById('btnTerm').onclick = () => {
  togglePanel('term');
  if (document.getElementById('term').style.display === 'block'){
    startTerminal();
    setTimeout(fitTerm, 40);
  }
};
document.getElementById('termClear').onclick = () => {
  if (term) term.clear();
  else if (termFallback) termFallback.out.textContent = '';
};
document.getElementById('termRestart').onclick = () => {
  termStarted = true;                        // já existe sessão; pedimos restart
  termSend({t:'restart', cols:termCols(), rows:termRows()});
  toast('Reiniciando shell...');
};
// reajusta o terminal quando o painel ou a janela mudam de tamanho
(function(){
  const panel = document.getElementById('term');
  if (window.ResizeObserver){
    new ResizeObserver(() => { if (panel.style.display === 'block') fitTerm(); }).observe(panel);
  }
  window.addEventListener('resize', () => { if (panel.style.display === 'block') fitTerm(); });
})();

/* ---------------- Barra: áudio ---------------- */
const btnAudio = document.getElementById('btnAudio');
const vol = document.getElementById('vol');
function setAudio(on){
  audioOn = on;
  video.muted = !on;
  if (on){
    video.volume = vol.value / 100;
    video.play().catch(()=>{});             // o clique do usuário libera o autoplay
  }
  send({type:'command', name: on ? 'audio_on' : 'audio_off'});
  btnAudio.classList.toggle('on', on);
  btnAudio.innerHTML = on ? '&#128266; Som ligado' : '&#128264; Ativar som';
  vol.style.display = on ? '' : 'none';
  toast(on ? 'Áudio do host ativado' : 'Áudio do host desligado');
}
btnAudio.onclick = () => setAudio(!audioOn);
vol.oninput = () => { video.volume = vol.value / 100; };

const btnKb = document.getElementById('btnKb');
btnKb.onclick = () => {
  kbCapture = !kbCapture; btnKb.classList.toggle('on', kbCapture);
  toast(kbCapture ? 'Teclado físico capturando' : 'Teclado físico liberado');
};

function togglePanel(id){
  const el = document.getElementById(id);
  el.style.display = (el.style.display === 'block') ? 'none' : 'block';
}
document.getElementById('btnClip').onclick  = () => togglePanel('clip');
document.getElementById('btnVkb').onclick   = () => togglePanel('kbd');
document.getElementById('btnFiles').onclick = () => { togglePanel('files'); if(document.getElementById('files').style.display==='block') loadDir(); };
document.getElementById('btnFs').onclick     = () => { (video.requestFullscreen||video.webkitRequestFullscreen).call(video); };
document.getElementById('btnLock').onclick   = () => { if(confirm('Bloquear a estação do host?')) send({type:'command', name:'lock'}); };

document.getElementById('selMon').onchange = (e) => send({type:'set_monitor', index: parseInt(e.target.value,10)});
document.getElementById('selQ').onchange   = (e) => send({type:'set_scale',   scale: parseInt(e.target.value,10)});

/* ---------------- Clipboard / digitar ---------------- */
document.getElementById('clipSend').onclick = () =>
  send({type:'clipboard_set', text: document.getElementById('clipText').value});
document.getElementById('clipGet').onclick  = () => send({type:'clipboard_get'});
document.getElementById('typeSend').onclick = () =>
  send({type:'type', text: document.getElementById('typeText').value});

/* ---------------- Gerenciador de arquivos ---------------- */
let curPath = '';
async function loadDir(path){
  const url = '/files' + (path ? ('?path=' + encodeURIComponent(path)) : '');
  const data = await (await fetch(url)).json();
  curPath = data.path;
  document.getElementById('fpath').textContent = data.error ? ('ERRO: ' + data.error) : data.path;
  const list = document.getElementById('flist');
  list.innerHTML = '';
  data.parent && (document.getElementById('fUp').dataset.parent = data.parent);
  for (const it of data.entries){
    const div = document.createElement('div');
    div.className = 'fitem' + (it.is_dir ? ' dir' : '');
    const nm = document.createElement('span'); nm.className = 'nm';
    nm.textContent = (it.is_dir ? '\\uD83D\\uDCC1 ' : '\\uD83D\\uDCC4 ') + it.name;
    if (it.is_dir) nm.onclick = () => loadDir(joinPath(curPath, it.name));
    div.appendChild(nm);
    if (!it.is_dir){
      const a = document.createElement('a');
      a.textContent = 'baixar';
      a.href = '/download?path=' + encodeURIComponent(joinPath(curPath, it.name));
      div.appendChild(a);
      const sz = document.createElement('span'); sz.className = 'sz';
      sz.textContent = humanSize(it.size); div.appendChild(sz);
    }
    list.appendChild(div);
  }
}
function joinPath(base, name){
  const sep = base.includes('\\\\') ? '\\\\' : '/';
  return base.replace(/[\\\\/]+$/,'') + sep + name;
}
function humanSize(n){
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n/1024).toFixed(1) + ' KB';
  if (n < 1073741824) return (n/1048576).toFixed(1) + ' MB';
  return (n/1073741824).toFixed(2) + ' GB';
}
document.getElementById('fUp').onclick = (e) => {
  const p = e.currentTarget.dataset.parent; if (p) loadDir(p);
};
document.getElementById('fReload').onclick = () => loadDir(curPath);
document.getElementById('fInput').onchange = async (e) => {
  const file = e.target.files[0]; if (!file) return;
  const fd = new FormData(); fd.append('file', file);
  await fetch('/upload?target=' + encodeURIComponent(curPath), {method:'POST', body:fd});
  e.target.value = ''; loadDir(curPath);
};

/* ---------------- Teclado virtual ---------------- */
const sticky = { shift:false, ctrl:false, alt:false, meta:false };
// formato: [rotulo, jsKey, ehImprimivel, classeLargura]
const KB = [
  [['Esc','Escape',false],['F1','F1',false],['F2','F2',false],['F3','F3',false],
   ['F4','F4',false],['F5','F5',false],['F6','F6',false],['F7','F7',false],
   ['F8','F8',false],['F9','F9',false],['F10','F10',false],['F11','F11',false],['F12','F12',false]],
  [['`','`',true],['1','1',true],['2','2',true],['3','3',true],['4','4',true],
   ['5','5',true],['6','6',true],['7','7',true],['8','8',true],['9','9',true],
   ['0','0',true],['-','-',true],['=','=',true],['Backspace','Backspace',false,'w2']],
  [['Tab','Tab',false,'w15'],['q','q',true],['w','w',true],['e','e',true],['r','r',true],
   ['t','t',true],['y','y',true],['u','u',true],['i','i',true],['o','o',true],['p','p',true],
   ['[','[',true],[']',']',true],['\\\\','\\\\',true]],
  [['Caps','CapsLock',false,'w15'],['a','a',true],['s','s',true],['d','d',true],['f','f',true],
   ['g','g',true],['h','h',true],['j','j',true],['k','k',true],['l','l',true],[';',';',true],
   ["'","'",true],['Enter','Enter',false,'w2']],
  [['Shift','Shift',false,'w2'],['z','z',true],['x','x',true],['c','c',true],['v','v',true],
   ['b','b',true],['n','n',true],['m','m',true],[',',',',true],['.','.',true],['/','/',true],
   ['Shift','Shift',false,'w2']],
  [['Ctrl','Control',false],['Win','Meta',false],['Alt','Alt',false],
   ['Espaço',' ',true,'w6'],['Alt','Alt',false],['Ctrl','Control',false],
   ['Del','Delete',false],['Home','Home',false],['End','End',false]],
  [['PgUp','PageUp',false],['PgDn','PageDown',false],['Ins','Insert',false],
   ['\\u2190','ArrowLeft',false],['\\u2191','ArrowUp',false],
   ['\\u2193','ArrowDown',false],['\\u2192','ArrowRight',false]],
];
const MODS = {'Shift':'shift','Control':'ctrl','Alt':'alt','Meta':'meta'};
function buildKeyboard(){
  const root = document.getElementById('kbd');
  root.innerHTML = '<h3>Teclado virtual</h3>';
  for (const row of KB){
    const r = document.createElement('div'); r.className = 'krow';
    for (const def of row){
      const [label, jsKey, printable, wcls] = def;
      const b = document.createElement('div');
      b.className = 'key' + (wcls ? (' ' + wcls) : '');
      b.textContent = label;
      if (MODS[jsKey]){
        b.classList.add('mod'); b.dataset.mod = MODS[jsKey];
        b.onclick = () => toggleMod(MODS[jsKey], jsKey);
      } else {
        b.onclick = () => pressVirtual(jsKey, printable, label);
      }
      r.appendChild(b);
    }
    root.appendChild(r);
  }
  const hint = document.createElement('div');
  hint.className = 'khint';
  hint.textContent = 'Modificadores (Ctrl/Alt/Shift/Win) ficam ativos ate clicar de novo.';
  root.appendChild(hint);
}
function toggleMod(name, jsKey){
  sticky[name] = !sticky[name];
  send({type: sticky[name] ? 'key_down' : 'key_up', key: jsKey});
  document.querySelectorAll('.key.mod[data-mod="' + name + '"]')
    .forEach(el => el.classList.toggle('active', sticky[name]));
}
function pressVirtual(jsKey, printable, label){
  const anyMod = sticky.shift || sticky.ctrl || sticky.alt || sticky.meta;
  if (anyMod){
    send({type:'key_down', key:jsKey});
    send({type:'key_up',   key:jsKey});
  } else if (printable){
    send({type:'type_char', char: label});
  } else {
    send({type:'key_down', key:jsKey});
    send({type:'key_up',   key:jsKey});
  }
}

/* ---------------- Inicialização ---------------- */
async function init(){
  buildKeyboard();
  try {
    const inf = await (await fetch('/info')).json();
    const sel = document.getElementById('selMon');
    sel.innerHTML = '<option value="0">Todos</option>';
    for (let i = 1; i < inf.monitors; i++){
      sel.innerHTML += '<option value="' + i + '"' + (i===1?' selected':'') + '>Monitor ' + i + '</option>';
    }
    if (!inf.audio){ btnAudio.style.display = 'none'; vol.style.display = 'none'; }
  } catch(_){}
  await start();
}
init();
</script>
</body></html>
"""


# =============================================================================
# Bootstrap
# =============================================================================
def main():
    # popula a geometria inicial do monitor (usada antes do 1º quadro)
    try:
        with mss.mss() as s:
            mons = s.monitors
            idx = state["monitor_index"] if state["monitor_index"] < len(mons) else (1 if len(mons) > 1 else 0)
            m = mons[idx]
            state["monitor"] = {"left": m["left"], "top": m["top"],
                                "width": m["width"], "height": m["height"]}
    except Exception as e:
        print("[aviso] não foi possível ler os monitores:", e)

    if PASSWORD == "admin":
        print("=" * 60)
        print(" ATENÇÃO: usando a senha PADRÃO 'admin'.")
        print(" Defina REMOTE_PASSWORD com uma senha forte antes de usar!")
        print("=" * 60)

    app = web.Application(client_max_size=4 * 1024 ** 3)  # uploads até ~4 GB
    app.router.add_get("/", index)
    app.router.add_post("/login", login)
    app.router.add_get("/info", info)
    app.router.add_post("/offer", offer)
    app.router.add_get("/files", files_list)
    app.router.add_get("/download", download)
    app.router.add_post("/upload", upload)
    app.on_shutdown.append(on_shutdown)

    print(f"Servindo em http://{HOST}:{PORT}  (acesse pelo IP da rede do host)")
    web.run_app(app, host=HOST, port=PORT, print=None)


if __name__ == "__main__":
    main()
