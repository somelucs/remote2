# -*- coding: utf-8 -*-
"""
Servidor HTTP local (aiohttp, em thread própria). Duas APIs no mesmo endereço:

  /            site: observações do agente, atividade, tela, histórico e os
  /api/*       mesmos parâmetros do app (inclusive a escolha do agente)
  /agent/api/* ferramenta do agente (agent_cli.py / ritool), autenticada pelo
               token da execução em andamento

O site aceita pedidos que viram comandos no computador, então é protegido
contra outras páginas abertas no navegador: toda chamada /api/* exige um
token que só a própria página recebe, e o cabeçalho Host é conferido (o que
barra DNS rebinding). Fora do loopback, exige também senha (RI_PASSWORD).
"""

import os
import json
import asyncio
import secrets
import threading

from aiohttp import web

import agents
import config
from agents.base import short
from backend import ActionError

LOOPBACK = ("127.0.0.1", "localhost", "::1")

LOGIN_HTML = """<!DOCTYPE html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Remote Interface</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1220;
color:#dbe8ff;font-family:system-ui,sans-serif}form{width:min(340px,90vw);background:#111a2e;
border:1px solid #22304d;border-radius:14px;padding:26px}h1{font-size:17px;margin:0 0 16px}
input,button{width:100%;box-sizing:border-box;padding:11px 13px;border-radius:9px;font-size:15px}
input{background:#0b1220;color:inherit;border:1px solid #22304d}button{margin-top:14px;border:0;
background:#22d3ee;color:#03121f;font-weight:700;cursor:pointer}p{color:#f87171;font-size:13px}
</style></head><body><form method="POST" action="/login"><h1>Remote Interface</h1>
<input name="password" type="password" placeholder="Senha" autofocus>
<button>Entrar</button><!--ERR--></form></body></html>"""


def _num(v):
    try:
        return "%g" % float(v)
    except (TypeError, ValueError):
        return "?"


def action_label(data):
    """Texto de atividade de uma ação de tela, no formato do próprio ritool."""
    t = data.get("type")
    if t in ("move", "click", "drag", "scroll"):
        verb = t
        if t == "click":
            try:
                verb = "double" if int(data.get("clicks", 1)) == 2 else "click"
            except (TypeError, ValueError):
                pass
        parts = [verb, _num(data.get("x")), _num(data.get("y"))]
        if t == "drag":
            parts += [_num(data.get("x2")), _num(data.get("y2"))]
        elif t == "scroll":
            parts.append(_num(data.get("dy")))
        elif data.get("button", "left") != "left":
            parts.append(str(data.get("button")))
        return "Tela(%s)" % " ".join(parts)
    if t == "type":
        return "Tela(type %s)" % short(data.get("text", ""), 120)
    if t == "hotkey":
        keys = [str(k) for k in data.get("keys") or []]
        return "Tela(%s %s)" % ("key" if len(keys) == 1 else "hotkey", " ".join(keys))
    return "Tela(%s)" % t


class Server:
    def __init__(self, core):
        self.core = core
        self.page_token = secrets.token_urlsafe(24)   # só a página servida conhece
        self.sessions = set()                          # cookies de login válidos
        self.host = config.HOST
        self.port = config.PORT
        self.loop = None
        self._ready = threading.Event()
        self._error = None
        if self.host not in LOOPBACK and not config.PASSWORD:
            print("[aviso] RI_HOST=%s exige RI_PASSWORD; servindo só em 127.0.0.1."
                  % self.host)
            self.host = "127.0.0.1"

    # ------------------------------------------------------------ inicialização
    def start(self):
        """Sobe o servidor em outra thread e retorna a URL do site."""
        threading.Thread(target=self._thread, daemon=True).start()
        self._ready.wait(15)
        if self._error:
            raise RuntimeError("não foi possível iniciar o site: %s" % self._error)
        shown = {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "::1"}.get(self.host, self.host)
        if ":" in shown:                               # IPv6 literal
            shown = "[%s]" % shown
        self.core.web_url = "http://%s:%d" % (shown, self.port)
        self.core.agent_url = self.core.web_url
        return self.core.web_url

    def _thread(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._serve())
        except Exception as e:
            self._error = e
            self._ready.set()
            return
        self._ready.set()
        self.loop.run_forever()

    async def _serve(self):
        app = web.Application(middlewares=[self._guard], client_max_size=2 * 1024 ** 2)
        r = app.router
        r.add_get("/", self.page)
        r.add_post("/login", self.login)
        r.add_get("/api/state", self.api_state)
        r.add_post("/api/settings", self.api_settings)
        r.add_post("/api/run", self.api_run)
        r.add_post("/api/stop", self.api_stop)
        r.add_post("/api/notes/delete", self.api_notes_delete)
        r.add_post("/api/history/clear", self.api_history_clear)
        r.add_get("/api/shot", self.api_shot)
        r.add_get("/agent/api/screenshot", self.agent_screenshot)
        r.add_post("/agent/api/action", self.agent_action)
        r.add_post("/agent/api/note", self.agent_note)
        r.add_post("/agent/api/finish", self.agent_finish)
        r.add_post("/agent/api/hook", self.agent_hook)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        last = None
        for port in range(config.PORT, config.PORT + 20):   # porta ocupada -> próxima
            try:
                await web.TCPSite(runner, self.host, port).start()
                self.port = port
                return
            except OSError as e:
                last = e
        raise last

    # ----------------------------------------------------------------- proteção
    @web.middleware
    async def _guard(self, request, handler):
        path = request.path
        if path.startswith("/agent/api/"):
            return await handler(request)             # token da execução, conferido lá
        host = (request.host or "").rsplit(":", 1)[0].strip("[]")
        if self.host not in ("0.0.0.0", "::", "") and host not in LOOPBACK + (self.host,):
            raise web.HTTPForbidden(text="host não permitido")
        if path.startswith("/api/"):
            if config.PASSWORD and request.cookies.get("ri_session") not in self.sessions:
                raise web.HTTPUnauthorized(text="login necessário")
            tok = request.headers.get("X-RI-Token") or request.query.get("k", "")
            if not secrets.compare_digest(tok.encode(), self.page_token.encode()):
                raise web.HTTPForbidden(text="token inválido — recarregue a página")
        return await handler(request)

    @staticmethod
    async def _json(request):
        """Corpo JSON como dict (400 se não for)."""
        try:
            data = await request.json()
        except Exception:
            data = None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text=json.dumps({"error": "envie um objeto JSON"}),
                                     content_type="application/json")
        return data

    # --------------------------------------------------------------------- site
    async def page(self, request):
        if config.PASSWORD and request.cookies.get("ri_session") not in self.sessions:
            return web.Response(text=LOGIN_HTML, content_type="text/html")
        with open(os.path.join(config.WEB_DIR, "index.html"), encoding="utf-8") as f:
            html = f.read().replace("__RI_TOKEN__", self.page_token)
        return web.Response(text=html, content_type="text/html",
                            headers={"Cache-Control": "no-store"})

    async def login(self, request):
        data = await request.post()
        if config.PASSWORD and secrets.compare_digest(
                str(data.get("password", "")).encode(), config.PASSWORD.encode()):
            tok = secrets.token_urlsafe(24)
            self.sessions.add(tok)
            resp = web.HTTPFound("/")
            resp.set_cookie("ri_session", tok, httponly=True, samesite="Strict")
            return resp
        return web.Response(text=LOGIN_HTML.replace(
            "<!--ERR-->", "<p>Senha incorreta.</p>"), content_type="text/html", status=401)

    async def api_state(self, request):
        """Estado para o site. Blocos grandes só vão quando a revisão mudou."""
        core, q = self.core, request.query

        def rev(name):
            try:
                return int(q.get(name, "-1"))
            except ValueError:
                return -1

        events, nxt = core.events_since(max(0, rev("since")))
        out = {"status": core.status(), "events": events, "next": nxt,
               "settings_rev": core.settings_rev, "notes_rev": core.notes_rev,
               "history_rev": core.history_rev, "shot_rev": core.shot_rev}
        with core.lock:
            if rev("settings_rev") != core.settings_rev:
                out["settings"] = dict(core.settings)
            if rev("notes_rev") != core.notes_rev:
                out["notes"] = list(core.notes)
            if rev("history_rev") != core.history_rev:
                out["history"] = list(core.history)
        if rev("settings_rev") < 0:                   # primeira carga
            b = core.backend
            out["schema"] = config.SETTINGS
            out["info"] = {
                "os": config.OS_NAME,
                "backend": b.describe() if b else "indisponível",
                "problem": b.problem if b else "", "stop": core.stop_backend,
                "monitors": max(0, len(b.monitors()) - 1) if b else 0,
                "data_dir": config.DATA_DIR,
                "agents": agents.listing()}
        return web.json_response(out)

    async def api_settings(self, request):
        try:
            clean = self.core.update_settings(await self._json(request))
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        return web.json_response({"ok": True, "settings": clean})

    async def api_run(self, request):
        data = await self._json(request)
        ok, err = self.core.start(str(data.get("prompt") or ""))
        return web.json_response({"ok": ok, "error": err}, status=200 if ok else 409)

    async def api_stop(self, request):
        return web.json_response({"ok": self.core.stop("web")})

    async def api_notes_delete(self, request):
        data = await self._json(request)
        if data.get("all"):
            self.core.delete_notes()
        elif data.get("id"):
            self.core.delete_notes(str(data["id"]))
        return web.json_response({"ok": True})

    async def api_history_clear(self, request):
        self.core.clear_history()
        return web.json_response({"ok": True})

    async def api_shot(self, request):
        png = self.core.last_shot
        if not png:
            raise web.HTTPNotFound()
        return web.Response(body=png, content_type="image/png",
                            headers={"Cache-Control": "no-store"})

    # ------------------------------------------------- ferramenta do agente
    def _agent(self, request, screen=False):
        """Execução dona do token. Recusa após Parar e, no modo terminal, a tela."""
        run = self.core.run
        tok = request.headers.get("X-Agent-Token", "")
        if not run or not run.running or not secrets.compare_digest(
                tok.encode(), run.token.encode()):
            raise web.HTTPForbidden(text=json.dumps({"error": "agente não autorizado"}))
        if run.stop_requested:
            raise web.HTTPForbidden(text=json.dumps({"error": "execução interrompida"}))
        if screen and run.mode == "terminal":
            raise web.HTTPForbidden(text=json.dumps(
                {"error": "modo SÓ TERMINAL: comandos de tela estão bloqueados"}))
        return run

    @staticmethod
    def _used(run, label):
        """Uma chamada da ferramenta chegou: é sinal de trabalho do agente. Se
        ele não descreve as próprias ferramentas no stdout (Devin em modo -p),
        a chamada vira aqui a linha de atividade do painel."""
        run.round_progress += 1
        run.session_started = True
        if label and not run.provider.tool_events:
            run.log("tool", label)
            run.set_activity(label)

    async def agent_screenshot(self, request):
        run = self._agent(request, screen=True)
        core, q = self.core, request.query
        if q.get("auto"):                      # o screenshot automático após uma ação
            self._used(run, "")
        else:
            self._used(run, "Tela(wait %s)" % q["wait"] if q.get("wait")
                       else "Tela(screenshot)")
        loop = asyncio.get_running_loop()
        try:
            png, w, h, mon = await loop.run_in_executor(
                None, core.backend.grab_png, core.get("monitor"),
                core.get("shot_max_width"), run.provider.shot_max_side)
        except ActionError as e:
            return web.json_response({"error": str(e)}, status=503)
        core.last_shot, core.shot_size, core.shot_monitor = png, (w, h), mon
        core.shot_rev += 1

        # onde ficam as janelas do app, em pixels do screenshot
        rects = []
        kx, ky = w / mon["width"], h / mon["height"]
        for (x1, y1, x2, y2) in list(core.overlays):
            x1, x2 = (x1 - mon["left"]) * kx, (x2 - mon["left"]) * kx
            y1, y2 = (y1 - mon["top"]) * ky, (y2 - mon["top"]) * ky
            if x2 > 0 and y2 > 0 and x1 < w and y1 < h:
                rects.append([max(0, int(x1)), max(0, int(y1)),
                              min(w, int(x2) + 1), min(h, int(y2) + 1)])
        return web.Response(body=png, content_type="image/png", headers={
            "X-Shot-Width": str(w), "X-Shot-Height": str(h),
            "X-Overlays": json.dumps(rects)})

    async def agent_action(self, request):
        run = self._agent(request, screen=True)
        core = self.core
        data = await self._json(request)
        self._used(run, action_label(data))
        if not core.shot_size:
            return web.json_response(
                {"error": "tire um screenshot antes da primeira ação"}, status=400)
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(
                None, lambda: core.backend.act(
                    data, core.shot_monitor, core.shot_size,
                    abort=lambda: run.stop_requested, on_keys=core.guard_injected_keys))
        except ActionError as e:
            if not run.provider.tool_events:
                run.log("warn", str(e))
            return web.json_response({"error": str(e)}, status=400)
        return web.json_response({"ok": True, "settle": core.get("settle")})

    async def agent_note(self, request):
        run = self._agent(request)
        data = await self._json(request)
        kind = data.get("kind")
        if kind not in ("observacao", "resultado", "insight"):
            kind = "observacao"
        text = str(data.get("text", "")).strip()
        if not text:
            return web.json_response({"error": "nota vazia"}, status=400)
        note = self.core.add_note(kind, str(data.get("title", "")), text, run.id, run.prompt)
        run.notes += 1
        self._used(run, "")
        run.log("note", "%s: %s" % ({"observacao": "Observação", "resultado": "Resultado",
                                     "insight": "Insight"}[kind],
                                    note["title"] or text.splitlines()[0][:120]))
        return web.json_response({"ok": True})

    async def agent_finish(self, request):
        run = self._agent(request)
        data = await self._json(request)
        status = "done" if data.get("status") == "done" else "failed"
        summary = str(data.get("summary", "")).strip()
        run.finished = (status, summary)
        self._used(run, "")
        run.log("done" if status == "done" else "fail", summary or "(sem resumo)")
        return web.json_response({"ok": True})

    async def agent_hook(self, request):
        """Aviso de um hook do agente (Devin: PreToolUse, PostToolUse...)."""
        run = self._agent(request)
        data = await self._json(request)
        payload = data.get("payload")
        if isinstance(payload, dict):
            try:
                run.provider.on_hook(run, str(data.get("event") or ""), payload)
            except Exception:
                pass
        return web.json_response({"ok": True})
