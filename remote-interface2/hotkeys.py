# -*- coding: utf-8 -*-
"""
Parada global por Enter/Espaço, com o foco em qualquer janela.

Há três fontes de teclas, da mais confiável para a menos; start() usa a
primeira que estiver disponível:

  1. Linux — teclado FÍSICO lido direto do kernel (/dev/input/event*).
     Funciona em X11 e em Wayland e nunca confunde as teclas que o próprio
     agente injeta (essas não passam por ali). Exige permissão de leitura:
     estar no grupo `input` (sudo usermod -aG input $USER, e entrar de novo
     na sessão).
  2. Windows — gancho de teclado de baixo nível, pela biblioteca pynput. O
     Windows marca as teclas injetadas por programa, então só as do usuário
     contam.
  3. X11 sem o grupo `input` (e macOS) — escuta global do pynput. Ali não dá
     para distinguir as teclas injetadas, então vale a "janela de guarda" do
     core, como para as teclas que chegam pelas janelas do app.

Em sessão Wayland sem a opção 1 nenhum programa enxerga o teclado das outras
janelas: fica só o caminho das janelas do app (ui.py), que exige o foco em
uma delas. O mesmo vale se o pynput não estiver instalado.
"""

import os
import glob
import time
import struct
import threading

import config

EVENT = struct.Struct("llHHi")       # struct input_event do Linux
EV_KEY = 1
STOP_CODES = (28, 96, 57)            # KEY_ENTER, KEY_KPENTER, KEY_SPACE

ANYWHERE = "em qualquer janela (teclado físico)"


def start(core):
    """Inicia a escuta em segundo plano. Retorna a descrição do modo ativo,
    ou "" se só as janelas do app puderem captar as teclas."""
    if config.IS_LINUX:
        if _start_evdev(core):
            return ANYWHERE
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" \
                or os.environ.get("WAYLAND_DISPLAY"):
            return ""                # o pynput só veria as janelas X11
    return _start_pynput(core)


def _fire(core, physical):
    """Dispara a parada fora da thread que escuta o teclado (matar a árvore de
    processos leva alguns milissegundos e um gancho não pode demorar)."""
    threading.Thread(target=core.user_stop_key, kwargs={"physical": physical},
                     daemon=True).start()


# =============================================================================
# 1. Linux: /dev/input
# =============================================================================
def _start_evdev(core):
    fds = _open_all({})
    if not fds:
        return False
    threading.Thread(target=_evdev_loop, args=(core, fds), daemon=True).start()
    return True


def _open_all(fds):
    """Abre os dispositivos ainda não abertos (teclados podem ser plugados depois)."""
    for path in glob.glob("/dev/input/event*"):
        if path not in fds.values():
            try:
                fds[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = path
            except OSError:
                pass
    return fds


def _evdev_loop(core, fds):
    import select
    last_scan = time.time()
    while not core.quit_requested:
        try:
            ready, _, _ = select.select(list(fds), [], [], 1.0)
        except (OSError, ValueError):
            ready = []
            time.sleep(0.2)
        for fd in ready:
            try:
                data = os.read(fd, EVENT.size * 64)
            except BlockingIOError:
                continue
            except OSError:                       # dispositivo removido
                fds.pop(fd, None)
                try:
                    os.close(fd)
                except OSError:
                    pass
                continue
            for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, etype, code, value = EVENT.unpack_from(data, off)
                if etype == EV_KEY and value == 1 and code in STOP_CODES:
                    core.user_stop_key(physical=True)
        if time.time() - last_scan > 5:
            last_scan = time.time()
            _open_all(fds)


# =============================================================================
# 2 e 3. pynput (Windows, X11, macOS)
# =============================================================================
def _start_pynput(core):
    try:
        from pynput import keyboard
    except Exception:                # não instalado, ou sem acesso ao display
        return ""
    try:
        if config.IS_WINDOWS:
            listener = keyboard.Listener(win32_event_filter=_windows_filter(core))
            label = ANYWHERE
        else:
            def on_press(key, injected=False):
                if injected:
                    return
                if key in (keyboard.Key.enter, keyboard.Key.space) \
                        or getattr(key, "vk", None) == 0xFF8D:      # Enter do teclado numérico
                    _fire(core, False)
            listener = keyboard.Listener(on_press=on_press)
            label = "em qualquer janela"
        listener.daemon = True
        listener.start()
        time.sleep(0.3)              # a escuta morre logo se o sistema a recusar
        return label if listener.is_alive() else ""
    except Exception:
        return ""


def _windows_filter(core):
    """Filtro do gancho de teclado do Windows (recebe a mensagem e o
    KBDLLHOOKSTRUCT). Só olha; nunca retém a tecla."""
    down = set()                     # teclas físicas pressionadas (ignora a repetição)

    def event_filter(msg, data):
        try:
            if data.flags & 0x10:                        # LLKHF_INJECTED: veio de programa
                return False
            vk = data.vkCode
            if msg in (0x0100, 0x0104):                  # WM_KEYDOWN / WM_SYSKEYDOWN
                if vk in (0x0D, 0x20) and vk not in down:    # VK_RETURN / VK_SPACE
                    _fire(core, True)
                down.add(vk)
            elif msg in (0x0101, 0x0105):                # WM_KEYUP / WM_SYSKEYUP
                down.discard(vk)
        except Exception:
            pass
        return False                 # nada a repassar aos callbacks do pynput

    return event_filter
