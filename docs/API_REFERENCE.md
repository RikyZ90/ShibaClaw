# ShibaClaw REST API Reference

This document describes the full HTTP REST API exposed by the ShibaClaw WebUI server (default: `http://127.0.0.1:3000`).

## Table of Contents

- [Authentication](#authentication)
- [Status](#status)
- [Settings](#settings)
- [Sessions](#sessions)
- [Context](#context)
- [Skills](#skills)
- [Profiles](#profiles)
- [Knowledge Base](#knowledge-base)
- [Gateway](#gateway)
- [Automations](#automations)
- [Filesystem](#filesystem)
- [OAuth](#oauth)
- [Onboarding](#onboarding)
- [System / Updates](#system--updates)
- [Internal](#internal)
- [WebSocket](#websocket)

---

## Authentication

When authentication is enabled (via `SHIBACLAW_AUTH_TOKEN` environment variable), every request must include:

```
Authorization: Bearer <token>
```

Requests without a valid token will receive `401 Unauthorized`.

---

### `GET /api/auth/status`

Check whether authentication is required by the server.

**Response**

```json
{ "auth_required": true }
```

---

### `POST /api/auth/verify`

Verify an auth token value.

**Request body**

```json
{ "token": "your-secret-token" }
```

**Response**

```json
{ "valid": true, "auth_required": true }
```

| Field | Type | Description |
|---|---|---|
| `valid` | boolean | Whether the submitted token is accepted |
| `auth_required` | boolean | Whether auth is enabled at all |

---

## Status

### `GET /api/status`

Returns general server and agent status.

**Response**

```json
{
  "status": "ok",
  "version": "0.5.2",
  "agent_configured": true,
  "oauth_configured": false,
  "provider": "openai",
  "model": "gpt-4o",
  "workspace": "/home/user/.shibaclaw/workspace",
  "restrict_workspace": true,
  "active_channels": ["discord", "telegram"],
  "gateway": true
}
```

| Field | Type | Description |
|---|---|---|
| `status` | string | `"ok"` or `"gateway_offline"` |
| `version` | string | Installed ShibaClaw version |
| `agent_configured` | boolean | Whether the agent is ready to serve requests |
| `oauth_configured` | boolean | Whether an OAuth provider is successfully linked |
| `provider` | string | Active LLM provider name |
| `model` | string | Active model identifier |
| `workspace` | string | Absolute path to the workspace directory |
| `restrict_workspace` | boolean | Whether the agent is sandboxed to the workspace |
| `active_channels` | array | List of active channel identifiers |
| `gateway` | boolean | Whether the gateway process is reachable |

---

## Settings

### `GET /api/settings`

Get the current configuration. **Secrets are redacted** (API keys replaced with `"***"`).

**Response** — the full `Config` object serialised to JSON.

```json
{
  "agents": {
    "defaults": {
      "provider": "openai",
      "model": "gpt-4o",
      "context_window_tokens": 128000,
      "pinned_skills": [],
      "max_pinned_skills": 5
    }
  },
  "providers": {
    "openai": { "api_key": "***" }
  }
}
```

---

### `POST /api/settings`

Update configuration with a **partial** JSON object (deep-merged into the current config). On success, resets the running agent.

Provider instances are stored in `providerEndpoints`, alongside the existing `providers` configuration. Each instance has a stable ID starting with `endpoint_`, a registered API `provider` type, a display `name`, `enabled` (default `true`), and optional `apiBase`, `apiKey`, and `extraHeaders`. Multiple instances can share the same type, name and model. API keys are optional for endpoints that do not require authentication; enter their URL in `apiBase`.

```json
{
  "providerEndpoints": {
    "endpoint_local_a": {
      "provider": "custom",
      "name": "Local server",
      "enabled": true,
      "apiBase": "http://localhost:1234/v1"
    },
    "endpoint_local_b": {
      "provider": "custom",
      "name": "Local server",
      "enabled": true,
      "apiBase": "http://localhost:5678/v1"
    }
  }
}
```

When supplied, `providerEndpoints` replaces the map of instance IDs; omitted IDs are removed. Fields of retained instances are merged. Omitted or redacted API keys preserve the stored key; `apiKey: ""` clears an instance's key. Keys use the encrypted vault when configured. Legacy `providers` entries also accept `name` and `enabled`.

Use `endpoint_local_a/org/model` to route a model to that instance. Only the instance prefix is removed before the provider request, preserving `org/model`. Disabled or deleted instances cannot fall back to another provider. In the WebUI, each endpoint has its own **Save endpoint** button; the model search in Agent settings and chat also offers manual IDs for each active source.

**Request body** (partial config)

```json
{
  "agents": {
    "defaults": {
      "model": "gpt-4o-mini"
    }
  }
}
```

**Response**

```json
{ "status": "updated" }
```

**Error responses**

| Status | Body | Cause |
|---|---|---|
| 400 | `{ "error": "No config" }` | Config not yet loaded |
| 422 | `{ "error": "Invalid config: ..." }` | Validation failure |

---

### `GET /api/models`

Get available models for one provider or aggregate all enabled, configured providers and endpoint instances.

**Query params**

| Param | Required | Description |
|---|---|---|
| `provider` | ❌ | Provider name or `endpoint_...` instance ID to fetch models for |

**Response**

```json
{
  "models": [
    {
      "id": "openai/gpt-4o",
      "raw_id": "gpt-4o",
      "name": "GPT-4o",
      "provider": "openai",
      "provider_label": "OpenAI"
    }
  ],
  "errors": [],
  "providers": [
    { "id": "openai", "name": "OpenAI", "api_base": "", "provider": "openai" }
  ]
}
```

The `providers` array lists active sources even when their model catalog is empty or unavailable, allowing a manually entered model ID. Instance model entries use their instance ID as `provider` and their display name as `provider_label`.

---

## Sessions

### `GET /api/sessions`

List all saved chat sessions.

**Response**

```json
{
  "sessions": [
    {
      "id": "abc123",
      "nickname": "My first session",
      "created_at": 1713500000,
      "message_count": 12
    }
  ]
}
```

---

### `GET /api/sessions/{session_id}`

Get details and message history for a specific session.

**Path params**

| Param | Description |
|---|---|
| `session_id` | Session identifier |

**Response**

```json
{
  "messages": [
    { "role": "user", "content": "Hello!" },
    { "role": "assistant", "content": "Hi there!" }
  ],
  "nickname": "My session",
  "profile_id": "default",
  "model": "gpt-4o",
  "knowledge_bases": ["docs-collection"]
}
```

---

### `PATCH /api/sessions/{session_id}`

Update session metadata (nickname, profile, active model, and/or active knowledge bases).

Send `{"model": null}` (or an empty string) to clear the session model override and resume the profile/configured default. The chat model picker exposes this as **Default**; it stays available after selecting a specific model. Chat and **Settings → Agent** share endpoint discovery and manual model entry, including custom models as the configured default.

**Request body** (all fields optional)

```json
{
  "nickname": "Renamed session",
  "profile_id": "my-profile",
  "model": "gpt-4o",
  "knowledge_bases": ["docs-collection"]
}
```

**Response**

```json
{
  "status": "updated",
  "profile_id": "my-profile"
}
```

---

### `DELETE /api/sessions/{session_id}`

Permanently delete a session.

**Response**

```json
{ "status": "deleted" }
```

| Status | Body | Cause |
|---|---|---|
| 404 | `{ "error": "Session not found" }` | Unknown session ID |

---

### `POST /api/sessions/{session_id}/archive`

Archive a session: consolidates its messages into long-term memory via the gateway, then deletes the session file.

**Response**

```json
{ "status": "archived" }
```

---

## Notifications

Manage the WebUI notification center.

### `GET /api/v1/notifications`

List saved notifications.

**Query params**

| Param | Required | Description |
|---|---|---|
| `unread` | ❌ | If `true`, returns only unread notifications |
| `limit` | ❌ | Maximum number of notifications to return |

**Response**

```json
{
  "notifications": [
    {
      "id": "notif_123",
      "read": false,
      "message": "Update available",
      "source": "system"
    }
  ]
}
```

---

### `POST /api/v1/notifications`

Create a new notification or modify read state.

**Request body**

To create:
```json
{
  "message": "Hello!",
  "source": "heartbeat"
}
```

To modify read state:
```json
{
  "operation": "mark_read",
  "id": "notif_123"
}
```

---

### `DELETE /api/v1/notifications`

Clear notifications.

**Query params**

| Param | Required | Description |
|---|---|---|
| `id` | ❌ | ID of the specific notification to delete. If omitted, deletes all notifications. |

---

## Context

### `GET /api/context`

Generate a detailed context summary including the assembled system prompt, token counts, and session messages.

**Query params**

| Param | Type | Default | Description |
|---|---|---|---|
| `session_id` | string | — | Include session messages in the summary |
| `summary` | boolean | false | Return only token counts (faster) |

**Full response**

```json
{
  "context": "## 🧠 System Prompt (1234 tokens)\n\n```markdown\n...\n```\n\n---\n\n## 💬 Session Messages (5 messages)\n...",
  "tokens": {
    "system_prompt": 1234,
    "tools": 0,
    "messages": 567,
    "total": 1801,
    "context_window": 128000,
    "usage_pct": 1
  }
}
```

**Summary-only response** (when `?summary=true`)

```json
{
  "tokens": {
    "system_prompt": 1234,
    "tools": 0,
    "messages": 567,
    "total": 1801,
    "context_window": 128000,
    "usage_pct": 1
  }
}
```

---

## Skills

### `GET /api/skills`

List all skills (built-in and workspace), with availability info and pinned status.

**Response**

```json
{
  "skills": [
    {
      "name": "web_search",
      "description": "Search the web using DuckDuckGo",
      "source": "builtin",
      "path": "/path/to/skill.md",
      "available": true,
      "missing_requirements": "",
      "always": false,
      "pinned": true
    }
  ],
  "pinned_skills": ["web_search"],
  "max_pinned_skills": 5
}
```

| Field | Type | Description |
|---|---|---|
| `source` | string | `"builtin"` or `"workspace"` |
| `available` | boolean | Whether all requirements are met |
| `missing_requirements` | string | Description of missing env vars or tools |
| `always` | boolean | Whether the skill is always loaded regardless of pinning |
| `pinned` | boolean | Whether this skill is currently pinned |

---

### `POST /api/skills/pin`

Set the complete list of pinned skills.

**Request body**

```json
{ "pinned_skills": ["web_search", "code_runner"] }
```

**Response**

```json
{ "status": "updated", "pinned_skills": ["web_search", "code_runner"] }
```

**Error responses**

| Status | Body | Cause |
|---|---|---|
| 422 | `{ "error": "Cannot pin more than N skills" }` | Exceeds `max_pinned_skills` |
| 422 | `{ "error": "Unknown skills: ..." }` | One or more skill names not found |

---

### `DELETE /api/skills/{name}`

Delete a workspace skill by name. Built-in skills cannot be deleted.

**Path params**

| Param | Description |
|---|---|
| `name` | Skill name |

**Response**

```json
{ "status": "deleted", "name": "my-skill" }
```

| Status | Body | Cause |
|---|---|---|
| 403 | `{ "error": "Cannot delete built-in skills" }` | Attempted to delete a built-in skill |
| 404 | `{ "error": "Skill '...' not found" }` | Unknown skill |

---

### `POST /api/skills/import`

Import skills from a `.zip` file upload.

**Request body** — `multipart/form-data`

| Field | Type | Description |
|---|---|---|
| `file` | file | `.zip` archive containing skill files |
| `conflict` | string | `"overwrite"` (default), `"skip"`, or `"rename"` |
| `dry_run` | boolean | If `true`, simulate import without writing any files |

**Response**

```json
{
  "status": "ok",
  "dry_run": false,
  "imported": ["my-skill"],
  "imported_count": 1,
  "skipped": [],
  "errors": []
}
```

---

## Profiles

Profiles define custom agent identities (soul, avatar, description). The `default` profile always exists and cannot be deleted.

### `GET /api/profiles`

List all available profiles.

**Response**

```json
{
  "profiles": [
    {
      "id": "default",
      "label": "Default",
      "description": "The standard ShibaClaw agent",
      "avatar": null
    },
    {
      "id": "researcher",
      "label": "Researcher",
      "description": "Focused research assistant",
      "avatar": "🔬"
    }
  ]
}
```

---

### `GET /api/profiles/{profile_id}`

Get a specific profile, including its soul content.

**Response**

```json
{
  "id": "researcher",
  "label": "Researcher",
  "description": "Focused research assistant",
  "soul": "You are a meticulous research assistant...",
  "avatar": "🔬"
}
```

| Status | Body | Cause |
|---|---|---|
| 404 | `{ "error": "Profile not found" }` | Unknown profile ID |

---

### `POST /api/profiles`

Create a new custom profile.

**Request body**

```json
{
  "id": "researcher",
  "label": "Researcher",
  "description": "Focused research assistant",
  "soul": "You are a meticulous research assistant...",
  "avatar": "🔬"
}
```

| Field | Required | Constraints |
|---|---|---|
| `id` | ✅ | 2–50 alphanumeric chars, hyphens, underscores |
| `label` | ✅ | Non-empty string |
| `description` | ❌ | Optional string |
| `soul` | ❌ | Markdown text defining the agent's personality |
| `avatar` | ❌ | Emoji or short string |

**Response** — `201 Created`

```json
{
  "id": "researcher",
  "label": "Researcher",
  "description": "Focused research assistant",
  "soul": "...",
  "avatar": "🔬"
}
```

| Status | Body | Cause |
|---|---|---|
| 409 | `{ "error": "Profile already exists" }` | ID already in use |
| 422 | `{ "error": "id and label are required" }` | Missing required fields |
| 422 | `{ "error": "Invalid id: ..." }` | ID does not match naming rules |

---

### `PUT /api/profiles/{profile_id}`

Update an existing profile. All body fields are optional; only provided fields are changed.

**Request body**

```json
{
  "label": "Senior Researcher",
  "soul": "You are an expert...",
  "avatar": "🧪"
}
```

**Response** — the updated profile object.

| Status | Body | Cause |
|---|---|---|
| 404 | `{ "error": "Profile not found" }` | Unknown profile ID |

---

### `DELETE /api/profiles/{profile_id}`

Delete a custom profile. The `default` profile and built-in profiles cannot be deleted.

**Response**

```json
{ "status": "deleted" }
```

| Status | Body | Cause |
|---|---|---|
| 403 | `{ "error": "Cannot delete built-in or default profile" }` | Protected profile |

---

## Knowledge Base

The Knowledge Base API manages cross-session vector stores using FAISS and LangChain. Files uploaded to a collection are chunked, embedded using HuggingFace embeddings (`all-MiniLM-L6-v2`), and stored locally for semantic search.

### `GET /api/knowledge`

List all available knowledge base collections.

**Response**

```json
{
  "collections": [
    {
      "id": "docs-collection",
      "name": "Documentation",
      "description": "Project manuals and deployment guides",
      "files": ["deploy_guide.md", "README.md"]
    }
  ]
}
```

---

### `POST /api/knowledge`

Create a new knowledge base collection.

**Request body**

```json
{
  "id": "docs-collection",
  "name": "Documentation",
  "description": "Project manuals and deployment guides"
}
```

**Response**

```json
{
  "id": "docs-collection",
  "name": "Documentation",
  "description": "Project manuals and deployment guides",
  "files": []
}
```

| Status | Body | Cause |
|---|---|---|
| 422 | `{ "error": "id and name are required" }` | Missing required parameters |
| 400 | `{ "error": "Collection docs-collection already exists" }` | Collection ID conflict |

---

### `PATCH /api/knowledge/{collection_id}`

Update collection metadata (rename or change description).

**Path params**

| Param | Description |
|---|---|
| `collection_id` | Collection identifier |

**Request body** (all fields optional)

```json
{
  "name": "New Collection Name",
  "description": "New Description"
}
```

**Response**

```json
{
  "id": "docs-collection",
  "name": "New Collection Name",
  "description": "New Description",
  "files": ["deploy_guide.md", "README.md"]
}
```

---

### `DELETE /api/knowledge/{collection_id}`

Delete an existing knowledge base collection and its FAISS index.

**Path params**

| Param | Description |
|---|---|
| `collection_id` | Collection identifier |

**Response**

```json
{
  "status": "deleted"
}
```

---

### `POST /api/knowledge/{collection_id}/upload`

Upload a document (PDF, CSV, HTML, or plain text) to a collection. The file is copied, chunked, and embedded into the collection's local FAISS vector store.

**Path params**

| Param | Description |
|---|---|
| `collection_id` | Collection identifier |

**Request**

Multipart form-data with the file payload:
- Key: `file`
- Value: Binary file stream

**Response**

```json
{
  "status": "uploaded",
  "filename": "guide.pdf"
}
```

---

## Gateway

The gateway is a separate background process that handles LLM inference and long-running tasks.

### `GET /api/gateway-health`

Check gateway reachability. Tries WebSocket first, falls back to raw HTTP.

**Response**

```json
{
  "reachable": true,
  "status": "ok",
  "provider_ready": true
}
```

| Field | Type | Description |
|---|---|---|
| `reachable` | boolean | Whether the gateway is reachable |
| `reason` | string | Present when `reachable` is `false`: `"no_config"` or `"unreachable"` |

---

### `POST /api/gateway-restart`

Send a restart command to the gateway.

**Response**

```json
{ "status": "restarting" }
```

| Status | Body | Cause |
|---|---|---|
| 503 | `{ "error": "Gateway unreachable" }` | Cannot reach gateway |

---

## Automations

Scheduled and interval-based background jobs managed by the gateway engine.

### `GET /api/automation/status`

Retrieve global status for the automation engine.

**Response**

```json
{
  "reachable": true,
  "running": false,
  "jobs": 3,
  "enabled": 2,
  "scheduled": 2,
  "heartbeats": 1,
  "next_wake_at_ms": 1713501000000
}
```

---

### `GET /api/automation/jobs`

List all background automation jobs.

**Response**

```json
{
  "jobs": [
    {
      "id": "daily-summary",
      "description": "Summarize today's commits",
      "enabled": true,
      "payload": {
        "kind": "scheduled",
        "cron": "0 8 * * *",
        "timezone": "UTC"
      },
      "state": {
        "last_run_at_ms": 1713500000000,
        "next_run_at_ms": 1713586400000,
        "last_status": "ok",
        "error_message": null
      }
    }
  ]
}
```

---

### `POST /api/automation/jobs`

Create a new automation job.

---

### `GET /api/automation/jobs/{job_id}`

Get details for a specific job.

---

### `PUT /api/automation/jobs/{job_id}`

Update a specific job.

---

### `DELETE /api/automation/jobs/{job_id}`

Delete a specific job.

---

### `POST /api/automation/jobs/{job_id}/trigger`

Manually trigger a specific job immediately.

---

## Filesystem

All filesystem operations are sandboxed to the configured workspace directory.

### `POST /api/upload`

Upload one or more files into the workspace `uploads/` directory.

**Request body** — `multipart/form-data`

| Field | Type | Description |
|---|---|---|
| `file` | file (repeatable) | One or more files to upload |

**Response**

```json
{
  "status": "success",
  "files": [
    {
      "filename": "document.pdf",
      "url": "/api/file-get?path=/abs/path/to/uploads/document.pdf"
    }
  ]
}
```

| Status | Body | Cause |
|---|---|---|
| 400 | `{ "error": "No files uploaded" }` | No `file` field in form |

---

### `GET /api/file-get`

Serve a file from the workspace. Restricted to paths within the workspace; images are cached for 1 hour.

**Query params**

| Param | Required | Description |
|---|---|---|
| `path` | ✅ | Absolute path to the file |

**Response** — the raw file bytes with inferred `Content-Type`.

| Status | Body | Cause |
|---|---|---|
| 400 | `{ "error": "No path provided" }` | Missing `path` param |
| 403 | `{ "error": "Forbidden" }` | Path is outside the workspace |
| 404 | `{ "error": "File not found" }` | File does not exist |

---

### `POST /api/file-save`

Overwrite a workspace file with new UTF-8 text content.

**Request body**

```json
{
  "path": "/abs/path/to/workspace/file.md",
  "content": "# New content\n\nHello world!"
}
```

**Response**

```json
{ "status": "ok", "path": "/abs/path/to/workspace/file.md", "bytes": 42 }
```

| Status | Body | Cause |
|---|---|---|
| 400 | `{ "error": "path and content are required" }` | Missing fields |
| 403 | `{ "error": "Forbidden" }` | Path outside workspace |
| 404 | `{ "error": "File not found" }` | File does not exist |

---

### `GET /api/fs/explore`

List the contents of a workspace directory.

**Query params**

| Param | Required | Description |
|---|---|---|
| `path` | ✅ | Absolute path to the directory |

**Response**

```json
{
  "current_path": "/abs/path/to/workspace/notes",
  "parent_path": "/abs/path/to/workspace",
  "items": [
    {
      "name": "ideas.md",
      "path": "notes/ideas.md",
      "is_dir": false,
      "size": 1024,
      "mtime": 1713500000.0
    },
    {
      "name": "archive",
      "path": "notes/archive",
      "is_dir": true,
      "size": null,
      "mtime": 1713400000.0
    }
  ]
}
```

Items are sorted: directories first, then files alphabetically.

| Status | Body | Cause |
|---|---|---|
| 403 | `{ "error": "Forbidden" }` | Path outside workspace |
| 404 | `{ "error": "Directory not found" }` | Path does not exist or is not a directory |

---

## OAuth

Manage OAuth-based LLM provider credentials.

### `GET /api/oauth/providers`

List OAuth-capable providers and their current auth status.

**Response**

```json
{
  "providers": [
    {
      "name": "github_copilot",
      "label": "GitHub Copilot",
      "status": "configured",
      "message": "Cached credentials found"
    },
    {
      "name": "openai_codex",
      "label": "OpenAI Codex",
      "status": "not_configured",
      "message": ""
    }
  ]
}
```

| `status` value | Meaning |
|---|---|
| `configured` | Valid credentials found |
| `not_configured` | No credentials stored |
| `error` | An unexpected error occurred |

---

### `POST /api/oauth/login`

Start an OAuth login flow for a provider. Returns a job object for polling.

**Request body**

```json
{ "provider": "github_copilot" }
```

Supported values: `"github_copilot"`, `"openai_codex"`.

**Response** — varies by provider, typically:

```json
{
  "job_id": "a1b2c3",
  "status": "running",
  "verification_uri": "https://github.com/login/device",
  "user_code": "ABCD-1234"
}
```

---

### `GET /api/oauth/job/{job_id}`

Poll the status of a running OAuth login job.

**Response**

```json
{
  "job": {
    "provider": "github_copilot",
    "status": "done",
    "logs": ["🔑 Waiting for authorization...", "✅ Token acquired"]
  }
}
```

| `status` value | Meaning |
|---|---|
| `running` | Still in progress |
| `done` | Successfully completed |
| `error` | Login failed |

| Status | Body | Cause |
|---|---|---|
| 404 | `{ "error": "Job not found" }` | Unknown job ID |

---

### `POST /api/oauth/code`

Submit a device authorization code to complete the OAuth flow.

**Request body**

```json
{ "job_id": "a1b2c3", "code": "ABCD-1234" }
```

**Response**

```json
{ "ok": true }
```

| Status | Body | Cause |
|---|---|---|
| 400 | `{ "error": "Job does not accept code input" }` | Flow does not require manual code |
| 404 | `{ "error": "Job not found" }` | Unknown job ID |

---

### `GET /api/oauth/openrouter/callback`

Handle OpenRouter OAuth PKCE callback flow.

---

### `GET /api/oauth/openrouter/callback/{job_id}/{flow_token}`

Handle OpenRouter OAuth PKCE callback flow with job ID tracking.

---

## Onboarding

First-run wizard endpoints for configuring providers and workspace templates.

### `GET /api/onboard/providers`

Return provider list with detection status (env vars, oauth, configured keys).

**Response**

```json
{
  "providers": [
    {
      "name": "openai",
      "label": "OpenAI",
      "env_key": "OPENAI_API_KEY",
      "default_model": "gpt-6-luna",
      "is_local": false,
      "is_oauth": false,
      "status": "env_detected"
    }
  ],
  "current_provider": "openai",
  "current_model": "gpt-4o"
}
```

| `status` value | Meaning |
|---|---|
| `available` | Provider is listed but not configured |
| `env_detected` | API key found in environment variables |
| `oauth_ok` | OAuth credentials present |
| `configured` | API key stored in config file |

---

### `GET /api/onboard/templates`

Return which workspace template files are new vs would be overwritten.

**Response**

```json
{
  "new_files": ["IDENTITY.md", "BOOTSTRAP.md", "memory/MEMORY.md"],
  "existing_files": ["SKILLS.md"]
}
```

---

### `POST /api/onboard/submit`

Apply the onboarding wizard: saves config, syncs workspace templates, and resets the agent.

**Request body**

```json
{
  "provider": "openai",
  "model": "gpt-4o",
  "api_key": "sk-...",
  "overwrite_templates": ["IDENTITY.md"]
}
```

| Field | Required | Description |
|---|---|---|
| `provider` | ✅ | Provider name |
| `model` | ✅ | Model identifier |
| `api_key` | ❌ | API key (not needed for local/oauth providers) |
| `overwrite_templates` | ❌ | List of existing template filenames to overwrite |

**Response**

```json
{ "status": "ok" }
```

| Status | Body | Cause |
|---|---|---|
| 422 | `{ "error": "provider and model are required" }` | Missing required fields |

---

## System / Updates

### `GET /api/update/check`

Check the appropriate update source for the current installation method.

**Query params**

| Param | Default | Description |
|---|---|---|
| `force` | false | Bypass any cached check result |

**Response**

```json
{
  "install_method": "pip",
  "update_available": true,
  "current": "0.1.0",
  "latest": "0.2.0",
  "display_current": "0.1.0",
  "display_latest": "0.2.0",
  "action_kind": "automatic",
  "action_label": "Update now",
  "action_command": "pip install --upgrade shibaclaw",
  "action_url": "https://github.com/...",
  "release_url": "https://github.com/...",
  "download_url": null,
  "manifest_url": "https://github.com/.../update_manifest.json",
  "summary": "Version 0.2.0 is available on PyPI.",
  "notes": [],
  "notification": {
    "category": "update",
    "title": "ShibaClaw update available",
    "body": "Version 0.2.0 is available on PyPI.",
    "action_label": "Update now",
    "action_command": "pip install --upgrade shibaclaw",
    "action_url": "https://github.com/...",
    "text": "🆕 *ShibaClaw update available*\n0.1.0 → 0.2.0\nSuggested: pip install --upgrade shibaclaw"
  },
  "checked_at": 1710000000,
  "stale": false,
  "error": null
}
```

`install_method` is one of `pip`, `docker`, `exe`, or `source`. Even when `update_available` is `false`, manual-install methods can still return `action_*`, `summary`, and `notes` so the WebUI can render method-specific guidance. For `source`, official repository checkouts compare the local version against the latest GitHub release manifest version and return release-oriented guidance rather than inspecting `origin/main`.

---

### `GET /api/update/manifest`

Fetch the update manifest from a GitHub URL.

**Query params**

| Param | Required | Description |
|---|---|---|
| `url` | ✅ | HTTPS URL on `github.com` or `raw.githubusercontent.com` |

**Response**

```json
{
  "manifest": { "version": "0.2.0", "changes": [] },
  "personal_files": [
    {
      "path": "USER.md",
      "note": "Customized identity template"
    }
  ]
}
```

The `personal_files` list contains workspace files that will be backed up before applying a pip update.

| Status | Body | Cause |
|---|---|---|
| 400 | `{ "error": "Invalid manifest URL" }` | URL is not from an allowed GitHub host |

---

### `POST /api/update/apply`

Apply a ShibaClaw update using a normalized update payload. For `pip` installs this runs the upgrade, optionally backs up personal files from the manifest, and restarts the server. For `docker`, `exe`, and `source`, it returns manual-action guidance without mutating the local install. For `source`, the suggested manual action is release-oriented, for example `git fetch --tags && git checkout vX.Y.Z && pip install -e .`.

**Request body**

```json
{
  "update": {
    "install_method": "pip",
    "latest": "0.2.0",
    "action_kind": "automatic",
    "action_label": "Update now",
    "action_command": "pip install --upgrade shibaclaw"
  },
  "manifest": { "version": "0.2.0", "changes": [] }
}
```

Legacy manifest-only requests are still accepted for backward compatibility.

**Response**

```json
{
  "install_method": "pip",
  "version": "0.2.0",
  "requires_manual_action": false,
  "action_kind": "automatic",
  "action_label": "Update now",
  "action_command": "pip install --upgrade shibaclaw",
  "action_url": "https://github.com/...",
  "message": "Updated ShibaClaw to 0.2.0.",
  "backup": {
    "moved": [
      {
        "from": "C:/Users/example/.shibaclaw/workspace/USER.md",
        "to": "C:/Users/example/.shibaclaw/workspace/_old/2026-05-13_0.2.0/USER.md"
      }
    ],
    "skipped": []
  },
  "pip": { "ok": true, "output": "...", "command": "python -m pip install --upgrade shibaclaw==0.2.0" },
  "restarting": true
}
```

Manual methods return the same top-level structure with `requires_manual_action: true`, `pip: null`, and `restarting: false`.

---

### `POST /api/restart`

Restart the ShibaClaw WebUI server process immediately.

**Response**

```json
{ "status": "restarting" }
```

---

## Internal

These endpoints are used internally by other ShibaClaw components and are **not intended for external use**.

### `POST /api/internal/session-notify`

Receive a background notification from the gateway and broadcast it to connected WebUI clients.

**Request body**

```json
{
  "session_key": "abc123",
  "content": "Task completed.",
  "source": "background",
  "persist": true,
  "msg_type": "response",
  "metadata": {
    "category": "update",
    "title": "ShibaClaw update available",
    "action_command": "pip install --upgrade shibaclaw"
  }
}
```

**Response**

```json
{ "delivered": true, "matched_sessions": 1 }
```

---

## WebSocket

### `WS /ws`

The primary real-time channel for all agent interactions.

**Connection URL**

```
ws://127.0.0.1:3000/ws
```

**Authentication** — include the token as a query parameter when auth is enabled:

```
ws://127.0.0.1:3000/ws?token=<your-token>
```

### Client → Server messages

All messages are JSON objects with a `type` field.

#### Start a chat turn

```json
{
  "type": "message",
  "id": "msg_abc123",
  "content": "Hello, agent!",
  "attachments": []
}
```

#### Interrupt the agent

```json
{ "type": "stop" }
```

#### Keep-alive ping

```json
{ "type": "ping" }
```

#### Start a new session

```json
{
  "type": "new_session",
  "profile_id": "default"
}
```

#### Switch session

```json
{
  "type": "switch_session",
  "session_id": "webui:abc12345"
}
```

#### Transcribe audio

```json
{
  "type": "transcribe",
  "id": "req_123",
  "audio": "base64_encoded_audio_string..."
}
```

### Server → Client messages

All messages are JSON objects with a `type` field.

| `type` | Description |
|---|---|
| `pong` | Response to `ping` |
| `connected` | Client connected successfully: `{ "type": "connected", "session_id": "...", "profile_id": "..." }` |
| `session_reset` | A new session was started |
| `session_status` | Status update for session processing state |
| `thinking` | Agent is processing |
| `response_chunk` | Streaming text chunk: `{ "type": "response_chunk", "content": "..." }` |
| `tool` | Agent tool call or tool result: `{ "type": "tool", "content": "...", "tool_hint": true }` |
| `response` | Turn complete with final response and attachments |
| `error` | An error occurred: `{ "type": "error", "message": "..." }` |
| `notification` | Background notification delivered to the session |
| `system_event` | System-level event (e.g. progress updates) |

Background notifications may include `source` and `metadata` fields. Update notifications use `metadata.category = "update"` plus optional `title`, `body`, `action_command`, and `action_url` fields.

---

*Generated from source code — last updated with ShibaClaw v0.4.5*


### Delegated task events

`spawn` and `spawn_mea` publish `subagent_status` events. The `metadata` object
contains `task_id`, `session_key`, `parent_turn_id`, `revision`, `kind`, `label`,
`task`, `status`, `phase`, `started_at`, and optional `finished_at`, `steps`,
`current_tool`, `result`, `error`, and `verdict` fields. Times are Unix seconds.

The status is `running`, `succeeded`, `failed`, `cancelled`, `timed_out`, or
`incomplete`. MEA uses `executing` and `auditing` phases. Clients should reject
older revisions and retain terminal cards instead of removing them.

Authenticated browser sockets can send `subagent_sync` to receive a
`subagent_snapshot` containing the current session's `tasks` and `snapshot_at`.
Switching sessions also sends a snapshot. `subagent_cancel` accepts a `task_id`;
the server uses the socket's subscribed session, never a caller-supplied session.
It responds with `subagent_cancel_ack` and an updated snapshot.

History retains up to 100 completed runs per session, plus active runs. Results
are limited to 16,000 characters, errors to 8,000, and tool steps to 60 names
(without tool arguments or observations). Private task content stays in memory.
After a gateway restart, previously running tasks become `incomplete`; they are
not automatically re-executed. Persistent privacy toggles use a content-free
marker to prevent an offline gateway from writing task content again.
