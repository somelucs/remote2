# -*- coding: utf-8 -*-
"""
Execução de um pedido: roda o agente escolhido (Claude Code ou Devin) via
`subprocess` e acompanha o que ele faz, alimentando o painel "Controle" e o
site.

  pedido -> AgentRun (thread) --subprocess--> claude -p   ou   devin -p
  agente --shell--> comandos de terminal comuns             (direto no PC)
  agente --shell--> ritool (agent_cli.py) --HTTP + token--> server.py
                                                    (tela/mouse/teclado/notas)

Este arquivo é o que NÃO muda de um agente para o outro: a thread, as
rodadas, a parada imediata, o histórico. O que muda (linha de comando,
leitura do stdout) fica nas classes de agents/.

O agente roda sem pedir aprovação a cada ferramenta: não há ninguém para
aprovar, e o pedido do usuário É a autorização. Ele só termina quando chama
`ritool done` (ou `fail`); se o processo sair antes disso, a conversa é
retomada até `max_rounds` rodadas.
"""

import os
import json
import time
import uuid
import shutil
import secrets
import threading
import subprocess

import config
import launcher
import procutil

QUICK_FAILURE = 45        # s: uma rodada que falha antes disso, sem ter feito nada,
                          # falhou ao iniciar/retomar (e pode ser refeita)


class AgentRun:
    def __init__(self, core, prompt, provider):
        self.core = core
        self.prompt = prompt
        self.provider = provider
        self.agent = provider.name
        self.agent_label = provider.label
        with core.lock:                    # o pedido usa os parâmetros de quando começou
            self.settings = dict(core.settings)
        self.id = uuid.uuid4().hex[:10]
        self.token = secrets.token_urlsafe(24)
        self.status = "running"   # running | done | failed | stopped | error
        self.activity = "Iniciando o %s…" % self.agent_label
        self._activity_ts = time.time()
        self.summary = ""
        self.finished = None      # (status, resumo) declarado pelo agente
        self.stop_requested = False
        self.stop_reason = ""
        self.proc = None
        self.started = time.time()
        self.ended = None
        self.turns = 0
        self.cost = 0.0
        self.round = 0
        self.attempt = 0          # processos iniciados (rodadas + novas tentativas)
        self.model = ""
        self.notes = 0            # notas escritas nesta execução
        self.session_started = False   # existe uma conversa que dá para retomar
        self.round_progress = 0   # sinais de trabalho na rodada atual
        self.round_result = False # a rodada terminou com um resultado do agente
        self.round_t0 = self.started
        self.pstate = {}          # estado particular do provider
        self.dir = os.path.join(config.RUN_DIR, self.id)
        self.thread = threading.Thread(target=self._run, daemon=True)

        s = self.settings
        self.mode = s["mode"]
        self.workdir = os.path.abspath(os.path.expanduser(os.path.expandvars(
            s["workdir"] or "~")))
        if not os.path.isdir(self.workdir):
            self.workdir = os.path.expanduser("~")

        # continua a conversa anterior, se pedido e se for o mesmo agente e pasta
        last = core.last_session
        self.resume = bool(s["keep_context"] and last and last.get("agent") == self.agent
                           and last.get("workdir") == self.workdir)
        self.session_id = last.get("id") if self.resume else provider.new_session_id()

    # ------------------------------------------------------------------ log
    def log(self, kind, text):
        self.core.log(kind, text, self.id)

    def set_activity(self, text):
        self.activity = str(text)[:120]
        self._activity_ts = time.time()

    @property
    def running(self):
        return self.status == "running"

    def snapshot(self):
        activity = self.activity
        if self.running and not self.provider.tool_events \
                and time.time() - self._activity_ts > 4:
            activity = "Trabalhando…"       # sem eventos do agente: não fixa a última ação
        return {"state": self.status, "running": self.running,
                "activity": activity, "prompt": self.prompt,
                "summary": self.summary, "started": self.started,
                "ended": self.ended, "turns": self.turns, "cost": self.cost,
                "round": self.round, "model": self.model, "id": self.id,
                "agent": self.agent, "agent_label": self.agent_label}

    # ------------------------------------------------------------- arquivos
    def write_file(self, name, text):
        """Grava um arquivo temporário deste pedido e retorna o caminho."""
        os.makedirs(self.dir, exist_ok=True)
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path

    def _env(self):
        env = os.environ.copy()
        env["RI_AGENT_URL"] = self.core.agent_url
        env["RI_AGENT_TOKEN"] = self.token
        env["RI_AGENT_SHOTS"] = config.SHOTS_DIR
        launcher.environment(env)           # atalho `ritool` na frente do PATH
        return self.provider.env(self, env)

    # ---------------------------------------------------------------- loop
    def start(self):
        for name in os.listdir(config.SHOTS_DIR):       # screenshots da execução anterior
            try:
                os.remove(os.path.join(config.SHOTS_DIR, name))
            except OSError:
                pass
        for name in os.listdir(config.RUN_DIR):         # temporários de pedidos anteriores
            shutil.rmtree(os.path.join(config.RUN_DIR, name), ignore_errors=True)
        os.makedirs(self.dir, exist_ok=True)
        launcher.ensure()
        # plano B caso o shell do agente não herde as variáveis de ambiente
        with open(config.RUNTIME_FILE, "w", encoding="utf-8") as f:
            json.dump({"url": self.core.agent_url, "token": self.token,
                       "shots": config.SHOTS_DIR}, f)
        try:
            os.chmod(config.RUNTIME_FILE, 0o600)
        except OSError:
            pass
        self.log("user", self.prompt)
        self.thread.start()

    def _run(self):
        rounds = max(1, int(self.settings["max_rounds"]))
        try:
            self.provider.prepare(self)
            message = self.provider.first_message(self)
            rnd, announce = 0, False
            while rnd < rounds and not (self.stop_requested or self.finished):
                self.round = rnd + 1
                if announce:
                    self.log("info", "Pedido ainda não concluído — retomando "
                                     "(rodada %d/%d)" % (rnd + 1, rounds))
                    announce = False
                outcome = self._run_round(self.resume or rnd > 0, message)
                if outcome == "retry":               # outro jeito de retomar a conversa
                    self.status = "running"
                    continue
                if outcome == "retry-fresh":         # a conversa anterior sumiu
                    self.log("info", "Não foi possível continuar a conversa anterior; "
                                     "iniciando uma nova.")
                    self.resume = False
                    self.session_id = self.provider.new_session_id()
                    self.pstate.pop("id_failed", None)
                    self.status = "running"
                    continue
                if outcome != "ok":
                    break
                message = self.provider.continue_message(self)
                rnd += 1
                announce = True
        except Exception as e:
            self.log("error", "Falha no agente: %s" % e)
            self.status = "error"
        finally:
            self._finish(rounds)

    def _run_round(self, resume, message):
        """Executa um processo do agente. Retorna "ok", "stop", "retry" ou "retry-fresh"."""
        self.attempt += 1
        self.round_progress = 0
        self.round_result = False
        self.round_t0 = time.time()
        launch = self.provider.launch(self, message, resume)
        try:
            self.proc = subprocess.Popen(
                launch.cmd,
                stdin=subprocess.PIPE if launch.stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                cwd=self.workdir, env=self._env(), **procutil.popen_isolated())
        except OSError as e:
            self.log("error", "Não foi possível iniciar o %s (%s): %s"
                     % (self.agent_label, launch.cmd[0], e))
            self.status = "error"
            return "stop"
        proc = self.proc
        if self.stop_requested:                  # parou enquanto o processo nascia
            procutil.kill_tree(proc.pid)

        stderr_tail = []

        def _drain_stderr():
            try:
                for line in proc.stderr:
                    stderr_tail.append(line.rstrip())
                    del stderr_tail[:-20]
            except (OSError, ValueError):
                pass
        threading.Thread(target=_drain_stderr, daemon=True).start()

        if launch.stdin is not None:
            try:
                proc.stdin.write(launch.stdin)
                proc.stdin.close()
            except (OSError, ValueError):
                pass

        self._guard(self.provider.round_started, proc)
        try:
            for line in proc.stdout:
                if self.stop_requested:
                    break
                self._guard(self.provider.on_line, line.rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        rc = proc.wait()
        self._guard(self.provider.round_ended, rc)

        if self.stop_requested:
            return "stop"
        if rc != 0 and not self.round_result:
            if self.finished:                    # já tinha declarado done/fail: vale
                return "ok"
            quick = self.round_progress == 0 and time.time() - self.round_t0 < QUICK_FAILURE
            if quick and resume:
                if self.provider.fallback_resume(self):
                    return "retry"
                if self.round == 1:
                    return "retry-fresh"
            tail = "\n".join(l for l in stderr_tail[-6:] if l.strip()) or "(sem saída de erro)"
            hint = self.provider.failure_hint()
            self.log("error", "%s saiu com código %d:\n%s%s"
                     % (self.provider.binary, rc, tail, "\n" + hint if hint else ""))
            self.status = "error"
            return "stop"
        return "ok"

    def _guard(self, fn, *args):
        """Chama o provider sem deixar um erro de leitura derrubar a execução."""
        try:
            fn(self, *args)
        except Exception as e:
            if not self.pstate.get("_warned"):
                self.pstate["_warned"] = True
                self.log("warn", "Falha ao interpretar a saída do %s: %s"
                         % (self.agent_label, e))

    # ------------------------------------------------------------- término
    def stop(self, reason="usuário"):
        """Interrompe NA HORA: mata o agente e tudo o que ele iniciou."""
        if self.stop_requested or not self.running:
            return
        self.stop_requested = True            # a API da ferramenta passa a recusar ações
        self.stop_reason = reason
        self.set_activity("Interrompendo…")
        p = self.proc
        if p and p.poll() is None:
            procutil.kill_tree(p.pid)
        if self.core.backend:
            threading.Thread(target=self.core.backend.release_all, daemon=True).start()

    def _finish(self, rounds):
        if self.stop_requested and not self.finished:
            self.status = "stopped"
            how = {"tecla": "Enter/Espaço", "web": "pelo site"}.get(
                self.stop_reason, "botão Parar")
            self.summary = "Interrompido pelo usuário (%s)." % how
            self.log("stop", self.summary)
        elif self.finished:
            self.status, self.summary = self.finished
        elif self.status == "running":
            self.status = "failed"
            self.summary = "O %s encerrou %d rodada(s) sem concluir o pedido." \
                           % (self.agent_label, rounds)
            self.log("error", self.summary)
        self.ended = time.time()
        self.activity = {"done": "Concluído", "failed": "Não concluído",
                         "stopped": "Interrompido", "error": "Erro"}[self.status]
        try:
            self.provider.cleanup(self)
        except Exception:
            pass
        try:
            os.remove(config.RUNTIME_FILE)
        except OSError:
            pass
        if self.session_started:              # a conversa existe: dá para continuá-la
            self.core.last_session = {"agent": self.agent, "workdir": self.workdir,
                                      "id": self.provider.resumable_id(self)}
        if self.status == "done" and self.summary and not self.notes:
            self.core.add_note("resultado", "", self.summary, self.id, self.prompt)
        self.core.add_history({
            "id": self.id, "prompt": self.prompt, "status": self.status,
            "summary": self.summary, "started": self.started, "ended": self.ended,
            "turns": self.turns, "cost": round(self.cost, 4), "model": self.model,
            "mode": self.mode, "agent": self.agent})
