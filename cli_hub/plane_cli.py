from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

import requests
from dotenv import dotenv_values
from rich.console import Console
from rich.table import Table

DEFAULT_TIMEOUT = 30.0
PRIORITY_ORDER = {"urgent": 0, "high": 1, "medium": 2, "low": 3, "none": 4, None: 5}
DEFAULT_ENV_PATH = Path(__file__).with_name(".env")


def load_cli_env(
    env_path: str | Path | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> None:
    target_env = environ if environ is not None else os.environ
    resolved_path = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
    if not resolved_path.exists():
        return
    for key, value in dotenv_values(resolved_path).items():
        if value is None:
            continue
        target_env.setdefault(key, value)



def require_setting(value: str | None, env_name: str, environ: dict[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    resolved = value or env.get(env_name)
    if resolved:
        return resolved
    raise SystemExit(f"Missing required setting: provide --{env_name.lower().replace('_', '-')} or set {env_name}")


class PlaneClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        session: requests.Session | Any | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "X-API-Key": api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
        )

    def _get(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self.session.get(f"{self.base_url}{path}", params=params, timeout=self.timeout)
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict):
            return payload
        raise ValueError(f"Expected JSON object from {path}, got {type(payload).__name__}")

    def get_projects(self, workspace_slug: str) -> list[dict[str, Any]]:
        return self._get(f"/api/v1/workspaces/{workspace_slug}/projects/").get("results", [])

    def get_states(self, workspace_slug: str, project_id: str) -> list[dict[str, Any]]:
        return self._get(f"/api/v1/workspaces/{workspace_slug}/projects/{project_id}/states/").get("results", [])

    def get_work_items(self, workspace_slug: str, project_id: str, per_page: int = 200) -> list[dict[str, Any]]:
        payload = self._get(
            f"/api/v1/workspaces/{workspace_slug}/projects/{project_id}/work-items/",
            params={"per_page": per_page},
        )
        return payload.get("results", [])

    def get_issues(self, workspace_slug: str, project_id: str, per_page: int = 200) -> list[dict[str, Any]]:
        payload = self._get(
            f"/api/v1/workspaces/{workspace_slug}/projects/{project_id}/issues/",
            params={"per_page": per_page},
        )
        return payload.get("results", [])



def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CLI para consultar o Plane via API")
    parser.add_argument("--base-url", help="Base URL da instancia Plane. Ex.: https://plane.porv.net")
    parser.add_argument("--api-key", help="Personal Access Token do Plane")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="Timeout HTTP em segundos")

    subparsers = parser.add_subparsers(dest="command", required=True)

    projects_parser = subparsers.add_parser("projects", help="Lista projetos do workspace")
    projects_parser.add_argument("--workspace", required=True, help="Workspace slug")
    projects_parser.add_argument("--format", choices=("table", "json"), default="table")

    states_parser = subparsers.add_parser("states", help="Lista estados de um projeto")
    states_parser.add_argument("--workspace", required=True, help="Workspace slug")
    states_parser.add_argument("--project-id", required=True, help="ID do projeto")
    states_parser.add_argument("--format", choices=("table", "json"), default="table")

    work_items_parser = subparsers.add_parser("work-items", help="Lista work-items de um projeto")
    work_items_parser.add_argument("--workspace", required=True, help="Workspace slug")
    work_items_parser.add_argument("--project-id", required=True, help="ID do projeto")
    work_items_parser.add_argument("--per-page", type=int, default=200)
    work_items_parser.add_argument("--format", choices=("table", "json"), default="table")

    pending_parser = subparsers.add_parser("pending", help="Resume tarefas pendentes por projeto")
    pending_parser.add_argument("--workspace", required=True, help="Workspace slug")
    pending_parser.add_argument("--per-page", type=int, default=200)
    pending_parser.add_argument("--format", choices=("table", "json"), default="table")

    return parser



def collect_pending_items(client: PlaneClient, workspace_slug: str, *, per_page: int = 200) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for project in client.get_projects(workspace_slug):
        states = client.get_states(workspace_slug, project["id"])
        states_by_id = {state["id"]: state for state in states}
        items = client.get_work_items(workspace_slug, project["id"], per_page=per_page)
        pending_items: list[dict[str, Any]] = []
        for item in items:
            state = states_by_id.get(item.get("state"))
            if not state or state.get("group") in {"completed", "cancelled"}:
                continue
            pending_items.append(
                {
                    "name": item.get("name", "<sem nome>"),
                    "priority": item.get("priority", "none"),
                    "target_date": item.get("target_date"),
                    "state": state.get("name", "<sem estado>"),
                    "state_group": state.get("group"),
                    "sequence_id": item.get("sequence_id", 0),
                    "assignee_count": len(item.get("assignees") or []),
                }
            )
        pending_items.sort(key=_pending_sort_key)
        summaries.append(
            {
                "project": project.get("name", project.get("id", "<projeto>")),
                "pending_count": len(pending_items),
                "state_counts": dict(Counter(item["state"] for item in pending_items)),
                "items": pending_items,
            }
        )
    return summaries



def _pending_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        PRIORITY_ORDER.get(item.get("priority"), 99),
        item.get("target_date") or "9999-12-31",
        item.get("sequence_id") or 0,
        item.get("name") or "",
    )



def render_table(command: str, payload: list[dict[str, Any]]) -> None:
    console = Console()
    if command == "projects":
        table = Table(title="Projetos")
        table.add_column("Nome")
        table.add_column("ID")
        table.add_column("Identifier")
        for project in payload:
            table.add_row(project.get("name", ""), project.get("id", ""), project.get("identifier", ""))
        console.print(table)
        return

    if command == "states":
        table = Table(title="Estados")
        table.add_column("Nome")
        table.add_column("Grupo")
        table.add_column("ID")
        for state in payload:
            table.add_row(state.get("name", ""), state.get("group", ""), state.get("id", ""))
        console.print(table)
        return

    if command == "work-items":
        table = Table(title="Work-items")
        table.add_column("Seq")
        table.add_column("Nome")
        table.add_column("Prioridade")
        table.add_column("Target")
        table.add_column("Estado")
        for item in payload:
            table.add_row(
                str(item.get("sequence_id", "")),
                item.get("name", ""),
                item.get("priority", ""),
                item.get("target_date") or "-",
                item.get("state") or item.get("state_id") or "-",
            )
        console.print(table)
        return

    if command == "pending":
        for project in payload:
            summary = Table(title=f"Pendentes — {project['project']}")
            summary.add_column("Nome")
            summary.add_column("Prioridade")
            summary.add_column("Vencimento")
            summary.add_column("Estado")
            summary.add_column("Responsáveis")
            for item in project["items"]:
                summary.add_row(
                    item["name"],
                    item["priority"],
                    item["target_date"] or "-",
                    item["state"],
                    str(item["assignee_count"]),
                )
            console.print(summary)
            console.print(f"[bold]Total pendentes:[/] {project['pending_count']}  |  [bold]Por estado:[/] {project['state_counts']}")
        return

    raise ValueError(f"Unsupported command for table rendering: {command}")



def _items_with_state_name(client: PlaneClient, workspace_slug: str, project_id: str, per_page: int) -> list[dict[str, Any]]:
    states_by_id = {state["id"]: state for state in client.get_states(workspace_slug, project_id)}
    items = client.get_work_items(workspace_slug, project_id, per_page=per_page)
    enriched = []
    for item in items:
        state = states_by_id.get(item.get("state"), {})
        enriched.append({**item, "state": state.get("name"), "state_group": state.get("group")})
    return enriched



def main(argv: list[str] | None = None) -> int:
    load_cli_env()
    parser = build_parser()
    args = parser.parse_args(argv)

    base_url = require_setting(args.base_url, "PLANE_BASE_URL")
    api_key = require_setting(args.api_key, "PLANE_API_KEY")
    client = PlaneClient(base_url=base_url, api_key=api_key, timeout=args.timeout)

    if args.command == "projects":
        payload = client.get_projects(args.workspace)
    elif args.command == "states":
        payload = client.get_states(args.workspace, args.project_id)
    elif args.command == "work-items":
        payload = _items_with_state_name(client, args.workspace, args.project_id, args.per_page)
    elif args.command == "pending":
        payload = collect_pending_items(client, args.workspace, per_page=args.per_page)
    else:
        raise SystemExit(f"Unknown command: {args.command}")

    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        render_table(args.command, payload)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
