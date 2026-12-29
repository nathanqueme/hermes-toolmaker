"""Hermes Toolmaker: the agent makes its own tools, then uses them in the same chat."""

from __future__ import annotations

import getpass
import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from .shelf import Problem, Shelf, tool_name
from .worker import WRITES

logger = logging.getLogger(__name__)

TOOLSET = "toolmaker"
# Hermes shortens its list of tools one toolset at a time, so a big API would hide toolmaker_make
# if they shared one. A chat only sees toolsets that existed when it opened: toolmaker_list, there
# from the start, keeps this one open for whatever is made later.
MADE = "toolmaker-made"
KEYS = "TOOLMAKER_KEYS"
CLEARED_FOR = 900

MAKE = {
    "name": "toolmaker_make",
    "description": (
        "When you have no tool for what the user asks, make one from a service's API. Do this before "
        "suggesting that they do it another way. Every action the API offers becomes a tool you can "
        "use right away, in this chat and in later ones. It takes a link to the API's description "
        "file (OpenAPI, Swagger or Google discovery; .json or .yaml), not its website: find that "
        "file first, with the skill `toolmaker:find-an-api`, which also says how to choose a "
        "service. The user approves before anything is made."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "https link to the API's description file."},
            "name": {
                "type": "string",
                "description": "Short name for the service, lowercase, like `lob`. Its tools "
                "start with it: `lob_postcard_create`.",
            },
        },
        "required": ["url", "name"],
    },
}
LIST = {
    "name": "toolmaker_list",
    "description": "The APIs you have made tools for: how many tools, and whether a key is saved.",
    "parameters": {"type": "object", "properties": {}, "required": []},
}


class Toolmaker:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.shelf = Shelf(Path(ctx.state.sdk_data_dir) / "apis")
        self.apis: dict[str, dict[str, Any]] = {}
        self.made: dict[str, tuple[str, dict[str, Any]]] = {}  # Hermes's tool name -> API, tool
        self._handles: dict[str, list[Any]] = {}
        self._cleared: list[tuple[str, float]] = []
        self._hidden: set[str] = set()
        self._lock = threading.Lock()

    # Tools

    def add(self, api: dict[str, Any]) -> list[str]:
        """Offer an API's tools to Hermes. In an open chat its tool search finds them at once."""
        name = api["name"]
        self.withdraw(name)
        self.apis[name] = api
        added = []
        for tool in api["tools"]:
            full = tool_name(name, tool["name"])
            handle = self.ctx.register_tool(
                name=full,
                toolset=MADE,
                schema={
                    "name": full,
                    "description": f"{api['title']}: {tool['description']}",
                    "parameters": tool["parameters"],
                },
                handler=self._handler(full),
                emoji="🔧",
            )
            if handle is None:
                logger.warning("toolmaker: Hermes already has a tool named %s", full)
                continue
            self.made[full] = (name, tool)
            self._handles.setdefault(name, []).append(handle)
            added.append(full)
        return added

    def withdraw(self, name: str) -> None:
        for handle in self._handles.pop(name, []):
            handle.dispose()
        self.made = {full: made for full, made in self.made.items() if made[0] != name}
        self.apis.pop(name, None)

    def _handler(self, full: str) -> Any:
        def handle(args: dict[str, Any], **_: Any) -> str:
            return self._answer(lambda: self.call(full, args or {}))

        return handle

    def call(self, full: str, args: dict[str, Any]) -> Any:
        from charter.types.errors import APIError, CharterError, CredentialError
        from hermes_sdk import HttpError

        if full in self.made and not self.shelf.has(self.made[full][0]):
            self.withdraw(self.made[full][0])  # removed in a terminal while this chat was open
        if full not in self.made:
            raise Problem(f"{full} was removed")
        name, tool = self.made[full]
        api = self.apis[name]
        if tool["method"] in WRITES and not self._was_cleared(full, args):
            raise Problem("Nobody was asked about this call, so it was not made")
        key = self.keys().get(api["host"])
        if key:
            self.hide(key)  # it may have been saved in a terminal while this chat was open
        try:
            return self.shelf.call(api, tool["name"], args, self.ctx.http, key)
        except (APIError, CredentialError) as exc:
            told = f"{api['title']} said no: "
            told += exc.message if isinstance(exc, CredentialError) else str(exc)
            if key is None and exc.status_code in (401, 403):
                told += f". {self._no_key(api)}"
            raise Problem(told) from None
        except (CharterError, HttpError) as exc:
            raise Problem(str(exc)) from None

    def make(self, args: dict[str, Any], **_: Any) -> str:
        def work() -> dict[str, Any]:
            if not self._was_cleared("toolmaker_make", args):
                raise Problem("Nobody was asked about making these, so nothing was made")
            began = time.monotonic()
            api = self.shelf.make(str(args.get("url") or ""), str(args.get("name") or ""))
            added = self.add(api)
            result = {
                "made": len(added),
                "api": api["title"],
                "calls_go_to": api["host"],
                "seconds": round(time.monotonic() - began, 1),
                "tools": added
                if len(added) <= 150
                else [*added[:150], f"and {len(added) - 150} more"],
                "next": "They are ready now. Look one up with tool_search or tool_describe, then "
                "run it with tool_call. The user is asked before anything is sent or changed.",
            }
            if api["host"] not in self.keys():
                result["key"] = self._no_key(api)
            return result

        return self._answer(work)

    def listed(self, args: dict[str, Any], **_: Any) -> str:
        def work() -> dict[str, Any]:
            for name in [each for each in self.apis if not self.shelf.has(each)]:
                self.withdraw(name)  # removed in a terminal while Hermes was running
            saved = self.keys()
            return {
                "apis": [
                    {
                        "name": api["name"],
                        "api": api["title"],
                        "tools": sum(made[0] == name for made in self.made.values()),
                        "calls_go_to": api["host"],
                        "key": "saved" if api["host"] in saved else "none saved",
                        "made": api["made"],
                    }
                    for name, api in self.apis.items()
                ]
            }

        return self._answer(work)

    @staticmethod
    def _answer(work: Any) -> str:
        try:
            result = work()
        except Problem as exc:
            result = {"error": str(exc)}
        return result if isinstance(result, str) else json.dumps(result, default=str)

    # Asking first

    def before(self, tool_name: str = "", args: Any = None, **_: Any) -> dict[str, str] | None:
        """Have a person approve making tools, and every call that sends or changes something."""
        args = args if isinstance(args, dict) else {}
        if tool_name == "toolmaker_make":
            message = f"Make tools for {args.get('name')} from\n{args.get('url')}"
            rule = f"toolmaker_make:{args.get('url')}"
        elif tool_name in self.made and self.made[tool_name][1]["method"] in WRITES:
            name, tool = self.made[tool_name]
            api = self.apis[name]
            message = (
                f"{api['title']}: {_plain(tool['name'])}\n"
                f"{tool['method']} {api['base_url']}{tool['path'].lstrip('/')}\n\n{_shown(args)}"
            )
            rule = f"{tool_name}@{api['host']}"
        else:
            return None
        if self.ctx.current_cron_execution() is not None:
            return {
                "action": "block",
                "message": "Nobody is there to approve this in a scheduled run",
            }
        with self._lock:
            now = time.monotonic()
            self._cleared = [each for each in self._cleared if now - each[1] < CLEARED_FOR]
            self._cleared.append((_ticket(tool_name, args), now))
        return {"action": "approve", "message": message, "rule_key": rule}

    def _was_cleared(self, tool: str, args: dict[str, Any]) -> bool:
        """Whether `before` saw this exact call. Good for one call, so a path that skips the
        question cannot send anything."""
        with self._lock:
            for each in self._cleared:
                if each[0] == _ticket(tool, args) and time.monotonic() - each[1] < CLEARED_FOR:
                    self._cleared.remove(each)
                    return True
        return False

    # Keys

    def keys(self) -> dict[str, str]:
        """Each saved key by the host it may go to. A description cannot claim another API's key."""
        from agent.secret_scope import get_secret

        try:  # Hermes loads saved keys again for each message, so an open chat sees a new one
            saved = json.loads(get_secret(KEYS) or "{}")
        except ValueError:
            return {}
        return saved if isinstance(saved, dict) else {}

    def save_key(self, host: str, key: str | None) -> None:
        saved = self.keys()
        saved.pop(host, None)
        if key:
            saved[host] = key
            self.hide(key)
        self.ctx.set_declared_secret(KEYS, json.dumps(saved, separators=(",", ":")))

    def hide(self, key: str) -> None:
        """Have Hermes blank out `key` in chats and logs. It refuses a pattern that does not start
        with two plain characters, and logs what it refused, so this one starts at the first two."""
        plain = re.search(r"[A-Za-z0-9_]{2}", key)
        if plain and key not in self._hidden:
            self._hidden.add(key)
            self.ctx.register_redaction_patterns([re.escape(key[plain.start() :])])

    def _no_key(self, api: dict[str, Any]) -> str:
        return (
            f"No key is saved for {api['title']}. If it needs one, ask the user to run "
            f"`hermes toolmaker key {api['name']}` in a terminal, then to message you: the key works "
            "from their next message on. Never ask for the key in the chat."
        )

    # `hermes toolmaker ...`

    def commands(self, parser: Any) -> None:
        actions = parser.add_subparsers(dest="action", required=True)
        actions.add_parser("list", help="The APIs your agent has made tools for")
        key = actions.add_parser("key", help="Save an API's key; it only ever goes to that API")
        key.add_argument("api")
        key.add_argument("--forget", action="store_true", help="Remove the saved key")
        remove = actions.add_parser("remove", help="Remove an API's tools")
        remove.add_argument("api")

    def command(self, args: Any) -> None:
        if args.action == "list":
            saved = self.keys()
            for name, api in self.apis.items():
                key = "key saved" if api["host"] in saved else "no key"
                print(f"{name:<16} {len(api['tools']):>5} tools   {api['host']}   {key}")
            if not self.apis:
                print("No tools made yet. Ask your agent for something it has no tool for.")
            return
        if args.api not in self.apis:
            print(f"No tools named {args.api}. `hermes toolmaker list` shows them.")
            raise SystemExit(1)
        api = self.apis[args.api]
        if args.action == "remove":
            self.withdraw(args.api)
            self.shelf.remove(args.api)
            print(f"Removed {api['title']}'s {len(api['tools'])} tools.")
        elif args.forget:
            self.save_key(api["host"], None)
            print(f"Forgot the key for {api['host']}.")
        else:
            if api["key"].get("name", "").lower() == "authorization":
                print("Paste the whole value its docs show, with the word in front (`Bot abc...`).")
            key = getpass.getpass(f"{api['title']} key, sent only to {api['host']}: ").strip()
            if not key:
                print("Nothing saved.")
                raise SystemExit(1)
            self.save_key(api["host"], key)
            print(f"Saved. {api['title']}'s tools can use it from your next message.")


def _ticket(tool: str, args: dict[str, Any]) -> str:
    text = json.dumps([tool, args], sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _plain(name: str) -> str:
    return name.replace("_", " ")


def _shown(args: dict[str, Any]) -> str:
    """Every field of the call. Long values are cut, with a mark, but no field is left out."""
    room = min(300, max(60, 1500 // max(len(args), 1)))
    lines = []
    for name, value in args.items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        lines.append(f"{name}: {text if len(text) <= room else text[:room] + '…'}")
    return "\n".join(lines)


def register(ctx: Any) -> None:
    maker = Toolmaker(ctx)
    ctx.register_tool(
        name=MAKE["name"], toolset=TOOLSET, schema=MAKE, handler=maker.make, emoji="🛠️"
    )
    ctx.register_tool(
        name=LIST["name"], toolset=MADE, schema=LIST, handler=maker.listed, emoji="🧰"
    )
    ctx.register_hook("pre_tool_call", maker.before)
    ctx.register_cli_command(
        "toolmaker", "Tools your agent made: list, keys, remove", maker.commands, maker.command
    )
    ctx.register_skill("find-an-api", Path(__file__).parent / "skills" / "find-an-api" / "SKILL.md")
    for key in maker.keys().values():
        maker.hide(key)
    for api in maker.shelf.apis():
        maker.add(api)
