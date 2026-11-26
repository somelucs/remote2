# -*- coding: utf-8 -*-
"""
Agente Claude Code: recebe uma tarefa digitada no site e roda o `claude`
(CLI) via subprocess. O Claude enxerga a mesma tela que o site mostra e
age pelas mesmas ações de mouse/teclado do site, usando a ferramenta
agent_cli.py. O claude roda sem restrições de permissão (todas as
ferramentas, shell, arquivos e MCPs liberados).

Fluxo:
  site --POST /agent/start--> AgentRun (thread) --subprocess--> claude -p
  claude --Bash--> agent_cli.py --HTTP HOST:PORT + token--> /agent/api/*
  /agent/api/* -> grab_agent_png() / apply_action()  (mesmo caminho do site)

O agente só termina quando chama `agent_cli.py done` (ou `fail`). Se o
processo do claude encerrar antes disso, a sessão é retomada (--resume)
pedindo para verificar a tela e continuar, até AGENT_ROUNDS rodadas.
"""

import uuid
import shutil
import signal
import tempfile

from config import *
from auth import *
from media import *
from input_control import *

AGENT_CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_cli.py")
MAX_EVENTS = 500

AGENT = {"run": None}     # execução atual (ou a última, para consulta)

# o servidor só escuta em HOST; 0.0.0.0 (todas as interfaces) -> loopback
AGENT_URL = "http://%s:%d" % ("127.0.0.1" if HOST in ("", "0.0.0.0") else HOST, PORT)

SYSTEM_PROMPT = """\
Você é um agente que opera o computador do usuário ({platform}) exatamente \
como uma pessoa faria diante da tela, usando a ferramenta abaixo, que \
envia ações pelo site de controle remoto.

FERRAMENTA (chame sempre via Bash, exatamente neste formato):
  python3 {cli} screenshot                -> salva um PNG da tela e imprime o caminho
  python3 {cli} click X Y [left|right|middle]
  python3 {cli} double X Y                -> clique duplo
  python3 {cli} move X Y
  python3 {cli} drag X1 Y1 X2 Y2
  python3 {cli} scroll X Y N              -> N>0 sobe, N<0 desce
  python3 {cli} type "texto"
  python3 {cli} key Enter                 -> uma tecla (Enter, Escape, Tab, Backspace, ArrowDown, F5...)
  python3 {cli} hotkey ctrl l             -> combinação de teclas
  python3 {cli} wait 2                    -> espera N segundos e tira screenshot
  python3 {cli} done "resumo"             -> declara a tarefa CONCLUÍDA
  python3 {cli} fail "motivo"             -> declara que não é possível concluir

Toda ação tira um screenshot novo logo depois e imprime o caminho do PNG. \
Para VER a tela, abra o PNG com a ferramenta Read. As coordenadas X Y são \
pixels DO SCREENSHOT (a saída informa largura x altura), com origem no canto \
superior esquerdo. O cursor do mouse aparece desenhado como uma seta.

MÉTODO:
1. Comece com screenshot + Read para entender o estado atual da tela.
2. Faça uma ação por vez. Depois de cada ação, abra o screenshot resultante \
e confira se ela surtiu efeito antes de seguir.
3. Aja pela interface gráfica, como o usuário faria: clicar em ícones da \
barra de tarefas/dock/menu de aplicativos, clicar em campos, digitar, \
pressionar Enter. Shell, arquivos e as demais ferramentas também estão \
liberados, caso ajudem.
4. Se algo ainda não respondeu, use wait e confira de novo; se errou o alvo, \
ajuste as coordenadas com base no screenshot mais recente.
5. Só chame done quando um screenshot confirmar VISUALMENTE que o objetivo \
foi atingido (ex.: a página pedida está carregada e visível). Nunca chame \
done por suposição.
6. Se a tarefa exigir algo que só o usuário pode fornecer ou decidir (senha, \
CAPTCHA, pagamento, confirmação de algo irreversível), chame fail explicando \
o que falta. Não tente adivinhar senhas nem contornar verificações.
7. Depois de done ou fail, responda com um resumo curto e pare.
"""

CONTINUE_PROMPT = (
    "Você encerrou sem declarar a tarefa concluída. Tire um screenshot, "
    "verifique o estado atual da tela e continue até concluir. Chame done só "
    "quando a tela confirmar o objetivo, ou fail se não for possível."
)


class AgentRun:
    def __init__(self, prompt):
        self.prompt = prompt
        self.session_id = str(uuid.uuid4())
        self.token = secrets.token_urlsafe(24)
        self.workdir = tempfile.mkdtemp(prefix="remote-agent-")
        self.status = "running"   # running | done | failed | stopped | error
        self.summary = ""
        self.finished = None      # (status, resumo) informado pelo agente
        self.stop_requested = False
        self.proc = None
        self.events = []
        self.next_index = 0
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True)

        # fallback caso o shell do Bash do claude não herde as variáveis
        cfg = os.path.join(self.workdir, ".agent.json")
        with open(cfg, "w") as f:
            json.dump({"url": AGENT_URL,
                       "token": self.token, "dir": self.workdir}, f)
        os.chmod(cfg, 0o600)

    # ------------------------------------------------------------------ log
    def log(self, kind, text):
        with self.lock:
            self.events.append({"i": self.next_index, "kind": kind,
                                "text": str(text)[:1500], "ts": time.time()})
            self.next_index += 1
            if len(self.events) > MAX_EVENTS:
                del self.events[:len(self.events) - MAX_EVENTS]

    def events_since(self, since):
        with self.lock:
            return [e for e in self.events if e["i"] >= since], self.next_index

    # ------------------------------------------------------------- comando
    def _cmd(self, first_round):
        cmd = [
            CLAUDE_BIN, "-p",
            "--output-format", "stream-json", "--verbose",
            "--dangerously-skip-permissions",
            "--append-system-prompt",
            SYSTEM_PROMPT.format(platform=platform.system(), cli=AGENT_CLI),
        ]
        if AGENT_MODEL:
            cmd += ["--model", AGENT_MODEL]
        if first_round:
            cmd += ["--session-id", self.session_id]
        else:
            cmd += ["--resume", self.session_id]
        return cmd

    def _env(self):
        env = os.environ.copy()
        env.pop("CLAUDECODE", None)          # permite rodar mesmo se o servidor
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)  # foi iniciado de dentro do claude
        env["REMOTE_AGENT_URL"] = AGENT_URL
        env["REMOTE_AGENT_TOKEN"] = self.token
        env["REMOTE_AGENT_DIR"] = self.workdir
        return env

    # ---------------------------------------------------------------- loop
    def start(self):
        state["agent_busy"] = True
        self.thread.start()

    def _run(self):
        message = "Tarefa do usuário: %s\n\nComece tirando um screenshot." % self.prompt
        try:
            for rnd in range(max(1, AGENT_ROUNDS)):
                if self.stop_requested or self.finished:
                    break
                if rnd:
                    self.log("info", "Tarefa ainda não concluída — retomando "
                                     "(rodada %d/%d)" % (rnd + 1, AGENT_ROUNDS))
                ok = self._run_round(rnd == 0, message)
                if not ok:
                    break
                message = CONTINUE_PROMPT
        except Exception as e:
            self.log("error", "Falha no agente: %s" % e)
            self.status = "error"
        finally:
            self._finish()

    def _run_round(self, first_round, message):
        """Executa um processo do claude. Retorna False se não vale insistir."""
        try:
            self.proc = subprocess.Popen(
                self._cmd(first_round),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                cwd=self.workdir, env=self._env(),
                start_new_session=(platform.system() != "Windows"),
            )
        except FileNotFoundError:
            self.log("error", "Executável '%s' não encontrado. Instale o Claude "
                              "Code ou defina REMOTE_CLAUDE_BIN." % CLAUDE_BIN)
            self.status = "error"
            return False

        stderr_tail = []
        def _drain_stderr():
            for line in self.proc.stderr:
                stderr_tail.append(line.rstrip())
                del stderr_tail[:-20]
        threading.Thread(target=_drain_stderr, daemon=True).start()

        try:
            self.proc.stdin.write(message)
            self.proc.stdin.close()
        except Exception:
            pass

        got_result = False
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "result":
                got_result = True
            self._handle_event(ev)

        rc = self.proc.wait()
        if self.stop_requested:
            return False
        if rc != 0 and not got_result:
            tail = "\n".join(stderr_tail[-6:]) or "(sem saída de erro)"
            self.log("error", "claude saiu com código %d:\n%s" % (rc, tail))
            self.status = "error"
            return False
        return True

    def _handle_event(self, ev):
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            self.log("info", "Claude iniciado (modelo: %s)" % ev.get("model", "?"))
        elif t == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                bt = block.get("type")
                if bt == "text" and block.get("text", "").strip():
                    self.log("text", block["text"].strip())
                elif bt == "tool_use":
                    self.log("tool", self._describe_tool(block))
        elif t == "user":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    if block.get("is_error"):
                        self.log("warn", self._result_text(block)[:400])
        elif t == "result":
            cost = ev.get("total_cost_usd")
            extra = (" · custo US$ %.4f" % cost) if isinstance(cost, (int, float)) else ""
            self.log("info", "Rodada encerrada (%s, %s turnos%s)"
                     % (ev.get("subtype", "?"), ev.get("num_turns", "?"), extra))

    @staticmethod
    def _describe_tool(block):
        name = block.get("name")
        inp = block.get("input") or {}
        if name == "Bash":
            cmd = inp.get("command", "")
            for prefix in ("python3 " + AGENT_CLI, sys.executable + " " + AGENT_CLI, AGENT_CLI):
                cmd = cmd.replace(prefix, "").strip()
            return "▶ " + cmd
        if name == "Read":
            return "👁 olhou a tela (%s)" % os.path.basename(inp.get("file_path", ""))
        return "⚙ %s" % name

    @staticmethod
    def _result_text(block):
        c = block.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return " ".join(b.get("text", "") for b in c if isinstance(b, dict))
        return ""

    # ------------------------------------------------------------- término
    def stop(self):
        self.stop_requested = True
        p = self.proc
        if p and p.poll() is None:
            try:
                if platform.system() == "Windows":
                    p.terminate()
                else:
                    os.killpg(os.getpgid(p.pid), signal.SIGTERM)
            except Exception:
                try:
                    p.terminate()
                except Exception:
                    pass

    def _finish(self):
        if self.stop_requested and not self.finished:
            self.status = "stopped"
            self.log("info", "Interrompido pelo usuário.")
        elif self.finished:
            self.status, self.summary = self.finished
        elif self.status == "running":
            self.status = "failed"
            self.log("error", "O agente encerrou %d rodadas sem concluir a tarefa."
                     % AGENT_ROUNDS)
        state["agent_busy"] = False
        shutil.rmtree(self.workdir, ignore_errors=True)

    @property
    def running(self):
        return self.status == "running"


# =============================================================================
# Rotas do SITE (protegidas pelo login)
# =============================================================================
async def agent_start(request):
    require_auth(request)
    data = await request.json()
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        return web.json_response({"error": "descreva a tarefa"}, status=400)
    cur = AGENT.get("run")
    if cur and cur.running:
        return web.json_response({"error": "já existe uma tarefa em execução"}, status=409)
    if not shutil.which(CLAUDE_BIN):
        return web.json_response({"error": "claude não encontrado no PATH"}, status=500)
    run = AgentRun(prompt)
    AGENT["run"] = run
    run.log("user", prompt)
    run.start()
    return web.json_response({"ok": True})


async def agent_status(request):
    require_auth(request)
    run = AGENT.get("run")
    if not run:
        return web.json_response({"status": "idle", "running": False,
                                  "events": [], "next": 0, "summary": ""})
    since = int(request.query.get("since", "0") or 0)
    events, nxt = run.events_since(since)
    return web.json_response({"status": run.status, "running": run.running,
                              "events": events, "next": nxt, "summary": run.summary})


async def agent_stop(request):
    require_auth(request)
    run = AGENT.get("run")
    if run and run.running:
        run.stop()
    return web.json_response({"ok": True})


# =============================================================================
# Rotas da FERRAMENTA do agente (token da execução atual)
# =============================================================================
def require_agent(request):
    run = AGENT.get("run")
    tok = request.headers.get("X-Agent-Token", "")
    if not run or not run.running or not secrets.compare_digest(tok, run.token):
        raise web.HTTPForbidden(text="agente não autorizado")
    return run


async def agent_api_screenshot(request):
    require_agent(request)
    loop = asyncio.get_event_loop()
    png, w, h, mon = await loop.run_in_executor(None, grab_agent_png)
    state["agent_shot"] = (w, h)
    state["monitor"] = mon
    return web.Response(body=png, content_type="image/png",
                        headers={"X-Shot-Width": str(w), "X-Shot-Height": str(h)})


async def agent_api_action(request):
    require_agent(request)
    data = await request.json()
    mon = state.get("monitor") or {"width": AGENT_SHOT_MAXW, "height": AGENT_SHOT_MAXW}
    w, h = state.get("agent_shot") or (
        min(mon["width"], AGENT_SHOT_MAXW),
        int(mon["height"] * min(1.0, AGENT_SHOT_MAXW / mon["width"])))

    # pixels do screenshot -> coordenada normalizada usada pelo apply_action
    for kx, ky in (("x", "y"), ("x2", "y2")):
        if kx in data and ky in data:
            data[kx] = float(data[kx]) / max(1, w - 1)
            data[ky] = float(data[ky]) / max(1, h - 1)
    if data.get("type") == "type":
        data.setdefault("interval", 0.02)

    loop = asyncio.get_event_loop()
    try:
        reply = await loop.run_in_executor(None, apply_action, data, None)
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    if reply and reply.get("type") == "error":
        return web.json_response({"ok": False, "error": reply["error"]}, status=400)
    return web.json_response({"ok": True, "reply": reply})


async def agent_api_finish(request):
    run = require_agent(request)
    data = await request.json()
    status = "done" if data.get("status") == "done" else "failed"
    summary = (data.get("summary") or "").strip()
    run.finished = (status, summary)
    run.log("done" if status == "done" else "error",
            ("✔ Concluído: " if status == "done" else "✖ Não concluído: ") + summary)
    return web.json_response({"ok": True})


def register_agent_routes(app):
    app.router.add_post("/agent/start", agent_start)
    app.router.add_get("/agent/status", agent_status)
    app.router.add_post("/agent/stop", agent_stop)
    app.router.add_get("/agent/api/screenshot", agent_api_screenshot)
    app.router.add_post("/agent/api/action", agent_api_action)
    app.router.add_post("/agent/api/finish", agent_api_finish)


async def stop_agent_on_shutdown(app):
    run = AGENT.get("run")
    if run and run.running:
        run.stop()
