"""Manage native MCP configuration in a single project's checkout."""

from hashlib import sha256
import json
import re
from pathlib import Path
from threading import Lock
import tomllib
from urllib.parse import urlsplit

from factoria.application.governance import ExecutionGovernor, GovernedAction
from factoria.application.policy_runtime import build_execution_context
from factoria.application.projects.config_schema import assert_config_writable
from factoria.git_local import ensure_local_project_files, tracked_project_files
from factoria.project_paths import project_path
from factoria.security import SecretScanner
from factoria.storage import atomic_write_bytes

_PATHS = {"codex": ".codex/config.toml", "opencode": "opencode.json"}
_START = "# >>> Factoría MCP >>>"
_END = "# <<< Factoría MCP <<<"
_LOCK = Lock()
_MAX_BYTES = 256 * 1024


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("La configuración MCP debe contener objetos.")
    return value


def _json(text: str) -> dict:
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("La configuración JSON contiene claves repetidas.")
        return result

    return _object(json.loads(text, object_pairs_hook=unique))


def _normalize(server) -> dict:
    server = _object(server)
    fields = {"command", "args", "url", "type", "enabled", "disabled"}
    if server.keys() - fields:
        raise ValueError(
            "Importa solo command y args para servidores locales, o url para remotos. "
            "Configura las credenciales en el proveedor."
        )
    if "url" in server and "command" not in server and "args" not in server:
        url = server["url"]
        if not isinstance(url, str) or any(c.isspace() for c in url):
            raise ValueError("URL MCP no válida.")
        parts = urlsplit(url)
        if (
            not parts.hostname or parts.username is not None or parts.query or parts.fragment
            or (parts.scheme != "https" and not (
                parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
            ))
        ):
            raise ValueError("Usa una URL HTTPS sin credenciales ni parámetros, o HTTP en localhost.")
        return {"url": url}
    if "url" not in server and "command" in server:
        command = server["command"]
        args = server.get("args", [])
        if isinstance(command, list) and "args" not in server:
            command, *args = command or [""]
        if (
            isinstance(command, str) and command.strip()
            and isinstance(args, list) and all(isinstance(arg, str) for arg in args)
            and all("\0" not in item and "\r" not in item and "\n" not in item for item in [command, *args])
        ):
            return {"command": command, "args": args}
    raise ValueError("Cada MCP necesita command y args, o una URL remota.")


def _import(text: str) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Pega o abre una configuración MCP en JSON o TOML.")
    data = _json(text) if text.lstrip().startswith("{") else tomllib.loads(text)
    if "mcpServers" in data:
        source = data["mcpServers"]
    elif "mcp_servers" in data:
        source = data["mcp_servers"]
    elif "mcp" in data:
        source = _object(data["mcp"])
        source = source.get("servers", source)
    else:
        source = data
    source = _object(source)
    if not 1 <= len(source) <= 100:
        raise ValueError("Importa entre 1 y 100 servidores por operación.")
    result = {}
    for name, server in source.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
            raise ValueError("Usa nombres de hasta 64 letras, números, guiones o guiones bajos.")
        result[name] = _normalize(server)
    if SecretScanner().scan_text(json.dumps(result), location="mcp"):
        raise ValueError("La configuración contiene un posible secreto.")
    return result


def _codex(text: str) -> tuple[str, dict, dict]:
    parts = re.split(r"^" + re.escape(_START) + r"\r?$", text, flags=re.MULTILINE)
    if len(parts) == 1 and _END not in text:
        return text, {}, _object(tomllib.loads(text).get("mcp_servers", {}))
    if len(parts) != 2 or not parts[1].rstrip().endswith(_END):
        raise ValueError("Revisa el bloque MCP de Factoría en .codex/config.toml.")
    base, block = parts
    managed = _object(tomllib.loads(block.rstrip().removesuffix(_END)).get("mcp_servers", {}))
    existing = _object(tomllib.loads(base).get("mcp_servers", {}))
    if managed.keys() & existing.keys():
        raise ValueError("Hay servidores duplicados en la configuración de Codex.")
    return base, managed, existing


def _encode_codex(base: str, servers: dict) -> str:
    lines = [_START]
    for name, server in servers.items():
        lines.append(f"[mcp_servers.{json.dumps(name)}]")
        lines.extend(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in server.items())
        lines.append("")
    return base + ("\n" if base and not base.endswith("\n") else "") + "\n".join([*lines, _END, ""])


def manage_project_mcp(root: Path, provider: str, request: dict) -> dict:
    if provider not in ("codex", "opencode"):
        raise ValueError("Selecciona Codex u OpenCode.")
    action = request.get("action")
    if action not in ("list", "import", "toggle"):
        raise ValueError("Operación MCP desconocida.")
    local = _PATHS[provider]
    governor = ExecutionGovernor()
    context = build_execution_context(root)
    governor.assert_allowed(GovernedAction.READ, context)
    if action != "list":
        assert_config_writable(root)
        governor.assert_allowed(GovernedAction.WRITE, context)
    with _LOCK:
        path = project_path(root, local)
        if provider == "opencode" and project_path(root, "opencode.jsonc").exists():
            raise ValueError("Este proyecto usa opencode.jsonc. Gestiona sus MCP en ese archivo.")
        raw = path.read_bytes() if path.exists() else b""
        if len(raw) > _MAX_BYTES:
            raise ValueError("La configuración MCP supera el tamaño admitido.")
        revision = sha256(raw).hexdigest()
        text = raw.decode("utf-8-sig")
        existing = {}
        legacy = False
        if provider == "codex":
            base, servers, existing = _codex(text)
        else:
            config = _json(text) if raw else {}
            mcp = _object(config.setdefault("mcp", {}))
            legacy = "servers" not in mcp and any(
                isinstance(value, dict) and value.get("type") in ("local", "remote")
                for value in mcp.values()
            )
            servers = mcp if legacy else _object(mcp.setdefault("servers", {}))
        flag = "disabled" if provider == "opencode" and not legacy else "enabled"
        tracked = local in tracked_project_files(root, (local,))
        if action != "list":
            if request.get("revision") != revision:
                raise ValueError("La configuración cambió. Actualiza la lista MCP antes de continuar.")
            if action == "import":
                incoming = _import(request.get("source"))
                overlaps = incoming.keys() & (servers.keys() | existing.keys())
                if overlaps:
                    raise ValueError("Ya existen estos MCP: " + ", ".join(sorted(overlaps)))
                for name, transport in incoming.items():
                    if provider == "opencode":
                        transport = (
                            {"type": "remote", "url": transport["url"]} if "url" in transport else
                            {"type": "local", "command": [transport["command"], *transport["args"]]}
                        )
                    servers[name] = {**transport, flag: flag == "disabled"}
            else:
                name, enabled = request.get("name"), request.get("enabled")
                if not isinstance(name, str) or name not in servers or type(enabled) is not bool:
                    raise ValueError("Selecciona un MCP gestionable y su estado.")
                _object(servers[name])[flag] = not enabled if flag == "disabled" else enabled
            output = (
                _encode_codex(base, servers) if provider == "codex"
                else json.dumps(config, ensure_ascii=False, indent=2) + "\n"
            ).encode()
            if len(output) > _MAX_BYTES:
                raise ValueError("La configuración MCP supera el tamaño admitido.")
            if provider == "codex":
                tomllib.loads(output.decode())
            ensure_local_project_files(root, (local,))
            if (path.read_bytes() if path.exists() else b"") != raw:
                raise ValueError("La configuración cambió durante la operación.")
            atomic_write_bytes(path, output)
            revision = sha256(output).hexdigest()
        return {
            "revision": revision,
            "path": local,
            "writable": not tracked,
            "servers": [
                {
                    "name": name,
                    "transport": "Remoto" if "url" in server else "Local",
                    "enabled": (not server.get("disabled", False) if flag == "disabled"
                                else server.get("enabled", True)),
                    "manageable": name in servers and not tracked,
                }
                for name, server in sorted({**existing, **servers}.items())
                if isinstance(server, dict)
            ],
        }
