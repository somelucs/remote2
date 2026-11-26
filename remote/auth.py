# -*- coding: utf-8 -*-
"""
Autenticação por senha (cookie de sessão).
"""

from config import *


def is_authed(request):
    return request.cookies.get("session") in SESSIONS


def require_auth(request):
    if not is_authed(request):
        raise web.HTTPUnauthorized(text="autenticação necessária")
