import pytest

from intranetmall_os_checker import (
    IntranetMallClient,
    LoginMetadata,
    OSApprovalStatus,
    _extract_page_debugger_websocket_url,
    extract_login_metadata,
    main,
    parse_os_approval_status,
)


LOGIN_HTML = """
<html>
  <body>
    <form action="db/autentica.asp" method="post">
      <input type="text" name="ABC123USER" />
      <input type="password" name="XYZ789PASS" />
      <button type="submit">ENTRAR</button>
    </form>
  </body>
</html>
"""

LOGIN_HTML_REORDERED = """
<html>
  <body>
    <form method="post" action="db/autentica.asp">
      <input name="ABC123USER" autocomplete="username" type="text" />
      <input autocomplete="current-password" name="XYZ789PASS" type="password" />
    </form>
  </body>
</html>
"""


OS_HTML = """
<div>Ordem de Serviço</div>
<div>O.S. 62008 26/04/2026 às 09:50</div>
<div class="btn btn-success btn-xs">Em Aprovação</div>
<div>Aprovadores</div>
<table>
  <tr><td>Leandro Das Marcês Pereira</td><td>Aguardando Aprovação</td></tr>
  <tr><td>Leonardo Abrantes</td><td>Aguardando Aprovação</td></tr>
  <tr><td>Inspetores Shopping Sul</td><td>Aguardando Aprovação</td></tr>
</table>
"""


def test_extract_login_metadata_reads_action_and_dynamic_fields():
    metadata = extract_login_metadata(LOGIN_HTML, "https://www.intranetmall.com/shoppingsul4/")

    assert metadata == LoginMetadata(
        login_url="https://www.intranetmall.com/shoppingsul4/db/autentica.asp",
        username_field="ABC123USER",
        password_field="XYZ789PASS",
    )


def test_extract_login_metadata_handles_reordered_input_attributes():
    metadata = extract_login_metadata(LOGIN_HTML_REORDERED, "https://www.intranetmall.com/shoppingsul4/")

    assert metadata == LoginMetadata(
        login_url="https://www.intranetmall.com/shoppingsul4/db/autentica.asp",
        username_field="ABC123USER",
        password_field="XYZ789PASS",
    )


def test_parse_os_approval_status_reads_main_status_and_approvers():
    status = parse_os_approval_status(OS_HTML, os_number="62008")

    assert status == OSApprovalStatus(
        os_number="62008",
        status="Em Aprovação",
        approved=False,
        approvers=[
            {"name": "Leandro Das Marcês Pereira", "status": "Aguardando Aprovação"},
            {"name": "Leonardo Abrantes", "status": "Aguardando Aprovação"},
            {"name": "Inspetores Shopping Sul", "status": "Aguardando Aprovação"},
        ],
    )


def test_extract_page_debugger_websocket_url_prefers_page_target():
    targets = [
        {"type": "service_worker", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/worker"},
        {"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/ABC"},
    ]

    assert _extract_page_debugger_websocket_url(targets) == "ws://127.0.0.1:9222/devtools/page/ABC"


class FakeResponse:
    def __init__(self, text, url, status_code=200):
        self.text = text
        self.url = url
        self.status_code = status_code
        self.content = text.encode("utf-8")
        self.apparent_encoding = "utf-8"
        self.encoding = None

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, timeout=30):
        self.calls.append(("GET", url, None))
        if url == "https://www.intranetmall.com/shoppingsul4/":
            return FakeResponse(LOGIN_HTML, url)
        if url == "https://www.intranetmall.com/shoppingsul4/loja/os/os4.asp?show=62008":
            return FakeResponse(OS_HTML, url)
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url, data=None, allow_redirects=True, timeout=30):
        self.calls.append(("POST", url, data))
        assert allow_redirects is True
        return FakeResponse("<a>Sair</a>", "https://www.intranetmall.com/shoppingsul4/loja/")


def test_client_logs_in_and_fetches_os_status():
    client = IntranetMallClient(
        base_url="https://www.intranetmall.com/shoppingsul4/",
        username="LOJ227",
        password="Sul123",
        session=FakeSession(),
    )

    status = client.get_os_approval_status("62008")

    assert status.status == "Em Aprovação"
    assert status.approved is False
    assert client.session.calls == [
        ("GET", "https://www.intranetmall.com/shoppingsul4/", None),
        (
            "POST",
            "https://www.intranetmall.com/shoppingsul4/db/autentica.asp",
            {"ABC123USER": "LOJ227", "XYZ789PASS": "Sul123"},
        ),
        ("GET", "https://www.intranetmall.com/shoppingsul4/loja/os/os4.asp?show=62008", None),
    ]


def test_client_raises_when_login_fails():
    class LoginFailureSession(FakeSession):
        def post(self, url, data=None, allow_redirects=True, timeout=30):
            self.calls.append(("POST", url, data))
            return FakeResponse("<div>Login inválido</div>", "https://www.intranetmall.com/shoppingsul4/")

    client = IntranetMallClient(
        base_url="https://www.intranetmall.com/shoppingsul4/",
        username="LOJ227",
        password="wrong",
        session=LoginFailureSession(),
    )

    with pytest.raises(RuntimeError, match="Falha no login"):
        client.get_os_approval_status("62008")


def test_client_captures_screenshot_when_requested(tmp_path):
    class FakeCapturer:
        def __init__(self):
            self.calls = []

        def capture_os_page(self, **kwargs):
            self.calls.append(kwargs)
            return kwargs["output_path"]

    client = IntranetMallClient(
        base_url="https://www.intranetmall.com/shoppingsul4/",
        username="LOJ227",
        password="Sul123",
        session=FakeSession(),
    )
    capturer = FakeCapturer()
    output_path = tmp_path / "os-62008.png"

    saved_path = client.capture_os_screenshot("62008", str(output_path), capturer=capturer)

    assert saved_path == str(output_path)
    assert capturer.calls == [
        {
            "base_url": "https://www.intranetmall.com/shoppingsul4/",
            "username": "LOJ227",
            "password": "Sul123",
            "os_number": "62008",
            "output_path": str(output_path),
        }
    ]


def test_main_saves_screenshot_when_option_is_present(monkeypatch, tmp_path, capsys):
    calls = []

    class FakeClient:
        def __init__(self, base_url, username, password):
            calls.append(("init", base_url, username, password))

        def get_os_approval_status(self, os_number):
            calls.append(("status", os_number))
            return OSApprovalStatus(
                os_number=os_number,
                status="Em Aprovação",
                approved=False,
                approvers=[],
            )

        def capture_os_screenshot(self, os_number, output_path):
            calls.append(("screenshot", os_number, output_path))
            return output_path

    monkeypatch.setattr("intranetmall_os_checker.IntranetMallClient", FakeClient)
    screenshot_path = tmp_path / "captura.png"
    monkeypatch.setattr(
        "sys.argv",
        [
            "intranetmall_os_checker.py",
            "62008",
            "--user",
            "LOJ227",
            "--password",
            "Sul123",
            "--screenshot",
            str(screenshot_path),
        ],
    )

    exit_code = main()
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "Screenshot salva em:" in output
    assert str(screenshot_path) in output
    assert calls == [
        ("init", "https://www.intranetmall.com/shoppingsul4/", "LOJ227", "Sul123"),
        ("status", "62008"),
        ("screenshot", "62008", str(screenshot_path)),
    ]


def test_main_reads_credentials_from_environment(monkeypatch):
    calls = []

    class FakeClient:
        def __init__(self, base_url, username, password):
            calls.append((base_url, username, password))

        def get_os_approval_status(self, os_number):
            return OSApprovalStatus(os_number=os_number, status="Em Aprovação", approved=False, approvers=[])

    monkeypatch.setattr("intranetmall_os_checker.IntranetMallClient", FakeClient)
    monkeypatch.setenv("INTRANETMALL_USER", "LOJ227")
    monkeypatch.setenv("INTRANETMALL_PASSWORD", "Sul123")

    exit_code = main(["62008"])

    assert exit_code == 0
    assert calls == [("https://www.intranetmall.com/shoppingsul4/", "LOJ227", "Sul123")]


def test_main_prompts_for_password_when_not_provided(monkeypatch):
    calls = []

    class FakeClient:
        def __init__(self, base_url, username, password):
            calls.append((base_url, username, password))

        def get_os_approval_status(self, os_number):
            return OSApprovalStatus(os_number=os_number, status="Em Aprovação", approved=False, approvers=[])

    monkeypatch.setattr("intranetmall_os_checker.IntranetMallClient", FakeClient)
    monkeypatch.setenv("INTRANETMALL_USER", "LOJ227")
    monkeypatch.delenv("INTRANETMALL_PASSWORD", raising=False)
    monkeypatch.setattr("intranetmall_os_checker.getpass.getpass", lambda prompt: "Sul123")

    exit_code = main(["62008"])

    assert exit_code == 0
    assert calls == [("https://www.intranetmall.com/shoppingsul4/", "LOJ227", "Sul123")]
