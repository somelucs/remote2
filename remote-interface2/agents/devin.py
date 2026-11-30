# -*- coding: utf-8 -*-
"""
Devin CLI ("Devin for Terminal", comando `devin`, da Cognition), em modo não
interativo. Escrito a partir da documentação oficial (https://docs.devin.ai/cli):

  devin --permission-mode dangerous --respect-workspace-trust false
        [--model M] [--export ARQ] [--resume ID | --continue] -p "<prompt>"

  -p / --print                 imprime a resposta e sai (o modo para scripts)
  --permission-mode dangerous  aprova sozinho todas as ferramentas; em -p não
                               há quem aprove, e o que pediria confirmação é negado
  --respect-workspace-trust false
                               em -p o aviso de "confiar nesta pasta" não pode
                               aparecer; sem isto o CLI falha numa pasta nova
  --resume ID / --continue     retoma uma sessão / a mais recente desta pasta
  --export ARQ                 grava a conversa em JSON (formato ATIF) a cada turno
  --prompt-file ARQ            lê o prompt de um arquivo

O que o Devin CLI NÃO tem, e como isso é contornado aqui:

  * prompt de sistema por linha de comando -> as instruções de operação vão no
    começo do próprio prompt, em TODA rodada (assim cada rodada se sustenta
    sozinha, mesmo que a retomada da sessão não traga o contexto de volta);
  * saída estruturada em tempo real -> o stdout é só o texto da resposta. As
    ações de tela, notas e done/fail aparecem ao vivo porque passam pelo
    servidor do app (server.py as registra); os demais comandos saem do
    arquivo de --export e, se ligado, dos hooks (PreToolUse/PostToolUse);
  * esforço de raciocínio e orçamento -> esses dois parâmetros são ignorados.

A sessão a retomar é descoberta pelo --export ou pelos hooks (`session_id`);
se a retomada por ID falhar, cai para --continue e, por fim, para sessão nova.
"""

import os
import json
import time
import threading

import config
import launcher
from . import prompts
from .base import (Provider, Launch, short, clip_lines, strip_ansi, tool_call,
                   describe_tool_call, describe_generic, is_shot, is_batch)

HEADER = "INSTRUÇÕES DE OPERAÇÃO — valem para todo este pedido."
SHELL_TOOLS = ("exec", "local_exec", "bash", "shell")
MAX_TEXT_LINES = 300          # linhas de resposta registradas por rodada


def _content_text(content):
    """Texto de um campo ATIF que pode ser string ou lista de partes."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content
                         if isinstance(p, dict) and p.get("text"))
    return ""


class DevinProvider(Provider):
    name = "devin"
    label = "Devin"
    binary = config.DEVIN_BIN
    bin_env = "RI_DEVIN_BIN"
    docs = "https://docs.devin.ai/cli"
    login = "rode `devin auth login`"
    tool_events = False
    supports_effort = False
    supports_budget = False
    shot_max_side = 1024      # imagens maiores o `read` do Devin reduz (70 %, mín. 1024 px)
    read_tool = "read"
    shell_tool = "exec; no Windows o shell padrão dela é o PowerShell"

    HOOK_EVENTS = ("SessionStart", "PreToolUse", "PostToolUse")
    # acima disto o prompt vai por --prompt-file (limite da linha de comando)
    INLINE_MAX = 24000 if config.IS_WINDOWS else 100000

    def failure_hint(self):
        return ("Confira se o Devin CLI está autenticado (`devin auth status`; para "
                "entrar, %s) e atualizado (`devin update`)." % self.login)

    # --------------------------------------------------------------- mensagens
    def _wrap(self, run, tail):
        return "\n\n".join([HEADER, prompts.instructions(self).rstrip(),
                            prompts.preamble(run), tail])

    def first_message(self, run):
        return self._wrap(run, prompts.request(run))

    def continue_message(self, run):
        return self._wrap(run, "Pedido original do usuário: %s\n\n%s"
                          % (run.prompt, prompts.CONTINUE_PROMPT))

    # ----------------------------------------------------------------- comando
    def launch(self, run, message, resume):
        st, s = run.pstate, run.settings
        exe = self.executable() or self.binary
        cmd = [exe, "--permission-mode", "dangerous",
               "--respect-workspace-trust", "false"]
        model = self.model(s)
        if model:
            cmd += ["--model", model]
        st["export"] = None
        if s["devin_export"]:
            st["export"] = os.path.join(run.dir, "devin_export_%d.json" % run.attempt)
            cmd += ["--export", st["export"]]
        st["resumed_by"] = ""
        if resume:
            if run.session_id and not st.get("id_failed"):
                cmd += ["--resume", run.session_id]
                st["resumed_by"] = "id"
            else:
                cmd.append("--continue")
                st["resumed_by"] = "continue"
        # o prompt: direto no argumento (a forma dos exemplos da documentação)
        # ou por arquivo, quando um argumento não o comporta
        how = os.environ.get("RI_DEVIN_PROMPT", "auto").strip().lower()
        by_file = how == "file" or (how != "arg" and (
            is_batch(exe) or len(message) > self.INLINE_MAX))
        if by_file:
            cmd += ["--prompt-file",
                    run.write_file("devin_prompt_%d.md" % run.attempt, message), "-p"]
        else:
            cmd += ["-p", message]
        return Launch(cmd, stdin=None)      # stdin fechado: nada a esperar dele

    def env(self, run, env):
        env.setdefault("NO_COLOR", "1")     # sem códigos de cor na saída
        return env

    # ------------------------------------------------------------------- hooks
    def prepare(self, run):
        """Atividade ao vivo (opcional): hooks do Devin na pasta de trabalho."""
        st = run.pstate
        st["lock"] = threading.Lock()
        if not run.settings["devin_hooks"]:
            return
        folder = os.path.join(run.workdir, ".devin")
        path = os.path.join(folder, "hooks.v1.json")
        try:
            if os.path.exists(path) and not self._ours(path):
                run.log("info", "Já existe %s: a atividade ao vivo do Devin fica "
                                "desligada neste pedido para não mexer nele." % path)
                return
            made_dir = not os.path.isdir(folder)
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._hooks(), f, indent=1)
            st["hooks_file"] = path
            st["hooks_dir"] = folder if made_dir else None
        except OSError as e:
            run.log("warn", "Não foi possível gravar os hooks do Devin: %s" % e)

    def _hooks(self):
        base = launcher.hook_command()
        return {ev: [{"matcher": "", "hooks": [{
            "type": "command", "command": "%s hook %s" % (base, ev), "timeout": 5}]}]
            for ev in self.HOOK_EVENTS}

    @staticmethod
    def _ours(path):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read(20000)
        except OSError:
            return False
        return config.TOOL in text and " hook " in text

    def cleanup(self, run):
        st = run.pstate
        path, folder = st.pop("hooks_file", None), st.pop("hooks_dir", None)
        for target, remove in ((path, os.remove), (folder, os.rmdir)):
            if target:
                try:
                    remove(target)          # rmdir só apaga a pasta se ficou vazia
                except OSError:
                    pass

    def on_hook(self, run, event, payload):
        st = run.pstate
        st["hook_events"] = st.get("hook_events", 0) + 1
        run.session_started = True
        sid = payload.get("session_id")
        if isinstance(sid, str) and sid.strip() and not run.session_id:
            run.session_id = sid.strip()
        name = payload.get("tool_name") or "?"
        inp = payload.get("tool_input")
        if event == "PreToolUse":
            run.round_progress += 1
            kind, label = self._describe(name, inp)
            if kind not in ("tela", "nota", "fim", "hook") and label:
                run.log("tool", label)      # as do ritool o servidor já registra
                run.set_activity(label)
        elif event == "PostToolUse":
            resp = payload.get("tool_response")
            resp = resp if isinstance(resp, dict) else {}
            kind, _ = self._describe(name, inp)
            out = str(resp.get("output") or "")
            if resp.get("success") is False:
                run.log("warn", clip_lines(str(resp.get("error") or out
                                               or "(erro sem mensagem)"), 6))
            elif kind == "exec" and out.strip():
                run.log("result", clip_lines(out, 4))

    # ------------------------------------------------------------------ rodada
    def round_started(self, run, proc):
        st = run.pstate
        st["lines"] = 0
        if not st.get("announced"):
            st["announced"] = True
            st["resumed_at_start"] = bool(st.get("resumed_by"))
            run.model = run.model or self.model(run.settings)
            run.log("info", "Devin iniciado · modelo %s · pasta %s"
                    % (run.model or "padrão do devin", run.workdir))
        run.set_activity("Trabalhando…")
        st["poller"] = None
        if st.get("export"):
            t = threading.Thread(target=self._poll_export, args=(run, proc, st["export"]),
                                 daemon=True)
            st["poller"] = t
            t.start()

    def on_line(self, run, line):
        """Em modo -p o stdout é o texto da resposta."""
        line = strip_ansi(line).rstrip()
        if not line.strip():
            return
        st = run.pstate
        st["lines"] = st.get("lines", 0) + 1
        if st["lines"] <= MAX_TEXT_LINES:
            run.set_activity("Respondendo…")
            run.log("text", line)
        elif st["lines"] == MAX_TEXT_LINES + 1:
            run.log("info", "… (resposta longa: as demais linhas não são mostradas)")

    def round_ended(self, run, rc):
        st = run.pstate
        t = st.get("poller")
        if t is not None:
            t.join(3)
        if st.get("export"):
            self._read_export(run, st["export"], None)
        if rc == 0:
            run.session_started = True

    def fallback_resume(self, run):
        st = run.pstate
        if st.get("resumed_by") == "id" and not st.get("id_failed"):
            st["id_failed"] = True          # daqui em diante: --continue
            run.log("info", "A sessão %s não pôde ser retomada pelo ID; tentando a "
                            "mais recente desta pasta (--continue)." % run.session_id)
            return True
        return False

    def resumable_id(self, run):
        """ID confiável para um próximo pedido retomar (None = usar --continue)."""
        return None if run.pstate.get("id_failed") else run.session_id

    # ------------------------------------------------------------------ export
    def _poll_export(self, run, proc, path):
        sig = None
        while proc.poll() is None and not run.stop_requested:
            time.sleep(1.0)
            sig = self._read_export(run, path, sig)

    def _read_export(self, run, path, last_sig):
        """Lê o arquivo de --export se mudou. Retorna a assinatura lida."""
        try:
            info = os.stat(path)
        except OSError:
            return last_sig
        sig = (info.st_mtime, info.st_size)
        if sig == last_sig:
            return sig
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return last_sig                 # ainda sendo escrito
        lock = run.pstate.get("lock") or threading.Lock()
        with lock:
            try:
                self._apply_export(run, data)
            except Exception as e:          # formato inesperado: só deixa de detalhar
                if not run.pstate.get("export_warned"):
                    run.pstate["export_warned"] = True
                    run.log("info", "Não foi possível ler a conversa exportada "
                                    "pelo Devin (%s)." % e)
        return sig

    def _apply_export(self, run, data):
        """Extrai de uma trajetória ATIF: sessão, modelo, passos, custo e os
        comandos desta rodada que ainda não foram mostrados."""
        st = run.pstate
        if not isinstance(data, dict):
            return
        sid = data.get("session_id")
        if isinstance(sid, str) and sid.strip() and not run.session_id:
            run.session_id = sid.strip()
        agent = data.get("agent")
        if isinstance(agent, dict) and isinstance(agent.get("model_name"), str) \
                and agent["model_name"].strip():
            run.model = agent["model_name"].strip()
        steps = data.get("steps")
        steps = [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []
        if steps:
            run.session_started = True

        # os passos desta rodada vêm depois do prompt que ela enviou
        start, last_user = None, None
        for i, step in enumerate(steps):
            if step.get("source") == "user":
                last_user = i
                if HEADER in _content_text(step.get("message")):
                    start = i
        start = (start if start is not None else last_user if last_user is not None else -1) + 1

        seen = st.setdefault("seen_calls", set())
        seen_results = st.setdefault("seen_results", set())
        live = bool(st.get("hook_events"))      # os hooks já mostraram tudo ao vivo
        n_agent, cost, has_cost = 0, 0.0, False
        for off, step in enumerate(steps[start:]):
            if step.get("source") == "agent":
                n_agent += 1
            metrics = step.get("metrics")
            if isinstance(metrics, dict) and isinstance(metrics.get("cost_usd"), (int, float)):
                cost, has_cost = cost + metrics["cost_usd"], True
            results = {}
            obs = step.get("observation")
            for r in (obs.get("results") or []) if isinstance(obs, dict) else []:
                if isinstance(r, dict):
                    results[r.get("source_call_id")] = _content_text(r.get("content"))
            calls = step.get("tool_calls")
            for j, call in enumerate(calls if isinstance(calls, list) else []):
                if not isinstance(call, dict):
                    continue
                call_id = call.get("tool_call_id")
                key = call_id or "%d:%d" % (start + off, j)
                kind, label = self._describe(call.get("function_name") or "?",
                                             call.get("arguments"))
                quiet = live or kind in ("tela", "nota", "fim", "hook") or not label
                if key not in seen:
                    seen.add(key)
                    run.round_progress += 1
                    if not quiet:
                        if not st.get("export_header"):
                            st["export_header"] = True
                            run.log("info", "Comandos do Devin (lidos da conversa exportada):")
                        run.log("tool", label)
                result = results.get(call_id) if call_id else None
                if result and key not in seen_results:
                    seen_results.add(key)
                    if not quiet and kind == "exec" and result.strip():
                        run.log("result", clip_lines(result, 4))

        rounds = st.setdefault("round_steps", {})
        rounds[run.attempt] = n_agent
        run.turns = sum(rounds.values())
        costs = st.setdefault("round_cost", {})
        if has_cost:
            costs[run.attempt] = cost
            run.cost = sum(costs.values())
        elif not costs and not st.get("resumed_at_start"):
            total = data.get("final_metrics")
            total = total.get("total_cost_usd") if isinstance(total, dict) else None
            if isinstance(total, (int, float)):
                run.cost = float(total)     # sessão criada neste pedido: o total é dele

    def _describe(self, name, inp):
        """(tipo, texto) de uma ferramenta do Devin (exec, read, edit, grep...)."""
        inp = inp if isinstance(inp, dict) else {}
        low = str(name).lower()
        shown = str(name)[:1].upper() + str(name)[1:]
        if low in SHELL_TOOLS:
            cmd = str(inp.get("command") or inp.get("cmd") or "").strip()
            call = tool_call(cmd)
            if call:
                return describe_tool_call(*call)
            return "exec", "%s(%s)" % (shown, short(cmd, 400))
        if low == "read":
            path = str(inp.get("path") or inp.get("file_path") or inp.get("file") or "")
            if path and is_shot(path):
                return "ver", "Ver tela(%s)" % path.replace("\\", "/").rsplit("/", 1)[-1]
            if path:
                return "outro", "Read(%s)" % path
        return describe_generic(shown, inp)
