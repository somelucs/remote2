#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
Ponte para sessões GNOME/Wayland (Mutter) — SÓ LINUX. NÃO é importado pelo
app: é executado como subprocesso pelo wayland.py usando o Python do SISTEMA
(/usr/bin/python3), que tem PyGObject + GStreamer (um venv não tem).
No Ubuntu: sudo apt install python3-gi gir1.2-gstreamer-1.0 gstreamer1.0-pipewire

O que faz:
  - Abre uma sessão org.gnome.Mutter.RemoteDesktop ligada a uma sessão
    org.gnome.Mutter.ScreenCast e grava cada monitor (cursor embutido).
  - Recebe os quadros via PipeWire (GStreamer pipewiresrc -> appsink) e
    publica o mais recente de cada monitor num arquivo em /dev/shm.
  - Lê comandos de entrada (JSON, um por linha) do stdin e repassa ao
    Mutter (mouse absoluto, botões, rolagem, teclas por keysym).

Protocolo:
  stdout: uma linha JSON {"monitors": [...]} quando estiver pronto
  stdin : {"op": "motion", "x": X, "y": Y}          (coords do layout lógico)
          {"op": "button", "button": "left", "down": true}
          {"op": "scroll", "steps": N, "axis": 0}     (N > 0 = para baixo)
          {"op": "key", "keysym": K, "down": true}
  Fecha sozinho quando o stdin chega ao fim (servidor encerrado).

Formato do /dev/shm (seqlock; seq ímpar = escrita em andamento):
  uint32 magic, seq, width, height, stride  + pixels BGRx
"""

import os
import sys
import json
import mmap
import struct
import threading

import gi
gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst

HDR = struct.Struct("<5I")
MAGIC = 0x574C4652      # "RFLW"

BUS_RD = "org.gnome.Mutter.RemoteDesktop"
BUS_SC = "org.gnome.Mutter.ScreenCast"
BUS_DC = "org.gnome.Mutter.DisplayConfig"

BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}   # evdev BTN_*


def log(*a):
    print("[wayland_helper]", *a, file=sys.stderr, flush=True)


class ShmFrame:
    """Último quadro de um monitor num arquivo mapeado em /dev/shm."""

    def __init__(self, path):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        self.mm = None
        self.size = 0
        self.seq = 0
        self._resize(HDR.size)

    def _resize(self, size):
        if self.mm is not None:
            self.mm.close()
        os.ftruncate(self.fd, size)
        self.mm = mmap.mmap(self.fd, size)
        self.size = size

    def write(self, w, h, stride, data):
        need = HDR.size + stride * h
        if need != self.size:
            self._resize(need)      # leitor percebe pelo tamanho e remapeia
        self.seq += 1
        HDR.pack_into(self.mm, 0, MAGIC, self.seq, w, h, stride)
        self.mm[HDR.size:HDR.size + stride * h] = data
        self.seq += 1
        HDR.pack_into(self.mm, 0, MAGIC, self.seq, w, h, stride)

    def close(self):
        try:
            os.unlink(self.path)
        except OSError:
            pass


class Bridge:
    def __init__(self, shm_prefix):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.loop = GLib.MainLoop()
        self.shm_prefix = shm_prefix
        self.streams = []           # dicts por monitor
        self.pipelines = []
        self.ready_sent = False
        self.lock = threading.Lock()
        self.pointer = (0.0, 0.0)

    # ---- D-Bus ------------------------------------------------------------
    def call(self, dest, path, iface, method, params=None, reply=None):
        return self.bus.call_sync(dest, path, iface, method, params,
                                  GLib.VariantType(reply) if reply else None,
                                  Gio.DBusCallFlags.NONE, -1, None)

    def prop(self, dest, path, iface, name):
        v = self.call(dest, path, "org.freedesktop.DBus.Properties", "Get",
                      GLib.Variant("(ss)", (iface, name)), "(v)")
        return v.unpack()[0]

    def connectors(self):
        """Conectores dos monitores ativos, na ordem do layout lógico."""
        st = self.call(BUS_DC, "/org/gnome/Mutter/DisplayConfig", BUS_DC,
                       "GetCurrentState", None).unpack()
        logical = sorted(st[2], key=lambda lm: (not lm[4], lm[0], lm[1]))  # primário 1º
        out = []
        for lm in logical:
            for mon in lm[5]:
                if mon[0] not in out:
                    out.append(mon[0])
        return out

    def start(self):
        rd_path = self.call(BUS_RD, "/org/gnome/Mutter/RemoteDesktop", BUS_RD,
                            "CreateSession", None, "(o)").unpack()[0]
        self.rd_path = rd_path
        sid = self.prop(BUS_RD, rd_path, BUS_RD + ".Session", "SessionId")
        sc_path = self.call(BUS_SC, "/org/gnome/Mutter/ScreenCast", BUS_SC, "CreateSession",
                            GLib.Variant("(a{sv})", ({"remote-desktop-session-id":
                                                      GLib.Variant("s", sid)},)),
                            "(o)").unpack()[0]

        for i, conn in enumerate(self.connectors()):
            spath = self.call(BUS_SC, sc_path, BUS_SC + ".Session", "RecordMonitor",
                              GLib.Variant("(sa{sv})", (conn, {
                                  "cursor-mode": GLib.Variant("u", 1),   # embutido
                              })), "(o)").unpack()[0]
            s = {"index": i, "connector": conn, "path": spath, "node": None,
                 "shm": ShmFrame("%s-%d" % (self.shm_prefix, i))}
            self.streams.append(s)
            self.bus.signal_subscribe(BUS_SC, BUS_SC + ".Stream", "PipeWireStreamAdded",
                                      spath, None, Gio.DBusSignalFlags.NONE,
                                      self._on_stream_added, s)

        self.bus.signal_subscribe(BUS_RD, BUS_RD + ".Session", "Closed", rd_path, None,
                                  Gio.DBusSignalFlags.NONE, self._on_closed, None)
        self.call(BUS_RD, rd_path, BUS_RD + ".Session", "Start", None)

    def _on_closed(self, *args):
        log("sessão encerrada pelo Mutter")
        self.loop.quit()

    def _on_stream_added(self, conn, sender, path, iface, signal, params, s):
        s["node"] = params.unpack()[0]
        p = self.prop(BUS_SC, s["path"], BUS_SC + ".Stream", "Parameters")
        s["left"], s["top"] = p.get("position", (0, 0))
        s["width"], s["height"] = p.get("size", (0, 0))
        self._start_pipeline(s)
        if all(x["node"] is not None for x in self.streams) and not self.ready_sent:
            self.ready_sent = True
            mons = [dict({k: x[k] for k in ("connector", "left", "top", "width", "height")},
                         shm=x["shm"].path) for x in self.streams]
            print(json.dumps({"monitors": mons}), flush=True)

    # ---- PipeWire / GStreamer --------------------------------------------
    def _start_pipeline(self, s):
        pipe = Gst.parse_launch(
            "pipewiresrc name=src always-copy=true ! videoconvert ! "
            "video/x-raw,format=BGRx ! appsink name=sink emit-signals=true "
            "max-buffers=1 drop=true sync=false")
        pipe.get_by_name("src").set_property("path", str(s["node"]))
        pipe.get_by_name("sink").connect("new-sample", self._on_sample, s)
        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_gst_error)
        pipe.set_state(Gst.State.PLAYING)
        self.pipelines.append(pipe)

    def _on_gst_error(self, bus, msg):
        err, dbg = msg.parse_error()
        log("erro GStreamer:", err.message, dbg or "")
        self.loop.quit()

    def _on_sample(self, sink, s):
        sample = sink.emit("pull-sample")
        caps = sample.get_caps().get_structure(0)
        w, h = caps.get_value("width"), caps.get_value("height")
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        if ok:
            try:
                stride = info.size // h if h else w * 4
                s["shm"].write(w, h, stride, info.data)
            finally:
                buf.unmap(info)
        return Gst.FlowReturn.OK

    # ---- Entrada -----------------------------------------------------------
    def _stream_at(self, x, y):
        for s in self.streams:
            if (s["node"] is not None and s["left"] <= x < s["left"] + s["width"]
                    and s["top"] <= y < s["top"] + s["height"]):
                return s
        return self.streams[0] if self.streams else None

    def handle(self, cmd):
        op = cmd.get("op")
        sess = BUS_RD + ".Session"
        if op == "motion":
            x, y = float(cmd["x"]), float(cmd["y"])
            s = self._stream_at(x, y)
            if s is None or s["node"] is None:
                return
            self.pointer = (x, y)
            self.call(BUS_RD, self.rd_path, sess, "NotifyPointerMotionAbsolute",
                      GLib.Variant("(sdd)", (s["path"], x - s["left"], y - s["top"])))
        elif op == "button":
            self.call(BUS_RD, self.rd_path, sess, "NotifyPointerButton",
                      GLib.Variant("(ib)", (BUTTONS.get(cmd.get("button"), 0x110),
                                            bool(cmd.get("down")))))
        elif op == "scroll":
            steps = int(cmd.get("steps", 0))
            if steps:
                self.call(BUS_RD, self.rd_path, sess, "NotifyPointerAxisDiscrete",
                          GLib.Variant("(ui)", (int(cmd.get("axis", 0)), steps)))
        elif op == "key":
            self.call(BUS_RD, self.rd_path, sess, "NotifyKeyboardKeysym",
                      GLib.Variant("(ub)", (int(cmd["keysym"]), bool(cmd.get("down")))))

    def stdin_loop(self):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                self.handle(json.loads(line))
            except Exception as e:
                log("comando falhou:", line, "->", e)
        GLib.idle_add(self.loop.quit)     # servidor fechou o pipe

    def run(self):
        self.start()
        threading.Thread(target=self.stdin_loop, daemon=True).start()
        try:
            self.loop.run()
        finally:
            for p in self.pipelines:
                p.set_state(Gst.State.NULL)
            for s in self.streams:
                s["shm"].close()
            try:
                self.call(BUS_RD, self.rd_path, BUS_RD + ".Session", "Stop", None)
            except Exception:
                pass


if __name__ == "__main__":
    Gst.init(None)
    prefix = sys.argv[1] if len(sys.argv) > 1 else "/dev/shm/remote-interface-%d" % os.getpid()
    try:
        Bridge(prefix).run()
    except Exception as e:
        log("falha:", e)
        sys.exit(1)
