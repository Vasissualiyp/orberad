"""The parts of scripts/demo-plugins that a shell is bad at. Standard library only, but for the
browser check, which needs Playwright and Chromium.

    port                      a free loopback port
    get PATH                  a field of the JSON on stdin ("plugins.sample.state" looks a row up)
    wheel DIR                 write the tiny package demo-wheel into DIR
    mcp ORBERAD TOOL JSON        call a fleet tool through `ORBERAD mcp` (ORBERAD_AGENT set by
    the caller) probe                     whether a browser can be started
    page MODE DIR URL LINK WANT
                              check the web server with MODE browser or http; LINK pairs (or "");
                              WANT is the version the plugin `sample` has, or "safe"
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import socket
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path


def port() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        print(sock.getsockname()[1])


def get(path: str) -> None:
    value = json.load(sys.stdin)
    for name in path.split("."):
        if isinstance(value, list):
            value = next((row for row in value if row.get("id") == name), None)
        else:
            value = value.get(name) if value is not None else None
    print("" if value is None else value)


def wheel(directory: str) -> None:
    info = "demo_wheel-1.0.dist-info"
    files = {
        "demo_wheel/__init__.py": 'WORD = "lamp"\n',
        f"{info}/METADATA": "Metadata-Version: 2.1\nName: demo-wheel\nVersion: 1.0\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = []
    for name, text in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).decode()
        record.append(f"{name},sha256={digest.rstrip('=')},{len(text.encode())}\n")
    files[f"{info}/RECORD"] = "".join(record) + f"{info}/RECORD,,\n"
    Path(directory).mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(Path(directory) / "demo_wheel-1.0-py3-none-any.whl", "w") as out:
        for name, text in files.items():
            # a ZipInfo has a fixed date: SOURCE_DATE_EPOCH (Nix) may name one a zip cannot hold
            out.writestr(zipfile.ZipInfo(name), text)


def mcp(orberad: str, tool: str, arguments: str) -> None:
    server = subprocess.Popen([orberad, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def send(message: dict) -> None:
        server.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        server.stdin.flush()

    def answer(ident: int) -> dict:
        for line in server.stdout:
            message = json.loads(line)
            if message.get("id") == ident:
                return message
        sys.exit("orberad mcp ended without an answer")

    client = {"name": "demo", "version": "1"}
    hello = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": client}
    send({"id": 1, "method": "initialize", "params": hello})
    answer(1)
    send({"method": "notifications/initialized"})
    call = {"name": tool, "arguments": json.loads(arguments)}
    send({"id": 2, "method": "tools/call", "params": call})
    print(json.dumps(answer(2)))
    server.stdin.close()
    server.wait(30)


def probe() -> None:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as driver:
            driver.chromium.launch().close()
    except Exception as error:  # not installed, or no browser: the HTTP check is made instead
        sys.exit(f"{type(error).__name__}: {str(error).splitlines()[0]}")


def _need(ok: object, what: str) -> None:
    if not ok:
        sys.exit(f"the page check failed: {what}")


def browser(directory: Path, url: str, link: str, want: str) -> None:
    from playwright.sync_api import expect, sync_playwright

    state = directory / "browser.json"
    errors: list[str] = []
    with sync_playwright() as driver:
        chromium = driver.chromium.launch()
        context = chromium.new_context(storage_state=None if link else str(state))
        page = context.new_page()
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda error: errors.append(str(error)))
        if link:
            page.goto(link)
            page.wait_for_url(re.compile(r"/app/"))
        page.goto(f"{url}app/plugins")
        row = page.locator("section[data-plugin='sample']")
        if want == "safe":
            expect(page.locator(".plugins-banner").first).to_contain_text("Safe mode")
        else:
            expect(row).to_have_attribute("data-state", "ok")
            expect(row).to_contain_text(want)
            page.goto(f"{url}app/sample")
            expect(page.get_by_test_id("sample-hello")).to_have_text("sample")
        context.storage_state(path=str(state))
        chromium.close()
    _need(not errors, f"console errors: {errors}")


def http(directory: Path, url: str, link: str, want: str) -> None:
    jar = directory / "cookie"
    origin = url.rstrip("/")

    def fetch(path: str, body: dict | None = None) -> tuple[bytes, list[str]]:
        headers = {"Origin": origin} if body is not None else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if jar.exists():
            headers["Cookie"] = jar.read_text()
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(origin + path, data, headers)  # noqa: S310
        with urllib.request.urlopen(request, timeout=30) as reply:  # noqa: S310
            return reply.read(), reply.headers.get_all("set-cookie") or []

    if link:
        _, cookies = fetch("/login/pair", {"code": link.partition("#pair=")[2], "name": "demo"})
        pairs = [line.partition(";")[0] for line in cookies]
        jar.write_text(next(p for p in pairs if "orberad_" in p.partition("=")[0]))
    found = json.loads(fetch("/api/plugins")[0])
    shell = fetch("/app/sample")[0].decode()
    boot = json.loads(re.search(r'id="boot"[^>]*>(.*?)</script>', shell, re.S)[1])
    if want == "safe":
        _need(found["safe"], "the server is not in safe mode")
        _need(not boot["plugins"], f"safe mode serves {boot['plugins']}")
        return
    row = next((r for r in found["plugins"] if r["id"] == "sample"), {})
    _need((row.get("state"), row.get("version")) == ("ok", want), f"the row of sample is {row}")
    _need(json.loads(fetch("/api/x/sample/hello")[0]) == {"hello": "sample"}, "its route")
    _need(b"from sample" in fetch("/x/sample/")[0], "its own page")
    entry = next((u for u in boot["plugins"] if "/x/sample/" in u), "")
    _need(entry and b"sample-hello" in fetch(entry)[0], f"its page module {boot['plugins']}")


def page(mode: str, directory: str, url: str, link: str, want: str) -> None:
    {"browser": browser, "http": http}[mode](Path(directory), url, link, want)


if __name__ == "__main__":
    commands = {f.__name__: f for f in (port, get, wheel, mcp, probe, page)}
    commands[sys.argv[1]](*sys.argv[2:])
