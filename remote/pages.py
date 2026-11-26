# -*- coding: utf-8 -*-
"""
Páginas HTML servidas pelo app: login e aplicação principal
(vídeo + controles + teclado virtual + arquivos + terminal + agente Claude).
"""


# =============================================================================
# Página de LOGIN
# =============================================================================
LOGIN_HTML = """<!DOCTYPE html>
<html lang="pt-br"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Acesso Remoto</title>
<style>
  :root{ --bg:#050b1a; --panel:#0a1630; --line:#1a2f5a; --txt:#dbe8ff;
         --muted:#6f8bb8; --accent:#22d3ee; --danger:#f87171; }
  *{box-sizing:border-box}
  body{margin:0;height:100vh;display:grid;place-items:center;background:
       radial-gradient(1200px 600px at 50% -10%, #0d2350 0%, var(--bg) 60%);
       color:var(--txt);font-family:ui-sans-serif,"Segoe UI",system-ui,sans-serif}
  .card{width:min(360px,92vw);background:var(--panel);border:1px solid var(--line);
        border-radius:14px;padding:28px 26px;box-shadow:0 30px 80px rgba(0,0,0,.5)}
  h1{margin:0 0 4px;font-size:18px;letter-spacing:.5px}
  p.sub{margin:0 0 20px;color:var(--muted);font-size:13px}
  label{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:1px}
  input{width:100%;margin-top:6px;padding:12px 14px;background:#081226;color:var(--txt);
        border:1px solid var(--line);border-radius:9px;font-size:15px;outline:none}
  input:focus{border-color:var(--accent)}
  button{width:100%;margin-top:18px;padding:12px;border:none;border-radius:9px;
          background:var(--accent);color:#03121f;font-weight:700;font-size:15px;
          cursor:pointer;letter-spacing:.3px}
  button:hover{filter:brightness(1.06)}
  .err{color:var(--danger);font-size:13px;margin:14px 0 0}
  .dot{font-family:ui-monospace,Consolas,monospace;color:var(--accent)}
</style></head>
<body>
  <form class="card" method="POST" action="/login">
    <h1><span class="dot">&gt;_</span> Controle Remoto</h1>
    <p class="sub">Sessão protegida por senha</p>
    <label for="pw">Senha</label>
    <input id="pw" name="password" type="password" autofocus autocomplete="current-password">
    <button type="submit">Entrar</button>
    <!--ERR-->
  </form>
</body></html>
"""


# =============================================================================
# Página principal do APP (vídeo + controles + teclado virtual + arquivos)
# =============================================================================
APP_HTML = """<!DOCTYPE html>
<html lang="pt-br"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Controle Remoto</title>
<!-- Terminal (xterm.js). Se o navegador estiver offline e falhar o load,
     o código cai para um terminal simples embutido automaticamente. -->
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/xterm@5.3.0/css/xterm.min.css">
<script src="https://cdn.jsdelivr.net/npm/xterm@5.3.0/lib/xterm.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/xterm-addon-fit@0.8.0/lib/xterm-addon-fit.min.js"></script>
<style>
  :root{ --bg:#050b1a; --panel:#0a1630; --panel2:#0e1d3d; --line:#1a2f5a;
         --txt:#dbe8ff; --muted:#6f8bb8; --accent:#22d3ee; --ok:#4ade80;
         --danger:#f87171; --mono:ui-monospace,"Cascadia Code",Consolas,monospace; }
  *{box-sizing:border-box}
  html,body{margin:0;height:100%}
  body{background:var(--bg);color:var(--txt);
       font-family:ui-sans-serif,"Segoe UI",system-ui,sans-serif;
       display:flex;flex-direction:column;overflow:hidden}

  /* Barra de ferramentas */
  #bar{display:flex;align-items:center;gap:8px;padding:8px 10px;flex-wrap:wrap;
       background:linear-gradient(#0b1a3a,#071228);border-bottom:1px solid var(--line);
       z-index:10}
  #bar .brand{font-family:var(--mono);color:var(--accent);font-weight:700;margin-right:6px;
              text-shadow:0 0 8px rgba(34,211,238,.6)}
  .btn{display:inline-flex;align-items:center;gap:6px;padding:7px 11px;font-size:13px;
       background:var(--panel2);color:var(--txt);border:1px solid var(--line);
       border-radius:8px;cursor:pointer;user-select:none;white-space:nowrap}
  .btn:hover{border-color:var(--accent);box-shadow:0 0 8px rgba(34,211,238,.25)}
  .btn.on{background:var(--accent);color:#03121f;border-color:var(--accent);font-weight:700}
  .btn.danger:hover{border-color:var(--danger);color:var(--danger)}
  select{background:var(--panel2);color:var(--txt);border:1px solid var(--line);
         border-radius:8px;padding:7px 8px;font-size:13px}
  .spacer{flex:1}
  #status{font-family:var(--mono);font-size:12px;color:var(--muted)}
  #status b{color:var(--danger)}
  #status.live b{color:var(--ok)}

  /* Área do vídeo */
  #stage{flex:1;position:relative;display:grid;place-items:center;background:#030916;
         overflow:hidden}
  #screen{max-width:100%;max-height:100%;width:auto;height:auto;display:block;
          background:#000;cursor:crosshair;touch-action:none;object-fit:contain}

  /* Painéis flutuantes */
  .panel{position:absolute;background:var(--panel);border:1px solid var(--line);
         border-radius:12px;padding:12px;box-shadow:0 20px 60px rgba(0,0,0,.55);
         display:none;z-index:20}
  .panel h3{margin:0 0 8px;font-size:12px;letter-spacing:1px;text-transform:uppercase;
            color:var(--muted)}
  .panel textarea,.panel input[type=text]{width:100%;background:#081226;color:var(--txt);
            border:1px solid var(--line);border-radius:8px;padding:8px;font-size:13px;
            font-family:var(--mono);resize:vertical}
  .row{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}

  /* Painel de arquivos */
  #files{right:14px;top:60px;width:min(440px,94vw);max-height:70vh;overflow:auto}
  #fpath{font-family:var(--mono);font-size:12px}
  .flist{margin-top:8px;border:1px solid var(--line);border-radius:8px;overflow:hidden}
  .fitem{display:flex;align-items:center;gap:8px;padding:7px 10px;font-size:13px;
         border-bottom:1px solid #12244a;cursor:default}
  .fitem:last-child{border-bottom:none}
  .fitem:hover{background:var(--panel2)}
  .fitem .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .fitem.dir .nm{color:var(--accent);cursor:pointer}
  .fitem .sz{color:var(--muted);font-size:11px;font-family:var(--mono)}
  .fitem a{color:var(--ok);text-decoration:none;font-size:12px}

  /* Clipboard */
  #clip{left:14px;top:60px;width:min(360px,92vw)}

  /* Teclado virtual */
  #kbd{left:50%;bottom:14px;transform:translateX(-50%);width:min(900px,98vw)}
  .krow{display:flex;gap:5px;margin-bottom:5px;justify-content:center}
  .key{flex:1 1 0;min-width:30px;padding:9px 4px;text-align:center;font-size:12px;
       background:var(--panel2);border:1px solid var(--line);border-radius:7px;
       cursor:pointer;user-select:none;font-family:var(--mono)}
  .key:hover{border-color:var(--accent)}
  .key:active{background:var(--accent);color:#03121f}
  .key.mod.active{background:var(--accent);color:#03121f;border-color:var(--accent)}
  .key.w15{flex-grow:1.5}.key.w2{flex-grow:2}.key.w6{flex-grow:6}
  .khint{font-size:11px;color:var(--muted);text-align:center;margin-top:4px}

  /* Controle de volume na barra */
  #vol{width:96px;accent-color:var(--accent);vertical-align:middle;cursor:pointer}

  /* Notificações (toasts) */
  #toasts{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);display:flex;
          flex-direction:column;gap:8px;z-index:50;pointer-events:none;align-items:center}
  .toast{background:var(--panel);border:1px solid var(--line);color:var(--txt);
         padding:9px 14px;border-radius:9px;font-size:13px;opacity:0;
         transform:translateY(8px);transition:opacity .25s,transform .25s;
         box-shadow:0 12px 30px rgba(0,0,0,.5);max-width:80vw}
  .toast.show{opacity:1;transform:none}

  /* Terminal dedicado */
  #term{left:50%;top:60px;transform:translateX(-50%);width:min(860px,96vw)}
  #term .thead{display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap}
  #term .thead h3{margin:0;flex:1}
  #termBody{height:min(58vh,480px);border:1px solid var(--line);border-radius:8px;
            overflow:hidden;background:#030916}
  #termBody .xterm{height:100%;padding:6px}
  /* terminal de fallback (sem xterm) */
  .tout{height:calc(min(58vh,480px) - 40px);overflow:auto;padding:8px;white-space:pre-wrap;
        word-break:break-all;font-family:var(--mono);font-size:12px;color:#bfe;line-height:1.35}
  .tin{display:flex;border-top:1px solid var(--line)}
  .tin input{flex:1;background:#081226;color:var(--txt);border:none;padding:8px;
             font-family:var(--mono);font-size:13px;outline:none}

  /* Agente Claude Code */
  #agent{right:14px;bottom:14px;width:min(440px,94vw)}
  #agent .thead{display:flex;align-items:center;gap:8px;margin-bottom:8px}
  #agent .thead h3{margin:0;flex:1}
  .pill{font-family:var(--mono);font-size:11px;padding:3px 8px;border-radius:99px;
        border:1px solid var(--line);color:var(--muted)}
  .pill.running{color:var(--accent);border-color:var(--accent)}
  .pill.done{color:var(--ok);border-color:var(--ok)}
  .pill.failed,.pill.error,.pill.stopped{color:var(--danger);border-color:var(--danger)}
  .alog{margin-top:10px;max-height:min(40vh,340px);overflow:auto;border:1px solid var(--line);
        border-radius:8px;background:#030916;font-family:var(--mono);font-size:12px}
  .alog:empty{display:none}
  .ev{padding:6px 9px;border-bottom:1px solid #12244a;white-space:pre-wrap;word-break:break-word}
  .ev:last-child{border-bottom:none}
  .ev.user{color:var(--accent)}
  .ev.text{color:var(--txt)}
  .ev.tool{color:#7dd3fc}
  .ev.info{color:var(--muted)}
  .ev.warn{color:#fbbf24}
  .ev.error{color:var(--danger)}
  .ev.done{color:var(--ok);font-weight:700}
  #agentBanner{position:absolute;left:50%;top:12px;transform:translateX(-50%);z-index:30;
               display:none;align-items:center;gap:10px;padding:8px 12px;font-size:13px;
               background:rgba(10,22,48,.92);border:1px solid var(--accent);border-radius:10px;
               box-shadow:0 0 18px rgba(34,211,238,.35)}
</style></head>
<body>

  <div id="bar">
    <span class="brand">&gt;_ remoto</span>
    <span class="btn" id="btnAudio">&#128264; Ativar som</span>
    <input id="vol" type="range" min="0" max="100" value="100" title="Volume" style="display:none">
    <span class="btn on" id="btnKb">&#9000; Teclado fisico</span>
    <span class="btn" id="btnVkb">&#9000; Teclado na tela</span>
    <span class="btn" id="btnClip">&#128203; Clipboard</span>
    <span class="btn" id="btnFiles">&#128193; Arquivos</span>
    <span class="btn" id="btnTerm">&gt;_ Terminal</span>
    <span class="btn" id="btnCursor" title="Mostrar o cursor do host no vídeo">&#10148; Cursor</span>
    <span class="btn" id="btnAgent">&#10022; Claude</span>
    <select id="selMon" title="Monitor"></select>
    <select id="selQ" title="Qualidade">
      <option value="1">100%</option>
      <option value="2">50%</option>
      <option value="3">33%</option>
    </select>
    <span class="btn" id="btnFs">&#9974; Tela cheia</span>
    <span class="btn danger" id="btnLock">&#128274; Bloquear</span>
    <span class="spacer"></span>
    <span id="status">conectando <b>&#9679;</b></span>
  </div>

  <div id="stage">
    <video id="screen" autoplay playsinline muted></video>

    <!-- Painel: Clipboard -->
    <div class="panel" id="clip">
      <h3>Area de transferencia</h3>
      <textarea id="clipText" rows="4" placeholder="Texto..."></textarea>
      <div class="row">
        <span class="btn" id="clipSend">Enviar p/ host</span>
        <span class="btn" id="clipGet">Obter do host</span>
      </div>
      <h3 style="margin-top:14px">Digitar texto no host</h3>
      <textarea id="typeText" rows="2" placeholder="Digite e clique em Enviar"></textarea>
      <div class="row"><span class="btn" id="typeSend">Digitar no host</span></div>
    </div>

    <!-- Painel: Arquivos -->
    <div class="panel" id="files">
      <h3>Arquivos do host</h3>
      <div class="row" style="margin-top:0">
        <span class="btn" id="fUp">&#11014; Pasta acima</span>
        <span class="btn" id="fReload">&#8635; Atualizar</span>
        <label class="btn">&#11015; Enviar arquivo
          <input type="file" id="fInput" style="display:none">
        </label>
      </div>
      <div id="fpath" style="margin-top:8px"></div>
      <div class="flist" id="flist"></div>
    </div>

    <!-- Teclado virtual -->
    <div class="panel" id="kbd"></div>

    <!-- Painel: Terminal -->
    <div class="panel" id="term">
      <div class="thead">
        <h3>Terminal do host</h3>
        <span class="btn" id="termClear">Limpar</span>
        <span class="btn" id="termRestart">&#8635; Reiniciar shell</span>
      </div>
      <div id="termBody"></div>
    </div>

    <!-- Painel: Agente Claude Code -->
    <div class="panel" id="agent">
      <div class="thead">
        <h3>Agente Claude Code</h3>
        <span class="pill" id="agentState">ocioso</span>
      </div>
      <textarea id="agentPrompt" rows="3"
        placeholder="Ex.: abra o YouTube no navegador  (Ctrl+Enter executa)"></textarea>
      <div class="row">
        <span class="btn" id="agentStart">&#9654; Executar</span>
        <span class="btn danger" id="agentStop">&#9632; Parar</span>
      </div>
      <div class="alog" id="agentLog"></div>
    </div>

    <!-- Aviso enquanto o agente está no controle -->
    <div id="agentBanner">
      <span>&#10022; Claude está controlando o computador — sua entrada está pausada</span>
      <span class="btn danger" id="agentTake">Assumir controle</span>
    </div>
  </div>

<script>
"use strict";
let pc, dc;
let audioOn = false, kbCapture = true, cursorOn = false;
let retryTimer = null;
// terminal dedicado
let termDc = null, term = null, fitAddon = null;
let termBoot = false, termStarted = false, termFallback = null;
const termDec = new TextDecoder();
const video  = document.getElementById('screen');
const statusEl = document.getElementById('status');
let remoteStream = new MediaStream();

const STMAP = { new:'iniciando', connecting:'conectando', connected:'conectado',
                disconnected:'desconectado', failed:'falhou', closed:'encerrado' };

/* ---------------- Notificações ---------------- */
function toast(msg){
  let host = document.getElementById('toasts');
  if (!host){ host = document.createElement('div'); host.id = 'toasts'; document.body.appendChild(host); }
  const t = document.createElement('div'); t.className = 'toast'; t.textContent = msg;
  host.appendChild(t);
  requestAnimationFrame(() => t.classList.add('show'));
  setTimeout(() => { t.classList.remove('show'); setTimeout(() => t.remove(), 300); }, 2200);
}

/* ---------------- WebRTC ---------------- */
async function start(){
  remoteStream = new MediaStream();
  pc = new RTCPeerConnection({ iceServers:[{urls:'stun:stun.l.google.com:19302'}] });
  pc.addTransceiver('video', {direction:'recvonly'});
  pc.addTransceiver('audio', {direction:'recvonly'});
  pc.ontrack = (e) => { remoteStream.addTrack(e.track); video.srcObject = remoteStream; };
  pc.onconnectionstatechange = () => {
    const st = pc.connectionState;
    statusEl.innerHTML = (STMAP[st] || st) + ' <b>&#9679;</b>';
    statusEl.classList.toggle('live', st === 'connected');
    if (st === 'connected' && audioOn) { video.muted = false; video.play().catch(()=>{}); }
    if (st === 'failed' || st === 'disconnected' || st === 'closed') scheduleReconnect();
  };
  dc = pc.createDataChannel('control', {ordered:true});
  dc.onmessage = onControlMessage;
  dc.onopen = () => send({type:'set_cursor', on:cursorOn});

  // canal DEDICADO para o terminal (separado do controle de mouse/teclado)
  termStarted = false;
  termDc = pc.createDataChannel('terminal', {ordered:true});
  termDc.binaryType = 'arraybuffer';            // saída do shell chega como bytes
  termDc.onmessage = onTermMessage;
  termDc.onopen = () => {
    const p = document.getElementById('term');
    if (p && p.style.display === 'block') startTerminal();
  };

  const off = await pc.createOffer();
  await pc.setLocalDescription(off);
  const r = await fetch('/offer', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({sdp: pc.localDescription.sdp, type: pc.localDescription.type})
  });
  await pc.setRemoteDescription(await r.json());
}

function scheduleReconnect(){
  if (retryTimer) return;
  toast('Conexão perdida — tentando reconectar...');
  retryTimer = setTimeout(async () => {
    retryTimer = null;
    try { pc && pc.close(); } catch(_){}
    try { await start(); } catch(_){ scheduleReconnect(); }
  }, 1500);
}

function send(obj){
  if (dc && dc.readyState === 'open') dc.send(JSON.stringify(obj));
}

function onControlMessage(e){
  let m; try { m = JSON.parse(e.data); } catch(_) { return; }
  if (m.type === 'clipboard') document.getElementById('clipText').value = m.text || '';
}

/* ---------------- Mouse / toque (Pointer Events) ---------------- */
/* Mapeia o ponto do navegador para a coordenada normalizada (0..1) do host,
   levando em conta as faixas pretas do object-fit:contain (letterbox). */
function norm(e){
  const r  = video.getBoundingClientRect();
  const vw = video.videoWidth  || r.width;
  const vh = video.videoHeight || r.height;
  if (!r.width || !r.height) return {x:0, y:0};
  const elAR = r.width / r.height;
  const vAR  = vw / vh;
  let cw, ch, ox, oy;            // dimensões e offset do conteúdo real
  if (vAR > elAR){               // limitado pela largura -> faixas em cima/baixo
    cw = r.width;  ch = r.width / vAR;  ox = 0;                 oy = (r.height - ch) / 2;
  } else {                       // limitado pela altura -> faixas nas laterais
    ch = r.height; cw = r.height * vAR; oy = 0;                 ox = (r.width  - cw) / 2;
  }
  let x = (e.clientX - r.left - ox) / cw;
  let y = (e.clientY - r.top  - oy) / ch;
  return { x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)) };
}

let lastMove = 0, pendingMove = null;
function flushMove(){
  if (pendingMove){ send({type:'mouse_move', x:pendingMove.x, y:pendingMove.y}); pendingMove = null; }
}
video.addEventListener('pointermove', (e) => {
  pendingMove = norm(e);
  const now = performance.now();
  if (now - lastMove < 16) return;          // ~60 Hz
  lastMove = now; flushMove();
});
video.addEventListener('pointerdown', (e) => {
  e.preventDefault();
  // captura o ponteiro: arrastar para fora do vídeo continua sendo rastreado
  try { video.setPointerCapture(e.pointerId); } catch(_){}
  const p = norm(e);
  send({type:'mouse_down', button:e.button, x:p.x, y:p.y});
});
video.addEventListener('pointerup', (e) => {
  e.preventDefault();
  flushMove();                              // garante a última posição antes de soltar
  const p = norm(e);
  send({type:'mouse_up', button:e.button, x:p.x, y:p.y});
  try { video.releasePointerCapture(e.pointerId); } catch(_){}
});
video.addEventListener('contextmenu', (e) => e.preventDefault());
video.addEventListener('wheel', (e) => {
  e.preventDefault(); send({type:'scroll', dy:(e.deltaY > 0 ? -3 : 3)});
}, {passive:false});

/* ---------------- Teclado físico ---------------- */
function typingInUI(){
  const a = document.activeElement;
  if (!a) return false;
  if (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA') return true;
  if (a.closest && a.closest('#term')) return true;   // foco dentro do terminal
  return false;
}
document.addEventListener('keydown', (e) => {
  if (!kbCapture || typingInUI()) return;
  e.preventDefault();
  const mod = e.ctrlKey || e.altKey || e.metaKey;
  if (e.key.length === 1 && !mod) send({type:'type_char', char:e.key});
  else send({type:'key_down', key:e.key});
});
document.addEventListener('keyup', (e) => {
  if (!kbCapture || typingInUI()) return;
  e.preventDefault();
  const mod = e.ctrlKey || e.altKey || e.metaKey;
  if (!(e.key.length === 1 && !mod)) send({type:'key_up', key:e.key});
});

/* ---------------- Terminal dedicado ---------------- */
function termSend(obj){
  if (termDc && termDc.readyState === 'open') termDc.send(JSON.stringify(obj));
}
function ensureTerminal(){
  if (termBoot) return;
  termBoot = true;
  const mount = document.getElementById('termBody');
  if (window.Terminal){                      // xterm.js disponível
    term = new Terminal({
      cursorBlink:true, fontSize:13, scrollback:5000, convertEol:false,
      fontFamily:'ui-monospace,"Cascadia Code",Consolas,monospace',
      theme:{ background:'#030916', foreground:'#d6deeb', cursor:'#22d3ee' },
    });
    try {
      if (window.FitAddon){ fitAddon = new FitAddon.FitAddon(); term.loadAddon(fitAddon); }
    } catch(_){}
    term.open(mount);
    fitTerm();
    term.onData(d => termSend({t:'in', d}));
    term.onResize(({cols, rows}) => termSend({t:'resize', cols, rows}));
  } else {                                    // fallback simples (offline)
    buildFallbackTerminal(mount);
    toast('xterm.js indisponível — usando terminal básico');
  }
}
function fitTerm(){
  if (fitAddon){ try { fitAddon.fit(); } catch(_){} }
}
function termCols(){ return term ? term.cols : 80; }
function termRows(){ return term ? term.rows : 24; }
function startTerminal(){
  ensureTerminal();
  fitTerm();
  if (!termStarted && termDc && termDc.readyState === 'open'){
    termStarted = true;
    termSend({t:'start', cols:termCols(), rows:termRows()});
  }
  if (term) term.focus();
  else if (termFallback) termFallback.inp.focus();
}
function writeTerm(data){            // data: string ou Uint8Array
  if (term){ term.write(data); return; }
  if (termFallback){
    const s = (typeof data === 'string') ? data : termDec.decode(data);
    termFallback.out.textContent += s;
    termFallback.out.scrollTop = termFallback.out.scrollHeight;
  }
}
function onTermMessage(e){
  const data = e.data;
  if (typeof data === 'string'){             // controle (JSON) vindo do host
    let m; try { m = JSON.parse(data); } catch(_){ writeTerm(data); return; }
    if (m.t === 'info') toast(m.msg);
    else if (m.t === 'exit'){ writeTerm('\\r\\n\\x1b[90m[sessão encerrada]\\x1b[0m\\r\\n'); termStarted = false; }
    return;
  }
  writeTerm(new Uint8Array(data));           // saída do shell (binário)
}
function buildFallbackTerminal(mount){
  mount.innerHTML = '';
  const out = document.createElement('div'); out.className = 'tout';
  const bar = document.createElement('div'); bar.className = 'tin';
  const inp = document.createElement('input');
  inp.type = 'text'; inp.placeholder = 'comando + Enter  (Ctrl+C interrompe)';
  inp.autocomplete = 'off'; inp.spellcheck = false;
  bar.appendChild(inp); mount.appendChild(out); mount.appendChild(bar);
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();                     // não vaza para a captura global
    if (e.key === 'Enter'){
      termSend({t:'in', d: inp.value + '\\n'}); inp.value = '';
    } else if (e.ctrlKey && (e.key === 'c' || e.key === 'C')){
      termSend({t:'in', d: '\\x03'});
    } else if (e.ctrlKey && (e.key === 'd' || e.key === 'D')){
      termSend({t:'in', d: '\\x04'});
    }
  });
  termFallback = { out, inp };
}

document.getElementById('btnTerm').onclick = () => {
  togglePanel('term');
  if (document.getElementById('term').style.display === 'block'){
    startTerminal();
    setTimeout(fitTerm, 40);
  }
};
document.getElementById('termClear').onclick = () => {
  if (term) term.clear();
  else if (termFallback) termFallback.out.textContent = '';
};
document.getElementById('termRestart').onclick = () => {
  termStarted = true;                        // já existe sessão; pedimos restart
  termSend({t:'restart', cols:termCols(), rows:termRows()});
  toast('Reiniciando shell...');
};
// reajusta o terminal quando o painel ou a janela mudam de tamanho
(function(){
  const panel = document.getElementById('term');
  if (window.ResizeObserver){
    new ResizeObserver(() => { if (panel.style.display === 'block') fitTerm(); }).observe(panel);
  }
  window.addEventListener('resize', () => { if (panel.style.display === 'block') fitTerm(); });
})();

/* ---------------- Barra: áudio ---------------- */
const btnAudio = document.getElementById('btnAudio');
const vol = document.getElementById('vol');
function setAudio(on){
  audioOn = on;
  video.muted = !on;
  if (on){
    video.volume = vol.value / 100;
    video.play().catch(()=>{});             // o clique do usuário libera o autoplay
  }
  send({type:'command', name: on ? 'audio_on' : 'audio_off'});
  btnAudio.classList.toggle('on', on);
  btnAudio.innerHTML = on ? '&#128266; Som ligado' : '&#128264; Ativar som';
  vol.style.display = on ? '' : 'none';
  toast(on ? 'Áudio do host ativado' : 'Áudio do host desligado');
}
btnAudio.onclick = () => setAudio(!audioOn);
vol.oninput = () => { video.volume = vol.value / 100; };

const btnKb = document.getElementById('btnKb');
btnKb.onclick = () => {
  kbCapture = !kbCapture; btnKb.classList.toggle('on', kbCapture);
  toast(kbCapture ? 'Teclado físico capturando' : 'Teclado físico liberado');
};

function togglePanel(id){
  const el = document.getElementById(id);
  el.style.display = (el.style.display === 'block') ? 'none' : 'block';
}
document.getElementById('btnClip').onclick  = () => togglePanel('clip');
document.getElementById('btnVkb').onclick   = () => togglePanel('kbd');
document.getElementById('btnFiles').onclick = () => { togglePanel('files'); if(document.getElementById('files').style.display==='block') loadDir(); };
document.getElementById('btnFs').onclick     = () => { (video.requestFullscreen||video.webkitRequestFullscreen).call(video); };
document.getElementById('btnLock').onclick   = () => { if(confirm('Bloquear a estação do host?')) send({type:'command', name:'lock'}); };

document.getElementById('selMon').onchange = (e) => send({type:'set_monitor', index: parseInt(e.target.value,10)});
document.getElementById('selQ').onchange   = (e) => send({type:'set_scale',   scale: parseInt(e.target.value,10)});

/* ---------------- Cursor do host ---------------- */
const btnCursor = document.getElementById('btnCursor');
function setCursor(on, quiet){
  cursorOn = on;
  btnCursor.classList.toggle('on', on);
  if (quiet) return;
  send({type:'set_cursor', on});
  toast(on ? 'Cursor do host visível' : 'Cursor do host oculto');
}
btnCursor.onclick = () => setCursor(!cursorOn);

/* ---------------- Agente Claude Code ---------------- */
const agentLog = document.getElementById('agentLog');
const agentPrompt = document.getElementById('agentPrompt');
const agentStateEl = document.getElementById('agentState');
const agentBanner = document.getElementById('agentBanner');
const AGENT_ST = { idle:'ocioso', running:'executando', done:'concluída',
                   failed:'não concluída', stopped:'interrompida', error:'erro' };
let agentNext = 0, agentTimer = null;

function addAgentEvent(ev){
  const div = document.createElement('div');
  div.className = 'ev ' + ev.kind;
  div.textContent = (ev.kind === 'user' ? '» ' : '') + ev.text;
  const atBottom = agentLog.scrollTop + agentLog.clientHeight >= agentLog.scrollHeight - 20;
  agentLog.appendChild(div);
  if (atBottom) agentLog.scrollTop = agentLog.scrollHeight;
}
function setAgentState(st, running){
  agentStateEl.textContent = AGENT_ST[st] || st;
  agentStateEl.className = 'pill ' + st;
  agentBanner.style.display = running ? 'flex' : 'none';
}
async function agentPoll(){
  clearTimeout(agentTimer);
  try {
    const d = await (await fetch('/agent/status?since=' + agentNext)).json();
    for (const ev of d.events) addAgentEvent(ev);
    agentNext = d.next;
    setAgentState(d.status, d.running);
    if (d.running) agentTimer = setTimeout(agentPoll, 800);
    else if (d.status === 'done') toast('Claude concluiu a tarefa');
  } catch(_){ agentTimer = setTimeout(agentPoll, 2000); }
}
async function agentStart(){
  const prompt = agentPrompt.value.trim();
  if (!prompt){ toast('Descreva a tarefa para o Claude'); return; }
  const r = await fetch('/agent/start', {
    method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({prompt})
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok){ toast(d.error || 'Falha ao iniciar o agente'); return; }
  agentLog.innerHTML = ''; agentNext = 0;
  agentPoll();
}
async function agentStop(){
  await fetch('/agent/stop', {method:'POST'}).catch(()=>{});
  toast('Parando o agente...');
  agentPoll();
}
document.getElementById('btnAgent').onclick = () => {
  togglePanel('agent');
  if (document.getElementById('agent').style.display === 'block') agentPrompt.focus();
};
document.getElementById('agentStart').onclick = agentStart;
document.getElementById('agentStop').onclick  = agentStop;
document.getElementById('agentTake').onclick  = agentStop;
agentPrompt.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)){ e.preventDefault(); agentStart(); }
});

/* ---------------- Clipboard / digitar ---------------- */
document.getElementById('clipSend').onclick = () =>
  send({type:'clipboard_set', text: document.getElementById('clipText').value});
document.getElementById('clipGet').onclick  = () => send({type:'clipboard_get'});
document.getElementById('typeSend').onclick = () =>
  send({type:'type', text: document.getElementById('typeText').value});

/* ---------------- Gerenciador de arquivos ---------------- */
let curPath = '';
async function loadDir(path){
  const url = '/files' + (path ? ('?path=' + encodeURIComponent(path)) : '');
  const data = await (await fetch(url)).json();
  curPath = data.path;
  document.getElementById('fpath').textContent = data.error ? ('ERRO: ' + data.error) : data.path;
  const list = document.getElementById('flist');
  list.innerHTML = '';
  data.parent && (document.getElementById('fUp').dataset.parent = data.parent);
  for (const it of data.entries){
    const div = document.createElement('div');
    div.className = 'fitem' + (it.is_dir ? ' dir' : '');
    const nm = document.createElement('span'); nm.className = 'nm';
    nm.textContent = (it.is_dir ? '\\uD83D\\uDCC1 ' : '\\uD83D\\uDCC4 ') + it.name;
    if (it.is_dir) nm.onclick = () => loadDir(joinPath(curPath, it.name));
    div.appendChild(nm);
    if (!it.is_dir){
      const a = document.createElement('a');
      a.textContent = 'baixar';
      a.href = '/download?path=' + encodeURIComponent(joinPath(curPath, it.name));
      div.appendChild(a);
      const sz = document.createElement('span'); sz.className = 'sz';
      sz.textContent = humanSize(it.size); div.appendChild(sz);
    }
    list.appendChild(div);
  }
}
function joinPath(base, name){
  const sep = base.includes('\\\\') ? '\\\\' : '/';
  return base.replace(/[\\\\/]+$/,'') + sep + name;
}
function humanSize(n){
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n/1024).toFixed(1) + ' KB';
  if (n < 1073741824) return (n/1048576).toFixed(1) + ' MB';
  return (n/1073741824).toFixed(2) + ' GB';
}
document.getElementById('fUp').onclick = (e) => {
  const p = e.currentTarget.dataset.parent; if (p) loadDir(p);
};
document.getElementById('fReload').onclick = () => loadDir(curPath);
document.getElementById('fInput').onchange = async (e) => {
  const file = e.target.files[0]; if (!file) return;
  const fd = new FormData(); fd.append('file', file);
  await fetch('/upload?target=' + encodeURIComponent(curPath), {method:'POST', body:fd});
  e.target.value = ''; loadDir(curPath);
};

/* ---------------- Teclado virtual ---------------- */
const sticky = { shift:false, ctrl:false, alt:false, meta:false };
// formato: [rotulo, jsKey, ehImprimivel, classeLargura]
const KB = [
  [['Esc','Escape',false],['F1','F1',false],['F2','F2',false],['F3','F3',false],
   ['F4','F4',false],['F5','F5',false],['F6','F6',false],['F7','F7',false],
   ['F8','F8',false],['F9','F9',false],['F10','F10',false],['F11','F11',false],['F12','F12',false]],
  [['`','`',true],['1','1',true],['2','2',true],['3','3',true],['4','4',true],
   ['5','5',true],['6','6',true],['7','7',true],['8','8',true],['9','9',true],
   ['0','0',true],['-','-',true],['=','=',true],['Backspace','Backspace',false,'w2']],
  [['Tab','Tab',false,'w15'],['q','q',true],['w','w',true],['e','e',true],['r','r',true],
   ['t','t',true],['y','y',true],['u','u',true],['i','i',true],['o','o',true],['p','p',true],
   ['[','[',true],[']',']',true],['\\\\','\\\\',true]],
  [['Caps','CapsLock',false,'w15'],['a','a',true],['s','s',true],['d','d',true],['f','f',true],
   ['g','g',true],['h','h',true],['j','j',true],['k','k',true],['l','l',true],[';',';',true],
   ["'","'",true],['Enter','Enter',false,'w2']],
  [['Shift','Shift',false,'w2'],['z','z',true],['x','x',true],['c','c',true],['v','v',true],
   ['b','b',true],['n','n',true],['m','m',true],[',',',',true],['.','.',true],['/','/',true],
   ['Shift','Shift',false,'w2']],
  [['Ctrl','Control',false],['Win','Meta',false],['Alt','Alt',false],
   ['Espaço',' ',true,'w6'],['Alt','Alt',false],['Ctrl','Control',false],
   ['Del','Delete',false],['Home','Home',false],['End','End',false]],
  [['PgUp','PageUp',false],['PgDn','PageDown',false],['Ins','Insert',false],
   ['\\u2190','ArrowLeft',false],['\\u2191','ArrowUp',false],
   ['\\u2193','ArrowDown',false],['\\u2192','ArrowRight',false]],
];
const MODS = {'Shift':'shift','Control':'ctrl','Alt':'alt','Meta':'meta'};
function buildKeyboard(){
  const root = document.getElementById('kbd');
  root.innerHTML = '<h3>Teclado virtual</h3>';
  for (const row of KB){
    const r = document.createElement('div'); r.className = 'krow';
    for (const def of row){
      const [label, jsKey, printable, wcls] = def;
      const b = document.createElement('div');
      b.className = 'key' + (wcls ? (' ' + wcls) : '');
      b.textContent = label;
      if (MODS[jsKey]){
        b.classList.add('mod'); b.dataset.mod = MODS[jsKey];
        b.onclick = () => toggleMod(MODS[jsKey], jsKey);
      } else {
        b.onclick = () => pressVirtual(jsKey, printable, label);
      }
      r.appendChild(b);
    }
    root.appendChild(r);
  }
  const hint = document.createElement('div');
  hint.className = 'khint';
  hint.textContent = 'Modificadores (Ctrl/Alt/Shift/Win) ficam ativos ate clicar de novo.';
  root.appendChild(hint);
}
function toggleMod(name, jsKey){
  sticky[name] = !sticky[name];
  send({type: sticky[name] ? 'key_down' : 'key_up', key: jsKey});
  document.querySelectorAll('.key.mod[data-mod="' + name + '"]')
    .forEach(el => el.classList.toggle('active', sticky[name]));
}
function pressVirtual(jsKey, printable, label){
  const anyMod = sticky.shift || sticky.ctrl || sticky.alt || sticky.meta;
  if (anyMod){
    send({type:'key_down', key:jsKey});
    send({type:'key_up',   key:jsKey});
  } else if (printable){
    send({type:'type_char', char: label});
  } else {
    send({type:'key_down', key:jsKey});
    send({type:'key_up',   key:jsKey});
  }
}

/* ---------------- Inicialização ---------------- */
async function init(){
  buildKeyboard();
  try {
    const inf = await (await fetch('/info')).json();
    const sel = document.getElementById('selMon');
    sel.innerHTML = '<option value="0">Todos</option>';
    for (let i = 1; i < inf.monitors; i++){
      sel.innerHTML += '<option value="' + i + '"' + (i===1?' selected':'') + '>Monitor ' + i + '</option>';
    }
    if (!inf.audio){ btnAudio.style.display = 'none'; vol.style.display = 'none'; }
    setCursor(!!inf.cursor, true);
    if (!inf.agent) document.getElementById('btnAgent').style.display = 'none';
  } catch(_){}
  agentPoll();                       // retoma o log se já houver tarefa rodando
  await start();
}
init();
</script>
</body></html>
"""
