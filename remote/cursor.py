# -*- coding: utf-8 -*-
"""
Desenho do cursor do host sobre os quadros capturados.

O mss não inclui o ponteiro do mouse na captura, então ele é desenhado aqui
a partir da posição real (pyautogui.position()). Usado pelo vídeo do site
(quando o usuário liga "Cursor") e sempre nos screenshots do agente.
"""

from config import *

# Seta clássica: "X" = contorno preto, "." = preenchimento branco
_ARROW = [
    "X",
    "XX",
    "X.X",
    "X..X",
    "X...X",
    "X....X",
    "X.....X",
    "X......X",
    "X.......X",
    "X........X",
    "X.........X",
    "X......XXXXX",
    "X...X..X",
    "X..XX..X",
    "X.X  X..X",
    "XX   X..X",
    "X     X..X",
    "      X..X",
    "       XX",
]


def _build_masks():
    h = len(_ARROW)
    w = max(len(r) for r in _ARROW)
    black = np.zeros((h, w), dtype=bool)
    white = np.zeros((h, w), dtype=bool)
    for y, row in enumerate(_ARROW):
        for x, c in enumerate(row):
            if c == "X":
                black[y, x] = True
            elif c == ".":
                white[y, x] = True
    return black, white


CURSOR_BLACK, CURSOR_WHITE = _build_masks()


def cursor_position():
    """Posição absoluta do mouse no desktop, ou None se indisponível."""
    if not INPUT_OK:
        return None
    try:
        p = pyautogui.position()
        return int(p[0]), int(p[1])
    except Exception:
        return None


def draw_cursor(arr, mon, scale=1, pos=None):
    """Desenha a seta em `arr` (BGR/BGRA, já reduzido por `scale`).

    `mon` é a geometria capturada {left,top,width,height}; a posição absoluta
    do mouse é convertida para coordenadas do quadro. Modifica `arr` in-place.
    """
    pos = pos or cursor_position()
    if pos is None:
        return arr
    x = int((pos[0] - mon["left"]) / scale)
    y = int((pos[1] - mon["top"]) / scale)
    h, w = arr.shape[0], arr.shape[1]

    # seta maior em telas grandes, para continuar visível no navegador
    mult = max(1, round(h / 900))
    black, white = CURSOR_BLACK, CURSOR_WHITE
    if mult > 1:
        black = black.repeat(mult, 0).repeat(mult, 1)
        white = white.repeat(mult, 0).repeat(mult, 1)
    ch, cw = black.shape

    # recorte (o cursor pode estar parcialmente fora do quadro)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + cw), min(h, y + ch)
    if x0 >= x1 or y0 >= y1:
        return arr
    mb = black[y0 - y:y1 - y, x0 - x:x1 - x]
    mw = white[y0 - y:y1 - y, x0 - x:x1 - x]
    region = arr[y0:y1, x0:x1, :3]
    region[mb] = 0
    region[mw] = 255
    return arr
