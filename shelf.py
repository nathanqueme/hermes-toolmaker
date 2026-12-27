"""The tools an agent has made: a folder per API, kept between chats, and how one of them is called."""

from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from . import worker

NAME = re.compile(r"[a-z][a-z0-9_]{1,30}")
LONGEST_NAME = 64  # what model providers accept for a tool
MAKING_TAKES_AT_MOST = 300


class Problem(Exception):
    """Something to tell the agent, in words it can act on."""


def tool_name(api: str, tool: str) -> str:
    full = f"{api}_{tool}"
    if len(full) <= LONGEST_NAME:
        return full
    return f"{full[: LONGEST_NAME - 7]}_{hashlib.sha256(full.encode()).hexdigest()[:6]}"


class Shelf:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._loaded: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def apis(self) -> list[dict[str, Any]]:
        found = []
        for file in sorted(self.folder.glob("*/tools.json")):
            try:
                found.append(json.loads(file.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return found

    def has(self, name: str) -> bool:
        return (self.folder / name / "tools.json").is_file()

    def make(self, url: str, name: str) -> dict[str, Any]:
        """Write the tools for the API described at `url`, replacing an earlier set of that name."""
        if not NAME.fullmatch(name):
            raise Problem("`name` must be 2 to 31 lowercase letters, digits or _, like `lob`")
        if not url.startswith("https://"):
            raise Problem("`url` must be an https link to the API's description")
        self.folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.folder, prefix=".making-") as made:
            try:
                done = subprocess.run(
                    [sys.executable, str(Path(worker.__file__)), url, name, made],
                    capture_output=True,
                    text=True,
                    timeout=MAKING_TAKES_AT_MOST,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise Problem("Reading that API took more than 5 minutes, so I stopped") from None
            try:
                answer = json.loads(done.stdout.strip().splitlines()[-1])
            except (IndexError, ValueError):
                raise Problem(f"Making the tools failed: {done.stderr.strip()[-400:]}") from None
            if "error" in answer:
                raise Problem(answer["error"])
            if not answer["made"]:
                raise Problem("That description lists no actions, so there is nothing to make")
            with self._lock:
                self.remove(name)
                shutil.move(made, self.folder / name)
                Path(made).mkdir()  # the temporary directory expects to clean up after itself
        return json.loads((self.folder / name / "tools.json").read_text(encoding="utf-8"))

    def remove(self, name: str) -> bool:
        self._loaded.pop(name, None)
        there = NAME.fullmatch(name) and (self.folder / name).is_dir()
        if there:
            shutil.rmtree(self.folder / name)
        return bool(there)

    def tool(self, api: str, tool: str) -> Any:
        """The Charter tool itself. Loaded on first use, so a chat never waits for tools it skips."""
        with self._lock:
            if api not in self._loaded:
                module = worker.load(api, self.folder / api)
                module.configure(api_key=PLACEHOLDER)
                self._loaded[api] = {each.name: each for each in module.TOOLS}
            return self._loaded[api][tool]

    def call(
        self, api: dict[str, Any], tool: str, arguments: Any, http: Any, key: str | None
    ) -> Any:
        async def send() -> Any:
            transport = _ThroughHermes(http, api, key)
            async with httpx.AsyncClient(transport=transport) as client:
                return await self.tool(api["name"], tool).ainvoke(arguments, client=client)

        return run(send())


PLACEHOLDER = "added-by-toolmaker"
_HERMES_SETS = {"host", "connection", "content-length", "accept-encoding", "transfer-encoding"}
_NO_LONGER_TRUE = {"content-encoding", "content-length", "transfer-encoding"}


class _ThroughHermes(httpx.AsyncBaseTransport):
    """Hands each request to Hermes, which refuses private addresses and never follows a redirect.

    The key is added here, after everything the model or the API's description had a say in, and
    only for the host it was saved for.
    """

    def __init__(self, http: Any, api: dict[str, Any], key: str | None) -> None:
        self._http, self._api, self._key = http, api, key

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if (
            request.url.scheme != "https"
            or request.url.netloc.decode().lower() != self._api["host"]
        ):
            raise Problem(f"{self._api['title']} tools only call {self._api['host']}")
        headers = {
            name: value
            for name, value in request.headers.items()
            if name.lower() not in _HERMES_SETS and PLACEHOLDER not in value
        }
        url = request.url
        place = self._api["key"]
        if self._key:
            if place["in"] == "header":
                headers[place["name"]] = self._key
            elif place["in"] == "query":
                url = url.copy_merge_params({place["name"]: self._key})
            elif place["in"] == "basic":
                pair = self._key if ":" in self._key else f"{self._key}:"
                headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
            else:
                headers["Authorization"] = f"Bearer {self._key}"
        content = await request.aread()
        answer = await asyncio.to_thread(
            self._http.request,
            request.method,
            str(url),
            headers=headers,
            content=content or None,
            timeout=60.0,
        )
        kept = {k: v for k, v in answer.headers.items() if k.lower() not in _NO_LONGER_TRUE}
        return httpx.Response(answer.status, headers=kept, content=answer.body)


def run(work: Coroutine[Any, Any, Any]) -> Any:
    """`work`'s result. Hermes may call a tool from a thread whose event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(work)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(contextvars.copy_context().run, asyncio.run, work).result()
