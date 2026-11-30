# -*- coding: utf-8 -*-
"""
Claude Code (CLI `claude`, da Anthropic), em modo não interativo:

  claude -p --output-format stream-json --verbose --dangerously-skip-permissions
         --append-system-prompt <instruções> [--model M] [--effort E]
         [--max-budget-usd N] (--session-id UUID | --resume UUID)
  o pedido vai pelo stdin.

O stdout é um JSON por linha (stream-json): eventos `system`/init, `assistant`
(texto, raciocínio e chamadas de ferramenta), `user` (resultados das
ferramentas) e `result` (custo e turnos). É daí que saem as linhas de
atividade do painel.

No Windows o Claude Code roda comandos pelo Git Bash (ferramenta Bash) e/ou
pelo PowerShell (ferramenta PowerShell); as duas chegam aqui do mesmo jeito.
"""

import json
import uuid

import config
from . import prompts
from .base import (Provider, Launch, short, clip_lines, tool_call, describe_tool_call,
                   describe_generic, is_shot, is_batch)

SHELL_TOOLS = ("Bash", "PowerShell")


class ClaudeProvider(Provider):
    name = "claude"
    label = "Claude Code"
    binary = config.CLAUDE_BIN
    bin_env = "RI_CLAUDE_BIN"
    docs = "https://code.claude.com/docs"
    login = "abra `claude` num terminal e faça o login"
    tool_events = True
    supports_effort = True
    supports_budget = True
    read_tool = "Read"
    shell_tool = "Bash; no Windows também PowerShell"

    def new_session_id(self):
        return str(uuid.uuid4())            # --session-id exige um UUID

    def failure_hint(self):
        return "Confira se o Claude Code está autenticado: %s." % self.login

    # --------------------------------------------------------------- mensagens
    def first_message(self, run):
        return prompts.preamble(run) + "\n\n" + prompts.request(run)

    def continue_message(self, run):
        return prompts.CONTINUE_PROMPT

    # ----------------------------------------------------------------- comando
    def launch(self, run, message, resume):
        s = run.settings
        exe = self.executable() or self.binary
        cmd = [exe, "-p", "--output-format", "stream-json", "--verbose",
               "--dangerously-skip-permissions"]
        system = prompts.instructions(self)
        if is_batch(exe):                   # instalado como .cmd: texto só por arquivo
            cmd += ["--append-system-prompt-file",
                    run.write_file("claude_system.md", system)]
        else:
            cmd += ["--append-system-prompt", system]
        model = self.model(s)
        if model:
            cmd += ["--model", model]
        if s["effort"]:
            cmd += ["--effort", s["effort"]]
        if s["max_budget"] > 0:
            cmd += ["--max-budget-usd", str(s["max_budget"])]
        cmd += ["--resume" if resume else "--session-id", run.session_id]
        return Launch(cmd, stdin=message)

    def env(self, run, env):
        env.pop("CLAUDECODE", None)              # permite rodar mesmo se o app
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)  # foi iniciado de dentro do claude
        return env

    # ----------------------------------------------------------------- eventos
    def on_line(self, run, line):
        line = line.strip()
        if not line.startswith("{"):
            return
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if isinstance(ev, dict):
            self._event(run, ev)

    def _event(self, run, ev):
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            run.model = ev.get("model", "") or run.model
            run.session_started = True
            run.set_activity("Pensando…")
            run.log("info", "Claude Code iniciado · modelo %s · pasta %s"
                    % (run.model or "?", run.workdir))
        elif t == "assistant":
            run.round_progress += 1
            for block in (ev.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                bt = block.get("type")
                if bt == "thinking":
                    run.set_activity("Pensando…")
                elif bt == "text" and (block.get("text") or "").strip():
                    run.set_activity("Respondendo…")
                    run.log("text", block["text"].strip())
                elif bt == "tool_use":
                    kind, label = self._describe(block)
                    run.pstate.setdefault("tools", {})[block.get("id")] = kind
                    run.set_activity(label)
                    run.log("tool", label)
        elif t == "user":
            content = (ev.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self._result(run, block)
            run.set_activity("Pensando…")
        elif t == "result":
            run.round_result = True
            cost = ev.get("total_cost_usd")
            if isinstance(cost, (int, float)):
                run.cost += cost
            if isinstance(ev.get("num_turns"), int):
                run.turns += ev["num_turns"]
            if ev.get("subtype") not in (None, "success"):
                run.log("warn", "Rodada encerrada: %s" % ev.get("subtype"))

    def _describe(self, block):
        """(tipo, texto) no estilo do Claude Code: Ferramenta(argumento)."""
        name = block.get("name") or "?"
        inp = block.get("input") if isinstance(block.get("input"), dict) else {}
        if name in SHELL_TOOLS:
            cmd = str(inp.get("command") or "").strip()
            call = tool_call(cmd)
            if call:                            # a ferramenta de tela/notas
                return describe_tool_call(*call)
            return "bash", "%s(%s)" % (name, short(cmd, 400))
        if name == "Read":
            path = str(inp.get("file_path") or "")
            if is_shot(path):
                return "ver", "Ver tela(%s)" % path.replace("\\", "/").rsplit("/", 1)[-1]
            return "outro", "Read(%s)" % path
        return describe_generic(name, inp)

    def _result(self, run, block):
        kind = run.pstate.setdefault("tools", {}).pop(block.get("tool_use_id"), "outro")
        c = block.get("content")
        if isinstance(c, list):
            c = "\n".join(b.get("text", "") for b in c if isinstance(b, dict))
        text = (c or "").strip() if isinstance(c, str) else ""
        failed = block.get("is_error") or (kind in ("tela", "nota", "fim")
                                           and text.startswith("ERRO"))
        if failed:
            run.log("warn", clip_lines(text or "(erro sem mensagem)", 6))
        elif kind == "bash" and text:
            run.log("result", clip_lines(text, 4))
