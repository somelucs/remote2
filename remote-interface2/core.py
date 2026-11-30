# -*- coding: utf-8 -*-
"""
Estado compartilhado entre as três partes do app, cada uma em sua thread:

  ui.py      (thread principal, Tk)   -> campo de pedido + painel "Controle"
  server.py  (thread do aiohttp)      -> site e API da ferramenta do agente
  agent.py   (thread por execução)    -> subprocesso do agente (Claude Code ou Devin)

Ninguém chama o outro diretamente: todos leem/escrevem aqui (sob um lock) e
as interfaces consultam periodicamente o que mudou (contadores `*_rev` e o
índice dos eventos), o que evita tocar no Tk fora da thread principal.
"""

import os
import json
import time
import uuid
import threading

import config


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:       # Windows: antivírus/indexador com o arquivo aberto
            time.sleep(0.05 * (attempt + 1))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    try:
        os.remove(tmp)
    except OSError:
        pass


class Core:
    def __init__(self):
        self.lock = threading.RLock()
        for d in (config.SHOTS_DIR, config.RUN_DIR):
            os.makedirs(d, exist_ok=True)

        # ---- parâmetros (persistidos) ------------------------------------
        self.settings = {s["key"]: s["default"] for s in config.SETTINGS}
        saved = _load(config.SETTINGS_FILE, {})
        for k, v in (saved.items() if isinstance(saved, dict) else ()):
            try:
                self.settings[k] = config.coerce(k, v)
            except ValueError:
                pass
        self.settings_rev = 1

        # ---- observações do agente e histórico (persistidos) -------------
        self.notes = _load(config.NOTES_FILE, [])
        if not isinstance(self.notes, list):
            self.notes = []
        self.notes_rev = 1
        self.history = _load(config.HISTORY_FILE, [])
        if not isinstance(self.history, list):
            self.history = []
        self.history_rev = 1

        # ---- atividade ao vivo --------------------------------------------
        self.events = []
        self.next_index = 0
        self.run = None               # AgentRun atual (ou o último)
        self.last_session = None      # {"agent", "id", "workdir"} p/ "manter contexto"

        # ---- tela -----------------------------------------------------------
        self.backend = None           # backend.Backend (definido no main)
        self.overlays = []            # retângulos absolutos das 2 janelas do app
        self.last_shot = None         # último PNG entregue ao agente
        self.shot_rev = 0
        self.shot_size = None         # (w, h) do último screenshot
        self.shot_monitor = None      # geometria do monitor desse screenshot
        self.inject_guard = 0.0       # até quando ignorar Enter/Espaço (são do agente)

        self.web_url = ""             # endereço do site (definido pelo server)
        self.agent_url = ""           # endereço que o agent_cli usa
        self.stop_backend = "janelas do app"   # como Enter/Espaço são detectados
        self.quit_requested = False

    # ------------------------------------------------------------ parâmetros
    def get(self, key):
        with self.lock:
            return self.settings[key]

    def update_settings(self, changes):
        """Aplica {chave: valor}. Retorna os valores efetivos. Levanta ValueError."""
        if not isinstance(changes, dict):
            raise ValueError("envie um objeto {parâmetro: valor}")
        clean = {k: config.coerce(k, v) for k, v in changes.items()}
        with self.lock:
            changed = {k: v for k, v in clean.items() if self.settings.get(k) != v}
            if changed:
                self.settings.update(changed)
                self.settings_rev += 1
                _save(config.SETTINGS_FILE, self.settings)
        return clean

    # --------------------------------------------------------------- agentes
    def provider(self):
        """O agente escolhido agora (agents.Provider)."""
        import agents
        return agents.get(self.get("agent"))

    # -------------------------------------------------------------- eventos
    def log(self, kind, text, run_id=None):
        with self.lock:
            self.events.append({"i": self.next_index, "ts": time.time(),
                                "kind": kind, "text": str(text)[:6000],
                                "run": run_id})
            self.next_index += 1
            extra = len(self.events) - config.MAX_EVENTS
            if extra > 0:
                del self.events[:extra]

    def events_since(self, since):
        with self.lock:
            return [e for e in self.events if e["i"] >= since], self.next_index

    # ---------------------------------------------------------- observações
    def add_note(self, kind, title, text, run_id=None, prompt=""):
        note = {"id": uuid.uuid4().hex[:12], "ts": time.time(), "kind": kind,
                "title": title.strip()[:200], "text": text.strip()[:20000],
                "run": run_id, "prompt": prompt[:300]}
        with self.lock:
            self.notes.append(note)
            self.notes_rev += 1
            _save(config.NOTES_FILE, self.notes)
        return note

    def delete_notes(self, note_id=None):
        with self.lock:
            if note_id is None:
                self.notes = []
            else:
                self.notes = [n for n in self.notes if n.get("id") != note_id]
            self.notes_rev += 1
            _save(config.NOTES_FILE, self.notes)

    # ------------------------------------------------------------ histórico
    def add_history(self, entry):
        with self.lock:
            self.history.append(entry)
            del self.history[:-config.MAX_HISTORY]
            self.history_rev += 1
            _save(config.HISTORY_FILE, self.history)

    def clear_history(self):
        with self.lock:
            self.history = []
            self.history_rev += 1
            _save(config.HISTORY_FILE, self.history)

    # ------------------------------------------------------------- execução
    @property
    def running(self):
        run = self.run
        return bool(run and run.running)

    def start(self, prompt):
        """Inicia um pedido com o agente escolhido. Retorna (ok, mensagem_de_erro)."""
        from agent import AgentRun
        prompt = (prompt or "").strip()
        if not prompt:
            return False, "descreva o pedido"
        with self.lock:
            if self.running:
                return False, "já existe um pedido em execução"
            provider = self.provider()
            if not provider.available():
                return False, provider.missing_message()
            self.run = AgentRun(self, prompt, provider)
            run = self.run
        run.start()
        return True, ""

    def stop(self, reason="usuário"):
        run = self.run
        if run and run.running:
            run.stop(reason)
            return True
        return False

    def wait_idle(self, timeout=3.0):
        """Espera a execução atual terminar de se encerrar (limpeza incluída)."""
        run = self.run
        if run is not None and run.thread.is_alive():
            run.thread.join(timeout)

    def status(self):
        """Resumo da execução atual/última para as interfaces."""
        run = self.run
        if not run:
            provider = self.provider()
            return {"state": "idle", "running": False, "activity": "Aguardando um pedido",
                    "prompt": "", "summary": "", "started": None, "ended": None,
                    "turns": 0, "cost": 0.0, "round": 0, "model": "",
                    "agent": provider.name, "agent_label": provider.label, "id": None}
        return run.snapshot()

    # ------------------------------------------------- guarda de teclas do agente
    def guard_injected_keys(self, seconds=0.5):
        """O agente vai digitar: Enter/Espaço que chegarem agora não são do usuário."""
        self.inject_guard = max(self.inject_guard, time.time() + seconds)

    def user_stop_key(self, physical=False):
        """Enter/Espaço foi pressionado. Para a execução se a tecla for do usuário.

        physical=True: a origem garante que a tecla é do teclado de verdade
        (leitura do kernel no Linux, ou o gancho do Windows, que marca as
        teclas injetadas). Senão veio de um caminho onde também chegam as
        teclas que o próprio agente injeta, e vale a janela de guarda.
        """
        run = self.run
        if not (run and run.running) or not self.get("stop_keys"):
            return False
        if time.time() - run.started < 0.6:     # ainda é o Enter que enviou o pedido
            return False
        if not physical and time.time() < self.inject_guard:
            return False
        return self.stop("tecla")
