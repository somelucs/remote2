# -*- coding: utf-8 -*-
"""
As duas (e únicas) janelas nativas do app, em Tk — a mesma interface no
Windows e no Linux:

  PromptBar     campo de texto na parte inferior da tela, onde o usuário
                digita o pedido para o agente (Claude Code ou Devin)
  ControlPanel  painel "Controle" no canto superior direito: status, o que o
                agente está executando/lendo e os parâmetros (os mesmos do site)

SEMPRE VISÍVEIS: as janelas não têm moldura nem botão na barra de tarefas e
ficam por cima de tudo ("override-redirect" + topmost), então não podem ser
minimizadas, fechadas ou cobertas. Um vigia ainda as reergue periodicamente,
caso outra janela do mesmo tipo (menus, dicas) passe por cima.

Onde o sistema muda o comportamento disso (make_overlay):
  - Windows e X11: override-redirect. No X11 esse tipo de janela não recebe o
    teclado sozinho; por isso todo clique nelas força o foco (focus_force).
  - Wayland (Tk roda via XWayland): override-redirect NUNCA recebe o teclado;
    usa-se uma janela administrada do tipo "dock".

O que mais depende do sistema fica em setup_look(): a fonte (Segoe UI no
Windows, Ubuntu no Ubuntu...), a escala da interface (DPI) e a área de todas
as telas, usada para manter as janelas visíveis com vários monitores.

MOVER / OCULTAR: as duas janelas são arrastáveis com o mouse (pelas áreas sem
controles) e têm um botão "–" que as recolhe numa bolha pequena, também
arrastável; um clique na bolha restaura a janela. Posição e estado ficam em
data/ui.json e são restaurados ao reabrir o app.

AGENTE / MODELO / ESFORÇO: escolhidos numa pílula no campo de pedido
("Claude · Opus · Alto ▾"), que abre um menu no estilo dos sites de IA
(AgentPicker). É ali que o usuário decide entre o Claude Code e o Devin.

O Tk só pode ser tocado na thread principal: nada aqui é chamado de outras
threads; a interface consulta o `core` a cada POLL_MS.
"""

import os
import json
import time
import subprocess
import tkinter as tk
import tkinter.font as tkfont
import webbrowser

import agents
import config
import procutil

POLL_MS = 120
WATCH_MS = 700
MAX_LOG_LINES = 1500
DRAG_THRESHOLD = 4        # px: abaixo disso um arraste conta como clique

BG, PANEL, FIELD, LINE = "#0d1424", "#131c31", "#0a1020", "#26365a"
TXT, MUTED, ACCENT = "#dbe6fb", "#7f93b6", "#22d3ee"
GREEN, RED, AMBER = "#34d399", "#f87171", "#fbbf24"
HOVER = "#1c2947"

# definidos por setup_look() antes de qualquer widget existir
SANS, MONO = "Helvetica", "Courier"
SCALE = 1.0
BOUNDS = (0, 0, 1920, 1080)        # (esq, topo, dir, base) de todas as telas

FONT_CANDIDATES = {
    "Windows": (["Segoe UI"], ["Cascadia Mono", "Consolas"]),
    "macOS": (["Helvetica Neue"], ["Menlo"]),
    "Linux": (["Ubuntu Sans", "Ubuntu", "Noto Sans", "Cantarell", "Adwaita Sans",
               "DejaVu Sans", "Liberation Sans"],
              ["Ubuntu Sans Mono", "Ubuntu Mono", "Noto Sans Mono", "Adwaita Mono",
               "DejaVu Sans Mono", "Liberation Mono"]),
}

STATE_LOOK = {      # estado -> (texto, cor)
    "idle": ("Pronto", MUTED), "running": ("Executando", ACCENT),
    "done": ("Concluído", GREEN), "failed": ("Não concluído", RED),
    "stopped": ("Interrompido", AMBER), "error": ("Erro", RED),
}


# =============================================================================
# Aparência por sistema: fonte, escala (DPI) e área das telas
# =============================================================================
def S(n):
    """Pixels de projeto (a 96 dpi) -> pixels desta tela."""
    return int(round(n * SCALE))


def font(size, bold=False, mono=False):
    return (MONO if mono else SANS, -max(1, S(size)), "bold" if bold else "normal")


def _xft_dpi():
    """Xft.dpi do servidor X: é onde o GNOME (X11 e XWayland) publica a escala."""
    try:
        out = subprocess.run(["xrdb", "-query"], capture_output=True, text=True,
                             timeout=2, **procutil.popen_hidden()).stdout
    except Exception:
        return None
    for line in out.splitlines():
        if line.lower().startswith("xft.dpi"):
            try:
                return float(line.split(":", 1)[1].strip())
            except (IndexError, ValueError):
                return None
    return None


def _detect_scale(root):
    env = os.environ.get("RI_UI_SCALE", "").replace(",", ".").strip()
    if env:
        try:
            return min(4.0, max(0.5, float(env)))
        except ValueError:
            pass
    dpi = 96.0
    try:
        if config.IS_LINUX:
            dpi = _xft_dpi() or 96.0
        else:                       # Windows/macOS: o Tk já conhece o DPI da tela
            dpi = float(root.winfo_fpixels("1i"))
    except Exception:
        pass
    return min(4.0, max(1.0, round(dpi / 96.0 * 4) / 4.0))     # passos de 25 %


def _tk_bounds(root):
    """Área que reúne todas as telas, nas coordenadas do Tk."""
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    try:                            # no Windows a "raiz virtual" cobre todos os monitores
        vx, vy = root.winfo_vrootx(), root.winfo_vrooty()
        vw, vh = root.winfo_vrootwidth(), root.winfo_vrootheight()
        if vw >= sw and vh >= sh:
            return (vx, vy, vx + vw, vy + vh)
    except tk.TclError:
        pass
    return (0, 0, sw, sh)


def setup_look(root):
    """Escolhe fonte, escala e limites das telas. Chamar antes de criar widgets."""
    global SANS, MONO, SCALE, BOUNDS
    SCALE = _detect_scale(root)
    BOUNDS = _tk_bounds(root)
    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        families = set()
    sans, mono = FONT_CANDIDATES.get(config.OS_NAME, FONT_CANDIDATES["Linux"])
    SANS = next((f for f in sans if f in families), "Helvetica")
    MONO = next((f for f in mono if f in families), "Courier")


def _work_area(area):
    """Área útil do monitor `area` (sem a barra de tarefas), quando o sistema informa."""
    if not config.IS_WINDOWS:
        return area
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.WinDLL("user32")     # instância própria: os protótipos não
        user32.MonitorFromPoint.restype = ctypes.c_void_p   # vazam para outras bibliotecas
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
        center = wintypes.POINT(area["left"] + area["width"] // 2,
                                area["top"] + area["height"] // 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(user32.MonitorFromPoint(center, 2), ctypes.byref(info)):
            r = info.rcWork
            if r.right > r.left and r.bottom > r.top:
                return {"left": r.left, "top": r.top,
                        "width": r.right - r.left, "height": r.bottom - r.top}
    except Exception:
        pass
    return area


class Button(tk.Label):
    """Botão plano (Label clicável): combina com o tema e nunca abre popups."""

    def __init__(self, parent, text, command, fg=TXT, bg=PANEL, size=12, bold=False,
                 padx=8, pady=3, on_right=None):
        super().__init__(parent, text=text, fg=fg, bg=bg, font=font(size, bold),
                         padx=S(padx), pady=S(pady), cursor="hand2")
        self._bg = bg
        self.bind("<Button-1>", lambda e: command())
        if on_right:
            self.bind("<Button-3>", lambda e: on_right())
        self.bind("<Enter>", lambda e: self.configure(bg=HOVER))
        self.bind("<Leave>", lambda e: self.configure(bg=self._bg))


def _on_wayland():
    return config.IS_LINUX and (
        bool(os.environ.get("WAYLAND_DISPLAY"))
        or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland")


def make_overlay(win, on_focus):
    """Configura `win` como janela sempre visível (ver o cabeçalho do módulo).

    No Wayland (Tk via XWayland) uma janela override-redirect NUNCA recebe o
    teclado: o compositor só entrega o foco ao XWayland quando uma janela
    administrada por ele está ativa, e override-redirect não é administrada.
    Lá usamos uma janela administrada do tipo "dock" (sem bordas, por cima e
    em todas as áreas de trabalho), que aceita o foco pedido no clique.
    No Windows e no X11 a override-redirect resolve.
    """
    managed = False
    if _on_wayland():
        for kind in ("dock", "splash"):
            try:
                win.attributes("-type", kind)
                managed = True
                break
            except tk.TclError:
                pass
    if not managed:
        win.overrideredirect(True)
    try:
        win.attributes("-topmost", True)
    except tk.TclError:
        pass
    win.configure(bg=LINE)                         # 1px de borda
    win.bind("<Button-1>", lambda e: on_focus(e), add="+")


def _clamp(x, y, w, h):
    """Mantém a janela inteira dentro da área das telas."""
    left, top, right, bottom = BOUNDS
    return (max(left, min(right - w, int(x))), max(top, min(bottom - h, int(y))))


def make_draggable(win, handles, on_click=None, on_end=None):
    """Arrastar `win` com o mouse por qualquer um dos widgets `handles`.

    Um clique sem arraste (menos de DRAG_THRESHOLD px) chama `on_click`; o
    fim de um arraste chama `on_end` (para salvar a posição).
    """
    st = {}

    def press(e):
        st.clear()
        st.update(dx=e.x_root - win.winfo_rootx(), dy=e.y_root - win.winfo_rooty(),
                  x0=e.x_root, y0=e.y_root, moved=False)

    def drag(e):
        if not st:
            return
        if not st["moved"] and \
                abs(e.x_root - st["x0"]) + abs(e.y_root - st["y0"]) < DRAG_THRESHOLD:
            return
        st["moved"] = True
        x, y = _clamp(e.x_root - st["dx"], e.y_root - st["dy"],
                      win.winfo_width(), win.winfo_height())
        win.geometry("+%d+%d" % (x, y))

    def release(e):
        if not st:
            return
        moved = st["moved"]
        st.clear()
        if moved:
            if on_end:
                win.after(120, on_end)
        elif on_click:
            on_click()

    for h in handles:
        h.bind("<Button-1>", press, add="+")
        h.bind("<B1-Motion>", drag, add="+")
        h.bind("<ButtonRelease-1>", release, add="+")
        h.configure(cursor="hand2" if on_click else "fleur")


class UiState:
    """Posição e estado (oculto/recolhido) das janelas, em data/ui.json."""

    def __init__(self):
        try:
            with open(config.UI_STATE_FILE, encoding="utf-8") as f:
                self.data = json.load(f)
            if not isinstance(self.data, dict):
                self.data = {}
        except Exception:
            self.data = {}

    def get(self, name):
        v = self.data.get(name)
        return v if isinstance(v, dict) else {}

    def set(self, name, value):
        self.data[name] = value
        try:
            os.makedirs(os.path.dirname(config.UI_STATE_FILE), exist_ok=True)
            with open(config.UI_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1)
        except OSError:
            pass


class Floating:
    """Base das duas janelas: arrastar, ocultar numa bolha e lembrar a posição.

    A subclasse define antes de chamar _setup_floating:
      win, ui, NAME      janela Tk, UiState e a chave no ui.json
      full, bubble       Frame do conteúdo normal e da bolha (não empacotados)
      ANCHOR             canto que fica parado ao ocultar/restaurar
      fixed_size         (w, h) da janela aberta, ou None = tamanho natural
    """
    ANCHOR = ("right", "top")
    fixed_size = None

    def _setup_floating(self, default_xy):
        self.collapsed = False
        self.full_size = None
        self.full.pack(fill="both", expand=True, padx=1, pady=1)
        saved = self.ui.get(self.NAME)
        x, y = default_xy
        sx, sy = saved.get("x"), saved.get("y")
        if isinstance(sx, int) and isinstance(sy, int) and \
                BOUNDS[0] <= sx < BOUNDS[2] - S(40) and \
                BOUNDS[1] <= sy < BOUNDS[3] - S(20):
            x, y = sx, sy
        self._place(x, y, self.fixed_size)

    def _req(self):
        self.win.update_idletasks()
        return self.win.winfo_reqwidth(), self.win.winfo_reqheight()

    def _place(self, x, y, size):
        """Posiciona a janela; size=None deixa o Tk usar o tamanho natural."""
        w, h = size or self._req()
        x, y = _clamp(x, y, w, h)
        if size:
            self.win.geometry("%dx%d+%d+%d" % (w, h, x, y))
        else:
            self.win.geometry("")
            self.win.geometry("+%d+%d" % (x, y))

    def _anchored(self, x, y, w, h, nw, nh):
        """Novo canto superior esquerdo ao trocar de (w, h) para (nw, nh)."""
        return (x + w - nw if self.ANCHOR[0] == "right" else x,
                y + h - nh if self.ANCHOR[1] == "bottom" else y)

    def collapse(self):
        """Oculta a janela, deixando só a bolha no lugar."""
        if self.collapsed:
            return
        self.win.update_idletasks()
        x, y = self.win.winfo_rootx(), self.win.winfo_rooty()
        w, h = self.win.winfo_width(), self.win.winfo_height()
        self.full_size = (w, h)
        self.full.pack_forget()
        self.bubble.pack(fill="both", expand=True, padx=1, pady=1)
        self.collapsed = True
        bw, bh = self._req()
        self._place(*self._anchored(x, y, w, h, bw, bh),
                    size=(bw, bh) if self.fixed_size else None)
        self._collapsed_changed()
        self.win.after(150, self._save)

    def expand(self):
        """Restaura a janela a partir da bolha."""
        if not self.collapsed:
            return
        self.win.update_idletasks()
        x, y = self.win.winfo_rootx(), self.win.winfo_rooty()
        bw, bh = self.win.winfo_width(), self.win.winfo_height()
        self.bubble.pack_forget()
        self.full.pack(fill="both", expand=True, padx=1, pady=1)
        self.collapsed = False
        w, h = self.fixed_size or self._req()
        self._place(*self._anchored(x, y, bw, bh, w, h), size=self.fixed_size)
        self._collapsed_changed()
        self.win.after(150, self._save)

    def _collapsed_changed(self):
        pass

    def _extra_state(self):
        return {}

    def _save(self):
        try:
            x, y = self.win.winfo_rootx(), self.win.winfo_rooty()
            if self.collapsed and self.full_size:      # guarda a posição da janela aberta
                x, y = self._anchored(x, y, self.win.winfo_width(),
                                      self.win.winfo_height(), *self.full_size)
        except tk.TclError:
            return
        self.ui.set(self.NAME, dict(x=int(x), y=int(y), collapsed=self.collapsed,
                                    **self._extra_state()))


# =============================================================================
# Seletor de agente, modelo e esforço (no campo de pedido)
# =============================================================================
class AgentPicker:
    """Pílula "Claude · Opus · Alto ▾" que abre um menu como o dos sites de IA.

    No topo, o AGENTE (Claude Code ou Devin) num controle segmentado; abaixo,
    a lista de modelos DESSE agente, com descrição e ✓ no atual; por fim o
    esforço, só para o agente que tem essa opção. Trocar de agente refaz o
    menu no lugar. Escolher um modelo fecha o menu; fecha também com Esc,
    clicando fora ou na própria pílula."""

    WIDTH = 340

    def __init__(self, parent, root, core, on_close=None):
        self.root, self.core, self.on_close = root, core, on_close
        self.aspec = config.SETTINGS_BY_KEY["agent"]
        self.espec = config.SETTINGS_BY_KEY["effort"]
        self.pill = Button(parent, "", self.toggle, fg=TXT, bg=FIELD, size=12,
                           padx=10, pady=5)
        self.popup = None
        self.body = None
        self.rev = -1
        self.shown_agent = None  # agente para o qual o menu aberto foi montado
        self.agent_segs = {}     # agente -> Label
        self.checks = {}         # modelo -> rótulo do ✓
        self.segs = {}           # esforço -> Label
        self.agent_desc = self.effort_desc = None
        root.bind_all("<Button-1>", self._click_anywhere, add="+")

    # -------------------------------------------------------------- textos
    def _model_spec(self, agent):
        return config.SETTINGS_BY_KEY[agent + "_model"]

    def _label(self):
        agent = self.core.get("agent")
        parts = [self.aspec.get("short", {}).get(agent, agent)]
        custom = self.core.get(agent + "_model_custom").strip()
        model = self.core.get(agent + "_model")
        if custom:
            parts.append(custom if len(custom) <= 20 else custom[:19] + "…")
        elif model:
            parts.append(dict(self._model_spec(agent)["choices"]).get(model, model))
        effort = self.core.get("effort")
        if effort and agents.get(agent).supports_effort:
            parts.append(self.espec.get("short", {}).get(effort, effort))
        return " · ".join(parts) + "  ▾"

    def refresh(self):
        if self.rev == self.core.settings_rev:
            return
        self.rev = self.core.settings_rev
        self.pill.configure(text=self._label())
        if self.popup:
            if self.shown_agent != self.core.get("agent"):
                self._fill()
            else:
                self._paint()

    def _set(self, key, value):
        try:
            self.core.update_settings({key: value})
        except ValueError as e:
            self.core.log("error", str(e))
        self.refresh()

    # ---------------------------------------------------------------- menu
    def toggle(self):
        if self.popup:
            self.close()
        else:
            self.open()

    def open(self):
        p = self.popup = tk.Toplevel(self.root)
        make_overlay(p, lambda e: p.focus_force())
        self.body = tk.Frame(p, bg=PANEL)
        self.body.pack(fill="both", expand=True, padx=1, pady=1)
        self._fill()
        p.bind("<Escape>", lambda e: self.close())
        p.bind("<FocusOut>", lambda e: self.root.after(150, self._check_focus))
        p.after(60, p.focus_force)

    def _title(self, text, top=10):
        tk.Label(self.body, text=text, fg=MUTED, bg=PANEL, font=font(11, True),
                 anchor="w").pack(fill="x", padx=S(14), pady=(S(top), S(6)))

    def _note(self, text, fg=MUTED, pady=(6, 12)):
        label = tk.Label(self.body, text=text, fg=fg, bg=PANEL, font=font(11), anchor="w",
                         justify="left", wraplength=S(self.WIDTH - 30))
        label.pack(fill="x", padx=S(14), pady=(S(pady[0]), S(pady[1])))
        return label

    def _segmented(self, choices, labels, on_pick, hover, group):
        seg = tk.Frame(self.body, bg=FIELD, highlightthickness=1, highlightbackground=LINE)
        seg.pack(fill="x", padx=S(14))
        out = {}
        for i, (value, label) in enumerate(choices):
            b = tk.Label(seg, text=labels.get(value, label), font=font(12), pady=S(5),
                         cursor="hand2")
            b.grid(row=0, column=i, sticky="nsew", padx=2, pady=2)
            seg.columnconfigure(i, weight=1, uniform=group)
            b.bind("<Button-1>", lambda e, v=value: on_pick(v))
            b.bind("<Enter>", lambda e, v=value: hover(v, True))
            b.bind("<Leave>", lambda e, v=value: hover(v, False))
            out[value] = b
        return out

    def _fill(self):
        """(Re)monta o conteúdo do menu para o agente atual."""
        body = self.body
        for w in body.winfo_children():
            w.destroy()
        agent = self.shown_agent = self.core.get("agent")
        provider = agents.get(agent)

        # ---- agente ---------------------------------------------------------
        self._title("Agente")
        self.agent_segs = self._segmented(
            self.aspec["choices"], {}, lambda v: self._set("agent", v),
            self._hover_agent, "agent")
        self.agent_desc = self._note("", pady=(6, 8))
        tk.Frame(body, bg=LINE, height=1).pack(fill="x")

        # ---- modelo ---------------------------------------------------------
        mspec = self._model_spec(agent)
        self._title("Modelo")
        descs = mspec.get("descriptions", {})
        self.checks = {}
        for value, label in mspec["choices"]:
            row = tk.Frame(body, bg=PANEL, cursor="hand2")
            row.pack(fill="x", padx=S(4))
            row.columnconfigure(0, weight=1)
            name = tk.Label(row, text=label, fg=TXT, bg=PANEL, font=font(13, True),
                            anchor="w", cursor="hand2")
            name.grid(row=0, column=0, sticky="w", padx=(S(10), S(6)), pady=(S(5), 0))
            desc = tk.Label(row, text=descs.get(value, ""), fg=MUTED, bg=PANEL,
                            font=font(11), anchor="w", cursor="hand2")
            desc.grid(row=1, column=0, sticky="w", padx=(S(10), S(6)), pady=(0, S(5)))
            check = tk.Label(row, text="", fg=ACCENT, bg=PANEL, font=font(14, True),
                             cursor="hand2")
            check.grid(row=0, column=1, rowspan=2, padx=(S(6), S(12)))
            parts = (row, name, desc, check)
            for w in parts:
                w.bind("<Button-1>", lambda e, v=value: self._pick_model(v))
                w.bind("<Enter>", lambda e, ws=parts: [x.configure(bg=HOVER) for x in ws])
                w.bind("<Leave>", lambda e, ws=parts: [x.configure(bg=PANEL) for x in ws])
            self.checks[value] = check
        custom = self.core.get(agent + "_model_custom").strip()
        if custom:
            self._note("Em uso: o modelo exato definido no site (%s). Apague-o lá "
                       "para voltar a escolher aqui." % custom, fg=AMBER, pady=(4, 6))
        tk.Frame(body, bg=LINE, height=1).pack(fill="x", pady=(S(6), 0))

        # ---- esforço --------------------------------------------------------
        self.segs, self.effort_desc = {}, None
        if provider.supports_effort:
            self._title("Esforço de raciocínio")
            self.segs = self._segmented(
                self.espec["choices"], self.espec.get("short", {}),
                lambda v: self._set("effort", v), self._hover_effort, "effort")
            self.effort_desc = self._note("")
        else:
            self._note("O %s não tem opção de esforço na linha de comando: o nível "
                       "é o configurado no próprio CLI." % provider.label, pady=(10, 12))

        self._paint()
        self._position()

    def _position(self):
        """Acima da pílula (o campo fica embaixo); abaixo se não couber."""
        p = self.popup
        p.update_idletasks()
        w, h = S(self.WIDTH), p.winfo_reqheight()
        px = self.pill.winfo_rootx() + self.pill.winfo_width() - w
        py = self.pill.winfo_rooty() - h - S(10)
        if py < BOUNDS[1]:
            py = self.pill.winfo_rooty() + self.pill.winfo_height() + S(10)
        px, py = _clamp(px, py, w, h)
        p.geometry("%dx%d+%d+%d" % (w, h, px, py))

    def _paint(self):
        agent = self.core.get("agent")
        provider = agents.get(agent)
        for value, b in self.agent_segs.items():
            if value == agent:
                b.configure(bg=ACCENT, fg="#03121f", font=font(12, True))
            else:
                b.configure(bg=FIELD, fg=TXT, font=font(12))
        if provider.available():
            self.agent_desc.configure(
                text=self.aspec.get("descriptions", {}).get(agent, ""), fg=MUTED)
        else:
            self.agent_desc.configure(
                text="Comando `%s` não encontrado. Instale o %s (%s) ou defina %s."
                     % (provider.binary, provider.label, provider.docs, provider.bin_env),
                fg=AMBER)
        custom = self.core.get(agent + "_model_custom").strip()
        model = self.core.get(agent + "_model")
        for value, check in self.checks.items():
            check.configure(text="✓" if value == model and not custom else "")
        effort = self.core.get("effort")
        for value, b in self.segs.items():
            if value == effort:
                b.configure(bg=ACCENT, fg="#03121f", font=font(12, True))
            else:
                b.configure(bg=FIELD, fg=TXT, font=font(12))
        if self.effort_desc is not None:
            self.effort_desc.configure(
                text=self.espec.get("descriptions", {}).get(effort, ""))

    def _hover_agent(self, value, inside):
        if value != self.core.get("agent") and value in self.agent_segs:
            self.agent_segs[value].configure(bg=HOVER if inside else FIELD)

    def _hover_effort(self, value, inside):
        if value != self.core.get("effort") and value in self.segs:
            self.segs[value].configure(bg=HOVER if inside else FIELD)

    def _pick_model(self, value):
        self._set(self.core.get("agent") + "_model", value)
        self.close()

    def _check_focus(self):
        if not self.popup:
            return
        try:
            f = self.popup.focus_get()
            inside = f is not None and f.winfo_toplevel() is self.popup
        except (KeyError, tk.TclError):
            inside = False
        if not inside:
            self.close(refocus=False)

    def _click_anywhere(self, event):
        """Clique em outra janela do app (fora do menu e da pílula) fecha o menu."""
        if not self.popup or event.widget is self.pill:
            return
        try:
            if event.widget.winfo_toplevel() is not self.popup:
                self.close(refocus=False)
        except (AttributeError, tk.TclError):
            pass

    def close(self, refocus=True):
        if not self.popup:
            return
        p, self.popup = self.popup, None
        self.body = None
        self.agent_segs, self.checks, self.segs = {}, {}, {}
        self.agent_desc = self.effort_desc = None
        try:
            p.destroy()
        except tk.TclError:
            pass
        if refocus and self.on_close:
            self.on_close()

    def lift(self):
        if self.popup:
            try:
                self.popup.lift()
                self.popup.attributes("-topmost", True)
            except tk.TclError:
                pass


# =============================================================================
# Campo de pedido (parte inferior da tela)
# =============================================================================
class PromptBar(Floating):
    HEIGHT = 54
    NAME = "bar"
    ANCHOR = ("right", "bottom")       # a bolha fica onde estava o botão "–"

    def __init__(self, root, core, area, ui):
        self.root = self.win = root
        self.core, self.ui = core, ui
        self.recall = None                 # posição ao navegar nos pedidos anteriores
        make_overlay(root, self._focus)

        height = S(self.HEIGHT)
        w = max(S(640), min(S(920), int(area["width"] * 0.5)))
        w = min(w, max(S(320), area["width"] - S(24)))
        self.fixed_size = (w, height)

        # ---- conteúdo normal -----------------------------------------------
        self.full = body = tk.Frame(root, bg=PANEL)

        self.grip = tk.Label(body, text="●", fg=MUTED, bg=PANEL, font=font(13), padx=S(12))
        self.grip.pack(side="left", fill="y")

        Button(body, "–", self.collapse, fg=MUTED, bg=PANEL, size=15,
               padx=8).pack(side="right", padx=(0, S(6)), pady=S(9))
        self.button = Button(body, "Enviar", self._button, fg="#03121f", bg=ACCENT,
                             size=13, bold=True, padx=16, pady=6)
        self.button.pack(side="right", padx=(S(8), S(4)), pady=S(9))
        self.picker = AgentPicker(body, root, core, on_close=self._focus)
        self.picker.pill.pack(side="right", padx=(S(8), 0), pady=S(9))

        self.text = tk.StringVar()
        self.entry = tk.Entry(
            body, textvariable=self.text, font=font(15), bg=FIELD, fg=TXT,
            insertbackground=ACCENT, relief="flat", highlightthickness=1,
            highlightbackground=LINE, highlightcolor=ACCENT,
            disabledbackground=FIELD, disabledforeground=MUTED)
        self.entry.pack(side="left", fill="both", expand=True, pady=S(9), ipady=S(4))

        # ---- bolha (campo oculto) --------------------------------------------
        self.bubble = tk.Frame(root, bg=PANEL)
        self.bubble_icon = tk.Label(self.bubble, text="●", fg=MUTED, bg=PANEL,
                                    font=font(13), padx=S(10))
        self.bubble_icon.pack(side="left")
        bubble_text = tk.Label(self.bubble, text="Pedir", fg=TXT, bg=PANEL,
                               font=font(12, True), pady=S(7))
        bubble_text.pack(side="left", padx=(0, S(12)))

        make_draggable(root, (self.grip, body), on_end=self._save)
        make_draggable(root, (self.bubble, self.bubble_icon, bubble_text),
                       on_click=self.expand, on_end=self._save)
        work = _work_area(area)             # acima da barra de tarefas, se houver
        self._setup_floating((area["left"] + (area["width"] - w) // 2,
                              work["top"] + work["height"] - height - S(22)))

        # texto de fundo do campo (dica / estado), some quando há texto digitado
        self.hint = tk.Label(self.entry, bg=FIELD, fg=MUTED, font=font(14), anchor="w")
        self.hint.bind("<Button-1>", self._focus)
        self.text.trace_add("write", lambda *a: self._place_hint())

        self.entry.bind("<Return>", self._submit)
        self.entry.bind("<KP_Enter>", self._submit)
        self.entry.bind("<Up>", lambda e: self._recall(-1))
        self.entry.bind("<Down>", lambda e: self._recall(+1))
        self._running = None
        self._hint_key = None
        self.refresh(core.status())

    def _collapsed_changed(self):
        self.picker.close()
        if not self.collapsed:
            self._focus()

    def _focus(self, event=None):
        self.root.focus_force()
        if not self.collapsed and str(self.entry["state"]) == "normal":
            self.entry.focus_set()

    def _place_hint(self):
        if self.text.get() and not self._running:
            self.hint.place_forget()
        else:
            self.hint.place(x=S(8), rely=0.5, anchor="w", relwidth=0.97)

    def _button(self):
        if self.core.running:
            self.core.stop("botão")
        else:
            self._submit()

    def _submit(self, event=None):
        prompt = self.text.get().strip()
        if not prompt or self.core.running:
            return "break"
        ok, err = self.core.start(prompt)
        if ok:
            self.text.set("")
            self.recall = None
        else:
            self.core.log("error", "Não foi possível iniciar: %s" % err)
        return "break"

    def _recall(self, step):
        prompts = [h.get("prompt", "") for h in self.core.history]
        if not prompts:
            return "break"
        pos = len(prompts) if self.recall is None else self.recall
        pos = max(0, min(len(prompts), pos + step))
        self.recall = pos
        self.text.set(prompts[pos] if pos < len(prompts) else "")
        self.entry.icursor("end")
        return "break"

    def refresh(self, st):
        running = st["running"]
        self.picker.refresh()
        if running and int(time.time() * 2) % 2:          # pisca enquanto executa
            self.grip.configure(fg=PANEL)
            self.bubble_icon.configure(fg=PANEL)
        else:
            color = STATE_LOOK[st["state"]][1]
            self.grip.configure(fg=color)
            self.bubble_icon.configure(fg=color)

        # a dica cita o agente: o que está rodando ou o escolhido para o próximo pedido
        label = st["agent_label"] if running else self.core.provider().label
        hint_key = (running, label, bool(self.core.get("stop_keys")))
        if hint_key != self._hint_key:
            self._hint_key = hint_key
            if running:
                keys = "Enter ou Espaço interrompem" if hint_key[2] \
                    else "use Parar para interromper"
                self.hint.configure(text="%s está executando…  %s" % (label, keys), fg=ACCENT)
            else:
                self.hint.configure(text="Peça algo ao %s e pressione Enter" % label, fg=MUTED)

        if running == self._running:
            return
        self._running = running
        if running:
            self.entry.configure(state="disabled")
            self.button.configure(text="Parar", bg=RED)
            self.button._bg = RED
            self.root.focus_set()
        else:
            self.entry.configure(state="normal")
            self.button.configure(text="Enviar", bg=ACCENT)
            self.button._bg = ACCENT
            if not self.collapsed:
                self._focus()                              # pronto para o próximo pedido
        self._place_hint()


# =============================================================================
# Painel "Controle" (canto superior direito)
# =============================================================================
class ControlPanel(Floating):
    WIDTH = 430
    BODY_HEIGHT = 404
    NAME = "panel"
    ANCHOR = ("right", "top")

    def __init__(self, root, core, area, ui):
        self.core, self.ui = core, ui
        self.win = tk.Toplevel(root)
        make_overlay(self.win, lambda e: self.win.focus_force())
        width = min(S(self.WIDTH), max(S(300), area["width"] - S(24)))
        self.width = width

        self.full = outer = tk.Frame(self.win, bg=PANEL, width=width)

        # ---- cabeçalho: título, estado, botões ---------------------------
        head = tk.Frame(outer, bg=PANEL)
        head.pack(fill="x", padx=S(10), pady=(S(8), S(2)))
        title = tk.Label(head, text="CONTROLE", fg=MUTED, bg=PANEL, font=font(11, True))
        title.pack(side="left")
        self.state = tk.Label(head, text="● Pronto", fg=MUTED, bg=PANEL, font=font(12, True))
        self.state.pack(side="left", padx=S(10))
        Button(head, "✕", self._quit, fg=MUTED, size=12).pack(side="right")
        Button(head, "–", self.collapse, fg=MUTED, size=14, padx=7).pack(side="right")
        self.fold = Button(head, "▾", self._toggle_fold, fg=MUTED, size=12)
        self.fold.pack(side="right")
        self.stop = Button(head, "■ Parar", lambda: core.stop("botão"), fg=RED,
                           size=12, bold=True)

        self.activity = tk.Label(outer, text="", fg=TXT, bg=PANEL, font=font(12),
                                 anchor="w", width=1)
        self.activity.pack(fill="x", padx=S(10))
        self.meta = tk.Label(outer, text="", fg=MUTED, bg=PANEL, font=font(11),
                             anchor="w", width=1)
        self.meta.pack(fill="x", padx=S(10), pady=(0, S(6)))
        make_draggable(self.win, (head, title, self.state, self.activity, self.meta),
                       on_end=self._save)

        # ---- corpo: abas Atividade / Parâmetros --------------------------
        self.body = tk.Frame(outer, bg=PANEL)
        self.body.pack(fill="both", expand=True)
        tabs = tk.Frame(self.body, bg=PANEL)
        tabs.pack(fill="x", padx=S(10))
        self.tabs = {}
        for key, label in (("log", "Atividade"), ("settings", "Parâmetros")):
            b = Button(tabs, label, lambda k=key: self._show(k), fg=MUTED, size=12, bold=True)
            b.pack(side="left", padx=(0, S(4)))
            self.tabs[key] = b
        Button(tabs, "Abrir site ↗", lambda: webbrowser.open(core.web_url),
               fg=ACCENT, size=12).pack(side="right")
        tk.Frame(self.body, bg=LINE, height=1).pack(fill="x", pady=(S(4), 0))

        self.pages = tk.Frame(self.body, bg=BG, width=width, height=S(self.BODY_HEIGHT))
        self.pages.pack(fill="both", expand=True)
        self.pages.pack_propagate(False)

        self.log = tk.Text(self.pages, bg=BG, fg=TXT, font=font(12, mono=True), wrap="word",
                           relief="flat", highlightthickness=0, padx=S(10), pady=S(8),
                           state="disabled", cursor="arrow", spacing1=1, spacing3=1)
        for tag, opts in {
            "user": {"foreground": ACCENT, "font": font(12, True, True),
                     "spacing1": S(8), "spacing3": S(4)},
            "bullet": {"foreground": GREEN}, "tool": {"foreground": TXT},
            "result": {"foreground": MUTED, "lmargin1": S(16), "lmargin2": S(34)},
            "text": {"foreground": "#b9c8e6", "font": font(12),
                     "spacing1": S(4), "spacing3": S(4)},
            "info": {"foreground": MUTED}, "note": {"foreground": ACCENT},
            "warn": {"foreground": AMBER, "lmargin1": S(16), "lmargin2": S(34)},
            "error": {"foreground": RED}, "done": {"foreground": GREEN},
            "stop": {"foreground": AMBER},
        }.items():
            self.log.tag_configure(tag, **opts)

        self.settings = tk.Frame(self.pages, bg=BG)
        self.controls = {}                 # chave -> função que mostra o valor atual
        self._build_settings()

        self.next_event = 0
        self.settings_rev = -1
        self.folded = False
        self._show("log")

        # ---- bolha (painel oculto): estado atual; clique restaura -----------
        self.bubble = tk.Frame(self.win, bg=PANEL)
        self.bubble_state = tk.Label(self.bubble, text="● Pronto", fg=MUTED, bg=PANEL,
                                     font=font(12, True), padx=S(12), pady=S(7))
        self.bubble_state.pack()
        make_draggable(self.win, (self.bubble, self.bubble_state),
                       on_click=self.expand, on_end=self._save)

        if ui.get(self.NAME).get("folded"):
            self._toggle_fold(save=False)
        self._setup_floating((area["left"] + area["width"] - width - S(16),
                              area["top"] + S(44)))

    # ------------------------------------------------------------------ abas
    def _show(self, key):
        self.log.pack_forget()
        self.settings.pack_forget()
        (self.log if key == "log" else self.settings).pack(fill="both", expand=True)
        for k, b in self.tabs.items():
            b.configure(fg=TXT if k == key else MUTED)

    def _toggle_fold(self, save=True):
        """Recolhe o painel para só o cabeçalho (continua visível)."""
        self.folded = not self.folded
        if self.folded:
            self.body.pack_forget()
        else:
            self.body.pack(fill="both", expand=True)
        self.fold.configure(text="▸" if self.folded else "▾")
        if save:
            self.win.after(150, self._save)

    def _extra_state(self):
        return {"folded": self.folded}

    def _quit(self):
        self.core.quit_requested = True

    # ----------------------------------------------------------- parâmetros
    def _build_settings(self):
        f = self.settings
        for spec in config.SETTINGS:
            if spec.get("panel") is False or spec.get("picker"):
                continue                           # só no site / no campo de pedido
            row = tk.Frame(f, bg=BG)
            row.pack(fill="x", padx=S(10), pady=(S(6), 0))
            tk.Label(row, text=spec["label"], fg=TXT, bg=BG, font=font(12),
                     anchor="w").pack(side="left")
            key, t = spec["key"], spec["type"]
            if t == "choice":
                self._choice(row, spec)
            elif t == "bool":
                self._toggle(row, key)
            else:
                self._stepper(row, spec)
        tk.Label(f, text="Agente, modelo e esforço: no campo de pedido.  Pasta de "
                         "trabalho, instruções extras e opções do Devin: no site.",
                 fg=MUTED, bg=BG, font=font(11), anchor="w", justify="left",
                 wraplength=self.width - S(24)).pack(fill="x", padx=S(10), pady=(S(10), 0))
        self.stop_info = tk.Label(f, text="", fg=MUTED, bg=BG, font=font(11), anchor="w",
                                  justify="left", wraplength=self.width - S(24))
        self.stop_info.pack(fill="x", padx=S(10), pady=(S(2), S(8)))

    def _set(self, key, value):
        try:
            self.core.update_settings({key: value})
        except ValueError as e:
            self.core.log("error", str(e))

    def _choice(self, row, spec):
        key, values = spec["key"], [c[0] for c in spec["choices"]]
        labels = dict(spec["choices"])

        def cycle(step):
            cur = self.core.get(key)
            i = values.index(cur) if cur in values else 0
            self._set(key, values[(i + step) % len(values)])

        b = Button(row, "", lambda: cycle(1), fg=ACCENT, bg=PANEL, size=12,
                   on_right=lambda: cycle(-1))
        b.pack(side="right")
        Button(row, "‹", lambda: cycle(-1), fg=MUTED, bg=BG, size=13, padx=5).pack(side="right")
        self.controls[key] = lambda v: b.configure(text=labels.get(v, v))

    def _toggle(self, row, key):
        b = Button(row, "", lambda: self._set(key, not self.core.get(key)), bg=PANEL, size=12)
        b.pack(side="right")
        self.controls[key] = lambda v: b.configure(
            text="Ligado" if v else "Desligado", fg=GREEN if v else MUTED)

    def _stepper(self, row, spec):
        key, step = spec["key"], spec.get("step", 1)

        def bump(sign):
            self._set(key, self.core.get(key) + sign * step)

        Button(row, "+", lambda: bump(+1), fg=ACCENT, bg=PANEL, size=13, padx=7).pack(side="right")
        value = tk.Label(row, text="", fg=TXT, bg=BG, font=font(12, mono=True), width=6)
        value.pack(side="right")
        Button(row, "−", lambda: bump(-1), fg=ACCENT, bg=PANEL, size=13, padx=7).pack(side="right")
        self.controls[key] = lambda v: value.configure(
            text=("%g" % v) if spec["type"] == "float" else str(v))

    # ------------------------------------------------------------ atualização
    def refresh(self, st):
        core = self.core
        label, color = STATE_LOOK[st["state"]]
        elapsed = ""
        if st["started"]:
            secs = int((st["ended"] or time.time()) - st["started"])
            elapsed = "  %d:%02d" % (secs // 60, secs % 60)
        self.state.configure(text="● %s%s" % (label, elapsed), fg=color)
        self.bubble_state.configure(text="● %s%s" % (label, elapsed), fg=color)
        if st["running"]:
            self.stop.pack(side="right", padx=(0, S(4)))
        else:
            self.stop.pack_forget()

        self.activity.configure(text=st["summary"] if not st["running"] and st["summary"]
                                else st["activity"])
        meta = []
        if st["started"]:
            meta.append(st["agent_label"])
        if st["round"] > 1:
            meta.append("rodada %d" % st["round"])
        if st["turns"]:
            meta.append("%d turnos" % st["turns"])
        if st["cost"]:
            meta.append("US$ %.2f" % st["cost"])
        if st["model"]:
            meta.append(st["model"])
        self.meta.configure(text=" · ".join(meta) or core.web_url)

        if self.settings_rev != core.settings_rev:
            self.settings_rev = core.settings_rev
            for key, show in self.controls.items():
                show(core.get(key))
            self.stop_info.configure(text="Parada por Enter/Espaço: %s." % core.stop_backend)

        events, self.next_event = core.events_since(self.next_event)
        if events:
            self._append(events)

    def _append(self, events):
        log = self.log
        at_end = log.yview()[1] > 0.999
        log.configure(state="normal")
        for ev in events:
            kind, text = ev["kind"], ev["text"]
            if kind == "user":
                log.insert("end", "> %s\n" % text, "user")
            elif kind == "tool":
                log.insert("end", "● ", "bullet")
                log.insert("end", text + "\n", "tool")
            elif kind in ("result", "warn"):
                log.insert("end", "⎿ " + text.replace("\n", "\n  ") + "\n", kind)
            elif kind == "note":
                log.insert("end", "✎ %s\n" % text, "note")
            elif kind == "done":
                log.insert("end", "✔ Concluído: %s\n" % text, "done")
            elif kind == "fail":
                log.insert("end", "✖ Não concluído: %s\n" % text, "error")
            elif kind == "error":
                log.insert("end", "✖ %s\n" % text, "error")
            elif kind == "stop":
                log.insert("end", "■ %s\n" % text, "stop")
            else:
                log.insert("end", text + "\n", kind if kind in ("text", "info") else "info")
        extra = int(log.index("end-1c").split(".")[0]) - MAX_LOG_LINES
        if extra > 0:
            log.delete("1.0", "%d.0" % (extra + 1))
        log.configure(state="disabled")
        if at_end:
            log.see("end")


# =============================================================================
# Aplicação
# =============================================================================
class App:
    def __init__(self, core):
        self.core = core
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Remote Interface")
        setup_look(self.root)

        area = self._screen_area()
        ui = UiState()
        self.bar = PromptBar(self.root, core, area, ui)
        self.panel = ControlPanel(self.root, core, area, ui)
        self.windows = (self.root, self.panel.win)
        self.root.deiconify()
        # janelas que estavam ocultas ao fechar o app voltam ocultas
        for f in (self.bar, self.panel):
            if ui.get(f.NAME).get("collapsed"):
                self.root.after(400, f.collapse)

        # Enter/Espaço durante a execução = parar (com o foco nestas janelas;
        # o hotkeys.py cobre o resto da tela quando disponível)
        self.root.bind_all("<KeyPress>", self._key, add="+")
        self.root.after(250, self.bar._focus)
        self.root.after(POLL_MS, self._poll)
        self.root.after(WATCH_MS, self._watch)

    def _screen_area(self):
        """Geometria do monitor onde as janelas ficam (o mesmo que o agente vê)."""
        b = self.core.backend
        try:
            if b and b.kind != "none":
                area = b.monitor(max(1, self.core.get("monitor")))
                if area["width"] > 0 and area["height"] > 0:
                    return area
        except Exception:
            pass
        return {"left": 0, "top": 0, "width": self.root.winfo_screenwidth(),
                "height": self.root.winfo_screenheight()}

    def _key(self, event):
        if event.keysym in ("Return", "KP_Enter", "space") and self.core.running:
            self.core.user_stop_key()
            return "break"

    def _poll(self):
        if self.core.quit_requested:
            self.quit()
            return
        try:
            st = self.core.status()
            self.bar.refresh(st)
            self.panel.refresh(st)
        except tk.TclError:
            pass
        self.root.after(POLL_MS, self._poll)

    def _watch(self):
        """Mantém as duas janelas visíveis e informa ao agente onde elas estão."""
        rects = []
        for w in self.windows:
            try:
                if not w.winfo_viewable():
                    w.deiconify()
                w.lift()
                w.attributes("-topmost", True)
                x, y = w.winfo_rootx(), w.winfo_rooty()
                rects.append((x, y, x + w.winfo_width(), y + w.winfo_height()))
            except tk.TclError:
                pass
        self.bar.picker.lift()                 # o menu aberto fica acima de tudo
        self.core.overlays = rects
        self.root.after(WATCH_MS, self._watch)

    def quit(self):
        self.core.quit_requested = True
        self.core.stop("botão")
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def run(self):
        self.root.mainloop()
