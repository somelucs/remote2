# -*- coding: utf-8 -*-
"""
Configuração, dependências e estado global compartilhado entre os módulos.

Todos os outros módulos fazem `from config import *`, então tudo o que for
público aqui (dependências, flags e o dicionário `state`) fica disponível
para eles.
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
    import mss.tools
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

try:
    from PIL import Image
    PIL_OK = True
except Exception:
    PIL_OK = False


# =============================================================================
# Configuração / estado global
# =============================================================================
PASSWORD = os.environ.get("REMOTE_PASSWORD", "admin")
HOST     = "100.70.220.29"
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
    "show_cursor": False, # desenha o cursor do host no vídeo (ativável no site)
    "agent_busy": False,  # agente Claude no controle -> entrada do site pausada
    "agent_shot": None,   # (w, h) do último screenshot entregue ao agente
}

# Constantes de áudio
SAMPLE_RATE = 48000
AUDIO_CH = 2
FRAME_SAMPLES = 960       # 20 ms @ 48 kHz

# Agente Claude Code
CLAUDE_BIN      = os.environ.get("REMOTE_CLAUDE_BIN", "claude")
AGENT_MODEL     = os.environ.get("REMOTE_AGENT_MODEL", "")    # vazio = padrão do claude
AGENT_ROUNDS    = int(os.environ.get("REMOTE_AGENT_ROUNDS", "4"))
AGENT_SHOT_MAXW = 1280    # largura máxima do screenshot enviado ao agente
