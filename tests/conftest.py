"""Loads the plugin the way Hermes does, as a package made of this directory, with a stand-in Hermes."""

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent

spec = importlib.util.spec_from_file_location(
    "toolmaker", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
plugin = importlib.util.module_from_spec(spec)
sys.modules["toolmaker"] = plugin
spec.loader.exec_module(plugin)

SAVED: dict[str, str] = {}


class HttpError(Exception):
    pass


sys.modules.setdefault("hermes_sdk", types.SimpleNamespace(HttpError=HttpError))
sys.modules.setdefault("hermes_cli", types.ModuleType("hermes_cli"))
sys.modules.setdefault(
    "hermes_cli.config", types.SimpleNamespace(get_env_value_prefer_dotenv=SAVED.get)
)


class Handle:
    def __init__(self, hermes, name):
        self.hermes, self.name = hermes, name

    def dispose(self):
        self.hermes.tools.pop(self.name, None)


class Hermes:
    """What the plugin uses of Hermes. A call goes through the hook first, as Hermes makes it."""

    def __init__(self, folder):
        self.tools, self.hooks, self.sent, self.redacted = {}, {}, [], []
        self.state = types.SimpleNamespace(sdk_data_dir=folder)
        self.http = self
        self.cron = None
        self.answer = (200, {"id": "psc_1"})

    def register_tool(self, name, toolset, schema, handler, emoji=""):
        self.tools[name] = types.SimpleNamespace(schema=schema, handler=handler, toolset=toolset)
        return Handle(self, name)

    def register_hook(self, name, fn):
        self.hooks[name] = fn

    def register_cli_command(self, *_):
        pass

    def register_skill(self, name, path):
        assert path.exists()

    def register_redaction_patterns(self, patterns):
        self.redacted += patterns

    def set_declared_secret(self, name, value):
        SAVED[name] = value

    def current_cron_execution(self):
        return self.cron

    def request(self, method, url, **kwargs):
        self.sent.append((method, url, kwargs))
        status, body = self.answer
        return types.SimpleNamespace(
            status=status,
            headers={"content-type": "application/json"},
            body=json.dumps(body).encode(),
        )

    def call(self, name, args, says="yes"):
        decision = self.hooks["pre_tool_call"](tool_name=name, args=args)
        if decision and (decision["action"] == "block" or says == "no"):
            return {"refused": decision["message"]}
        return json.loads(self.tools[name].handler(args))


CARDS = {
    "openapi": "3.0.0",
    "info": {"title": "Cards API", "version": "1"},
    "servers": [{"url": "https://api.cards.example/v1"}],
    "components": {"securitySchemes": {"key": {"type": "http", "scheme": "basic"}}},
    "paths": {
        "/cards": {
            "get": {"operationId": "cards_list", "description": "List cards.", "responses": {}},
            "post": {
                "operationId": "card_create",
                "description": "Send a card.",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["to"],
                                "properties": {
                                    "to": {"type": "string", "description": "Who gets it."},
                                    "message": {"type": "string"},
                                },
                            }
                        }
                    },
                },
                "responses": {},
            },
        }
    },
}


def make(document, folder, name="cards", url="https://cards.example/openapi.json"):
    """What the worker does, without its own process or the network."""
    from toolmaker import worker

    target = folder / name
    target.mkdir(parents=True)
    worker.write(document, url, name, target)
    shelf = worker.describe(name, target, document, url)
    (target / "tools.json").write_text(json.dumps(shelf))
    return shelf


@pytest.fixture
def hermes(tmp_path):
    SAVED.clear()
    make(CARDS, tmp_path / "apis")
    ctx = Hermes(tmp_path)
    plugin.register(ctx)
    return ctx
