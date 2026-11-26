#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ferramenta de linha de comando usada pelo agente Claude Code.

NÃO é chamada pelo main.py: o agent.py libera para o `claude` apenas o
comando `python3 agent_cli.py ...`, e é por ele que o Claude vê a tela e
envia mouse/teclado — pelas mesmas rotas do servidor que o site usa.

Usa só a biblioteca padrão. URL, token e pasta de trabalho chegam pelas
variáveis REMOTE_AGENT_URL / REMOTE_AGENT_TOKEN / REMOTE_AGENT_DIR (ou pelo
arquivo .agent.json na pasta atual).
"""

import os
import sys
import json
import time
import urllib.request
import urllib.error

USAGE = """uso:
  agent_cli.py screenshot
  agent_cli.py click X Y [left|right|middle]
  agent_cli.py double X Y
  agent_cli.py move X Y
  agent_cli.py drag X1 Y1 X2 Y2
  agent_cli.py scroll X Y N          (N>0 sobe, N<0 desce)
  agent_cli.py type "texto"
  agent_cli.py key TECLA
  agent_cli.py hotkey TECLA TECLA...
  agent_cli.py wait SEGUNDOS
  agent_cli.py done "resumo"
  agent_cli.py fail "motivo"
"""

SETTLE = 0.6    # espera após cada ação antes do screenshot automático


def load_cfg():
    url = os.environ.get("REMOTE_AGENT_URL")
    tok = os.environ.get("REMOTE_AGENT_TOKEN")
    wdir = os.environ.get("REMOTE_AGENT_DIR")
    if not (url and tok):
        try:
            with open(os.path.join(os.getcwd(), ".agent.json")) as f:
                c = json.load(f)
            url, tok, wdir = c["url"], c["token"], c.get("dir")
        except Exception:
            die("configuração do agente não encontrada (rode pelo site).")
    return url.rstrip("/"), tok, (wdir or os.getcwd())


def die(msg):
    print("ERRO: " + msg)
    sys.exit(1)


def request(cfg, method, path, payload=None):
    url, tok, _ = cfg
    body = None
    headers = {"X-Agent-Token": tok}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read(), r.headers
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error", detail)
        except Exception:
            pass
        die("%s %s -> %s %s" % (method, path, e.code, detail))
    except urllib.error.URLError as e:
        die("servidor inacessível: %s" % e.reason)


def screenshot(cfg):
    png, headers = request(cfg, "GET", "/agent/api/screenshot")
    path = os.path.join(cfg[2], "shot_%d.png" % int(time.time() * 1000))
    with open(path, "wb") as f:
        f.write(png)
    w, h = headers.get("X-Shot-Width"), headers.get("X-Shot-Height")
    print("screenshot: %s (%sx%s) — abra com Read para ver a tela" % (path, w, h))


def action(cfg, payload):
    request(cfg, "POST", "/agent/api/action", payload)
    print("ok: %s" % payload.get("type"))
    time.sleep(SETTLE)
    screenshot(cfg)


def num(v):
    try:
        return float(v)
    except ValueError:
        die("coordenada inválida: %r" % v)


def main(argv):
    if not argv:
        print(USAGE)
        sys.exit(1)
    cmd, args = argv[0].lower(), argv[1:]
    cfg = load_cfg()

    def need(n):
        if len(args) < n:
            die("faltam argumentos para '%s'\n%s" % (cmd, USAGE))

    if cmd == "screenshot":
        screenshot(cfg)
    elif cmd == "click":
        need(2)
        btn = args[2] if len(args) > 2 else "left"
        action(cfg, {"type": "click", "x": num(args[0]), "y": num(args[1]), "button": btn})
    elif cmd == "double":
        need(2)
        action(cfg, {"type": "click", "x": num(args[0]), "y": num(args[1]), "clicks": 2})
    elif cmd == "move":
        need(2)
        action(cfg, {"type": "mouse_move", "x": num(args[0]), "y": num(args[1])})
    elif cmd == "drag":
        need(4)
        action(cfg, {"type": "drag", "x": num(args[0]), "y": num(args[1]),
                     "x2": num(args[2]), "y2": num(args[3])})
    elif cmd == "scroll":
        need(3)
        action(cfg, {"type": "scroll", "x": num(args[0]), "y": num(args[1]),
                     "dy": int(num(args[2]))})
    elif cmd == "type":
        need(1)
        action(cfg, {"type": "type", "text": " ".join(args)})
    elif cmd == "key":
        need(1)
        action(cfg, {"type": "hotkey", "keys": [args[0]]})
    elif cmd == "hotkey":
        need(1)
        keys = [k for a in args for k in a.replace("+", " ").split()]
        action(cfg, {"type": "hotkey", "keys": keys})
    elif cmd == "wait":
        secs = min(30.0, max(0.0, num(args[0]) if args else 1.0))
        time.sleep(secs)
        screenshot(cfg)
    elif cmd in ("done", "fail"):
        summary = " ".join(args)
        request(cfg, "POST", "/agent/api/finish",
                {"status": "done" if cmd == "done" else "fail", "summary": summary})
        print("registrado: %s. Responda com um resumo curto e pare." % cmd)
    else:
        die("comando desconhecido '%s'\n%s" % (cmd, USAGE))


if __name__ == "__main__":
    main(sys.argv[1:])
