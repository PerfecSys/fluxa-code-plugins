"""The connections and their passwords.

Two lists: the global one (bancos.json beside the editor's config.json — every folder sees
it) and the project's (.fluxa-code/bancos.json in the open folder — no password in it, so
it can go into git). A connection is known by its ref, "global:<id>" or "project:<id>".

And, with the editor connected to the company's vault (the core's vault.py), the vault's own:
"vault:<bundle>" — the bundles with KIND that the person's groups get. Nothing of those is
kept here, not even encrypted: where the database is and the password come from the vault
each time a connection opens, the person's side for the person and the assistant's for the
AI assistants (vault_side). They can't be edited here: the vault's administrator does that.

Passwords never reach the browser and are never written in clear: bancos-senhas.json (beside
config.json) keeps them encrypted (Fernet) with a key of the user's, outside every project —
bancos.key, readable only by the user (chmod 600); on Windows that key is also sealed with
the user's Windows login (DPAPI). CE_BANCOS_KEY (a Fernet key) replaces the file — for an
editor served on the web, where the key is kept with the server's other secrets.
"""

import base64
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

import config_store
from routers.fs import _workspace_root
from i18n import http_error

KINDS = ("oracle", "postgres", "mysql", "mssql", "sqlite")
VAULT = "vault"  # the scope of a connection that comes from the company's vault
# a bundle's keys → what a connection keeps (the vault's "connection bundle")
VAULT_KEYS = {"KIND": "kind", "HOST": "host", "PORT": "port", "DATABASE": "database", "SERVICE": "service",
              "DSN": "dsn", "USER": "user", "FILE": "file", "SSL": "ssl"}
YES = {"1", "true", "yes", "on", "sim", "s", "y"}
PROJECT_DIR = ".fluxa-code"  # the editor's files in a project: bancos.json, consultas/
LEGACY_DIR = ".code-editor"  # its name before Fluxa Code
DEFAULT_PORTS = {"oracle": 1521, "postgres": 5432, "mysql": 3306, "mssql": 1433}
# what a connection keeps (anything else sent is ignored)
FIELDS = {
    "name": str, "kind": str, "host": str, "port": int, "service": str, "dsn": str,
    "database": str, "user": str, "file": str, "ssl": bool,
    "savePassword": bool, "confirmWrites": bool, "autocommit": bool,
}
_lock = threading.Lock()


def _config_dir() -> Path:
    return Path(config_store.CONFIG_PATH).parent


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def project_dir() -> str:
    """.fluxa-code — or .code-editor in a project that has it and not .fluxa-code (made before
    the new name): its connections and query files stay where they are."""
    try:
        root = _workspace_root()
    except HTTPException:
        return PROJECT_DIR
    return LEGACY_DIR if (root / LEGACY_DIR).is_dir() and not (root / PROJECT_DIR).exists() else PROJECT_DIR


def project_file() -> str:
    return f"{project_dir()}/bancos.json"


# --- the lists -------------------------------------------------------------------------

def _list_path(scope: str) -> Path:
    if scope == "global":
        return _config_dir() / "bancos.json"
    if scope == "project":
        return _workspace_root() / project_file()
    raise http_error(400, "bancos.unknownScope", scope=scope)


def clean(data: dict[str, Any]) -> dict[str, Any]:
    """What a connection keeps, typed; refuses one that can't connect anywhere."""
    out: dict[str, Any] = {}
    for key, kind in FIELDS.items():
        if key not in data or data[key] is None:
            continue
        value = data[key]
        try:
            out[key] = value.strip() if kind is str and isinstance(value, str) else kind(value)
        except (TypeError, ValueError):
            raise http_error(400, "bancos.badValue", field=key) from None
    if out.get("kind") not in KINDS:
        raise http_error(400, "bancos.chooseKind")
    if not out.get("name"):
        raise http_error(400, "bancos.nameIt")
    if out["kind"] == "sqlite":
        if not out.get("file"):
            raise http_error(400, "bancos.sqliteFile")
    elif not out.get("dsn") and not out.get("host"):
        raise http_error(400, "bancos.host")
    out.setdefault("savePassword", out["kind"] != "sqlite")
    out.setdefault("confirmWrites", True)
    out.setdefault("autocommit", False)
    if out["kind"] in DEFAULT_PORTS and not out.get("port"):
        out["port"] = DEFAULT_PORTS[out["kind"]]
    return out


def _load(scope: str) -> list[dict[str, Any]]:
    data = _read_json(_list_path(scope), {})
    items = data.get("conexoes", []) if isinstance(data, dict) else []
    return [c for c in items if isinstance(c, dict) and c.get("id") and c.get("kind") in KINDS]


def _save(scope: str, items: list[dict[str, Any]]) -> None:
    note = ("Conexões de banco do Fluxa Code. Sem senhas: elas ficam criptografadas "
            "na pasta do usuário.")
    _write_json(_list_path(scope), {"_sobre": note, "conexoes": items})


def has_workspace() -> bool:
    try:
        _workspace_root()
        return True
    except HTTPException:
        return False


def is_vault(ref: str | None) -> bool:
    return bool(ref) and ref.startswith(f"{VAULT}:")


def _vault():
    """The editor's vault module — None in an editor from before it had one."""
    try:
        import vault
    except ImportError:
        return None
    return vault


def vault_connections() -> tuple[list[dict[str, Any]], str | None]:
    """The vault's bundles that are database connections, as the panel lists them — and why
    the vault didn't give them, when it didn't. What a row has is what the vault's list has:
    the name, the kind, the environment and whether the AI assistants have an account there."""
    vault = _vault()
    if vault is None or not vault.connected():
        return [], None
    try:
        bundles = vault.bundles()
    except vault.VaultError as err:
        return [], str(err)
    out = []
    for b in bundles:
        if b.get("kind") not in KINDS:
            continue  # a bundle of something else (a service's variables)
        out.append({
            "id": b["name"], "ref": f"{VAULT}:{b['name']}", "scope": VAULT, "name": b["name"], "kind": b["kind"],
            "environment": str(b.get("environment") or ""), "description": str(b.get("description") or ""),
            "assistant": bool(b.get("assistant")), "expired": bool(b.get("expired")),
            # the vault has the password: never asked here, never kept here
            "hasPassword": True, "savePassword": False, "confirmWrites": True, "autocommit": False,
        })
    return out, None


def vault_side(ref: str, role: str) -> tuple[dict[str, Any], str | None]:
    """A vault connection as one of its sides gets it — "person" or "assistant" — and that
    side's password. Read from the vault now, so its history says who took the credential and
    for whom; raises HTTPException with what the vault said (403: no account for that side)."""
    vault = _vault()
    name = ref.partition(":")[2]
    if vault is None:
        raise http_error(404, "bancos.connectionNotFound")
    try:
        entries = vault.read(name, role)
    except vault.VaultError as err:
        raise HTTPException(err.status, str(err)) from None
    data: dict[str, Any] = {"name": name, "savePassword": False, "confirmWrites": True, "autocommit": False}
    for key, field in VAULT_KEYS.items():
        if key not in entries:
            continue
        value = entries[key].strip()
        if field == "kind":
            value = value.lower()
        elif field == "ssl":
            value = value.lower() in YES
        elif field == "port" and not value:
            continue
        data[field] = value
    if data.get("kind") not in KINDS:
        raise http_error(400, "bancos.vaultNotConnection", name=name)
    return {**clean(data), "ref": ref, "scope": VAULT}, entries.get("PASSWORD") or None


def all_connections() -> list[dict[str, Any]]:
    """Every connection the open folder sees — the vault's first (on a name both have, the
    one the company governs is the one a name means), then the project's; with hasPassword."""
    out = list(vault_connections()[0])
    for scope in ("project", "global"):
        if scope == "project" and not has_workspace():
            continue
        for c in _load(scope):
            ref = f"{scope}:{c['id']}"
            out.append({**c, "ref": ref, "scope": scope, "hasPassword": has_secret(ref)})
    return out


def get(ref: str) -> dict[str, Any]:
    scope, _, ident = ref.partition(":")
    if scope == VAULT:
        items, error = vault_connections()
        for c in items:
            if c["id"] == ident:
                return c
        if error:
            raise HTTPException(502, error)
        raise http_error(404, "bancos.connectionNotFound")
    for c in _load(scope):
        if c["id"] == ident:
            return {**c, "ref": ref, "scope": scope}
    raise http_error(404, "bancos.connectionNotFound")


def save(scope: str, data: dict[str, Any], ref: str | None = None, password: str | None = None) -> dict[str, Any]:
    """Creates (ref None) or updates a connection — moving it to `scope` if it was elsewhere,
    its password along. password: None keeps the stored one, "" removes it, text replaces it."""
    if is_vault(ref) or scope == VAULT:
        raise http_error(400, "bancos.vaultManaged")
    item = clean(data)
    with _lock:
        if ref:
            get(ref)  # 404 if it's gone
            old_scope, _, ident = ref.partition(":")
        else:
            old_scope, ident = scope, secrets.token_hex(4)
        item["id"] = ident
        if old_scope != scope:
            _save(old_scope, [c for c in _load(old_scope) if c["id"] != ident])
        items = _load(scope)
        if any(c["id"] == ident for c in items):
            items = [item if c["id"] == ident else c for c in items]
        else:
            items.append(item)
        _save(scope, items)
    new_ref = f"{scope}:{ident}"
    if ref and ref != new_ref:
        moved = get_secret(ref)
        set_secret(ref, None)
        if moved and password is None:
            set_secret(new_ref, moved)
    if not item.get("savePassword"):
        set_secret(new_ref, None)
    elif password is not None:
        set_secret(new_ref, password or None)
    return {**get(new_ref), "hasPassword": has_secret(new_ref)}


def delete(ref: str) -> None:
    if is_vault(ref):
        raise http_error(400, "bancos.vaultManaged")
    scope, _, ident = ref.partition(":")
    with _lock:
        get(ref)
        _save(scope, [c for c in _load(scope) if c["id"] != ident])
    set_secret(ref, None)


# --- the passwords ---------------------------------------------------------------------

def _dpapi(data: bytes, protect: bool) -> bytes:
    """Windows: the bytes sealed/unsealed with the user's login (CryptProtectData)."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buffer = ctypes.create_string_buffer(data, len(data))
    source, result = Blob(len(data), buffer), Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)):
        raise OSError("O Windows não liberou a chave das senhas (DPAPI).")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


def _key() -> bytes:
    if os.environ.get("CE_BANCOS_KEY"):
        return os.environ["CE_BANCOS_KEY"].encode()
    path = _config_dir() / "bancos.key"
    if path.exists():
        raw = path.read_bytes()
        return _dpapi(raw, protect=False) if os.name == "nt" else raw.strip()
    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)  # only the user reads it
    with os.fdopen(fd, "wb") as f:
        f.write(_dpapi(key, protect=True) if os.name == "nt" else key)
    return key


def _secrets_path() -> Path:
    return _config_dir() / "bancos-senhas.json"


def _secret_key(ref: str) -> str:
    """Project connections are per folder: the same id in two projects is two passwords."""
    scope, _, ident = ref.partition(":")
    if scope == "project":
        return f"project:{_workspace_root().as_posix()}:{ident}"
    return ref


def has_secret(ref: str) -> bool:
    return _secret_key(ref) in _read_json(_secrets_path(), {})


def get_secret(ref: str) -> str | None:
    token = _read_json(_secrets_path(), {}).get(_secret_key(ref))
    if not token:
        return None
    try:
        return Fernet(_key()).decrypt(base64.urlsafe_b64decode(token)).decode("utf-8")
    except (InvalidToken, ValueError, OSError):
        return None  # another key (the file was copied from elsewhere): ask again


def set_secret(ref: str, password: str | None) -> None:
    with _lock:
        data = _read_json(_secrets_path(), {})
        key = _secret_key(ref)
        if password:
            token = Fernet(_key()).encrypt(password.encode("utf-8"))
            data[key] = base64.urlsafe_b64encode(token).decode()
        else:
            data.pop(key, None)
        _write_json(_secrets_path(), data)
        if os.name != "nt":
            os.chmod(_secrets_path(), 0o600)
