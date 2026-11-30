# -*- coding: utf-8 -*-
"""
Configuração fixa (plataforma, caminhos, rede) e o ESQUEMA dos parâmetros.

Os parâmetros de SETTINGS aparecem tanto no app (painel "Controle" e seletor
do campo de pedido) quanto na aba "Configurações" do site: as interfaces são
geradas a partir desta lista, então um parâmetro novo só precisa ser declarado
aqui.

Nada neste arquivo depende do sistema operacional além das três constantes
IS_WINDOWS / IS_LINUX / IS_MAC, que o resto do código consulta quando precisa
de um caminho diferente por plataforma.
"""

import os
import sys

# ----------------------------------------------------------------- plataforma
IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
OS_NAME = "Windows" if IS_WINDOWS else "macOS" if IS_MAC else "Linux"

# ------------------------------------------------------------------- caminhos
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.path.expanduser(
    os.environ.get("RI_DATA_DIR") or os.path.join(BASE_DIR, "data")))
SHOTS_DIR = os.path.join(DATA_DIR, "shots")     # screenshots da execução atual
BIN_DIR = os.path.join(DATA_DIR, "bin")         # atalho `ritool` (launcher.py)
RUN_DIR = os.path.join(DATA_DIR, "run")         # arquivos temporários de cada pedido
WEB_DIR = os.path.join(BASE_DIR, "web")
AGENT_CLI = os.path.join(BASE_DIR, "agent_cli.py")
TOOL = "ritool"                                  # nome do comando que o agente digita

SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
NOTES_FILE = os.path.join(DATA_DIR, "notes.json")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
RUNTIME_FILE = os.path.join(DATA_DIR, "runtime.json")   # url+token p/ o agent_cli
UI_STATE_FILE = os.path.join(DATA_DIR, "ui.json")       # posição/ocultação das janelas

# ----------------------------------------------------------------------- rede
# Site: só na própria máquina por padrão. Para abrir na rede, defina RI_HOST
# (ex.: 0.0.0.0) E uma senha em RI_PASSWORD — sem senha o app recusa.
HOST = os.environ.get("RI_HOST", "127.0.0.1")
try:
    PORT = int(os.environ.get("RI_PORT", "8765"))
except ValueError:
    PORT = 8765
PASSWORD = os.environ.get("RI_PASSWORD", "")

# -------------------------------------------------------------------- agentes
# Executáveis dos dois CLIs (nome no PATH ou caminho completo).
CLAUDE_BIN = os.environ.get("RI_CLAUDE_BIN", "claude")
DEVIN_BIN = os.environ.get("RI_DEVIN_BIN", "devin")

MAX_EVENTS = 2000         # eventos de atividade mantidos em memória
MAX_HISTORY = 200         # pedidos guardados no histórico


def tool_python():
    """Interpretador que roda o agent_cli.py (o mesmo deste app).

    No Windows o `pythonw.exe` não serve: programas sem console não devolvem a
    saída ao shell do agente, então troca-se pelo `python.exe` vizinho.
    """
    exe = sys.executable or ("python" if IS_WINDOWS else "python3")
    if IS_WINDOWS and os.path.basename(exe).lower() == "pythonw.exe":
        alt = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.isfile(alt):
            exe = alt
    return exe


# ----------------------------------------------------------------- parâmetros
# type: choice | bool | int | float | text
# "panel": False -> só aparece no site (textos livres e opções avançadas)
# "picker": True -> no app fica no seletor do campo de pedido (não no Controle);
#                   "descriptions"/"short" são os textos desse seletor
# "agent": "x"   -> só vale para esse agente (as interfaces avisam/ocultam)
SETTINGS = [
    {"key": "agent", "label": "Agente", "type": "choice", "default": "claude",
     "choices": [["claude", "Claude Code"], ["devin", "Devin"]],
     "picker": True,
     "short": {"claude": "Claude", "devin": "Devin"},
     "descriptions": {"claude": "Claude Code, da Anthropic (comando claude)",
                      "devin": "Devin CLI, da Cognition (comando devin)"},
     "help": "Qual agente de IA cumpre os pedidos. Vale a partir do próximo pedido."},
    {"key": "mode", "label": "Modo", "type": "choice", "default": "auto",
     "choices": [["auto", "Tela + terminal"], ["tela", "Priorizar tela"],
                 ["terminal", "Só terminal"]],
     "help": "Tela + terminal: o agente escolhe o caminho mais direto. "
             "Só terminal: bloqueia screenshots, mouse e teclado."},
    {"key": "claude_model", "label": "Modelo do Claude Code", "type": "choice",
     "default": "", "agent": "claude", "picker": True,
     "choices": [["", "Padrão"], ["fable", "Fable"], ["opus", "Opus"],
                 ["sonnet", "Sonnet"], ["haiku", "Haiku"]],
     "descriptions": {"": "O modelo configurado no Claude Code",
                      "fable": "Para as tarefas mais longas e difíceis",
                      "opus": "Raciocínio profundo, tarefas complexas",
                      "sonnet": "Equilíbrio entre qualidade e velocidade",
                      "haiku": "O mais rápido e econômico"},
     "help": "Repassado como `claude --model` (Padrão = o configurado no claude)."},
    {"key": "devin_model", "label": "Modelo do Devin", "type": "choice",
     "default": "", "agent": "devin", "picker": True,
     "choices": [["", "Padrão"], ["adaptive", "Adaptive"], ["opus", "Opus"],
                 ["sonnet", "Sonnet"], ["swe", "SWE"], ["codex", "Codex"],
                 ["gpt", "GPT"], ["gemini", "Gemini"]],
     "descriptions": {"": "O modelo configurado no Devin",
                      "adaptive": "Roteador: escolhe o modelo a cada pedido",
                      "opus": "Claude Opus mais recente",
                      "sonnet": "Claude Sonnet mais recente",
                      "swe": "Família SWE, da Cognition",
                      "codex": "Codex mais recente, da OpenAI",
                      "gpt": "GPT mais recente, da OpenAI",
                      "gemini": "Gemini mais recente, do Google"},
     "help": "Repassado como `devin --model` (Padrão = o configurado no devin). "
             "Os nomes curtos apontam para a versão mais recente de cada família."},
    {"key": "effort", "label": "Esforço (Claude Code)", "type": "choice", "default": "",
     "agent": "claude", "picker": True,
     "choices": [["", "Padrão"], ["low", "Baixo"], ["medium", "Médio"],
                 ["high", "Alto"], ["xhigh", "Muito alto"], ["max", "Máximo"]],
     "short": {"": "Padrão", "low": "Baixo", "medium": "Médio", "high": "Alto",
               "xhigh": "Extra", "max": "Máx"},
     "descriptions": {"": "O nível configurado no Claude Code",
                      "low": "Responde rápido, raciocina pouco",
                      "medium": "Equilíbrio entre rapidez e cuidado",
                      "high": "Pensa mais antes de agir",
                      "xhigh": "Raciocínio extenso",
                      "max": "Raciocínio máximo (mais lento e caro)"},
     "help": "Quanto o modelo raciocina antes de agir (`claude --effort`). O Devin "
             "CLI não tem essa opção na linha de comando."},
    {"key": "keep_context", "label": "Manter contexto", "type": "bool",
     "default": False,
     "help": "O próximo pedido continua a mesma conversa do anterior (mesmo agente "
             "e mesma pasta)."},
    {"key": "stop_keys", "label": "Enter/Espaço param", "type": "bool",
     "default": True,
     "help": "Durante a execução, Enter ou Espaço interrompem o agente na hora."},
    {"key": "max_rounds", "label": "Rodadas máx.", "type": "int", "default": 3,
     "min": 1, "max": 10, "step": 1,
     "help": "Quantas vezes retomar o agente se ele parar sem concluir."},
    {"key": "shot_max_width", "label": "Largura do screenshot", "type": "int",
     "default": 1280, "min": 640, "max": 2560, "step": 160,
     "help": "Largura máxima (px) da imagem da tela enviada ao agente. Com o Devin "
             "o maior lado fica limitado a 1024 px, que é o que ele lê sem reduzir."},
    {"key": "monitor", "label": "Monitor", "type": "int", "default": 1,
     "min": 0, "max": 8, "step": 1,
     "help": "Monitor que o agente vê e controla (0 = todos juntos)."},
    {"key": "settle", "label": "Espera após ação (s)", "type": "float",
     "default": 0.6, "min": 0.0, "max": 5.0, "step": 0.2,
     "help": "Pausa entre uma ação e o screenshot automático seguinte."},
    {"key": "max_budget", "label": "Orçamento Claude (US$)", "type": "float",
     "default": 0.0, "min": 0.0, "max": 100.0, "step": 0.5, "agent": "claude",
     "help": "Limite de gasto por rodada no Claude Code (0 = sem limite). O Devin "
             "CLI não tem limite equivalente."},
    {"key": "workdir", "label": "Pasta de trabalho", "type": "text",
     "default": "~", "panel": False,
     "help": "Diretório onde o agente é iniciado (~ = sua pasta pessoal)."},
    {"key": "extra_instructions", "label": "Instruções extras", "type": "text",
     "default": "", "panel": False, "multiline": True,
     "help": "Texto acrescentado às instruções do agente em todo pedido."},
    {"key": "claude_model_custom", "label": "Modelo exato (Claude Code)",
     "type": "text", "default": "", "panel": False, "agent": "claude",
     "help": "Opcional: nome completo de um modelo. Se preenchido, vale no lugar "
             "do seletor."},
    {"key": "devin_model_custom", "label": "Modelo exato (Devin)",
     "type": "text", "default": "", "panel": False, "agent": "devin",
     "help": "Opcional: nome aceito por `devin --model` (veja `devin models list`). "
             "Se preenchido, vale no lugar do seletor."},
    {"key": "devin_export", "label": "Devin: ler a conversa exportada",
     "type": "bool", "default": True, "panel": False, "agent": "devin",
     "help": "Usa `devin --export` (formato ATIF) para mostrar os comandos que o "
             "Devin executou, o modelo, os passos e a sessão a retomar."},
    {"key": "devin_hooks", "label": "Devin: atividade ao vivo (hooks)",
     "type": "bool", "default": False, "panel": False, "agent": "devin",
     "help": "Experimental. Durante o pedido grava .devin/hooks.v1.json na pasta de "
             "trabalho (e apaga ao terminar) para o Devin avisar cada ferramenta "
             "que usa. Sem isso, só as ações de tela e as notas aparecem ao vivo."},
]

SETTINGS_BY_KEY = {s["key"]: s for s in SETTINGS}


def coerce(key, value):
    """Converte/valida um valor recebido de uma interface. Levanta ValueError."""
    spec = SETTINGS_BY_KEY.get(key)
    if spec is None:
        raise ValueError("parâmetro desconhecido: %s" % key)
    t = spec["type"]
    if t == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "on", "sim", "yes")
        return bool(value)
    if t == "choice":
        value = "" if value is None else str(value)
        if value not in [c[0] for c in spec["choices"]]:
            raise ValueError("valor inválido para %s: %r" % (key, value))
        return value
    if t in ("int", "float"):
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise ValueError("%s precisa ser um número" % spec["label"])
        num = min(spec.get("max", num), max(spec.get("min", num), num))
        return int(round(num)) if t == "int" else round(num, 3)
    return str(value if value is not None else "")[:4000]
