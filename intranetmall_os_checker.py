from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import html
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unicodedata
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests


@dataclass(eq=True)
class LoginMetadata:
    login_url: str
    username_field: str
    password_field: str


@dataclass(eq=True)
class OSApprovalStatus:
    os_number: str
    status: str
    approved: bool
    approvers: list[dict[str, str]]


def _decode_response(response: Any) -> str:
    content = getattr(response, "content", b"")
    if isinstance(content, bytes) and content:
        for encoding in (getattr(response, "apparent_encoding", None), "utf-8", "latin-1"):
            if not encoding:
                continue
            try:
                return content.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
    return getattr(response, "text", "")


def _clean_text(value: str) -> str:
    value = html.unescape(value)
    value = value.replace("\xa0", " ")
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _normalize_for_match(value: str) -> str:
    value = _clean_text(value)
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return value.casefold()


def _json_js_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _extract_page_debugger_websocket_url(targets: list[dict[str, Any]]) -> str:
    for target in targets:
        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
            return str(target["webSocketDebuggerUrl"])
    raise RuntimeError("Não foi possível localizar uma aba DevTools do tipo page")


def extract_login_metadata(login_html: str, base_url: str) -> LoginMetadata:
    form_match = re.search(r"<form[^>]+action=[\"']([^\"']+)[\"'][^>]*>", login_html, re.IGNORECASE)
    if not form_match:
        raise RuntimeError("Não foi possível localizar o formulário de login")

    username_field = None
    password_field = None
    for input_match in re.finditer(r"<input\b([^>]*)>", login_html, re.IGNORECASE | re.DOTALL):
        attrs = dict(
            (key.casefold(), value)
            for key, _, value in re.findall(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*([\"'])(.*?)\2", input_match.group(1), re.DOTALL)
        )
        field_type = attrs.get("type", "").casefold()
        field_name = attrs.get("name")
        if not field_name:
            continue
        if field_type == "text" and username_field is None:
            username_field = field_name
        elif field_type == "password" and password_field is None:
            password_field = field_name

    if not username_field or not password_field:
        raise RuntimeError("Não foi possível localizar os campos dinâmicos de login")

    return LoginMetadata(
        login_url=urljoin(base_url, form_match.group(1)),
        username_field=username_field,
        password_field=password_field,
    )


def _extract_main_status(os_html: str) -> str | None:
    status_patterns = ["Em Aprovação", "Aprovado", "Aprovada", "Reprovado", "Reprovada", "Cancelado", "Cancelada"]
    normalized_patterns = [(_normalize_for_match(pattern), pattern) for pattern in status_patterns]

    badge_pattern = re.compile(r"<(?:div|span)[^>]*class=[\"'][^\"']*(?:btn|status)[^\"']*[\"'][^>]*>(.*?)</(?:div|span)>", re.IGNORECASE | re.DOTALL)
    for badge_html in badge_pattern.findall(os_html):
        badge_text = _normalize_for_match(badge_html)
        for normalized_pattern, original_pattern in normalized_patterns:
            if normalized_pattern in badge_text:
                return original_pattern

    normalized_html = _normalize_for_match(os_html)
    for normalized_pattern, original_pattern in normalized_patterns:
        if normalized_pattern in normalized_html:
            return original_pattern
    return None



def parse_os_approval_status(os_html: str, os_number: str) -> OSApprovalStatus:
    main_status = _extract_main_status(os_html)
    if not main_status:
        raise RuntimeError(f"Não foi possível identificar o status principal da OS {os_number}")

    approvers: list[dict[str, str]] = []
    row_pattern = re.compile(r"<tr[^>]*>\s*(.*?)\s*</tr>", re.IGNORECASE | re.DOTALL)
    cell_pattern = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.IGNORECASE | re.DOTALL)
    for row_html in row_pattern.findall(os_html):
        cells = [_clean_text(cell) for cell in cell_pattern.findall(row_html)]
        if len(cells) < 2:
            continue
        name, status = cells[0], cells[1]
        if _normalize_for_match(name) == "responsavel":
            continue
        if "aprov" not in _normalize_for_match(status):
            continue
        approvers.append({"name": name, "status": status})

    return OSApprovalStatus(
        os_number=str(os_number),
        status=main_status,
        approved=_normalize_for_match(main_status).startswith("aprovad"),
        approvers=approvers,
    )


class ChromeScreenshotCapturer:
    def __init__(self, chrome_binary: str | None = None):
        self.chrome_binary = chrome_binary or self._find_chrome_binary()

    @staticmethod
    def _find_chrome_binary() -> str:
        for candidate in ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]:
            path = shutil.which(candidate)
            if path:
                return path
        raise RuntimeError("Não encontrei um navegador Chrome/Chromium para gerar o screenshot")

    @staticmethod
    def _reserve_port() -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    def capture_os_page(self, *, base_url: str, username: str, password: str, os_number: str, output_path: str) -> str:
        asyncio.run(
            self._capture_os_page(
                base_url=base_url,
                username=username,
                password=password,
                os_number=str(os_number),
                output_path=output_path,
            )
        )
        return output_path

    async def _capture_os_page(self, *, base_url: str, username: str, password: str, os_number: str, output_path: str) -> None:
        port = self._reserve_port()
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="intranetmall-chrome-") as user_data_dir:
            process = subprocess.Popen(
                [
                    self.chrome_binary,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-sync",
                    "--remote-debugging-address=127.0.0.1",
                    f"--remote-debugging-port={port}",
                    f"--user-data-dir={user_data_dir}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                websocket_url = self._wait_for_debugger(port)
                import websockets

                async with websockets.connect(websocket_url, max_size=None) as ws:
                    client = _CDPClient(ws)
                    await client.enable_page()
                    await client.set_viewport(1440, 2200)
                    await client.navigate(base_url)
                    await client.wait_for_text("ENTRAR")
                    await client.submit_login(username=username, password=password)
                    await client.wait_for_text("Sair")
                    os_url = urljoin(base_url if base_url.endswith("/") else base_url + "/", f"loja/os/os4.asp?show={os_number}")
                    await client.navigate(os_url)
                    await client.wait_for_text(f"O.S. {os_number}")
                    await client.wait_for_text("Aprovadores")
                    await client.capture_full_page_screenshot(output_path)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()

    @staticmethod
    def _wait_for_debugger(port: int, timeout: float = 15.0) -> str:
        deadline = time.time() + timeout
        last_error: Exception | None = None
        url = f"http://127.0.0.1:{port}/json/list"
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=1) as response:
                    data = json.loads(response.read().decode("utf-8"))
                    return _extract_page_debugger_websocket_url(data)
            except Exception as exc:  # pragma: no cover - timing dependent
                last_error = exc
                time.sleep(0.2)
        raise RuntimeError(f"Chrome headless não respondeu a tempo: {last_error}")


class _CDPClient:
    def __init__(self, websocket: Any):
        self.websocket = websocket
        self.next_id = 0

    async def _send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next_id += 1
        await self.websocket.send(json.dumps({"id": self.next_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(await self.websocket.recv())
            if message.get("id") == self.next_id:
                if "error" in message:
                    raise RuntimeError(f"CDP error em {method}: {message['error']}")
                return message.get("result", {})

    async def enable_page(self) -> None:
        await self._send("Page.enable")
        await self._send("Runtime.enable")

    async def set_viewport(self, width: int, height: int) -> None:
        await self._send(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": width,
                "height": height,
                "deviceScaleFactor": 1,
                "mobile": False,
            },
        )

    async def navigate(self, url: str) -> None:
        await self._send("Page.navigate", {"url": url})
        await asyncio.sleep(1.2)

    async def evaluate(self, expression: str) -> Any:
        result = await self._send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        return result.get("result", {}).get("value")

    async def wait_for_text(self, text: str, timeout: float = 15.0) -> None:
        normalized = _normalize_for_match(text)
        deadline = time.time() + timeout
        expression = "document.body ? document.body.innerText : ''"
        while time.time() < deadline:
            body_text = await self.evaluate(expression)
            if normalized in _normalize_for_match(body_text or ""):
                return
            await asyncio.sleep(0.3)
        raise RuntimeError(f"Texto não encontrado na página a tempo: {text}")

    async def submit_login(self, *, username: str, password: str) -> None:
        expression = f"""
(() => {{
  const form = document.querySelector('form');
  if (!form) throw new Error('form not found');
  const user = form.querySelector('input[type="text"]');
  const pass = form.querySelector('input[type="password"]');
  if (!user || !pass) throw new Error('login inputs not found');
  user.focus();
  user.value = {_json_js_string(username)};
  user.dispatchEvent(new Event('input', {{ bubbles: true }}));
  pass.focus();
  pass.value = {_json_js_string(password)};
  pass.dispatchEvent(new Event('input', {{ bubbles: true }}));
  form.submit();
  return true;
}})()
"""
        await self.evaluate(expression)
        await asyncio.sleep(1.5)

    async def capture_full_page_screenshot(self, output_path: str) -> None:
        metrics = await self.evaluate(
            "({width: Math.max(document.body.scrollWidth, document.documentElement.scrollWidth, 1440), "
            "height: Math.max(document.body.scrollHeight, document.documentElement.scrollHeight, 2200)})"
        )
        width = max(int(metrics.get("width", 1440)), 1440)
        height = max(int(metrics.get("height", 2200)), 2200)
        await self.set_viewport(width, height)
        screenshot = await self._send(
            "Page.captureScreenshot",
            {"format": "png", "captureBeyondViewport": True, "fromSurface": True},
        )
        Path(output_path).write_bytes(base64.b64decode(screenshot["data"]))


class IntranetMallClient:
    def __init__(self, base_url: str, username: str, password: str, session: requests.Session | None = None):
        self.base_url = base_url if base_url.endswith("/") else base_url + "/"
        self.username = username
        self.password = password
        self.session = session or requests.Session()

    def login(self) -> None:
        response = self.session.get(self.base_url, timeout=30)
        response.raise_for_status()
        metadata = extract_login_metadata(_decode_response(response), self.base_url)

        payload = {
            metadata.username_field: self.username,
            metadata.password_field: self.password,
        }
        auth_response = self.session.post(metadata.login_url, data=payload, allow_redirects=True, timeout=30)
        auth_response.raise_for_status()
        auth_html = _decode_response(auth_response)
        if "sair" not in _normalize_for_match(auth_html):
            raise RuntimeError("Falha no login: credenciais inválidas ou resposta inesperada")

    def fetch_os_page(self, os_number: str) -> str:
        os_url = urljoin(self.base_url, f"loja/os/os4.asp?show={os_number}")
        response = self.session.get(os_url, timeout=30)
        response.raise_for_status()
        return _decode_response(response)

    def get_os_approval_status(self, os_number: str) -> OSApprovalStatus:
        self.login()
        os_html = self.fetch_os_page(os_number)
        return parse_os_approval_status(os_html, str(os_number))

    def capture_os_screenshot(self, os_number: str, output_path: str, capturer: Any | None = None) -> str:
        active_capturer = capturer or ChromeScreenshotCapturer()
        return active_capturer.capture_os_page(
            base_url=self.base_url,
            username=self.username,
            password=self.password,
            os_number=str(os_number),
            output_path=output_path,
        )


def build_summary(result: OSApprovalStatus) -> str:
    lines = [
        f"OS {result.os_number}: {result.status}",
        f"Aprovada? {'sim' if result.approved else 'não'}",
    ]
    if result.approvers:
        lines.append("Aprovadores:")
        for approver in result.approvers:
            lines.append(f"- {approver['name']}: {approver['status']}")
    return "\n".join(lines)


def _require_nonempty_setting(value: str | None, env_name: str) -> str:
    resolved = (value or os.getenv(env_name) or "").strip()
    if resolved:
        return resolved
    raise SystemExit(f"Missing required setting: provide --{env_name.lower().replace('_', '-')} or set {env_name}")



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifica o status de aprovação de uma OS no Intranet Mall")
    parser.add_argument("os_number", help="Número da OS a consultar")
    parser.add_argument("--base-url", default="https://www.intranetmall.com/shoppingsul4/", help="URL base do shopping")
    parser.add_argument("--user", help="Usuário de login (ou INTRANETMALL_USER)")
    parser.add_argument("--password", help="Senha de login (ou INTRANETMALL_PASSWORD; se omitida, solicita via prompt)")
    parser.add_argument("--screenshot", help="Caminho do arquivo PNG para salvar o print da OS")
    args = parser.parse_args(argv)

    username = _require_nonempty_setting(args.user, "INTRANETMALL_USER")
    password = (args.password or os.getenv("INTRANETMALL_PASSWORD") or "").strip()
    if not password:
        password = getpass.getpass("Senha do Intranet Mall: ").strip()
    if not password:
        raise SystemExit("Missing required setting: provide --password, set INTRANETMALL_PASSWORD, or enter a password when prompted")

    client = IntranetMallClient(base_url=args.base_url, username=username, password=password)
    result = client.get_os_approval_status(args.os_number)
    print(build_summary(result))
    if args.screenshot:
        saved_path = client.capture_os_screenshot(args.os_number, args.screenshot)
        print(f"Screenshot salva em: {saved_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
