# -*- coding: utf-8 -*-
"""
Terminal dedicado (PTY) entregue por um DataChannel próprio ("terminal").
"""

from config import *


# =============================================================================
# TERMINAL: shell real (PTY) entregue por um DataChannel DEDICADO ("terminal")
# =============================================================================
# A entrada (teclas/linhas) chega como TEXTO (JSON); a saída do shell é enviada
# como BINÁRIO (bytes crus), para não quebrar sequências UTF-8/ANSI no meio.
#
#   * Linux/macOS: usa o módulo 'pty' da stdlib -> suporte COMPLETO a programas
#     interativos (vim, htop, top, sudo, less, REPLs, etc.).
#   * Windows: usa pywinpty (ConPTY) se instalado -> também com suporte total.
#     Sem pywinpty, cai para cmd.exe via pipes: roda a maioria dos comandos,
#     mas TUIs interativas podem não funcionar (instale 'pip install pywinpty').
#
# AVISO: isto concede acesso de shell COMPLETO ao host (mesmo nível de confiança
# do restante do app). Já está protegido por login, mas use com responsabilidade.
class TerminalSession:
    def __init__(self, send_bytes, send_json, cols=80, rows=24):
        self.send_bytes = send_bytes       # callable(bytes) -> envia ao navegador
        self.send_json = send_json         # callable(dict)  -> envia controle
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        self.alive = True
        self.backend = None                # 'pty' | 'winpty' | 'pipe'
        self.proc = None
        self.master_fd = None
        self.pty = None
        try:
            if platform.system() == "Windows":
                self._start_windows()
            else:
                self._start_posix()
        except Exception as e:
            self.alive = False
            self._safe_json({"t": "info", "msg": "Falha ao iniciar terminal: %s" % e})
            self._safe_json({"t": "exit"})

    # ---------------------------- POSIX (pty) --------------------------------
    def _start_posix(self):
        import pty
        shell = os.environ.get("SHELL") or "/bin/bash"
        if not os.path.exists(shell):
            shell = "/bin/sh"
        self.master_fd, slave_fd = pty.openpty()
        self._winsize_posix(self.rows, self.cols)
        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        def _preexec():
            os.setsid()                       # nova sessão; o filho vira líder
            try:                              # torna o PTY a tty CONTROLADORA
                import fcntl as _f, termios as _t
                _f.ioctl(0, _t.TIOCSCTTY, 0)  # fd 0 já é o slave (via dup2)
            except Exception:
                pass
        self.proc = subprocess.Popen(
            [shell],
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            preexec_fn=_preexec, env=env,
            cwd=os.path.expanduser("~"), close_fds=True,
        )
        os.close(slave_fd)
        self.backend = "pty"
        threading.Thread(target=self._read_posix, daemon=True).start()
        threading.Thread(target=self._wait_proc, daemon=True).start()

    def _winsize_posix(self, rows, cols):
        import fcntl, termios, struct
        try:
            fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))
        except Exception:
            pass

    def _read_posix(self):
        import select
        while self.alive:
            try:
                r, _, _ = select.select([self.master_fd], [], [], 0.2)
            except Exception:
                break
            if self.master_fd in r:
                try:
                    data = os.read(self.master_fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                self.send_bytes(data)
        self._exit()

    # --------------------------- Windows -------------------------------------
    def _start_windows(self):
        try:
            import winpty  # pywinpty (ConPTY)
            self.pty = winpty.PtyProcess.spawn(
                os.environ.get("COMSPEC", "cmd.exe"),
                dimensions=(self.rows, self.cols),
            )
            self.backend = "winpty"
            threading.Thread(target=self._read_winpty, daemon=True).start()
        except Exception:
            self._safe_json({"t": "info", "msg":
                "pywinpty ausente: terminal básico (sem TUIs interativas). "
                "Para suporte total: pip install pywinpty"})
            self.proc = subprocess.Popen(
                os.environ.get("COMSPEC", "cmd.exe"),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, bufsize=0,
                cwd=os.path.expanduser("~"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.backend = "pipe"
            threading.Thread(target=self._read_pipe, daemon=True).start()
            threading.Thread(target=self._wait_proc, daemon=True).start()

    def _read_winpty(self):
        while self.alive:
            try:
                data = self.pty.read(65536)         # str
            except EOFError:
                break
            except Exception:
                break
            if data:
                self.send_bytes(data.encode("utf-8", "ignore"))
            else:
                if not self.pty.isalive():
                    break
                time.sleep(0.005)
        self._exit()

    def _read_pipe(self):
        try:
            fd = self.proc.stdout.fileno()
        except Exception:
            self._exit(); return
        while self.alive:
            try:
                data = os.read(fd, 65536)
            except Exception:
                break
            if not data:
                break
            self.send_bytes(data)
        self._exit()

    # ---------------------------- comum --------------------------------------
    def _wait_proc(self):
        try:
            if self.proc:
                self.proc.wait()
        except Exception:
            pass
        self._exit()

    def write(self, data: bytes):
        if not self.alive:
            return
        try:
            if self.backend == "pty":
                os.write(self.master_fd, data)
            elif self.backend == "winpty":
                self.pty.write(data.decode("utf-8", "ignore"))
            elif self.backend == "pipe":
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
        except Exception:
            pass

    def resize(self, cols, rows):
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        if self.backend == "pty":
            self._winsize_posix(self.rows, self.cols)
        elif self.backend == "winpty":
            try:
                self.pty.setwinsize(self.rows, self.cols)
            except Exception:
                pass

    def _safe_json(self, obj):
        try:
            self.send_json(obj)
        except Exception:
            pass

    def _exit(self):
        if not self.alive:
            return
        self.alive = False
        self._safe_json({"t": "exit"})

    def close(self):
        self.alive = False
        try:
            if self.backend == "pty":
                try:
                    os.close(self.master_fd)
                except Exception:
                    pass
                try:
                    import signal
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                except Exception:
                    try:
                        self.proc.terminate()
                    except Exception:
                        pass
            elif self.backend == "winpty":
                try:
                    self.pty.terminate(force=True)
                except Exception:
                    pass
            elif self.backend == "pipe":
                try:
                    self.proc.terminate()
                except Exception:
                    pass
        except Exception:
            pass


def handle_terminal(message, term_state, send_bytes, send_json):
    """Mensagens vindas do navegador pelo canal 'terminal'.

    Texto (JSON):  {"t":"start"|"in"|"resize"|"restart", ...}
    Binário:       tratado como entrada crua (raramente usado pelo cliente).
    """
    if isinstance(message, (bytes, bytearray)):
        sess = term_state.get("session")
        if sess:
            sess.write(bytes(message))
        return
    try:
        m = json.loads(message)
    except Exception:
        return
    t = m.get("t")
    cols = int(m.get("cols", 80) or 80)
    rows = int(m.get("rows", 24) or 24)

    if t == "start":
        if term_state.get("session") is None:
            term_state["session"] = TerminalSession(send_bytes, send_json, cols, rows)
    elif t == "in":
        sess = term_state.get("session")
        if sess:
            sess.write(m.get("d", "").encode("utf-8", "ignore"))
    elif t == "resize":
        sess = term_state.get("session")
        if sess:
            sess.resize(cols, rows)
    elif t == "restart":
        sess = term_state.get("session")
        if sess:
            sess.close()
        term_state["session"] = TerminalSession(send_bytes, send_json, cols, rows)
