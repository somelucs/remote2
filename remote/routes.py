# -*- coding: utf-8 -*-
"""
Rotas HTTP: páginas, login, info, sinalização WebRTC e arquivos.
"""

import shutil

from config import *
from auth import *
from media import *
from input_control import *
from terminal import *
from pages import *


# =============================================================================
# Rotas HTTP
# =============================================================================
async def index(request):
    if not is_authed(request):
        return web.Response(text=LOGIN_HTML, content_type="text/html")
    return web.Response(text=APP_HTML, content_type="text/html")


async def login(request):
    data = await request.post()
    if data.get("password") == PASSWORD:
        token = secrets.token_urlsafe(24)
        SESSIONS.add(token)
        resp = web.HTTPFound("/")
        resp.set_cookie("session", token, httponly=True, samesite="Strict")
        return resp
    html = LOGIN_HTML.replace("<!--ERR-->",
                              '<p class="err">Senha incorreta.</p>')
    return web.Response(text=html, content_type="text/html", status=401)


async def info(request):
    require_auth(request)
    try:
        with mss.mss() as s:
            n = len(s.monitors)
    except Exception:
        n = 2
    return web.json_response({
        "monitors": n,
        "audio": AUDIO_LIB,
        "clipboard": CLIP_OK,
        "input": INPUT_OK,
        "platform": platform.system(),
        "terminal": True,
        "cursor": state.get("show_cursor", False),
        "agent": shutil.which(CLAUDE_BIN) is not None,
    })


async def offer(request):
    require_auth(request)
    params = await request.json()
    desc = RTCSessionDescription(sdp=params["sdp"], type=params["type"])

    pc = RTCPeerConnection(configuration=ICE)
    pcs.add(pc)

    # Adiciona os tracks de saída (servidor -> navegador)
    pc.addTrack(ScreenTrack())
    audio_track = None
    if AUDIO_LIB:
        try:
            audio_track = SystemAudioTrack()
            pc.addTrack(audio_track)
        except Exception as e:
            print("[aviso] áudio não adicionado:", e)
            audio_track = None

    # estado do terminal desta conexão (1 shell por conexão, sob demanda)
    term_state = {"session": None}

    @pc.on("datachannel")
    def on_datachannel(channel):
        if channel.label == "terminal":
            loop = asyncio.get_event_loop()

            # aiortc não é thread-safe: as threads de leitura do PTY agendam
            # os envios no event loop com call_soon_threadsafe.
            def _emit(payload):
                def _do():
                    try:
                        if channel.readyState == "open":
                            channel.send(payload)
                    except Exception:
                        pass
                try:
                    loop.call_soon_threadsafe(_do)
                except Exception:
                    pass

            def send_bytes(data):
                _emit(data)

            def send_json(obj):
                _emit(json.dumps(obj))

            @channel.on("message")
            def on_term_message(message):
                handle_terminal(message, term_state, send_bytes, send_json)

            @channel.on("close")
            def on_term_close():
                sess = term_state.get("session")
                if sess:
                    sess.close()
                term_state["session"] = None
            return

        # canal de CONTROLE (mouse/teclado/comandos) — padrão
        @channel.on("message")
        def on_message(message):
            handle_control(message, channel, audio_track)

    @pc.on("connectionstatechange")
    async def on_state():
        if pc.connectionState in ("failed", "closed"):
            sess = term_state.get("session")
            if sess:
                sess.close()
            term_state["session"] = None
            await pc.close()
            pcs.discard(pc)

    await pc.setRemoteDescription(desc)
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)

    return web.json_response({
        "sdp": pc.localDescription.sdp,
        "type": pc.localDescription.type,
    })


async def files_list(request):
    require_auth(request)
    path = request.query.get("path") or os.path.expanduser("~")
    path = os.path.abspath(path)
    entries = []
    error = None
    try:
        for name in sorted(os.listdir(path), key=str.lower):
            full = os.path.join(path, name)
            try:
                is_dir = os.path.isdir(full)
                size = 0 if is_dir else os.path.getsize(full)
            except Exception:
                is_dir, size = False, 0
            entries.append({"name": name, "is_dir": is_dir, "size": size})
    except Exception as e:
        error = str(e)
    return web.json_response({
        "path": path,
        "parent": os.path.dirname(path),
        "entries": entries,
        "error": error,
    })


async def download(request):
    require_auth(request)
    path = request.query.get("path")
    if not path or not os.path.isfile(path):
        raise web.HTTPNotFound()
    fname = os.path.basename(path)
    return web.FileResponse(
        path,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


async def upload(request):
    require_auth(request)
    target = request.query.get("target") or os.path.expanduser("~")
    os.makedirs(target, exist_ok=True)
    reader = await request.multipart()
    saved = None
    async for field in reader:
        if field.name == "file":
            saved = field.filename
            dest = os.path.join(target, os.path.basename(saved))
            with open(dest, "wb") as f:
                while True:
                    chunk = await field.read_chunk()
                    if not chunk:
                        break
                    f.write(chunk)
    return web.json_response({"ok": saved is not None, "saved": saved})


async def on_shutdown(app):
    await asyncio.gather(*[pc.close() for pc in list(pcs)], return_exceptions=True)
    pcs.clear()

