#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=====================================================================
 Remote Interface 2 — um agente de IA opera este computador a seu pedido
=====================================================================

Ponto de entrada. Rode:   python main.py      (Windows e Linux)

Aparecem duas janelas, sempre visíveis por cima de tudo:
  - embaixo, o campo onde você digita o pedido — e onde escolhe QUAL agente
    vai cumpri-lo: Claude Code ou Devin;
  - no canto superior direito, o painel "Controle" (status, o que o agente
    está executando/lendo e os parâmetros).
O agente cumpre o pedido combinando comandos de terminal com a leitura e o
controle da tela (screenshots, mouse e teclado). Enter ou Espaço durante a
execução interrompem na hora. O site local (endereço impresso ao iniciar)
tem os mesmos parâmetros e a aba onde o agente escreve observações,
resultados e insights.

Módulos:
  config.py          plataforma, caminhos, rede e o esquema dos parâmetros
  core.py            estado compartilhado (parâmetros, eventos, notas, histórico)
  agent.py           execução de um pedido: subprocess do agente, rodadas, parada
  agents/            um módulo por agente: claude.py (Claude Code) e devin.py (Devin)
  agent_cli.py       ferramenta que o agente chama (tela, notas, done/fail)
  launcher.py        atalho `ritool` para o agent_cli.py (sh e .cmd)
  procutil.py        iniciar/matar a árvore de processos (Windows e Linux)
  backend.py         screenshots e mouse/teclado (mss + pyautogui)
  wayland.py         exceção do Linux: GNOME/Wayland via Mutter (+ wayland_helper.py)
  hotkeys.py         parada global por Enter/Espaço
  server.py          site + API da ferramenta do agente (aiohttp)
  ui.py              as duas janelas nativas (Tk)
  web/index.html     o site

Instalação:  pip install -r requirements.txt
             + pelo menos um dos agentes instalado e autenticado:
               Claude Code (`claude`) e/ou Devin CLI (`devin`).

!!! O agente roda SEM pedir permissão a cada passo e com acesso total à sua
    conta neste computador. Peça apenas o que você mesmo faria, acompanhe
    pelo painel e use Enter/Espaço (ou Parar) se algo sair do esperado.
=====================================================================
"""

import os
import sys
import signal

REQUIRED = [("aiohttp", "aiohttp"), ("numpy", "numpy"), ("PIL", "pillow")]


def _platform_setup():
    """Ajustes que precisam vir antes de qualquer janela ou captura de tela."""
    for stream in (sys.stdout, sys.stderr):           # acentos em qualquer console
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    if os.name == "nt":
        # Declara o processo ciente do DPI. Sem isso o Windows "mente" as
        # coordenadas em telas com escala (125 %, 150 %...) e o Tk, a captura
        # (mss) e o mouse (pyautogui) deixariam de falar os mesmos pixels.
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)      # por monitor
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _check_dependencies():
    """Confere o que é indispensável e explica como instalar o que faltar."""
    missing = []
    for module, package in REQUIRED:
        try:
            __import__(module)
        except Exception:
            missing.append(package)
    if missing:
        print("Faltam bibliotecas: %s\nInstale com:  %s -m pip install -r requirements.txt"
              % (", ".join(missing), sys.executable or "python"))
        return False
    try:
        __import__("tkinter")
    except Exception:
        print("Falta o Tk (tkinter), usado nas janelas do app.\n"
              "  Ubuntu:  sudo apt install python3-tk\n"
              "  Windows: reinstale o Python marcando \"tcl/tk and IDLE\".")
        return False
    return True


def main():
    _platform_setup()
    if not _check_dependencies():
        return 1

    import agents
    import hotkeys
    import launcher
    from core import Core
    from backend import Backend
    from server import Server

    core = Core()
    launcher.ensure()
    core.backend = Backend()
    if core.backend.kind == "wayland":
        print("[tela] captura e entrada via Mutter/PipeWire (Wayland)")
    if core.backend.problem:
        print("[aviso]", core.backend.problem)

    url = Server(core).start()
    print("Site: %s" % url, flush=True)

    core.stop_backend = hotkeys.start(core) or \
        "com o foco no campo de pedido ou no Controle"

    for info in agents.listing():
        print("[agente] %s: %s" % (info["label"],
                                   info["path"] if info["available"] else "não encontrado"))
    chosen = core.provider()
    if chosen.available():
        core.log("info", "Pronto. Digite um pedido no campo abaixo (agente: %s)."
                 % chosen.label)
    else:
        others = [p for p in agents.PROVIDERS.values() if p.available()]
        core.log("error", "O agente escolhido não está instalado: %s."
                 % chosen.missing_message())
        if others:
            core.log("info", "Disponível neste computador: %s — troque o agente no "
                             "seletor do campo de pedido." % ", ".join(p.label for p in others))
    if core.backend.problem:
        core.log("warn", core.backend.problem)
    core.log("info", "Site: %s" % url)

    try:
        from ui import App                  # só aqui: importar o Tk exige um display
        app = App(core)
    except Exception as e:
        print("Não foi possível abrir as janelas do app: %s" % e)
        core.backend.close()
        return 1

    def _quit(*_):
        core.quit_requested = True
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):       # SIGBREAK só existe no Windows
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), _quit)
            except (OSError, ValueError):
                pass
    try:
        app.run()
    finally:
        core.quit_requested = True
        core.stop("botão")
        core.wait_idle(3)                   # deixa a execução desfazer o que criou
        core.backend.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
