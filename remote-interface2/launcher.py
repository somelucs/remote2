# -*- coding: utf-8 -*-
"""
Atalho `ritool`: o comando curto que o agente digita no shell dele para chamar
o agent_cli.py (tela, mouse, teclado, notas, done/fail).

Por que um atalho em vez de `python agent_cli.py ...`:
  - o mesmo texto funciona em qualquer shell — bash/zsh no Linux, Git Bash e
    PowerShell no Windows (no PowerShell um caminho entre aspas nem é comando
    sem o operador `&`);
  - não depende de existir `python3` no PATH (no Windows normalmente não há):
    o atalho chama o mesmo interpretador que está rodando este app.

São dois arquivos em data/bin, recriados ao iniciar, e essa pasta entra na
frente do PATH do agente:
  ritool       script sh    (Linux, macOS, Git Bash)
  ritool.cmd   lote do cmd  (PowerShell e cmd.exe; só no Windows)

Os caminhos chegam de preferência por variáveis de ambiente (RI_PYTHON,
RI_AGENT_CLI, RI_AGENT_RUNTIME), definidas no processo do agente; os valores
embutidos nos arquivos são só o plano B, caso o shell não as herde.
"""

import os
import shlex

import config

SH_NAME = config.TOOL
CMD_NAME = config.TOOL + ".cmd"

_SH = """#!/bin/sh
# Gerado pelo Remote Interface (launcher.py); recriado a cada inicio.
# Atalho para o agent_cli.py, usado pelo agente de IA.
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL='*'
py=${RI_PYTHON:-}
[ -n "$py" ] || py=@PY@
cli=${RI_AGENT_CLI:-}
[ -n "$cli" ] || cli=@CLI@
if [ -z "${RI_AGENT_RUNTIME:-}" ]; then
  RI_AGENT_RUNTIME=@RUNTIME@
  export RI_AGENT_RUNTIME
fi
exec "$py" "$cli" "$@"
"""

_CMD = """@echo off
rem Gerado pelo Remote Interface (launcher.py); recriado a cada inicio.
rem Atalho para o agent_cli.py, usado pelo agente de IA.
setlocal
@PY@
@CLI@
@RUNTIME@
if not defined RI_AGENT_CLI (
  echo ERRO: variavel RI_AGENT_CLI ausente. Chame o agent_cli.py pelo caminho completo.
  exit /b 1
)
"%RI_PYTHON%" "%RI_AGENT_CLI%" %*
exit /b %ERRORLEVEL%
"""


def sh_path():
    return os.path.join(config.BIN_DIR, SH_NAME)


def cmd_path():
    return os.path.join(config.BIN_DIR, CMD_NAME)


def _cmd_default(var, value, fallback=""):
    """Linha `if not defined VAR set "VAR=valor"` — só para valores que o cmd
    lê sem ambiguidade (ASCII, sem os caracteres que ele interpreta)."""
    safe = bool(value) and all(32 <= ord(c) < 127 and c not in '%"!^&<>|' for c in value)
    value = value if safe else fallback
    return 'if not defined %s set "%s=%s"' % (var, var, value) if value else "rem (sem padrao para %s)" % var


def _write(path, text, newline, encoding, mode=None):
    try:
        with open(path, encoding=encoding, newline="") as f:
            same = f.read() == text.replace("\n", newline)
    except (OSError, UnicodeError):
        same = False
    if not same:
        with open(path, "w", encoding=encoding, newline=newline) as f:
            f.write(text)
    if mode is not None and not config.IS_WINDOWS:
        os.chmod(path, mode)


def ensure():
    """Cria/atualiza os atalhos em data/bin. Retorna a pasta."""
    os.makedirs(config.BIN_DIR, exist_ok=True)
    python = config.tool_python()
    sh = (_SH.replace("@PY@", shlex.quote(python))
          .replace("@CLI@", shlex.quote(config.AGENT_CLI))
          .replace("@RUNTIME@", shlex.quote(config.RUNTIME_FILE)))
    _write(sh_path(), sh, "\n", "utf-8", 0o755)
    if config.IS_WINDOWS:
        cmd = (_CMD.replace("@PY@", _cmd_default("RI_PYTHON", python, "python"))
               .replace("@CLI@", _cmd_default("RI_AGENT_CLI", config.AGENT_CLI))
               .replace("@RUNTIME@", _cmd_default("RI_AGENT_RUNTIME", config.RUNTIME_FILE)))
        _write(cmd_path(), cmd, "\r\n", "ascii")
    return config.BIN_DIR


def environment(env):
    """Acrescenta a `env` (dict) o que o atalho e o agent_cli.py usam."""
    env["RI_PYTHON"] = config.tool_python()
    env["RI_AGENT_CLI"] = config.AGENT_CLI
    env["RI_AGENT_RUNTIME"] = config.RUNTIME_FILE
    env["PATH"] = config.BIN_DIR + os.pathsep + env.get("PATH", "")
    return env


# ------------------------------------------------- como citar o atalho no prompt
def quoted_posix():
    """Caminho completo do atalho para bash/zsh (no Windows: Git Bash)."""
    path = sh_path()
    if config.IS_WINDOWS:
        path = path.replace("\\", "/")
    return shlex.quote(path)


def quoted_powershell():
    """Caminho completo do atalho para o PowerShell (com o operador &)."""
    return "& '%s'" % cmd_path().replace("'", "''")


def hook_command():
    """Comando para os hooks do Devin chamarem o atalho, sem depender do PATH.

    A documentação não diz qual shell roda os hooks no Windows; um caminho sem
    espaços vale tanto no PowerShell (o shell padrão do Devin lá) quanto no
    cmd.exe. Com espaços, só a forma do PowerShell é possível.
    """
    if not config.IS_WINDOWS:
        return shlex.quote(sh_path())
    path = cmd_path()
    return quoted_powershell() if " " in path else path
