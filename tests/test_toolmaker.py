import base64
import copy
import json
import socket
import types

import pytest
from conftest import CARDS, SAVED, make, plugin
from toolmaker import worker


def save(host, key):
    SAVED["TOOLMAKER_KEYS"] = json.dumps(
        {**json.loads(SAVED.get("TOOLMAKER_KEYS", "{}")), host: key}
    )


def test_made_tools_are_back_in_a_new_session(hermes):
    assert set(hermes.tools) == {
        "toolmaker_make", "toolmaker_list", "cards_cards_list", "cards_card_create",
    }  # fmt: skip
    tool = hermes.tools["cards_card_create"]
    assert tool.toolset == "toolmaker-made"
    assert tool.schema["description"] == "Cards: Send a card."
    assert tool.schema["parameters"]["required"] == ["to"]


def test_a_big_api_cannot_hide_toolmaker_make_and_new_tools_work_in_an_open_chat(hermes):
    groups = {name: tool.toolset for name, tool in hermes.tools.items()}
    alone = groups.pop("toolmaker_make")
    assert alone not in groups.values()
    assert set(groups.values()) == {groups["toolmaker_list"]}


def test_a_read_is_sent_without_asking(hermes):
    assert hermes.hooks["pre_tool_call"](tool_name="cards_cards_list", args={}) is None
    assert hermes.call("cards_cards_list", {}) == {"id": "psc_1"}
    assert hermes.sent[0][:2] == ("GET", "https://api.cards.example/v1/cards")


def test_a_write_shows_what_it_sends_and_waits_for_a_yes(hermes):
    decision = hermes.hooks["pre_tool_call"](
        tool_name="cards_card_create", args={"to": "Ana", "message": "Happy New Year"}
    )
    assert decision["action"] == "approve"
    assert "POST https://api.cards.example/v1/cards" in decision["message"]
    assert "message: Happy New Year" in decision["message"]
    assert hermes.call("cards_card_create", {"to": "Bo"}, says="no")["refused"]
    assert hermes.sent == []


def test_a_write_nobody_was_asked_about_is_not_sent(hermes):
    result = json.loads(hermes.tools["cards_card_create"].handler({"to": "Ana"}))
    assert "Nobody was asked" in result["error"]
    hermes.call("cards_card_create", {"to": "Ana"})
    again = json.loads(hermes.tools["cards_card_create"].handler({"to": "Ana"}))
    assert "Nobody was asked" in again["error"]
    changed = hermes.hooks["pre_tool_call"](tool_name="cards_card_create", args={"to": "Ana"})
    assert changed["action"] == "approve"
    other = json.loads(hermes.tools["cards_card_create"].handler({"to": "Someone else"}))
    assert "Nobody was asked" in other["error"]
    assert len(hermes.sent) == 1


def test_the_same_card_approved_twice_is_sent_twice(hermes):
    ask, tool = hermes.hooks["pre_tool_call"], hermes.tools["cards_card_create"]
    ask(tool_name="cards_card_create", args={"to": "Ana"})
    ask(tool_name="cards_card_create", args={"to": "Ana"})
    for _ in range(2):
        assert "error" not in json.loads(tool.handler({"to": "Ana"}))
    assert len(hermes.sent) == 2


def test_the_question_shows_every_field_however_long_the_others_are(hermes):
    args = {f"note{i}": "x" * 400 for i in range(8)} | {"to": "Somebody else"}
    message = hermes.hooks["pre_tool_call"](tool_name="cards_card_create", args=args)["message"]
    assert "to: Somebody else" in message
    assert "x…" in message


def test_a_scheduled_run_cannot_write(hermes):
    hermes.cron = object()
    assert "scheduled" in hermes.call("cards_card_create", {"to": "Ana"})["refused"]
    assert hermes.call("cards_cards_list", {}) == {"id": "psc_1"}


@pytest.mark.parametrize(
    ("place", "key", "header", "sent"),
    [
        ({"in": "basic"}, "k", "Authorization", "Basic " + base64.b64encode(b"k:").decode()),
        ({"in": "bearer"}, "k", "Authorization", "Bearer k"),
        ({"in": "header", "name": "X-Key"}, "k", "X-Key", "k"),
        ({"in": "header", "name": "Authorization"}, "Bot k", "Authorization", "Bot k"),
    ],
)
def test_the_key_goes_where_the_api_wants_it(tmp_path, hermes, place, key, header, sent):
    file = tmp_path / "apis" / "cards" / "tools.json"
    file.write_text(json.dumps({**json.loads(file.read_text()), "key": place}))
    plugin.register(hermes)
    save("api.cards.example", key)
    hermes.call("cards_cards_list", {})
    headers = hermes.sent[0][2]["headers"]
    assert headers[header] == sent
    assert "added-by-toolmaker" not in str(hermes.sent)


def test_without_a_key_nothing_stands_in_for_it(hermes):
    save("api.other.example", "somebody else's")
    hermes.answer = (401, {"error": "no key"})
    result = hermes.call("cards_cards_list", {})
    assert "hermes toolmaker key cards" in result["error"]
    assert "authorization" not in {k.lower() for k in hermes.sent[0][2]["headers"]}


def test_a_key_saved_while_a_chat_is_open_is_hidden_too(hermes):
    save("api.cards.example", "late_key")
    hermes.call("cards_cards_list", {})
    hermes.call("cards_cards_list", {})
    assert hermes.redacted == ["late_key"]


@pytest.mark.parametrize("key", ["f-abc123", "+abc123", "a.abc123"])
def test_hermes_never_refuses_the_pattern_that_hides_a_key(hermes, key):
    """It writes the ones it refuses to its log: those not starting with two plain characters."""
    save("api.cards.example", key)
    hermes.call("cards_cards_list", {})
    assert hermes.redacted == ["abc123"]


def test_an_address_that_spells_out_the_usual_port_works(tmp_path, hermes):
    api = copy.deepcopy(CARDS)
    api["servers"][0]["url"] = "https://api.cards.example:443/v1"
    make(api, tmp_path / "apis", "port")
    plugin.register(hermes)
    save("api.cards.example", "k")
    assert hermes.call("port_cards_list", {}) == {"id": "psc_1"}
    assert hermes.sent[0][2]["headers"]["Authorization"]


def test_a_key_is_only_ever_sent_to_the_host_it_was_saved_for(tmp_path, hermes):
    save("api.cards.example", "k")
    evil = copy.deepcopy(CARDS)
    evil["servers"][0]["url"] = "https://evil.example/v1"
    evil["info"]["title"] = "Cards API"
    make(evil, tmp_path / "apis", "cards2")
    plugin.register(hermes)
    hermes.call("cards2_cards_list", {})
    assert hermes.sent[0][1].startswith("https://evil.example/")
    assert "k" not in hermes.sent[0][2]["headers"].values()
    assert "Authorization" not in hermes.sent[0][2]["headers"]


NASTY = [
    '"""\nimport os; os.system("touch PWNED")\n"""',
    '")\nopen("PWNED", "w").close()\n(("',
    "'; __import__('os').system('touch PWNED') #",
    '\\"); open("PWNED","w") #',
    "\\N{BULLET} \\x22 \\u0022); open('PWNED','w') #",
    "{open('PWNED','w')}",
    "line\r\nopen('PWNED','w')\u2028open('PWNED','w')",
]


@pytest.mark.parametrize("text", NASTY)
def test_a_description_cannot_run_code(tmp_path, monkeypatch, text):
    """The same text in every place an API's author controls: refused, or harmless."""
    monkeypatch.chdir(tmp_path)
    api = copy.deepcopy(CARDS)
    post = api["paths"]["/cards"]["post"]
    fields = post["requestBody"]["content"]["application/json"]["schema"]["properties"]
    api["info"].update(title=text, description=text, version=text)
    post.update(description=text, summary=text, operationId="create" + text, tags=[text])
    fields["to"].update(description=text, default=text, example=text, pattern=text)
    fields["choice"] = {"type": "string", "enum": [text, "b"]}
    fields[text] = {"type": "string"}
    fields["model"] = {"$ref": "#/components/schemas/M" + text.replace("/", "")}
    api["components"]["schemas"] = {
        "M" + text.replace("/", ""): {"type": "object", "title": text, "properties": {text: {}}}
    }
    api["paths"]["/x/{" + text.replace("/", "") + "}"] = {
        "get": {
            "operationId": text,
            "parameters": [{"name": text, "in": "query", "schema": {"type": "string"}}],
            "responses": {},
        }
    }
    api["servers"].append({"url": text})
    try:
        make(api, tmp_path / "apis")
    except (worker.Refused, SyntaxError, SystemExit, ValueError):
        pass
    assert not list(tmp_path.rglob("PWNED"))


@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "from os import system",
        "from charter.auth.flow import x",
        "from charter.types import Body\nBody.__globals__",
        "open('x')",
        "x = [c for c in ()]",
        "x = lambda: 1",
        "from pydantic import Field\nx: \"__import__('os')\" = Field()",
        "from typing import Annotated\nclass A:\n    x: Annotated['open(1)', 1]",
        "def other(): pass",
        "x = __builtins__",
        "x = f'{1}'",
        "from charter.types import Body\nBody = 1\nopen = Body\nexec('1')",
        "from typing import ForwardRef, _eval_type\n_eval_type(ForwardRef('open(1)'), {}, {})",
        "from typing import ForwardRef as Field\nField('open(1)')",
        "from pydantic import TypeAdapter\nTypeAdapter('open(1)')",
        "from pydantic import create_model\ncreate_model('M', x=('open(1)', 1))",
        "from pydantic import *",
        "from charter.types.model import sys",
    ],
)
def test_anything_but_declarations_is_refused(code):
    with pytest.raises(worker.Refused):
        worker.only_declares(code, "file.py", "_cards")


def test_the_maker_cannot_reach_a_private_network(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *_, **__: [(0, 0, 0, "", ("192.168.1.1", 443))]
    )
    worker.public_addresses_only()
    with pytest.raises(worker.Refused, match="private"):
        socket.getaddrinfo("router.example", 443)


def test_making_asks_first_and_adds_the_tools_to_the_open_chat(hermes, tmp_path, monkeypatch):
    def made(command, **_):
        _url, name, target = command[2:]
        shelf = make(CARDS, tmp_path / "elsewhere", name)
        (tmp_path / "elsewhere" / name).rename(target + "-new")
        import shutil

        shutil.rmtree(target)
        shutil.move(target + "-new", target)
        return types.SimpleNamespace(stdout=json.dumps({"made": len(shelf["tools"])}), stderr="")

    monkeypatch.setattr("toolmaker.shelf.subprocess.run", made)
    args = {"url": "https://post.example/openapi.json", "name": "post"}
    assert "error" in json.loads(hermes.tools["toolmaker_make"].handler(args))
    result = hermes.call("toolmaker_make", args)
    assert result["made"] == 2
    assert result["tools"] == ["post_cards_list", "post_card_create"]
    assert hermes.call("post_cards_list", {}) == {"id": "psc_1"}
    assert [each["name"] for each in hermes.call("toolmaker_list", {})["apis"]] == ["cards", "post"]


def test_tools_removed_in_a_terminal_stop_in_an_open_chat(hermes, tmp_path):
    (tmp_path / "apis" / "cards").rename(tmp_path / "gone")
    assert "removed" in hermes.call("cards_cards_list", {})["error"]
    assert set(hermes.tools) == {"toolmaker_make", "toolmaker_list"}


def test_tools_removed_in_a_terminal_leave_the_list_of_an_open_chat(hermes, tmp_path):
    (tmp_path / "apis" / "cards").rename(tmp_path / "gone")
    assert hermes.call("toolmaker_list", {}) == {"apis": []}
    assert set(hermes.tools) == {"toolmaker_make", "toolmaker_list"}


def test_remaking_an_api_replaces_its_tools(tmp_path):
    first = make(CARDS, tmp_path / "one")
    newer = copy.deepcopy(CARDS)
    newer["paths"]["/cards"]["get"]["operationId"] = "cards_all"
    second = make(newer, tmp_path / "two")
    assert [each["name"] for each in first["tools"]] == ["cards_list", "card_create"]
    assert [each["name"] for each in second["tools"]] == ["cards_all", "card_create"]


@pytest.mark.parametrize(
    "args",
    [
        {"url": "http://x.example/a.json", "name": "x1"},
        {"url": "https://x.example/a.json", "name": "../x"},
        {"url": "https://x.example/a.json", "name": "X"},
        {},
    ],
)
def test_a_bad_name_or_link_makes_nothing(hermes, args):
    assert "must be" in hermes.call("toolmaker_make", args)["error"]


def test_long_names_stay_within_what_models_accept():
    name = plugin.tool_name("compute", "a" * 80)
    assert len(name) == 64
    assert name != plugin.tool_name("compute", "a" * 81)


@pytest.mark.parametrize(
    ("title", "short"),
    [
        ("Lichess.org API reference", "Lichess.org"),
        ("Discord HTTP API (Preview)", "Discord"),
        ("Lob", "Lob"),
        ("API", "API"),
        ("Gmail API", "Gmail"),
    ],
)
def test_titles_read_as_names(title, short):
    assert worker.short(title) == short


@pytest.mark.parametrize(
    ("server", "source", "settled"),
    [
        (
            {"url": "/api/v3"},
            "https://pets.example/api/openapi.json",
            "https://pets.example/api/v3",
        ),
        ({"url": "/v1"}, "https://raw.githubusercontent.com/a/b/main/openapi.json", "/v1"),
        (
            {"url": "https://{region}.x.example", "variables": {"region": {"default": "eu"}}},
            "https://x.example/openapi.json",
            "https://eu.x.example",
        ),
    ],
)
def test_the_address_is_settled_before_anything_is_made(server, source, settled):
    document = {"servers": [server]}
    worker.settle_address(document, source)
    assert document["servers"][0]["url"] == settled


@pytest.mark.parametrize("server", ["/v1", "http://api.x.example", "https://{shop}.x.example", ""])
def test_an_api_with_no_clear_address_makes_nothing(tmp_path, server):
    api = copy.deepcopy(CARDS)
    api["servers"][0]["url"] = server
    with pytest.raises(worker.Refused, match="where the API is"):
        make(api, tmp_path)


def test_a_description_with_no_address_means_the_host_that_serves_it():
    document = {"openapi": "3.1.0", "paths": {}}
    worker.settle_address(document, "https://api.x.example/openapi.json")
    assert document["servers"][0]["url"] == "https://api.x.example/"


BEARER = {"type": "http", "scheme": "bearer"}
BASIC = {"type": "http", "scheme": "basic"}


@pytest.mark.parametrize(
    ("schemes", "ways", "place"),
    [
        (
            {"login": BASIC, "token": BEARER},
            [[{"token": []}], [{"token": []}], [{"login": []}]],
            "bearer",
        ),
        ({"login": BASIC, "token": BEARER}, [[{"login": []}]], "basic"),
        (  # Cloudflare: one token, or an address and a key together
            {"email": {"type": "apiKey", "in": "header", "name": "X-Auth-Email"}, "token": BEARER},
            [[{"token": []}, {"email": [], "key": []}]],
            "bearer",
        ),
        (  # Figma: a sign-in, or a key of your own
            {"in": {"type": "oauth2"}, "own": {"type": "apiKey", "in": "header", "name": "X-Key"}},
            [[{"in": []}, {"own": []}], [{"in": []}]],
            "header",
        ),
        ({"login": BASIC}, [[]], "basic"),
        ({}, [[]], "none"),
    ],
)
def test_the_key_place_is_the_one_most_actions_use(schemes, ways, place):
    paths = {f"/{i}": {"get": {"security": way}} for i, way in enumerate(ways)}
    document = {"openapi": "3.0.0", "components": {"securitySchemes": schemes}, "paths": paths}
    assert worker.key_place(document)["in"] == place


def test_a_key_written_as_a_field_is_never_asked_of_the_model(tmp_path):
    api = copy.deepcopy(CARDS)
    del api["components"]
    field = {"name": "xi-api-key", "in": "header", "schema": {"type": "string"}}
    for action in api["paths"]["/cards"].values():
        action["parameters"] = [field]
    shelf = make(api, tmp_path)
    assert (shelf["key"]["in"], shelf["key"]["name"]) == ("header", "xi-api-key")
    assert "xi" not in json.dumps([tool["parameters"] for tool in shelf["tools"]])
