# -*- coding: utf-8 -*-
"""
Base comum dos agentes. Cada agente (Claude Code, Devin) é um CLI rodado via
`subprocess`; o que muda de um para o outro fica isolado numa subclasse de
Provider:

  - como achar o executável;
  - como montar a linha de comando de uma rodada (launch);
  - como interpretar o que ele escreve no stdout (on_line);
  - o que ele consegue informar (modelo, custo, sessão para retomar).

O laço de execução (rodadas, parada, histórico) é o mesmo para todos e fica em
agent.py (AgentRun), que conversa com o agente só por esta interface.
"""

import os
import re
import shutil

import config

ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")

# chamada da ferramenta do app dentro de um comando de shell: `ritool ...`,
# `/caminho/ritool ...`, `& 'C:\...\ritool.cmd' ...` ou `python agent_cli.py ...`
_TOOL_RE = re.compile(
    r"(?:^|[\s\"'&;|/\\(])(?:%s(?:\.cmd)?|agent_cli\.py)[\"']?\s+(.*)" % re.escape(config.TOOL),
    re.S | re.I)


def strip_ansi(text):
    return ANSI_RE.sub("", text)


def short(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def clip_lines(text, max_lines):
    lines = [l.rstrip() for l in str(text).splitlines() if l.strip()]
    out = [l if len(l) <= 220 else l[:219] + "…" for l in lines[:max_lines]]
    if len(lines) > max_lines:
        out.append("… +%d linhas" % (len(lines) - max_lines))
    return "\n".join(out)


def tool_call(command):
    """Se `command` chama a ferramenta do app, retorna (verbo, resto); senão None."""
    m = _TOOL_RE.search(command or "")
    if not m:
        return None
    rest = m.group(1).strip()
    return (rest.split(None, 1)[0].lower() if rest else ""), rest


def describe_tool_call(verb, rest):
    """(tipo, texto) de uma chamada da ferramenta do app, no estilo Ferramenta(argumento)."""
    if verb == "note":
        return "nota", "Nota(%s)" % short(rest[4:].strip(), 160)
    if verb in ("done", "fail"):
        return "fim", "Encerrar(%s)" % short(rest, 160)
    if verb == "hook":
        return "hook", ""
    return "tela", "Tela(%s)" % short(rest, 200)


def describe_generic(name, inp):
    """(tipo, texto) para uma ferramenta qualquer: Nome(argumento mais informativo)."""
    inp = inp if isinstance(inp, dict) else {}
    for key in ("file_path", "path", "pattern", "url", "query", "description", "prompt",
                "command"):
        if inp.get(key):
            return "outro", "%s(%s)" % (name, short(str(inp[key]), 200))
    return "outro", "%s()" % name


def is_shot(path):
    """`path` é um screenshot desta execução?"""
    try:
        norm = lambda p: os.path.normcase(os.path.normpath(p))
        return norm(os.path.dirname(str(path))) == norm(config.SHOTS_DIR)
    except Exception:
        return False


def is_batch(exe):
    """O executável é um lote do Windows (.cmd/.bat)? Nesse caso quem o roda é
    o cmd.exe, que corta argumentos em quebras de linha e interpreta % & ^ —
    textos longos têm de ir por arquivo, nunca por argumento."""
    return config.IS_WINDOWS and str(exe).lower().endswith((".cmd", ".bat"))


class Launch:
    """Como iniciar uma rodada: a linha de comando e o que escrever no stdin
    (None = stdin fechado)."""

    def __init__(self, cmd, stdin=None):
        self.cmd = cmd
        self.stdin = stdin


class Provider:
    name = ""               # valor em settings["agent"]
    label = ""              # nome mostrado ao usuário
    binary = ""             # executável (nome no PATH ou caminho)
    bin_env = ""            # variável de ambiente que troca o executável
    docs = ""               # onde instalar
    login = ""              # como autenticar
    tool_events = True      # o stdout descreve cada ferramenta usada (senão o
                            # servidor registra as chamadas do ritool)
    supports_effort = False
    supports_budget = False
    shot_max_side = None    # maior lado (px) que o agente lê sem reduzir a imagem
    read_tool = "leitura de arquivos"
    shell_tool = "shell"

    # ------------------------------------------------------------ executável
    def extra_dirs(self):
        """Pastas de instalação comuns que podem não estar no PATH deste app."""
        home = os.path.expanduser("~")
        dirs = [os.path.join(home, ".local", "bin")]
        if config.IS_WINDOWS:
            for var, tail in (("APPDATA", ("npm",)),
                              ("LOCALAPPDATA", ("Microsoft", "WinGet", "Links"))):
                if os.environ.get(var):
                    dirs.append(os.path.join(os.environ[var], *tail))
        else:
            dirs += [os.path.join(home, "bin"), os.path.join(home, ".npm-global", "bin"),
                     "/usr/local/bin", "/opt/homebrew/bin"]
        return dirs

    def executable(self):
        """Caminho completo do executável, ou None se não estiver instalado."""
        name = os.path.expanduser(os.path.expandvars(self.binary))
        found = shutil.which(name)
        if found:
            return found
        if os.path.dirname(name):               # caminho explícito que não existe
            return None
        exts = (".exe", ".cmd", ".bat") if config.IS_WINDOWS else ("",)
        for d in self.extra_dirs():
            for ext in exts:
                cand = os.path.join(d, name + ext)
                if os.path.isfile(cand) and (config.IS_WINDOWS or os.access(cand, os.X_OK)):
                    return cand
        return None

    def available(self):
        return self.executable() is not None

    def missing_message(self):
        return ("executável '%s' não encontrado — instale o %s (%s) ou defina %s"
                % (self.binary, self.label, self.docs, self.bin_env))

    def failure_hint(self):
        """Dica mostrada quando o agente sai com erro."""
        return ""

    # ------------------------------------------------------------- parâmetros
    def model(self, settings):
        """Modelo pedido pelo usuário ("" = o padrão do próprio CLI)."""
        custom = str(settings.get(self.name + "_model_custom") or "").strip()
        return custom or settings.get(self.name + "_model") or ""

    def new_session_id(self):
        """Identificador da conversa a criar (None se só o CLI o define)."""
        return None

    def resumable_id(self, run):
        """Identificador para um próximo pedido retomar esta conversa (None =
        o agente retoma "a mais recente da pasta")."""
        return run.session_id

    # ------------------------------------------------------------ o que varia
    def prepare(self, run):
        """Antes da primeira rodada."""

    def first_message(self, run):
        raise NotImplementedError

    def continue_message(self, run):
        raise NotImplementedError

    def launch(self, run, message, resume):
        """Launch desta rodada. `resume`: continuar a conversa já existente."""
        raise NotImplementedError

    def env(self, run, env):
        """Ajustes no ambiente do processo."""
        return env

    def round_started(self, run, proc):
        """O processo da rodada acabou de nascer."""

    def on_line(self, run, line):
        """Uma linha do stdout do agente."""

    def round_ended(self, run, rc):
        """O processo da rodada terminou com código `rc`."""

    def fallback_resume(self, run):
        """A rodada falhou logo ao retomar a conversa: há outro jeito de
        retomar? Se True, a rodada é refeita."""
        return False

    def on_hook(self, run, event, payload):
        """Aviso de um hook do agente (quando ele tem hooks)."""

    def cleanup(self, run):
        """Depois da última rodada (sempre chamado)."""
