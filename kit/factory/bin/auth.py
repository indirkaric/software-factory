"""How the local check authenticates as a test user, for verify (imported, not run).

config.json `verify.auth` picks a provider ({"provider": ...}; default keycloak):
  keycloak        the development stack's Keycloak: password grant of `client_id` in `realm`
                  (defaults: the old `verify.realm` / `verify.client_id`); `url` overrides
                  http://localhost:<AUTH_PORT>; users default to admin/manager/user/basic,
                  password = user name
  token-endpoint  the project's own login: POST `path` on `service` (or a full `url`), body
                  `body` with {username}/{password} filled in (`format`: json or form), the
                  token at `token_field` (dotted, default access_token), sent as
                  `Authorization: <scheme> <token>` (scheme default Bearer)
  api-key         `header` (default X-API-Key) with each user's `key`
  none            no credentials; `auth` prints a harmless marker header
`users`: {"<role>": {"username": ..., "password": ...} | {"key": ...}}. A value `env:NAME` is read
from the environment, then from the stack's .env (test users from the project's seed or .env).
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

PROVIDERS = ("keycloak", "token-endpoint", "api-key", "none")
KEYCLOAK_USERS = ("admin", "manager", "user", "basic")


class AuthError(Exception):
    pass


def settings(vcfg):
    a = dict(vcfg.get("auth") or {})
    a.setdefault("provider", "keycloak")
    if a["provider"] == "keycloak":
        a.setdefault("realm", vcfg.get("realm", "factory"))
        a.setdefault("client_id", vcfg.get("client_id", "factory-app"))
    return a


def roles(vcfg):
    a = settings(vcfg)
    if a.get("users"):
        return list(a["users"])
    return list(KEYCLOAK_USERS) if a["provider"] in ("keycloak", "none") else []


def problems(vcfg):
    """What is wrong with verify.auth ([] when usable)."""
    a = settings(vcfg)
    p = a["provider"]
    if p not in PROVIDERS:
        return [f"verify.auth.provider is {p!r}; one of {', '.join(PROVIDERS)}"]
    if p == "token-endpoint" and not (a.get("url") or (a.get("service") and a.get("path"))):
        return ["verify.auth (token-endpoint) needs `url`, or `service` and `path`"]
    if p in ("token-endpoint", "api-key") and not a.get("users"):
        return [f"verify.auth ({p}) needs `users`: one entry per test role"]
    return []


def value(v, env):
    if isinstance(v, str) and v.startswith("env:"):
        name = v[4:]
        got = os.environ.get(name, env.get(name))
        if got is None:
            raise AuthError(f"{name} is set neither in the environment nor in the stack's .env")
        return got
    return v


def user(a, role, env):
    users = a.get("users") or {}
    if users:
        if role not in users:
            raise AuthError(f"no test user for role {role}; verify.auth.users has {', '.join(users)}")
        return {k: value(v, env) for k, v in users[role].items()}
    return {"username": role, "password": role}


def dig(doc, path):
    for part in path.split("."):
        doc = doc[int(part)] if isinstance(doc, list) else doc[part]
    return doc


def post(url, data, headers):
    req = urllib.request.Request(url, data, headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise AuthError(f"{url} answered {e.code} for the test user")
    except (OSError, ValueError) as e:
        raise AuthError(f"{url} gave no token: {getattr(e, 'reason', e)}")


def token(vcfg, role, env, base_url):
    """The raw credential for role (a token or key; '' for none). base_url(service) is the URL
    the host reaches a service at (the run's port when the task runs it, else the stack's)."""
    a = settings(vcfg)
    p = a["provider"]
    if p == "none":
        return ""
    u = user(a, role, env)
    if p == "api-key":
        if not u.get("key"):
            raise AuthError(f"verify.auth.users.{role} has no key")
        return u["key"]
    if p == "keycloak":
        base = a.get("url") or f"http://localhost:{env.get('AUTH_PORT', '8080')}"
        url = f"{base.rstrip('/')}/realms/{a['realm']}/protocol/openid-connect/token"
        data = urllib.parse.urlencode({"grant_type": "password", "client_id": a["client_id"],
                                       "username": u.get("username"), "password": u.get("password")}).encode()
        doc = post(url, data, {"Content-Type": "application/x-www-form-urlencoded"})
        return doc["access_token"]
    url = a.get("url") or (base_url(a["service"]).rstrip("/") + a["path"])
    body = {k: (v.format(**u) if isinstance(v, str) else v) for k, v in
            (a.get("body") or {"username": "{username}", "password": "{password}"}).items()}
    if a.get("format", "json") == "form":
        data, ctype = urllib.parse.urlencode(body).encode(), "application/x-www-form-urlencoded"
    else:
        data, ctype = json.dumps(body).encode(), "application/json"
    doc = post(url, data, {"Content-Type": ctype, "Accept": "application/json"})
    try:
        return str(dig(doc, a.get("token_field", "access_token")))
    except (KeyError, IndexError, TypeError, ValueError):
        raise AuthError(f"{url} answered without {a.get('token_field', 'access_token')}")


def header(vcfg, role, env, base_url):
    """The HTTP header that authenticates as role: `Name: value`."""
    a = settings(vcfg)
    tok = token(vcfg, role, env, base_url)
    if a["provider"] == "none":
        return f"X-Factory-Check: {role}"
    if a["provider"] == "api-key":
        return f"{a.get('header', 'X-API-Key')}: {tok}"
    return f"Authorization: {a.get('scheme', 'Bearer')} {tok}"
