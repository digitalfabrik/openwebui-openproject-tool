"""
title: OpenProject
description: Search and read OpenProject work packages (tickets) via the OpenProject API v3.
version: 0.1.0
license: MIT
requirements: aiohttp
"""

import json
import re
from typing import Any, Awaitable, Callable, Optional

import aiohttp
from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        base_url: str = Field(
            default="https://tasks.tuerantuer.org",
            description="Base URL of the OpenProject instance (without /api/v3).",
        )
        api_key: str = Field(
            default="",
            description="Fallback API key used when a user has not set their own key.",
        )
        max_results: int = Field(
            default=25, description="Upper limit for search results per request."
        )
        max_text_length: int = Field(
            default=6000,
            description="Descriptions and comments longer than this are truncated.",
        )
        timeout_seconds: int = Field(default=30, description="HTTP request timeout.")

    class UserValves(BaseModel):
        api_key: str = Field(
            default="",
            description="Your personal OpenProject API key (My account -> Access tokens). "
            "Results are limited to what you are allowed to see.",
        )

    def __init__(self):
        self.valves = self.Valves()

    # ------------------------------------------------------------------ helpers

    def _api_key(self, user: Optional[dict]) -> str:
        user_valves = (user or {}).get("valves")
        if user_valves is not None:
            key = getattr(user_valves, "api_key", None)
            if key is None and isinstance(user_valves, dict):
                key = user_valves.get("api_key")
            if key:
                return key
        return self.valves.api_key

    def _base(self) -> str:
        return self.valves.base_url.rstrip("/")

    async def _get(
        self, path: str, user: Optional[dict], params: Optional[dict] = None
    ) -> dict:
        key = self._api_key(user)
        if not key:
            raise RuntimeError(
                "No OpenProject API key configured. Set one in the tool's user valves "
                "(or ask an admin to set a fallback key)."
            )
        url = f"{self._base()}/api/v3{path}"
        auth = aiohttp.BasicAuth("apikey", key)
        timeout = aiohttp.ClientTimeout(total=self.valves.timeout_seconds)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                url, params=params, auth=auth, headers={"Accept": "application/hal+json"}
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except Exception:
                    data = {}
                if resp.status >= 400:
                    message = data.get("message") if isinstance(data, dict) else None
                    raise RuntimeError(
                        f"OpenProject API error {resp.status}: {message or resp.reason}"
                    )
                return data

    def _truncate(self, text: Optional[str]) -> str:
        text = (text or "").strip()
        limit = self.valves.max_text_length
        if len(text) > limit:
            return text[:limit] + "\n[... truncated]"
        return text

    @staticmethod
    def _link_title(obj: dict, name: str) -> str:
        link = (obj.get("_links") or {}).get(name) or {}
        return link.get("title") or "-"

    def _wp_url(self, wp_id: Any) -> str:
        return f"{self._base()}/work_packages/{wp_id}"

    async def _resolve_project_id(self, project: str, user: Optional[dict]) -> str:
        project = project.strip()
        if project.isdigit():
            return project
        data = await self._get(f"/projects/{project}", user)
        return str(data["id"])

    @staticmethod
    async def _status(emitter: Optional[Callable], description: str, done: bool):
        if emitter:
            await emitter(
                {"type": "status", "data": {"description": description, "done": done}}
            )

    # -------------------------------------------------------------------- tools

    async def search_tickets(
        self,
        query: str = "",
        project: str = "",
        status: str = "all",
        assigned_to_me: bool = False,
        limit: int = 10,
        __user__: dict = {},
        __event_emitter__: Callable[[dict], Awaitable[None]] = None,
    ) -> str:
        """
        Search OpenProject tickets (work packages) by text in subject, description and comments.
        Searches both open and closed tickets by default; use the status parameter to narrow this down.
        Returns a list of matching tickets with ID, subject, project, status, assignee and link.
        Use read_ticket with an ID to get the full details of a ticket.

        :param query: Search text. Leave empty to list tickets matching only the other filters.
        :param project: Optional project identifier (e.g. "integreat") or numeric project ID to restrict the search to.
        :param status: "all" (default, open and closed tickets), "open" (only open tickets) or "closed" (only closed/resolved tickets).
        :param assigned_to_me: If true, only return tickets assigned to the current user.
        :param limit: Maximum number of results (default 10).
        """
        status = (status or "all").strip().lower()
        if status not in ("all", "open", "closed"):
            return f"Invalid status '{status}'. Use 'all', 'open' or 'closed'."
        await self._status(__event_emitter__, f"Searching OpenProject for '{query}'", False)
        try:
            filters = []
            if query.strip():
                filters.append({"search": {"operator": "**", "values": [query.strip()]}})
            if status == "open":
                filters.append({"status": {"operator": "o", "values": []}})
            elif status == "closed":
                filters.append({"status": {"operator": "c", "values": []}})
            if assigned_to_me:
                filters.append({"assignee": {"operator": "=", "values": ["me"]}})
            if project.strip():
                project_id = await self._resolve_project_id(project, __user__)
                filters.append({"project": {"operator": "=", "values": [project_id]}})

            page_size = max(1, min(int(limit or 10), self.valves.max_results))
            params = {
                "filters": json.dumps(filters),
                "sortBy": json.dumps([["updatedAt", "desc"]]),
                "pageSize": str(page_size),
                "offset": "1",
            }
            data = await self._get("/work_packages", __user__, params)
        except Exception as e:
            await self._status(__event_emitter__, "OpenProject search failed", True)
            return f"Error searching OpenProject: {e}"

        elements = (data.get("_embedded") or {}).get("elements") or []
        total = data.get("total", len(elements))
        await self._status(__event_emitter__, f"Found {total} ticket(s)", True)
        if not elements:
            return "No tickets found."

        lines = [f"Found {total} ticket(s), showing {len(elements)}:"]
        for wp in elements:
            lines.append(
                f"- #{wp.get('id')} [{self._link_title(wp, 'type')}] {wp.get('subject')}"
                f" | Project: {self._link_title(wp, 'project')}"
                f" | Status: {self._link_title(wp, 'status')}"
                f" | Assignee: {self._link_title(wp, 'assignee')}"
                f" | Updated: {wp.get('updatedAt', '-')}"
                f" | {self._wp_url(wp.get('id'))}"
            )
        return "\n".join(lines)

    async def read_ticket(
        self,
        ticket_id: int,
        include_comments: bool = True,
        __user__: dict = {},
        __event_emitter__: Callable[[dict], Awaitable[None]] = None,
    ) -> str:
        """
        Read a single OpenProject ticket (work package) including its description, metadata and comments.

        :param ticket_id: Numeric ID of the ticket, e.g. 1234 (a leading "#" is allowed).
        :param include_comments: Whether to include the comment history (default true).
        """
        wp_id = re.sub(r"\D", "", str(ticket_id))
        if not wp_id:
            return "Invalid ticket ID."
        await self._status(__event_emitter__, f"Reading ticket #{wp_id}", False)
        try:
            wp = await self._get(f"/work_packages/{wp_id}", __user__)
            activities = []
            if include_comments:
                act = await self._get(f"/work_packages/{wp_id}/activities", __user__)
                activities = (act.get("_embedded") or {}).get("elements") or []
        except Exception as e:
            await self._status(__event_emitter__, f"Could not read ticket #{wp_id}", True)
            return f"Error reading ticket #{wp_id}: {e}"

        fields = [
            ("Type", self._link_title(wp, "type")),
            ("Project", self._link_title(wp, "project")),
            ("Status", self._link_title(wp, "status")),
            ("Priority", self._link_title(wp, "priority")),
            ("Author", self._link_title(wp, "author")),
            ("Assignee", self._link_title(wp, "assignee")),
            ("Responsible", self._link_title(wp, "responsible")),
            ("Version", self._link_title(wp, "version")),
            ("Parent", self._link_title(wp, "parent")),
            ("Start date", wp.get("startDate") or "-"),
            ("Due date", wp.get("dueDate") or "-"),
            ("Progress", f"{wp.get('percentageDone')}%" if wp.get("percentageDone") is not None else "-"),
            ("Created", wp.get("createdAt") or "-"),
            ("Updated", wp.get("updatedAt") or "-"),
            ("URL", self._wp_url(wp_id)),
        ]
        out = [f"# #{wp_id}: {wp.get('subject')}", ""]
        out += [f"- {name}: {value}" for name, value in fields if value != "-"]
        description = self._truncate((wp.get("description") or {}).get("raw"))
        out += ["", "## Description", description or "(no description)"]

        if include_comments:
            comments = []
            for a in activities:
                text = (a.get("comment") or {}).get("raw")
                if text and text.strip():
                    comments.append(
                        f"### {self._link_title(a, 'user')} ({a.get('createdAt', '')})\n"
                        f"{self._truncate(text)}"
                    )
            out += ["", f"## Comments ({len(comments)})"]
            out += comments or ["(no comments)"]

        await self._status(__event_emitter__, f"Read ticket #{wp_id}", True)
        return "\n".join(out)

    async def list_projects(
        self,
        query: str = "",
        __user__: dict = {},
        __event_emitter__: Callable[[dict], Awaitable[None]] = None,
    ) -> str:
        """
        List OpenProject projects visible to the user, optionally filtered by name or identifier.
        Use the returned identifier for the project parameter of search_tickets.

        :param query: Optional text to filter projects by name or identifier.
        """
        await self._status(__event_emitter__, "Listing OpenProject projects", False)
        params = {"pageSize": "100", "sortBy": json.dumps([["name", "asc"]])}
        filters = [{"active": {"operator": "=", "values": ["t"]}}]
        if query.strip():
            filters.append(
                {"name_and_identifier": {"operator": "~", "values": [query.strip()]}}
            )
        params["filters"] = json.dumps(filters)
        try:
            data = await self._get("/projects", __user__, params)
        except Exception as e:
            await self._status(__event_emitter__, "Listing projects failed", True)
            return f"Error listing projects: {e}"

        elements = (data.get("_embedded") or {}).get("elements") or []
        await self._status(__event_emitter__, f"Found {len(elements)} project(s)", True)
        if not elements:
            return "No projects found."
        return "\n".join(
            f"- {p.get('name')} (identifier: {p.get('identifier')}, id: {p.get('id')})"
            for p in elements
        )
