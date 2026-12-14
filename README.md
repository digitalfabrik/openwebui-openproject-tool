# OpenWebUI OpenProject Tool

An OpenWebUI tool that lets the model search and read OpenProject work packages (tickets) through the OpenProject API v3.

## Functions

- `search_tickets(query, project, status, assigned_to_me, limit)`: full-text search across subject, description and comments. `status` can be `all` (default, open and closed tickets), `open` or `closed`.
- `read_ticket(ticket_id, include_comments)`: shows a ticket's metadata, description and comments.
- `list_projects(query)`: lists projects and their identifiers, which you can pass to `search_tickets`.

## Installation

1. In OpenWebUI, go to **Workspace → Tools → +** and paste the contents of `openproject_tool.py`.
2. **Valves** (admin): `base_url` (default `https://tasks.tuerantuer.org`), an optional fallback `api_key`, and limits.
3. **User valves**: each user enters their own OpenProject API key (*My account → Access tokens → API*). Results then only include what that user is allowed to see.
