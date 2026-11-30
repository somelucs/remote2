# -*- coding: utf-8 -*-
"""
Agentes de IA que o app sabe conduzir, um módulo por CLI:

  claude.py   Claude Code  (`claude -p`, saída stream-json)
  devin.py    Devin CLI    (`devin -p`, saída em texto + --export/hooks)

Os dois são rodados por `subprocess` pelo mesmo laço (agent.py); o usuário
escolhe qual usar no parâmetro "Agente" (campo de pedido, Controle ou site).
Para acrescentar outro agente: uma subclasse de base.Provider aqui e uma
opção a mais em config.SETTINGS["agent"].
"""

from .base import Provider
from .claude import ClaudeProvider
from .devin import DevinProvider

PROVIDERS = {p.name: p for p in (ClaudeProvider(), DevinProvider())}
DEFAULT = "claude"


def get(name):
    """Provider pelo nome em settings["agent"] (cai no padrão se desconhecido)."""
    return PROVIDERS.get(name) or PROVIDERS[DEFAULT]


def listing():
    """Situação de cada agente, para as interfaces."""
    out = []
    for p in PROVIDERS.values():
        exe = p.executable()
        out.append({"name": p.name, "label": p.label, "available": exe is not None,
                    "path": exe or "", "binary": p.binary, "docs": p.docs,
                    "login": p.login, "effort": p.supports_effort,
                    "budget": p.supports_budget})
    return out


__all__ = ["Provider", "PROVIDERS", "DEFAULT", "get", "listing"]
