# Remote Interface 2

Um agente de IA opera este computador a seu pedido: você digita o que quer num
campo na parte inferior da tela e ele executa, combinando **comandos de
terminal** com **leitura e controle da tela** (screenshots, mouse e teclado).

Versão alternativa do `remote-interface`, com duas diferenças:

1. **Windows e Linux (Ubuntu)** com o mesmo código e as mesmas bibliotecas.
2. **Dois agentes**, e você escolhe qual usar a cada pedido:
   **Claude Code** (`claude`) ou **Devin** (`devin`, o Devin CLI da Cognition).
   Os dois são rodados pelo `subprocess` do Python.

## Instalação

### Windows

```powershell
py -m pip install -r requirements.txt
py main.py
```

O Tk já vem com o Python do python.org. Para o Claude Code rodar comandos pelo
bash, instale o Git for Windows (sem ele o Claude Code usa o PowerShell); o
Devin usa o PowerShell por padrão.

### Ubuntu

```bash
sudo apt install python3-tk python3-venv
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python main.py
```

A sessão padrão do Ubuntu é **GNOME em Wayland**; nela a tela é capturada e
controlada pelo Mutter, o que pede pacotes do sistema:

```bash
sudo apt install python3-gi gir1.2-gstreamer-1.0 gstreamer1.0-pipewire wl-clipboard
```

Em sessão **Xorg** ("Ubuntu on Xorg", na engrenagem da tela de login) nada
disso é preciso — só `sudo apt install xclip`, para a área de transferência.

### Os agentes

Instale e autentique pelo menos um. O app detecta os dois ao iniciar e mostra
no seletor quem está disponível.

| Agente | Instalar | Entrar |
|---|---|---|
| Claude Code | https://code.claude.com/docs | abrir `claude` uma vez e fazer o login |
| Devin CLI | https://docs.devin.ai/cli (Linux: `curl -fsSL https://cli.devin.ai/install.sh \| bash`; Windows: instalador do site) | `devin auth login` |

## Como usar

Aparecem duas janelas, sempre por cima de tudo (não minimizam, não fecham,
não somem atrás de outras janelas):

| Janela | Onde | Para quê |
|---|---|---|
| Campo de pedido | embaixo, ao centro | digitar o pedido e Enter; ↑/↓ recuperam pedidos anteriores |
| Controle | canto superior direito | status, o que o agente executa/lê ao vivo, parâmetros, Parar, abrir o site, sair (✕) |

**Escolher o agente:** a pílula do campo de pedido (`Claude · Opus · Alto ▾`)
abre um menu com o **Agente** no topo (Claude Code ou Devin), os **modelos**
daquele agente e, para o Claude Code, o **esforço**. A escolha vale a partir do
próximo pedido e fica salva. O site tem o mesmo seletor ao lado do campo.

Arraste as janelas com o mouse: o Controle pelo cabeçalho/área de status e o
campo pelo ponto à esquerda ou pela borda. O botão `–` oculta a janela numa
bolha pequena (também arrastável); um clique na bolha a restaura. `▾` recolhe
o Controle para só o cabeçalho. Posições e estado ficam em `data/ui.json`.

**Parar na hora:** durante a execução, **Enter** ou **Espaço** matam o agente
e tudo o que ele iniciou (também: botão Parar nas duas janelas e no site).

| Sistema | Enter/Espaço valem… |
|---|---|
| Windows | com o foco em qualquer janela (gancho de teclado do `pynput`; só contam as teclas físicas) |
| Linux | nas janelas do app — ou em qualquer janela se você estiver no grupo `input`: `sudo usermod -aG input $USER` e entrar de novo na sessão (vale em Wayland e em Xorg) |
| Linux, Xorg | alternativa ao grupo `input`: `pip install pynput` (o pip compila o `evdev`: `sudo apt install build-essential python3-dev`) |

O painel mostra qual modo está ativo.

## Site

O endereço é impresso ao iniciar (padrão `http://127.0.0.1:8765`) e há um
botão "Abrir site" no Controle.

- **Observações** — onde o agente escreve observações, resultados e insights
  de cada pedido (Markdown).
- **Atividade** — o mesmo registro ao vivo do painel.
- **Tela** — o último screenshot que o agente viu.
- **Histórico** — pedidos anteriores, com o agente, a duração, os turnos e o custo.
- **Configurações** — todos os parâmetros, inclusive os que só existem no
  site (pasta de trabalho, instruções extras, opções do Devin) e a situação de
  cada agente neste computador.

## Parâmetros

| Parâmetro | Efeito |
|---|---|
| Agente | Claude Code ou Devin |
| Modo | Tela + terminal (o agente escolhe), Priorizar tela, ou Só terminal (bloqueia screenshot/mouse/teclado) |
| Modelo | um por agente; repassado como `--model` (ou "Modelo exato", no site, para um nome fora da lista) |
| Esforço | só Claude Code (`--effort`) |
| Manter contexto | o próximo pedido continua a conversa anterior (mesmo agente e pasta) |
| Enter/Espaço param | liga/desliga a parada por tecla |
| Rodadas máx. | retomadas se o agente parar sem declarar o pedido concluído |
| Largura do screenshot | resolução da imagem enviada ao agente (com o Devin, maior lado ≤ 1024 px) |
| Monitor | qual monitor ele vê e controla (0 = todos) |
| Espera após ação | pausa antes do screenshot automático |
| Orçamento | só Claude Code (`--max-budget-usd` por rodada; 0 = sem limite) |
| Devin: ler a conversa exportada | usa `devin --export` para listar os comandos, o modelo e os passos |
| Devin: atividade ao vivo (hooks) | experimental, ver abaixo |

Variáveis de ambiente:

| Variável | Para quê |
|---|---|
| `RI_CLAUDE_BIN`, `RI_DEVIN_BIN` | executável de cada agente (nome ou caminho completo) |
| `RI_PORT`, `RI_HOST` + `RI_PASSWORD` | porta; abrir o site na rede (sem senha o app só serve em 127.0.0.1) |
| `RI_DATA_DIR` | onde ficam os dados (padrão: `data/` nesta pasta) |
| `RI_UI_SCALE` | escala das janelas (ex.: `1.5`), se a detecção do DPI não agradar |
| `RI_BACKEND=x11` | Linux: força mss/pyautogui mesmo em sessão Wayland |
| `RI_SYSTEM_PYTHON` | Linux/Wayland: Python do sistema que roda a ponte do Mutter (padrão `/usr/bin/python3`) |
| `RI_DEVIN_PROMPT=file\|arg` | como o prompt chega ao Devin (padrão: argumento; arquivo se for longo) |

## Como cada agente é chamado

Os dois recebem as mesmas instruções e usam a mesma ferramenta, o comando
`ritool` (atalho para o `agent_cli.py`, colocado na frente do PATH do agente):
`ritool screenshot`, `click`, `type`, `hotkey`, `note`, `done`, `fail`…

**Claude Code**

```
claude -p --output-format stream-json --verbose --dangerously-skip-permissions
       --append-system-prompt <instruções> [--model M] [--effort E]
       [--max-budget-usd N] (--session-id UUID | --resume UUID)      # pedido no stdin
```

A saída é um JSON por linha; dela saem, ao vivo, as ferramentas usadas, o
texto, o modelo, os turnos e o custo.

**Devin**

```
devin --permission-mode dangerous --respect-workspace-trust false
      [--model M] [--export ARQ] [--resume ID | --continue] -p "<prompt>"
```

O Devin CLI não tem prompt de sistema por linha de comando, nem saída
estruturada, nem opção de esforço ou de orçamento. Por isso:

- as instruções de operação vão no começo do próprio prompt, em toda rodada;
- as ações de tela, as notas e o done/fail aparecem ao vivo porque passam pelo
  servidor do app; os demais comandos (`exec`, `read`, `edit`…) aparecem ao
  fim de cada rodada, lidos do arquivo de `--export` (formato ATIF);
- para vê-los **ao vivo**, ligue "Devin: atividade ao vivo (hooks)" no site:
  durante o pedido o app grava `.devin/hooks.v1.json` na pasta de trabalho
  (hooks `SessionStart`, `PreToolUse`, `PostToolUse`) e o apaga ao terminar.
  Se já existir um arquivo desses que não seja do app, ele não é tocado;
- o screenshot é limitado a 1024 px no maior lado, que é o que a leitura de
  imagens do Devin envia sem reduzir (as coordenadas continuam exatas);
- a sessão a retomar vem do `--export`/hooks; se a retomada pelo ID falhar,
  usa `--continue` (a mais recente da pasta) e, por fim, uma sessão nova.

> **Importante:** a parte do Devin foi escrita a partir da documentação oficial
> (docs.devin.ai/cli, versão de novembro de 2026) e **não foi executada com um
> Devin instalado**. Se algo divergir na sua versão, compare com `devin --help`;
> os pontos a conferir estão todos em `agents/devin.py` (`launch`).

## Notas por sistema

**Windows**

- O app se declara ciente do DPI: janelas, captura e mouse usam os mesmos
  pixels em telas com escala (125 %, 150 %…).
- O texto é digitado como Unicode (`SendInput`), então não depende do layout
  do teclado (ABNT2, US…).
- Janelas de programas abertos **como Administrador** não aceitam mouse e
  teclado de um programa comum; para controlá-las, rode o app como
  Administrador também.
- No PowerShell, textos com acentos, aspas, `%` ou várias linhas devem ir por
  arquivo (`ritool type --file caminho.txt`); o agente é instruído a fazer isso.

**Ubuntu / Linux**

- Wayland + GNOME: captura e entrada pelo Mutter; aparece o indicador de
  compartilhamento de tela enquanto o app está aberto. Em outros compositores
  Wayland a ponte não existe: use uma sessão Xorg.
- Xorg: `mss` + `pyautogui`. Só vai por tecla o caractere que o layout atual
  produz de fato; o resto é colado (Ctrl+V).

## Segurança

O agente roda sem pedir confirmação a cada passo (`--dangerously-skip-permissions`
no Claude Code, `--permission-mode dangerous` no Devin) e tem o mesmo acesso
que você neste computador. Peça só o que você mesmo faria e acompanhe pelo
Controle. O site aceita pedidos, então fica restrito à própria máquina e
protegido por token de página + checagem de Host; não o exponha na rede sem
`RI_PASSWORD` e um túnel/VPN.

## Arquitetura

```
main.py ── core.py (estado compartilhado: parâmetros, eventos, notas, histórico)
   ├─ ui.py        Tk, thread principal: campo de pedido (+ seletor de agente) e Controle
   ├─ server.py    aiohttp, thread própria: site (/api/*) e ferramenta do agente (/agent/api/*)
   ├─ agent.py     thread por pedido: subprocess do agente, rodadas, parada, histórico
   │    └─ agents/ claude.py · devin.py  (linha de comando e leitura da saída de cada CLI)
   ├─ backend.py   screenshots e mouse/teclado: mss + pyautogui
   │    └─ wayland.py + wayland_helper.py  (só Linux: GNOME/Wayland pelo Mutter)
   ├─ hotkeys.py   Enter/Espaço globais (/dev/input no Linux, pynput no Windows e no X11)
   ├─ procutil.py  matar a árvore de processos (psutil)
   └─ launcher.py  gera o atalho ritool (sh e .cmd) em data/bin

agente ──shell──> comandos comuns no PC
agente ──shell──> ritool (agent_cli.py) ──HTTP + token da execução──> server.py
                  (screenshot, click, type, hotkey, note, done, fail)
```

Os parâmetros são declarados uma vez em `config.py` (`SETTINGS`); o painel e
o site são gerados a partir dessa lista. Para acrescentar um agente: uma
subclasse de `agents.base.Provider` e uma opção em `SETTINGS["agent"]`.
Dados ficam em `data/`.
