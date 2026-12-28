"""Turns one API description into a folder of tools, in a process of its own.

    python worker.py <url> <name> <folder>

It reads the description, has Charter write the tools, refuses the result if it holds anything but
declarations, and saves what Hermes needs to list them. No model is involved.
"""

from __future__ import annotations

import ast
import contextlib
import importlib
import importlib.util
import io
import ipaddress
import json
import re
import socket
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

WRITES = {"POST", "PUT", "PATCH", "DELETE"}
MAX_BYTES = 64 * 1024 * 1024

# Everything a drafted pack is made of. An API description comes from the internet, and what is
# written from it gets run, so a file holding anything else is refused before it is imported.
_IMPORTS = {
    "__future__", "typing", "pydantic", "charter.auth", "charter.factories", "charter.packs",
    "charter.tool", "charter.types", "charter.types.model",
}  # fmt: skip
# These two can also turn a string into running code (`ForwardRef`, `TypeAdapter`), so by name.
_NAMES = {
    "__future__": {"annotations"},
    "typing": {"Annotated", "Any", "Dict", "List", "Literal", "Optional", "Set", "Tuple", "Union"},
    "pydantic": {"Field"},
}
_NODES = (
    ast.Module, ast.Expr, ast.Constant, ast.ImportFrom, ast.alias, ast.Assign, ast.AnnAssign,
    ast.ClassDef, ast.Name, ast.Load, ast.Store, ast.Subscript, ast.Tuple, ast.List, ast.Dict,
    ast.Call, ast.keyword, ast.UnaryOp, ast.USub, ast.FunctionDef, ast.arguments, ast.arg,
)  # fmt: skip
# A type may be written as a string, which gets evaluated. Without a bracket to call with, nothing runs.
_TYPE_IN_QUOTES = re.compile(r"[\w\[\], |.]+")


# A `$ref` to another file, up to its `#`, in JSON or YAML.
_PART = re.compile(r"""["']?\$ref["']?\s*:\s*["']?([^"'#\s]+)""")


# Where a description may be kept, and no API is served.
_CODE_HOSTS = ("https://raw.githubusercontent.com/", "https://github.com/", "https://gitlab.com/")


class Refused(Exception):
    """Why no tools were made, in words the agent can pass on."""


def _may_import(module: str, name: str) -> bool:
    """Of Charter's modules, only what Charter wrote: they import `typing` and more themselves."""
    if module in _NAMES:
        return name in _NAMES[module]
    thing = getattr(importlib.import_module(module), name, None)
    return str(getattr(thing, "__module__", "")).split(".")[0] == "charter"


def only_declares(source: str, where: str, builder: str) -> None:
    """Refuse a file that does more than declare fields and tools."""
    tree = ast.parse(source)
    imported = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and not node.level
        for alias in node.names
    }

    def check(node: ast.AST, in_type: bool) -> None:
        line = getattr(node, "lineno", 0)
        if not isinstance(node, _NODES):
            raise Refused(f"{where}:{line} holds {type(node).__name__}, which no tool needs")
        if isinstance(node, ast.ImportFrom) and not node.level and node.module not in _IMPORTS:
            raise Refused(f"{where}:{line} imports {node.module}")
        if isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                if not _may_import(str(node.module), alias.name):
                    raise Refused(f"{where}:{line} imports {alias.name} from {node.module}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in {*imported, builder}:
                raise Refused(f"{where}:{line} calls {ast.unparse(node.func)[:60]}")
            in_type = False
        if (
            isinstance(node, ast.Name)
            and node.id.startswith("__")
            and node.id not in ("__name__", "__all__")
        ):
            raise Refused(f"{where}:{line} uses {node.id}")
        if isinstance(node, ast.FunctionDef) and (node.name != "configure" or node.decorator_list):
            raise Refused(f"{where}:{line} defines {node.name}()")
        if isinstance(node, ast.ClassDef) and node.decorator_list:
            raise Refused(f"{where}:{line} decorates {node.name}")
        if isinstance(node, ast.Subscript):
            in_type = not (isinstance(node.value, ast.Name) and node.value.id == "Literal")
        quoted = node.value if isinstance(node, ast.Constant) else None
        if in_type and isinstance(quoted, str) and not _TYPE_IN_QUOTES.fullmatch(quoted):
            raise Refused(f"{where}:{line} has a type that is not one")
        for field, value in ast.iter_fields(node):
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, ast.AST):
                    check(child, in_type or field in ("annotation", "returns"))

    check(tree, False)


def public_addresses_only() -> None:
    """No request this process makes may reach this computer or the network it is on."""
    resolve = socket.getaddrinfo

    def guarded(host: Any, *args: Any, **kwargs: Any) -> Any:
        found = resolve(host, *args, **kwargs)
        for entry in found:
            if not ipaddress.ip_address(entry[4][0].split("%")[0]).is_global:
                raise Refused(f"{host} is on a private network")
        return found

    socket.getaddrinfo = guarded


def read(url: str) -> dict[str, Any]:
    import urllib.request

    from charter.draft.openapi import parse_spec

    request = urllib.request.Request(url, headers={"User-Agent": "hermes-toolmaker"})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise Refused("The file is larger than 64 MB")
    text = body.decode("utf-8", "replace")
    if text.lstrip()[:1] == "<":
        raise Refused(
            "That link is a web page, not an API description. Look for the OpenAPI, Swagger or "
            "Google discovery file itself, a .json or .yaml"
        )
    document = parse_spec(text)
    if not isinstance(document, dict) or not (
        {"openapi", "swagger"} & set(document)
        or document.get("kind") == "discovery#restDescription"
    ):
        raise Refused("That file is not an OpenAPI, Swagger or Google discovery document")
    return document


def fetch_parts(document: dict[str, Any], url: str) -> None:
    """Read the files a split description refers to, many at a time. Charter reads them one by one,
    and Lichess has 368; what is read here it finds already in its cache."""
    from charter.draft.openapi import _fetch_shared

    def parts(text: str, base: str) -> set[str]:
        found = {urljoin(base, ref) for ref in _PART.findall(text)}
        return {each for each in found if each.startswith("https://") and "/example" not in each}

    def fetch(part: str) -> tuple[str, str]:
        try:
            return part, _fetch_shared(part)
        except Exception:  # noqa: BLE001 - Charter asks again and says what is wrong
            return part, ""

    seen = {url}
    wave = parts(json.dumps(document, default=str), url) - seen
    with ThreadPoolExecutor(max_workers=16) as pool:
        while wave and len(seen) + len(wave) < 512:
            seen |= wave
            wave = {p for part, text in pool.map(fetch, wave) for p in parts(text, part)} - seen


_VERBS = {"get", "post", "put", "patch", "delete"}
_KEY_HEADER = re.compile(r"(?i)(x-|xi-)?(api|access|auth)[-_]?(key|token)|authorization")


def key_place(document: dict[str, Any]) -> dict[str, str]:
    """Where this API wants its key: the way that opens the most of its actions with one key."""
    if document.get("kind") == "discovery#restDescription":
        return {"in": "bearer"}
    schemes = (document.get("components") or {}).get("securitySchemes") or {}
    schemes = schemes or document.get("securityDefinitions") or {}
    places = {name: place for name, each in schemes.items() if (place := _place(each))}
    opens: Counter[str] = Counter()
    headers: Counter[str] = Counter()
    for path in (document.get("paths") or {}).values():
        for verb, action in path.items() if isinstance(path, dict) else ():
            if verb not in _VERBS or not isinstance(action, dict):
                continue
            ways = action.get("security", document.get("security")) or []
            opens.update({next(iter(way)) for way in ways if len(way) == 1} & places.keys())
            for field in action.get("parameters") or []:
                name = str(field.get("name")) if field.get("in") == "header" else ""
                if _KEY_HEADER.fullmatch(name):
                    headers[name] += 1
    order = ["bearer", "header", "basic", "query"]

    def rank(name: str) -> tuple[float, bool, int]:
        # A sign-in opens as much, but what a person can paste is the other kind of key.
        signs_in = schemes[name].get("type") in ("oauth2", "openIdConnect")
        return -opens[name] / (2 if signs_in else 1), signs_in, order.index(places[name]["in"])

    best = sorted(places, key=rank)
    if best and (opens or not headers):
        return places[best[0]]
    if headers:  # a plain field of every action, which is how FastAPI writes it
        return {"in": "header", "name": headers.most_common(1)[0][0], "field": "yes"}
    return {"in": "none"}


def _place(scheme: Any) -> dict[str, str] | None:
    if not isinstance(scheme, dict):
        return None
    kind, how = scheme.get("type"), str(scheme.get("scheme", "")).lower()
    name = str(scheme.get("name"))
    if kind == "apiKey" and scheme.get("in") in ("header", "query"):
        return {"in": scheme["in"], "name": name} if re.fullmatch(r"[\w.\[\]-]+", name) else None
    if kind == "basic" or (kind == "http" and how == "basic"):
        return {"in": "basic"}
    return {"in": "bearer"} if kind in ("http", "oauth2", "openIdConnect") else None


def settle_address(document: dict[str, Any], url: str) -> None:
    """Make the API's own address whole: `/api/v3` counts from where the description is served, and
    `https://{region}.example.com` comes with a default to use."""
    # What the standard says a description without an address means.
    if "openapi" in document and '"servers"' not in json.dumps(document, default=str):
        document["servers"] = [{"url": "/"}]
    servers = document.get("servers")
    if not isinstance(servers, list) or not servers or not isinstance(servers[0], dict):
        return
    address = str(servers[0].get("url") or "")
    for name, choice in (servers[0].get("variables") or {}).items():
        if isinstance(choice, dict) and choice.get("default"):
            address = address.replace("{" + name + "}", str(choice["default"]))
    if "://" not in address and not url.startswith(_CODE_HOSTS):
        address = urljoin(url, address or "/")
    servers[0]["url"] = address


def write(document: dict[str, Any], url: str, name: str, folder: Path) -> str:
    from charter.draft import main as draft

    saved = folder / "source.json"
    saved.write_text(json.dumps(document, default=str), encoding="utf-8")
    said = io.StringIO()
    out = folder / name
    options = ["--base", url, "--pack", name, "--out", str(out), "--no-format"]
    key = key_place(document)
    if "field" in key:  # else every tool would ask the model for the key
        options += ["--token-header", key["name"]]
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        code = draft(
            [str(saved), *options],
            repo=False,
            prog="charter draft",
        )
    if code:
        raise Refused(f"Charter could not read it: {said.getvalue().strip()[-600:]}")
    for file in sorted(out.rglob("*.py")):
        only_declares(file.read_text(encoding="utf-8"), str(file.relative_to(folder)), f"_{name}")
    return said.getvalue()


def load(name: str, folder: Path) -> Any:
    """Import a pack from its folder under a name nothing else can have."""
    package = f"_toolmaker_{name}"
    for loaded in [each for each in sys.modules if each.split(".")[0] == package]:
        del sys.modules[loaded]  # an earlier set of the same name
    spec = importlib.util.spec_from_file_location(
        package, folder / name / "__init__.py", submodule_search_locations=[str(folder / name)]
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[package] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(package, None)
        raise
    return module


def short(title: str) -> str:
    """`Lichess.org API reference` -> `Lichess.org`."""
    plain = re.sub(r"[\s:,-]*\b((HTTP|REST|public|web) )*API\b.*$", "", title, flags=re.IGNORECASE)
    return " ".join((plain or title).split())[:60]


def describe(name: str, folder: Path, document: dict[str, Any], url: str) -> dict[str, Any]:
    from charter.tool import context_fields

    module = load(name, folder)
    base = str(module.BASE_URL)
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?/[^{}\s]*", base):
        raise Refused(
            f"The description does not say where the API is: its address is {base!r}. If the user "
            "has an address of their own there (a shop, a workspace), these tools cannot use it yet"
        )
    tools = []
    skipped = []
    for tool in module.TOOLS:
        if context_fields(tool.args_schema):  # it sends a file, which an agent cannot hold
            skipped.append(f"{tool.name}: needs a file")
            continue
        try:
            parameters = tool.to_json_schema()["parameters"]
        except Exception as exc:  # noqa: BLE001 - one bad tool must not cost the others
            skipped.append(f"{tool.name}: {type(exc).__name__}")
            continue
        tools.append(
            {
                "name": tool.name,
                "method": tool.method,
                "path": str(tool.url_template),
                "description": tool.description,
                "parameters": parameters,
            }
        )
    info = document.get("info") or {}
    return {
        "name": name,
        "title": short(str(info.get("title") or document.get("title") or "")) or name,
        "source": url,
        "base_url": base,
        "host": base.split("/")[2].lower().removesuffix(":443"),
        "key": key_place(document),
        "made": time.strftime("%Y-%m-%d"),
        "tools": tools,
        "skipped": skipped,
    }


def main() -> int:
    url, name, target = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    public_addresses_only()
    try:
        document = read(url)
        settle_address(document, url)
        fetch_parts(document, url)
        write(document, url, name, target)
        shelf = describe(name, target, document, url)
    except Refused as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the agent is told
        reason = getattr(exc, "reason", None)
        cause = reason if isinstance(reason, Refused) else exc
        print(json.dumps({"error": f"{type(cause).__name__}: {cause}"[:600]}))
        return 1
    (target / "tools.json").write_text(json.dumps(shelf), encoding="utf-8")
    (target / "source.json").unlink()
    print(json.dumps({"made": len(shelf["tools"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
