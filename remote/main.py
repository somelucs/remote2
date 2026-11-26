#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=====================================================================
 Controle Remoto via Navegador  -  versão WebRTC (UDP) + aiohttp
=====================================================================

Ponto de entrada. Rode:   python main.py

Módulos (todos neste diretório, importados via `from modulo import *`):
  config.py         dependências, configuração e estado global
  cursor.py         desenho do cursor do host sobre os quadros
  media.py          tracks de vídeo/áudio e screenshot PNG do agente
  input_control.py  mouse/teclado (pyautogui) e mensagens de controle
  terminal.py       shell PTY no DataChannel "terminal"
  auth.py           login por senha (cookie de sessão)
  pages.py          HTML das páginas (login e app)
  routes.py         rotas HTTP (páginas, WebRTC, arquivos)
  agent.py          agente Claude Code (subprocess) + rotas /agent/*
  agent_cli.py      ferramenta que o Claude chama para ver/agir na tela
                    (não é importada: é executada pelo próprio claude)

Novidades em relação ao remote0.py (backup nesta pasta):
  - Botão "Cursor": desenha o ponteiro do host no vídeo (liga/desliga).
  - Botão "Claude": envia uma tarefa ao Claude Code, que opera o
    computador pela própria tela do site até concluir (ou desistir).
---------------------------------------------------------------------
INSTALAÇÃO
---------------------------------------------------------------------
    pip install aiohttp aiortc av numpy mss pyautogui soundcard pyperclip pillow

(Opcional, no Windows, para o TERMINAL com suporte total a programas
 interativos:  pip install pywinpty)

(No Windows o áudio loopback funciona via WASAPI. No Linux via PulseAudio
 monitor. No macOS o "soundcard" não captura loopback sem BlackHole.)

---------------------------------------------------------------------
COMO RODAR
---------------------------------------------------------------------
    set REMOTE_PASSWORD=suaSenhaForte        (Windows)
    export REMOTE_PASSWORD=suaSenhaForte     (Linux/macOS)
    python main.py

Depois acesse de outro dispositivo:  http://IP_DO_HOST:5000   (ou REMOTE_PORT)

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

from config import *
from routes import *
from agent import *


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
    register_agent_routes(app)
    app.on_shutdown.append(stop_agent_on_shutdown)
    app.on_shutdown.append(on_shutdown)

    print(f"Servindo em http://{HOST}:{PORT}  (acesse pelo IP da rede do host)")
    web.run_app(app, host=HOST, port=PORT, print=None)


if __name__ == "__main__":
    main()
