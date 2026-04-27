from __future__ import annotations

from types import SimpleNamespace

import pytest

from cli_hub.plane_cli import (
    PlaneClient,
    build_parser,
    collect_pending_items,
    load_cli_env,
    require_setting,
)


class DummyResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")

    def json(self):
        return self._payload


class DummySession:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []
        self.headers = {}

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": params, "timeout": timeout})
        try:
            return self.responses[url]
        except KeyError as exc:
            raise AssertionError(f"unexpected url: {url}") from exc


def test_require_setting_prefers_explicit_value():
    assert require_setting("token", "PLANE_API_KEY", {"PLANE_API_KEY": "env-token"}) == "token"



def test_require_setting_uses_environment_fallback():
    assert require_setting(None, "PLANE_API_KEY", {"PLANE_API_KEY": "env-token"}) == "env-token"



def test_require_setting_raises_when_missing():
    with pytest.raises(SystemExit, match="PLANE_API_KEY"):
        require_setting(None, "PLANE_API_KEY", {})



def test_build_parser_supports_pending_subcommand():
    parser = build_parser()
    args = parser.parse_args(["pending", "--workspace", "pessoal-igor"])

    assert args.command == "pending"
    assert args.workspace == "pessoal-igor"
    assert args.format == "table"



def test_load_cli_env_reads_cli_hub_dotenv(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "PLANE_BASE_URL=https://plane.example\nPLANE_API_KEY=dotenv-token\nPLANE_WORKSPACE_SLUG=demo\n",
        encoding="utf-8",
    )

    env = {}
    load_cli_env(env_path=env_path, environ=env)

    assert env == {
        "PLANE_BASE_URL": "https://plane.example",
        "PLANE_API_KEY": "dotenv-token",
        "PLANE_WORKSPACE_SLUG": "demo",
    }



def test_load_cli_env_does_not_override_existing_environment(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "PLANE_BASE_URL=https://plane.example\nPLANE_API_KEY=dotenv-token\n",
        encoding="utf-8",
    )

    env = {"PLANE_API_KEY": "already-set"}
    load_cli_env(env_path=env_path, environ=env)

    assert env["PLANE_API_KEY"] == "already-set"
    assert env["PLANE_BASE_URL"] == "https://plane.example"



def test_client_uses_x_api_key_header():
    session = DummySession({})

    client = PlaneClient(base_url="https://plane.example", api_key="secret-token", session=session)

    assert session.headers["X-API-Key"] == "secret-token"
    assert session.headers["Content-Type"] == "application/json"
    assert session.headers["Accept"] == "application/json"



def test_get_projects_calls_workspace_endpoint():
    base_url = "https://plane.example"
    session = DummySession(
        {
            f"{base_url}/api/v1/workspaces/demo/projects/": DummyResponse({"results": [{"id": "p1", "name": "Demo"}]})
        }
    )
    client = PlaneClient(base_url=base_url, api_key="secret-token", session=session)

    projects = client.get_projects("demo")

    assert projects == [{"id": "p1", "name": "Demo"}]
    assert session.calls == [
        {
            "url": f"{base_url}/api/v1/workspaces/demo/projects/",
            "params": None,
            "timeout": 30.0,
        }
    ]



def test_collect_pending_items_filters_completed_and_cancelled_states():
    class FakeClient:
        def get_projects(self, workspace_slug):
            assert workspace_slug == "demo"
            return [{"id": "project-1", "name": "Ops"}]

        def get_states(self, workspace_slug, project_id):
            assert workspace_slug == "demo"
            assert project_id == "project-1"
            return [
                {"id": "s1", "name": "Backlog", "group": "backlog"},
                {"id": "s2", "name": "Doing", "group": "started"},
                {"id": "s3", "name": "Done", "group": "completed"},
                {"id": "s4", "name": "Cancelled", "group": "cancelled"},
            ]

        def get_work_items(self, workspace_slug, project_id, per_page=200):
            assert workspace_slug == "demo"
            assert project_id == "project-1"
            assert per_page == 200
            return [
                {"name": "Task A", "state": "s1", "priority": "high", "target_date": "2026-04-20", "sequence_id": 2, "assignees": []},
                {"name": "Task B", "state": "s2", "priority": "medium", "target_date": None, "sequence_id": 3, "assignees": ["u1"]},
                {"name": "Task C", "state": "s3", "priority": "high", "target_date": None, "sequence_id": 4, "assignees": []},
                {"name": "Task D", "state": "s4", "priority": "low", "target_date": None, "sequence_id": 5, "assignees": []},
            ]

    summary = collect_pending_items(FakeClient(), "demo")

    assert summary == [
        {
            "project": "Ops",
            "pending_count": 2,
            "state_counts": {"Backlog": 1, "Doing": 1},
            "items": [
                {
                    "name": "Task A",
                    "priority": "high",
                    "target_date": "2026-04-20",
                    "state": "Backlog",
                    "state_group": "backlog",
                    "sequence_id": 2,
                    "assignee_count": 0,
                },
                {
                    "name": "Task B",
                    "priority": "medium",
                    "target_date": None,
                    "state": "Doing",
                    "state_group": "started",
                    "sequence_id": 3,
                    "assignee_count": 1,
                },
            ],
        }
    ]



def test_collect_pending_items_sorts_by_priority_then_due_date():
    class FakeClient:
        def get_projects(self, workspace_slug):
            return [{"id": "project-1", "name": "Ops"}]

        def get_states(self, workspace_slug, project_id):
            return [{"id": "s1", "name": "Backlog", "group": "backlog"}]

        def get_work_items(self, workspace_slug, project_id, per_page=200):
            return [
                {"name": "Later high", "state": "s1", "priority": "high", "target_date": "2026-04-30", "sequence_id": 3, "assignees": []},
                {"name": "Soon high", "state": "s1", "priority": "high", "target_date": "2026-04-20", "sequence_id": 2, "assignees": []},
                {"name": "Medium", "state": "s1", "priority": "medium", "target_date": "2026-04-10", "sequence_id": 1, "assignees": []},
            ]

    summary = collect_pending_items(FakeClient(), "demo")

    assert [item["name"] for item in summary[0]["items"]] == ["Soon high", "Later high", "Medium"]
