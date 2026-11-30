#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ferramenta de linha de comando usada pelo agente (Claude Code ou Devin) para
ver a tela, agir com mouse/teclado e registrar observações no site.

NÃO é importada pelo app: o agente a chama pelo shell dele, normalmente pelo
atalho `ritool` (ver launcher.py), e ela fala com o servidor local
(server.py) usando o token da execução atual. Usa só a biblioteca padrão e
funciona igual no Windows e no Linux.

URL e token chegam pelas variáveis RI_AGENT_URL / RI_AGENT_TOKEN ou, se o
shell do agente não as herdar, pelo arquivo runtime.json (RI_AGENT_RUNTIME).
"""

import os
import sys
import json
import time
import locale
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))

USAGE = """uso:
  ritool screenshot
  ritool click X Y [left|right|middle]
  ritool double X Y
  ritool move X Y
  ritool drag X1 Y1 X2 Y2
  ritool scroll X Y N          (N>0 sobe, N<0 desce)
  ritool type "texto"
  ritool key TECLA
  ritool hotkey TECLA TECLA...
  ritool wait SEGUNDOS
  ritool note [observacao|resultado|insight] "Título" "texto"
  ritool done "resumo"
  ritool fail "motivo"
em type, note, done e fail o texto também pode vir de:
  -               o stdin (ex.: heredoc do bash)
  --file CAMINHO  um arquivo UTF-8
"""

NOTE_KINDS = ("observacao", "resultado", "insight")

# o servidor é local: nunca passar por um proxy configurado no sistema
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def die(msg):
    print("ERRO: " + msg)
    sys.exit(1)


def _utf8_output():
    """Saída sempre em UTF-8 (no Windows o padrão para pipes é a página ANSI)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def load_cfg(fatal=True):
    url = os.environ.get("RI_AGENT_URL")
    tok = os.environ.get("RI_AGENT_TOKEN")
    shots = os.environ.get("RI_AGENT_SHOTS")
    if not (url and tok):
        for path in (os.environ.get("RI_AGENT_RUNTIME"),
                     os.path.join(os.environ.get("RI_DATA_DIR") or os.path.join(HERE, "data"),
                                  "runtime.json")):
            if not path:
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    c = json.load(f)
                url, tok, shots = c["url"], c["token"], c.get("shots") or shots
                break
            except Exception:
                url = tok = None
    if not (url and tok):
        if fatal:
            die("configuração do agente não encontrada (não há pedido em execução; "
                "inicie pelo main.py).")
        return None
    return url.rstrip("/"), tok, (shots or os.getcwd())


def request(cfg, method, path, payload=None, timeout=120):
    url, tok, _ = cfg
    body = None
    headers = {"X-Agent-Token": tok}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url + path, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return r.read(), r.headers
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error", detail)
        except Exception:
            pass
        die("%s (%s)" % (detail, e.code))
    except urllib.error.URLError as e:
        die("servidor inacessível: %s" % e.reason)
    except OSError as e:
        die("servidor inacessível: %s" % e)


# ------------------------------------------------------------------- textos
def _decode(raw):
    """Bytes de um arquivo/stdin -> texto, sem a quebra de linha final."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):           # UTF-16 (PowerShell antigo)
        text = raw.decode("utf-16", "replace")
    else:
        text = None
        for enc in ("utf-8-sig", locale.getpreferredencoding(False) or "utf-8"):
            try:
                text = raw.decode(enc)
                break
            except (UnicodeDecodeError, LookupError):
                pass
        if text is None:
            text = raw.decode("latin-1")
    text = text.replace("\r\n", "\n")
    return text[:-1] if text.endswith("\n") else text


def text_from(args):
    """Texto de um comando: os argumentos, o stdin (`-`) ou um arquivo (`--file`)."""
    if args and args[0] in ("--file", "-f"):
        if len(args) < 2:
            die("--file exige o caminho do arquivo")
        try:
            with open(args[1], "rb") as f:
                return _decode(f.read())
        except OSError as e:
            die("não foi possível ler %s: %s" % (args[1], e))
    if args == ["-"]:
        return _decode(sys.stdin.buffer.read())
    return " ".join(args)


# --------------------------------------------------------------------- tela
def screenshot(cfg, query=""):
    png, headers = request(cfg, "GET", "/agent/api/screenshot" + query)
    path = os.path.join(cfg[2], "shot_%d.png" % int(time.time() * 1000))
    with open(path, "wb") as f:
        f.write(png)
    print("screenshot: %s (%sx%s) - abra este PNG com a sua ferramenta de leitura "
          "para ver a tela" % (path, headers.get("X-Shot-Width"), headers.get("X-Shot-Height")))
    try:
        rects = json.loads(headers.get("X-Overlays") or "[]")
    except ValueError:
        rects = []
    if rects:
        print("janelas do assistente (ignore; não clique nelas): "
              + "  ".join("x %d-%d, y %d-%d" % (r[0], r[2], r[1], r[3]) for r in rects))


def action(cfg, payload):
    body, _ = request(cfg, "POST", "/agent/api/action", payload)
    try:
        settle = float(json.loads(body).get("settle", 0.6))
    except Exception:
        settle = 0.6
    print("ok: %s" % payload.get("type"))
    time.sleep(settle)
    screenshot(cfg, "?auto=1")


def num(v):
    try:
        return float(v)
    except ValueError:
        die("número inválido: %r" % v)


def hook(args):
    """Chamado pelos hooks do Devin: repassa o evento ao app. Nunca falha nem
    escreve nada (a saída de um hook é interpretada pelo agente)."""
    try:
        raw = sys.stdin.buffer.read()
        payload = json.loads(raw.decode("utf-8", "replace") or "{}")
        cfg = load_cfg(fatal=False)
        if cfg and isinstance(payload, dict):
            event = args[0] if args else str(payload.get("hook_event_name") or "")
            body = json.dumps({"event": event, "payload": payload}).encode("utf-8")
            req = urllib.request.Request(
                cfg[0] + "/agent/api/hook", data=body, method="POST",
                headers={"X-Agent-Token": cfg[1], "Content-Type": "application/json"})
            _OPENER.open(req, timeout=3).close()
    except BaseException:
        pass
    sys.exit(0)


def main(argv):
    _utf8_output()
    if not argv:
        print(USAGE)
        sys.exit(1)
    cmd, args = argv[0].lower(), argv[1:]
    if cmd == "hook":
        hook(args)
    if cmd in ("-h", "--help", "help"):
        print(USAGE)
        return
    cfg = load_cfg()

    def need(n):
        if len(args) < n:
            die("faltam argumentos para '%s'\n%s" % (cmd, USAGE))

    if cmd == "screenshot":
        screenshot(cfg)
    elif cmd == "click":
        need(2)
        action(cfg, {"type": "click", "x": num(args[0]), "y": num(args[1]),
                     "button": args[2] if len(args) > 2 else "left"})
    elif cmd == "double":
        need(2)
        action(cfg, {"type": "click", "x": num(args[0]), "y": num(args[1]), "clicks": 2})
    elif cmd == "move":
        need(2)
        action(cfg, {"type": "move", "x": num(args[0]), "y": num(args[1])})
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
        action(cfg, {"type": "type", "text": text_from(args)})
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
        screenshot(cfg, "?wait=%g" % secs)
    elif cmd == "note":
        kind = "observacao"
        if args and args[0].lower() in NOTE_KINDS:
            kind, args = args[0].lower(), args[1:]
        need(1)
        if args[0] in ("--file", "-f") or args == ["-"]:
            title, text = "", text_from(args)        # só o texto, sem título
        elif len(args) > 1:
            title, text = args[0], text_from(args[1:])
        else:
            title, text = "", args[0]                # só um argumento: é o texto
        if not text.strip():
            title, text = "", title
        request(cfg, "POST", "/agent/api/note",
                {"kind": kind, "title": title, "text": text})
        print("anotado no site (%s)." % kind)
    elif cmd in ("done", "fail"):
        request(cfg, "POST", "/agent/api/finish",
                {"status": "done" if cmd == "done" else "fail",
                 "summary": text_from(args)})
        print("registrado: %s. Responda com um resumo curto e pare." % cmd)
    else:
        die("comando desconhecido '%s'\n%s" % (cmd, USAGE))


if __name__ == "__main__":
    main(sys.argv[1:])
