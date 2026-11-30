# -*- coding: utf-8 -*-
"""
Processos, do mesmo jeito no Windows e no Linux: como iniciar o agente num
grupo próprio e como matar NA HORA o agente e tudo o que ele iniciou.

Com o `psutil` (biblioteca multiplataforma) a árvore de processos é percorrida
igual nos dois sistemas. Sem ele há um plano B por plataforma: `taskkill /T`
no Windows e /proc + grupo de processos no Linux.
"""

import os
import signal
import subprocess

import config

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)


def popen_isolated():
    """Argumentos do Popen para o agente nascer isolado deste app.

    Windows: grupo próprio (o Ctrl+C do console do app não o atinge) e sem
    janela de console — os shells que ele abrir herdam o console invisível.
    POSIX: sessão própria, o que também cria um grupo de processos só dele.
    """
    if config.IS_WINDOWS:
        return {"creationflags": _NEW_GROUP | _NO_WINDOW}
    return {"start_new_session": True}


def popen_hidden():
    """Argumentos do Popen para utilitários auxiliares não piscarem um console."""
    return {"creationflags": _NO_WINDOW} if config.IS_WINDOWS else {}


def _psutil():
    try:
        import psutil
        return psutil
    except Exception:
        return None


def kill_tree(pid):
    """Mata na hora o processo `pid` e todos os descendentes."""
    psutil = _psutil()
    procs, pids = [], []
    # os descendentes são levantados ANTES de matar o pai: depois eles ficam
    # órfãos e não dá mais para achá-los pelo parentesco
    if psutil is not None:
        try:
            root = psutil.Process(pid)
            procs = root.children(recursive=True) + [root]
        except psutil.Error:
            procs = []
    elif config.IS_WINDOWS:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, **popen_hidden())
        return
    else:
        pids = _descendants_proc(pid) + [pid]

    if not config.IS_WINDOWS:                # o grupo inteiro de uma vez
        try:
            pgid = os.getpgid(pid)
            if pgid != os.getpgid(0):        # nunca o grupo do próprio app
                os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    for p in procs:
        try:
            p.kill()
        except Exception:                    # já morreu / sem permissão
            pass
    for p in pids:
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass


def _descendants_proc(pid):
    """Descendentes de `pid` lendo o /proc (Linux, quando não há psutil)."""
    parents = {}
    try:
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    with open("/proc/%s/stat" % d) as f:
                        parents[int(d)] = int(f.read().rsplit(")", 1)[1].split()[1])
                except (OSError, ValueError, IndexError):
                    pass
    except OSError:
        return []
    found, i = [pid], 0
    while i < len(found):
        found += [p for p, pp in parents.items() if pp == found[i] and p not in found]
        i += 1
    return found[1:]
