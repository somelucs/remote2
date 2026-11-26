# -*- coding: utf-8 -*-
"""
Mídia: track de vídeo (tela), track de áudio (loopback) e screenshots PNG
usados pelo agente Claude.
"""

import io
import math

from config import *
from cursor import *


def current_monitor(sct):
    """Monitor escolhido no site (state['monitor_index']) para um mss aberto."""
    mons = sct.monitors
    idx = state.get("monitor_index", 1)
    if idx < 0 or idx >= len(mons):
        idx = 1 if len(mons) > 1 else 0
    m = mons[idx]
    return {"left": m["left"], "top": m["top"],
            "width": m["width"], "height": m["height"]}


# =============================================================================
# Track de VÍDEO: captura a tela com mss e entrega quadros ao WebRTC
# =============================================================================
class ScreenTrack(VideoStreamTrack):
    def __init__(self):
        super().__init__()
        self._sct = mss.mss()

    async def recv(self):
        pts, time_base = await self.next_timestamp()   # paceia ~30 fps

        mon = current_monitor(self._sct)
        # publica a geometria atual para o mapeamento de cliques
        state["monitor"] = mon

        shot = self._sct.grab(mon)
        arr = np.asarray(shot)              # BGRA, shape (h, w, 4)

        scale = max(1, int(state.get("scale", 1)))
        if scale > 1:
            arr = arr[::scale, ::scale, :]  # downscale rápido por slicing

        arr = arr[:, :, :3]                 # descarta alfa -> BGR
        h, w = arr.shape[0], arr.shape[1]
        h -= h % 2
        w -= w % 2                          # encoders preferem dimensões pares
        arr = np.ascontiguousarray(arr[:h, :w, :])

        if state.get("show_cursor"):
            draw_cursor(arr, mon, scale)

        frame = av.VideoFrame.from_ndarray(arr, format="bgr24")
        frame.pts = pts
        frame.time_base = time_base
        return frame


# =============================================================================
# Track de ÁUDIO: captura o som do sistema (loopback) em thread separada
# =============================================================================
class SystemAudioTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self):
        super().__init__()
        self._q = queue.Queue(maxsize=60)
        self._enabled = False     # começa desligado (ativável pelo usuário)
        self._pts = 0
        self._alive = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()

    def set_enabled(self, value: bool):
        self._enabled = bool(value)

    def stop(self):
        self._alive = False
        super().stop()

    def _capture_loop(self):
        try:
            spk = sc.default_speaker()
            loop_mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
        except Exception as e:
            print("[aviso] não foi possível iniciar o loopback de áudio:", e)
            return
        try:
            with loop_mic.recorder(samplerate=SAMPLE_RATE, channels=AUDIO_CH) as rec:
                while self._alive:
                    data = rec.record(numframes=FRAME_SAMPLES)  # float32 [n, ch]
                    if not self._enabled:
                        data = np.zeros_like(data)              # silêncio
                    try:
                        self._q.put_nowait(data)
                    except queue.Full:
                        pass
        except Exception as e:
            print("[aviso] captura de áudio interrompida:", e)

    def _get_chunk(self):
        return self._q.get(timeout=0.5)

    async def recv(self):
        loop = asyncio.get_event_loop()
        try:
            data = await loop.run_in_executor(None, self._get_chunk)
        except Exception:
            data = None

        if data is None or not self._enabled:
            samples = np.zeros((1, FRAME_SAMPLES * AUDIO_CH), dtype=np.int16)
        else:
            samples = (np.clip(data, -1.0, 1.0) * 32767.0).astype(np.int16).reshape(1, -1)

        frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="stereo")
        frame.sample_rate = SAMPLE_RATE
        frame.pts = self._pts
        frame.time_base = fractions.Fraction(1, SAMPLE_RATE)
        self._pts += FRAME_SAMPLES
        return frame


# =============================================================================
# Screenshot PNG para o agente (mesma tela que o site mostra, com cursor)
# =============================================================================
def grab_agent_png():
    """Retorna (png_bytes, largura, altura, geometria_do_monitor).

    A imagem é reduzida para no máximo AGENT_SHOT_MAXW de largura; as
    coordenadas que o agente envia de volta estão nesse espaço de pixels.
    """
    with mss.mss() as sct:
        mon = current_monitor(sct)
        shot = sct.grab(mon)
    rgb = np.asarray(shot)[:, :, 2::-1]          # BGRA -> RGB
    pos = cursor_position()

    if PIL_OK:
        k = min(1.0, AGENT_SHOT_MAXW / mon["width"])
        w = max(1, int(mon["width"] * k))
        h = max(1, int(mon["height"] * k))
        img = Image.fromarray(np.ascontiguousarray(rgb))
        if (w, h) != img.size:
            img = img.resize((w, h), Image.LANCZOS)
        arr = np.array(img)
        draw_cursor(arr, mon, mon["width"] / w, pos)
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="PNG", optimize=False)
        png = buf.getvalue()
    else:
        step = max(1, math.ceil(mon["width"] / AGENT_SHOT_MAXW))
        arr = np.ascontiguousarray(rgb[::step, ::step, :])
        h, w = arr.shape[0], arr.shape[1]
        draw_cursor(arr, mon, mon["width"] / w, pos)
        png = mss.tools.to_png(arr.tobytes(), (w, h))

    return png, w, h, mon
