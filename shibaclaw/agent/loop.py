"""Agent loop: the core engine where the Shiba hunts for answers."""

from __future__ import annotations

import asyncio
import copy
import json
import os
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, cast

from loguru import logger

from shibaclaw.agent.mcp_manager import MCPManager
from shibaclaw.agent.checkpoint_manager import CheckpointManager
from shibaclaw.agent.context_overflow_guard import ContextOverflowError, ContextOverflowGuard
from shibaclaw.agent.cost_circuit_breaker import CostCircuitBreaker
from shibaclaw.agent.hard_step_cap import HardStepCap
from shibaclaw.agent.semantic_tool_circuit_breaker import SemanticToolCircuitBreaker
from shibaclaw.agent.sre_monitor import SREMonitor
from shibaclaw.agent.stuck_detector import StuckDetector
from shibaclaw.agent.context import ScentBuilder
from shibaclaw.agent.memory import PackMemory, ScentKeeper
from shibaclaw.agent.skills import BUILTIN_SKILLS_DIR
from shibaclaw.agent.subagent import SubagentManager
from shibaclaw.agent.tools.preflight import ToolPreflightGuard
from shibaclaw.agent.turn_journal import REFUSAL, JournalError, TurnJournal
from shibaclaw.agent.tools.automation import AutomationTool
from shibaclaw.agent.tools.filesystem import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool
from shibaclaw.agent.tools.interactive import (
    AskUserTool,
    RequestCredentialTool,
    SessionSearchTool,
    UpdateProgressTool,
)
from shibaclaw.agent.tools.memory_search import MemorySearchTool
from shibaclaw.agent.tools.memory_ops import MemoryForgetTool, ProposeSkillTool
from shibaclaw.agent.tools.message import MessageTool
from shibaclaw.agent.tools.registry import SkillVault
from shibaclaw.agent.tools.shell import ExecTool
from shibaclaw.agent.tools.spawn import SpawnMeaTool, SpawnTool
from shibaclaw.agent.tools.web import WebFetchTool, WebSearchTool
from shibaclaw.agent.tools.knowledge import KnowledgeSearchTool
from shibaclaw.agent.interactive import normalize_permission_mode
from shibaclaw.brain.manager import PackManager, Session
from shibaclaw.bus.events import InboundMessage, OutboundMessage
from shibaclaw.bus.queue import MessageBus
from shibaclaw.evolve.gate import SESSION_KEY as EVOLVE_SESSION_KEY
from shibaclaw.evolve.switch import handle as evolve_handle
from shibaclaw.evolve.switch import is_owner_surface, owner_chat
from shibaclaw.integrations.telegram_labels import telegram_owner_ids
from shibaclaw.config.paths import get_media_dir
from shibaclaw.helpers.system import get_os_type
from shibaclaw.thinkers.base import Thinker


_MEDIA_RE = re.compile(r'\{\s*"media"\s*:\s*\[\s*"[^"]*"(?:\s*,\s*"[^"]*")*\s*\]\s*\}')


def _telegram_allow_from_ids(channels_config: Any | None) -> set[str]:
    """Owner Telegram ids from channels.telegram.allowFrom (``*`` ignored)."""
    if channels_config is None:
        return set()
    extra = getattr(channels_config, "model_extra", None) or {}
    tg = extra.get("telegram") if isinstance(extra, dict) else None
    if tg is None:
        tg = getattr(channels_config, "telegram", None)
    if tg is None:
        return set()
    if hasattr(tg, "model_dump"):
        data = tg.model_dump(by_alias=True)
    elif isinstance(tg, dict):
        data = tg
    else:
        return set()
    raw = data.get("allowFrom") or data.get("allow_from") or []
    if not isinstance(raw, list):
        return set()
    return {str(x) for x in raw if x is not None and str(x).strip() and str(x) != "*"}


if TYPE_CHECKING:
    from shibaclaw.config.schema import ExecToolConfig, WebSearchConfig


class ShibaBrain:
    """The core agent loop."""

    _TOOL_RESULT_MAX_CHARS = 16_000
    _TOOL_RESULT_LOOP_MAX_CHARS = 8_000

    def __init__(
        self,
        bus: MessageBus,
        provider: Thinker | None,
        workspace: Path,
        config: Any | None = None,
        model: str | None = None,
        max_iterations: int = 10,
        context_window_tokens: int = 4000,
        web_search_config: WebSearchConfig | None = None,
        web_proxy: str | None = None,
        exec_config: ExecToolConfig | None = None,
        automation_service: Any | None = None,
        restrict_to_workspace: bool = True,
        session_manager: PackManager | None = None,
        mcp_servers: dict[str, Any] | None = None,
        channels_config: Any | None = None,
        learning_enabled: bool = True,
        learning_interval: int = 10,
        memory_max_prompt_tokens: int = 2000,
        memory_compact_threshold_tokens: int = 1600,
        consolidation_model: str | None = None,
        session_router: Any | None = None,
    ):
        self.bus = bus
        self.channels_config = channels_config
        self.provider = provider
        self.workspace = workspace
        self.config = config
        self.model = model or (provider.get_default_model() if provider else "unknown")
        self.max_iterations = max_iterations
        self.context_window_tokens = context_window_tokens
        self.web_search_config = web_search_config or WebSearchConfig()
        self.web_proxy = web_proxy
        self.exec_config = exec_config or ExecToolConfig()
        self.automation_service = automation_service
        self.restrict_to_workspace = restrict_to_workspace
        self.session_router = session_router
        self.tool_timeout = (
            config.agents.defaults.tool_timeout
            if config
            else int(os.getenv("SHIBACLAW_TOOL_TIMEOUT", "660"))
        )
        self.loop_wall_timeout = (
            config.agents.defaults.loop_wall_timeout
            if config
            else int(os.getenv("SHIBACLAW_LOOP_WALL_TIMEOUT", "600"))
        )
        subagent_timeout = (
            config.agents.defaults.subagent_timeout
            if config
            else int(os.getenv("SHIBACLAW_SUBAGENT_TIMEOUT", "600"))
        )

        self.context = ScentBuilder(workspace)
        self.sessions = session_manager or PackManager(workspace)
        self.tools = SkillVault()
        self.turn_journal = TurnJournal(workspace / "runtime" / "turns")
        self._ephemeral_journal = TurnJournal(None)
        self.subagents = SubagentManager(
            provider=provider,
            workspace=workspace,
            bus=bus,
            model=self.model,
            web_search_config=self.web_search_config,
            web_proxy=web_proxy,
            exec_config=self.exec_config,
            restrict_to_workspace=restrict_to_workspace,
            timeout=subagent_timeout,
            agent_runner=self,
            verification_config=config.tools.verification if config else None,
        )

        self._running = False
        self.mcp = MCPManager(self.tools)
        if mcp_servers:
            self.mcp.reconfigure(mcp_servers)

        self._active_tasks: dict[str, list[asyncio.Task]] = {}  # session_key -> tasks
        self._background_tasks: set[asyncio.Task] = set()
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._provider_cache: dict[str, Thinker] = {}
        self._steering_queues: dict[str, list[dict]] = {}
        self.memory_consolidator = PackMemory(
            workspace=workspace,
            provider=cast(Thinker, provider),
            model=self.model,
            sessions=self.sessions,
            context_window_tokens=context_window_tokens,
            build_messages=self.context.build_messages,
            get_tool_definitions=self.tools.get_definitions,
            learning_enabled=learning_enabled,
            learning_interval=learning_interval,
            memory_max_prompt_tokens=memory_max_prompt_tokens,
            memory_compact_threshold_tokens=memory_compact_threshold_tokens,
            consolidation_model=consolidation_model,
        )
        self.memory = ScentKeeper(workspace)
        self._available_channels = self._extract_enabled_channels()
        self._register_default_tools()
        logger.debug("Agent initialized for workspace: {}", workspace)

    def _extract_enabled_channels(self) -> list[str]:
        """Return names of enabled channels from channels_config."""
        if not self.channels_config:
            return []
        names: list[str] = []
        extras = getattr(self.channels_config, "__pydantic_extra__", None) or {}
        for name, section in extras.items():
            enabled = (
                section.get("enabled", False)
                if isinstance(section, dict)
                else getattr(section, "enabled", False)
            )
            if enabled:
                names.append(name)
        return names

    def _history_max_age_hours(self, channel: str) -> float | None:
        """Return Telegram's configured prompt-history window."""
        if channel != "telegram":
            return None
        telegram = getattr(self.channels_config, "telegram", None)
        if telegram is None:
            extras = getattr(self.channels_config, "model_extra", None) or {}
            telegram = extras.get("telegram") if isinstance(extras, dict) else None
        if isinstance(telegram, dict):
            value = telegram.get("historyMaxAgeHours", telegram.get("history_max_age_hours", 24))
        else:
            value = getattr(telegram, "history_max_age_hours", 24)
        try:
            return None if float(value) <= 0 else float(value)
        except (TypeError, ValueError):
            return 24.0

    async def reconfigure(self, new_cfg: Any, new_provider: Any) -> None:
        """Hot-reload agent configuration without restarting the gateway process.

        Updates provider, model, and all tool/config references in-place.
        MCP connections are torn down first, then tools are re-registered, and
        MCP reconnection is awaited synchronously so the agent never has a
        window where MCP tools are missing.
        """
        self.provider = new_provider
        self.config = new_cfg
        self.model = new_cfg.agents.defaults.model or (
            new_provider.get_default_model() if new_provider else self.model
        )
        self.max_iterations = new_cfg.agents.defaults.max_tool_iterations
        self.context_window_tokens = new_cfg.agents.defaults.context_window_tokens
        self.restrict_to_workspace = new_cfg.tools.restrict_to_workspace
        self.web_proxy = new_cfg.tools.web.proxy
        self.web_search_config = new_cfg.tools.web.search
        self.exec_config = new_cfg.tools.exec
        self.tool_timeout = new_cfg.agents.defaults.tool_timeout
        self.loop_wall_timeout = new_cfg.agents.defaults.loop_wall_timeout
        self.channels_config = new_cfg.channels
        self._available_channels = self._extract_enabled_channels()
        self._provider_cache.clear()

        # MCP: reconfigure incrementally
        new_mcp = new_cfg.tools.mcp_servers or {}
        mcp_changed = self.mcp.reconfigure(new_mcp)

        # Re-register default tools (always needed for exec/web/restrict changes)
        self.tools = SkillVault()
        self.mcp.tools = self.tools
        self._register_default_tools()

        # MCP: reconnect incrementally so tools are updated immediately
        if mcp_changed and new_mcp:
            try:
                await self.mcp.connect()
            except Exception as exc:
                logger.error("MCP reconnection after reconfigure failed: {}", exc)

        # Update memory consolidator provider/model
        self.memory_consolidator.provider = new_provider
        self.memory_consolidator.model = self.model
        self.memory_consolidator.learning_enabled = new_cfg.agents.defaults.learning_enabled
        self.memory_consolidator.learning_interval = new_cfg.agents.defaults.learning_interval

        # Update subagent manager
        self.subagents.reconfigure(new_cfg, new_provider)

        logger.info("ShibaBrain reconfigured (model={})", self.model)

    @staticmethod
    def _mcp_configs_differ(a: dict, b: dict) -> bool:
        """Compare two MCP server config dicts via JSON serialization, connection-affecting fields only."""

        def _serialize(servers: dict) -> dict:
            if not servers:
                return {}
            result = {}
            for k, v in servers.items():
                if hasattr(v, "model_dump"):
                    v_dict = v.model_dump(mode="json")
                elif isinstance(v, dict):
                    v_dict = v
                else:
                    v_dict = {}
                # Only include connection affecting fields to avoid unnecessary disconnects/reconnects
                result[k] = {
                    field: v_dict.get(field)
                    for field in ("type", "command", "args", "env", "url", "headers", "oauth")
                }
            return result

        return _serialize(a) != _serialize(b)

    def _resolve_provider_for_model(self, model: str | None) -> Thinker | None:
        """Return the provider instance that should serve the requested model."""
        requested_model = model or self.model
        from shibaclaw.helpers.model_ids import split_model_id

        explicit_provider, _ = split_model_id(requested_model)
        strict_endpoint = bool(explicit_provider and explicit_provider.startswith("endpoint_"))
        fallback = None if strict_endpoint else self.provider
        if not self.config:
            return fallback

        if explicit_provider:
            configured = (
                self.config.provider_endpoints.get(explicit_provider)
                if strict_endpoint else getattr(self.config.providers, explicit_provider, None)
            )
            if (strict_endpoint and not configured) or (configured and not configured.enabled):
                return None

        if requested_model == self.model:
            return self.provider

        try:
            temp_cfg = self.config.model_copy(deep=True)
            temp_cfg.agents.defaults.provider = "auto"
            requested_provider_name = temp_cfg.get_provider_name(requested_model)
        except Exception:
            return fallback

        if not requested_provider_name:
            return fallback

        cached_provider = self._provider_cache.get(requested_provider_name)
        if cached_provider:
            return cached_provider

        try:
            from shibaclaw.cli.base import _make_provider

            temp_cfg = self.config.model_copy(deep=True)
            temp_cfg.agents.defaults.provider = "auto"
            temp_cfg.agents.defaults.model = requested_model
            resolved_provider = _make_provider(temp_cfg, exit_on_error=False)
        except Exception as exc:
            logger.error(
                "Failed to build provider {} for model {}: {}",
                requested_provider_name,
                requested_model,
                exc,
            )
            return fallback

        if resolved_provider:
            self._provider_cache[requested_provider_name] = resolved_provider
            return resolved_provider
        return fallback


    def _filter_tools_for_profile(
        self, tool_defs: list[dict], profile_id: str | None
    ) -> list[dict]:
        """Apply profile enabled_tools allowlist and/or disabled_tools denylist.

        Precedence: enabled_tools (if set) wins as allowlist.
        disabled_tools "*" means deny-all unless enabled_tools is set.
        """
        try:
            from shibaclaw.agent.profiles import ProfileManager

            pm = ProfileManager(self.workspace)
            enabled = pm.get_enabled_tools(profile_id)
            disabled = pm.get_disabled_tools(profile_id)
        except Exception:
            return tool_defs

        out = tool_defs
        if enabled is not None:
            allow = set(enabled)
            if "*" not in allow:
                filtered: list[dict] = []
                for d in out:
                    name = (d.get("function") or {}).get("name") or d.get("name") or ""
                    if name in allow:
                        filtered.append(d)
                out = filtered
        elif disabled:
            if "*" in disabled:
                return []
            blocked = set(disabled)
            filtered = []
            for d in out:
                name = (d.get("function") or {}).get("name") or d.get("name") or ""
                if name not in blocked:
                    filtered.append(d)
            out = filtered
        return out

    def _tool_disabled_for_profile(self, tool_name: str, profile_id: str | None) -> bool:
        try:
            from shibaclaw.agent.profiles import ProfileManager

            pm = ProfileManager(self.workspace)
            enabled = pm.get_enabled_tools(profile_id)
            disabled = pm.get_disabled_tools(profile_id)
        except Exception:
            return profile_id is not None
        if enabled is not None:
            if "*" in enabled:
                return False
            return tool_name not in set(enabled)
        if not disabled:
            return False
        if "*" in disabled:
            return True
        return tool_name in disabled

    def _register_default_tools(self) -> None:
        """Register the default set of tools."""
        allowed_dir = self.workspace if self.restrict_to_workspace else None
        extra_read = [BUILTIN_SKILLS_DIR] if allowed_dir else None
        if allowed_dir:
            extra_read = [*(extra_read or []), get_media_dir()]
        self.tools.register(
            ReadFileTool(
                workspace=self.workspace, allowed_dir=allowed_dir, extra_allowed_dirs=extra_read
            )
        )
        for cls in (WriteFileTool, EditFileTool, ListDirTool):
            self.tools.register(cls(workspace=self.workspace, allowed_dir=allowed_dir))
        if self.exec_config.enable:
            _os = get_os_type()
            logger.debug("ExecTool initialised for OS: {}", _os)
            self.tools.register(
                ExecTool(
                    working_dir=str(self.workspace),
                    timeout=self.exec_config.timeout,
                    restrict_to_workspace=self.restrict_to_workspace,
                    path_append=self.exec_config.path_append,
                    install_audit=self.exec_config.install_audit,
                    install_audit_timeout=self.exec_config.install_audit_timeout,
                    install_audit_block_severity=self.exec_config.install_audit_block_severity,
                )
            )
        self.tools.register(WebSearchTool(config=self.web_search_config, proxy=self.web_proxy))
        from shibaclaw.agent.knowledge_manager import is_rag_available

        if is_rag_available():
            self.tools.register(KnowledgeSearchTool(workspace=self.workspace))
        self.tools.register(WebFetchTool(proxy=self.web_proxy))
        self.tools.register(MemorySearchTool(workspace=self.workspace))
        self.tools.register(MemoryForgetTool(workspace=self.workspace))
        self.tools.register(ProposeSkillTool(workspace=self.workspace))
        self.tools.register(
            MessageTool(
                send_callback=self.bus.publish_outbound,
                workspace=self.workspace,
                router=self.session_router,
            )
        )
        from shibaclaw.agent.tools.agent_send import AgentSendTool

        self.tools.register(
            AgentSendTool(
                sessions=self.sessions,
                bus=self.bus,
                workspace=self.workspace,
                owner_ids=_telegram_allow_from_ids(self.channels_config),
            )
        )
        self.tools.register(SpawnTool(manager=self.subagents))
        self.tools.register(SpawnMeaTool(manager=self.subagents))
        if self.automation_service:
            self.tools.register(AutomationTool(self.automation_service))

        self.tools.register(AskUserTool(send_callback=self.bus.publish_outbound))
        self.tools.register(RequestCredentialTool())
        self.tools.register(UpdateProgressTool())
        self.tools.register(SessionSearchTool(sessions=self.sessions))

        # Telegram Chat Automation secretary archive (owner-only via allowFrom).
        try:
            from shibaclaw.agent.tools.secretary import BusinessSearchTool, BusinessSendTool

            owner_ids = _telegram_allow_from_ids(self.channels_config)
            self.tools.register(
                BusinessSearchTool(sessions=self.sessions, owner_ids=owner_ids)
            )
            self.tools.register(
                BusinessSendTool(
                    sessions=self.sessions,
                    send_callback=self.bus.publish_outbound,
                    owner_ids=owner_ids,
                )
            )
        except Exception as e:
            logger.error("Failed to register secretary tools: {}", e)

        self.mcp.restore_active_tools()

    def _apply_permission_mode(self, session: Session | None):
        """Bind per-turn FS/exec permission mode via contextvars; return (mode, tokens)."""
        from shibaclaw.agent.sandbox_ctx import bind_permission_mode

        meta = session.metadata if session else {}
        mode = normalize_permission_mode(
            meta.get("permission_mode"),
            restrict_to_workspace=self.restrict_to_workspace,
        )
        tokens = bind_permission_mode(mode, self.workspace)
        return mode, tokens

    def inject_steering_message(
        self,
        session_key: str,
        content: str,
        media: list[str] | None = None,
        attachments: list[dict] | None = None,
    ) -> bool:
        target_key = session_key
        session_router = getattr(self, "session_router", None)
        if target_key not in self._steering_queues and session_router:
            if resolved := session_router.resolve(session_key):
                target_key = resolved

        if target_key in self._steering_queues:
            self._steering_queues[target_key].append(
                {
                    "role": "user",
                    "content": content,
                    "media": media,
                    "attachments": attachments,
                    "timestamp": datetime.now().isoformat(),
                }
            )
            return True
        return False

    # Default-deny for non-allowlisted Telegram (openGroups / Chat Automation peers).
    # Only these tools are exposed; memory/knowledge/FS/exec/MCP/plugins stay owner-side.
    _NON_ALLOWLISTED_ALLOWED_TOOLS = frozenset(
        {
            "web_search",
            "web_fetch",
        }
    )

    def _is_allowlisted_turn(
        self, metadata: dict | None, channel: str | None = None
    ) -> bool:
        """WebUI/CLI/system and allowlisted Telegram senders keep full tools.

        Telegram is fail-closed: missing ``is_allowlisted`` → restricted tools.
        Other channels keep legacy fail-open when the flag is absent.
        """
        ch = str(channel or (metadata or {}).get("channel") or "").lower()
        if ch in {"webui", "cli", "system", "automation"}:
            return True
        flag = (metadata or {}).get("is_allowlisted")
        if ch == "telegram":
            return flag is True
        if flag is False:
            return False
        return True

    def _non_allowlisted_tool_allowed(self, tool_name: str) -> bool:
        return tool_name in self._NON_ALLOWLISTED_ALLOWED_TOOLS

    def _filter_tools_for_allowlist(
        self,
        tool_defs: list[dict],
        metadata: dict | None,
        channel: str | None = None,
    ) -> list[dict]:
        """Allow-list only for non-allowlisted Telegram turns (default-deny).

        Also strips ``session_search`` outside WebUI/CLI/system — global
        transcript search must not run on chat channels (cross-session leak).
        """
        ch = str(channel or (metadata or {}).get("channel") or "").lower()
        out: list[dict] = []
        allowlisted = self._is_allowlisted_turn(metadata, channel)
        for d in tool_defs:
            name = (d.get("function") or {}).get("name") or d.get("name") or ""
            if name == "session_search" and ch not in {"webui", "cli", "system"}:
                continue
            if allowlisted or self._non_allowlisted_tool_allowed(name):
                out.append(d)
        return out

    def _tool_blocked_for_non_allowlisted(
        self,
        tool_name: str,
        metadata: dict | None,
        channel: str | None = None,
    ) -> bool:
        ch = str(channel or (metadata or {}).get("channel") or "").lower()
        if tool_name == "session_search" and ch not in {"webui", "cli", "system"}:
            return True
        if self._is_allowlisted_turn(metadata, channel):
            return False
        return not self._non_allowlisted_tool_allowed(tool_name)

    def _set_tool_context(
        self,
        channel: str,
        chat_id: str,
        message_id: str | None,
        session_key: str | None = None,
        model: str | None = None,
        provider: Any | None = None,
        metadata: dict | None = None,
        parent_messages: list[dict[str, Any]] | None = None,
        profile_id: str | None = None,
    ) -> None:
        """Update tool context for the current message and session."""
        for name in ("message", "spawn", "spawn_mea", "automation", "think"):
            if tool := self.tools.get(name):
                if hasattr(tool, "set_context"):
                    if name == "message":
                        tool.set_context(channel, chat_id, message_id)
                    elif name in {"spawn", "spawn_mea"}:
                        kwargs = {
                            "model": model,
                            "provider": provider,
                            "parent_messages": parent_messages,
                        }
                        kwargs["ephemeral"] = self._checkpoint_forbidden(session_key, metadata)
                        definitions = self._filter_tools_for_profile(self.tools.get_definitions(), profile_id)
                        definitions = self._filter_tools_for_allowlist(definitions, metadata, channel)
                        kwargs["allowed_tools"] = frozenset(
                            (d.get("function") or {}).get("name") or d.get("name") or ""
                            for d in definitions
                        )
                        journal = self._journal_for(session_key)
                        kwargs["parent_turn_id"] = str(journal.scope(session_key)) if session_key else None
                        tool.set_context(
                            channel, chat_id, session_key, **kwargs
                        )
                    else:
                        tool.set_context(channel, chat_id, session_key)
        for name in (
            "ask_user",
            "request_credential",
            "update_progress",
            "session_search",
        ):
            if tool := self.tools.get(name):
                if hasattr(tool, "set_context"):
                    tool.set_context(
                        channel,
                        chat_id,
                        session_key,
                        metadata=metadata or {},
                    )
        # Secretary tools need turn metadata for owner ACL.
        for name in ("business_search", "business_send"):
            if tool := self.tools.get(name):
                if hasattr(tool, "set_context"):
                    tool.set_context(channel, chat_id, metadata=metadata or {})
        if tool := self.tools.get("agent_send"):
            if hasattr(tool, "set_context"):
                tool.set_context(
                    channel,
                    chat_id,
                    session_key,
                    metadata=metadata or {},
                    profile_id=profile_id,
                    ephemeral=self._checkpoint_forbidden(session_key, metadata),
                )

    @staticmethod
    def _strip_think(text: str | None) -> str | None:
        """Remove <think>…</think> blocks that some models embed in content."""
        if not text:
            return None
        return re.sub(r"<think>[\s\S]*?</think>", "", text).strip() or None

    @staticmethod
    def _tool_hint(tool_calls: list) -> str:
        """Format tool calls as concise hint, e.g. 'web_search("query")'."""

        def _mask_sensitive(val: str) -> str:
            val = re.sub(r'(?i)(bearer\s+)[A-Za-z0-9\-\._~+/]{15,}', r'\1***', val)
            val = re.sub(r'(?i)(api[_-]?key["\']?\s*[:=]\s*["\']?)[A-Za-z0-9\-\._~+/]{15,}', r'\1***', val)
            val = re.sub(r'(?i)(token["\']?\s*[:=]\s*["\']?)[A-Za-z0-9\-\._~+/]{15,}', r'\1***', val)
            val = re.sub(r'(?i)([?&](?:token|key|api[_-]?key|access[_-]?token)=)[A-Za-z0-9\-\._~+/]{10,}', r'\1***', val)
            if len(val) > 100:
                val = val[:47] + "..."
            return val

        def _fmt(tc):
            args = (tc.arguments[0] if isinstance(tc.arguments, list) else tc.arguments) or {}
            val = next(iter(args.values()), None) if isinstance(args, dict) else None
            if not isinstance(val, str):
                return tc.name
            val = _mask_sensitive(val)
            return f'{tc.name}("{val}")'

        return ", ".join(_fmt(tc) for tc in tool_calls)

    @staticmethod
    def _resolve_model(
        profile_id: str | None,
        session_metadata: dict | None,
        workspace: str | Path,
    ) -> str | None:
        """Session metadata model wins over profile manifest."""
        meta = session_metadata or {}
        raw = meta.get("model")
        if raw is not None:
            text = str(raw).strip()
            if text:
                return text
        try:
            from shibaclaw.agent.profiles import ProfileManager

            return ProfileManager(workspace).get_model(profile_id)
        except Exception:
            return None

    @staticmethod
    def _resolve_temperature(
        profile_id: str | None,
        session_metadata: dict | None,
        workspace: str | Path,
    ) -> float | None:
        """Session metadata temperature wins over profile manifest."""
        meta = session_metadata or {}
        raw = meta.get("temperature")
        if raw is not None:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
        try:
            from shibaclaw.agent.profiles import ProfileManager

            return ProfileManager(workspace).get_temperature(profile_id)
        except Exception:
            return None

    async def _run_agent_loop(
        self,
        initial_messages: list[dict],
        on_progress: Callable[..., Awaitable[None]] | None = None,
        on_response_token: Callable[[str], Awaitable[None]] | None = None,
        *,
        channel: str = "cli",
        chat_id: str = "direct",
        skill_names: list[str] | None = None,
        profile_id: str | None = None,
        model: str | None = None,
        session_key: str | None = None,
        metadata: dict | None = None,
        temperature: float | None = None,
    ) -> tuple[str | None, list[str], list[dict]]:
        """Run the agent iteration loop.

        The system prompt (``messages[0]``) is built once per turn and reused
        for every LLM call in that turn, so replayed signed thinking keeps the
        same conversation prefix.
        """
        from shibaclaw.agent.sandbox_ctx import reset_permission_mode

        perm_tokens = None
        if session_key:
            try:
                session = self.sessions.get_or_create(session_key)
                _, perm_tokens = self._apply_permission_mode(session)
            except Exception as e:
                logger.debug("permission mode bind skipped: {}", e)
        try:
            return await self._run_agent_loop_inner(
                initial_messages,
                on_progress,
                on_response_token,
                channel=channel,
                chat_id=chat_id,
                skill_names=skill_names,
                profile_id=profile_id,
                model=model,
                session_key=session_key,
                metadata=metadata,
                temperature=temperature,
            )
        finally:
            reset_permission_mode(perm_tokens)
            if session_key:
                journal = self._journal_for(session_key)
                if journal is not None:
                    try:
                        journal.clear_stop(session_key)
                    except JournalError as exc:
                        logger.error("turn journal: {}", exc)

    def _checkpoint_forbidden(self, session_key: str | None, metadata: dict | None) -> bool:
        """Incognito and ephemeral sessions must not be written to checkpoint files."""
        meta = metadata or {}
        if meta.get("incognito") or meta.get("ephemeral"):
            return True
        if not session_key or not getattr(self, "sessions", None):
            return False
        try:
            sess = self.sessions.get_or_create(session_key)
        except Exception:
            return False
        smeta = getattr(sess, "metadata", None) or {}
        return bool(smeta.get("incognito") or smeta.get("ephemeral"))

    async def _run_agent_loop_inner(
        self,
        initial_messages: list[dict],
        on_progress: Callable[..., Awaitable[None]] | None = None,
        on_response_token: Callable[[str], Awaitable[None]] | None = None,
        *,
        channel: str = "cli",
        chat_id: str = "direct",
        skill_names: list[str] | None = None,
        profile_id: str | None = None,
        model: str | None = None,
        session_key: str | None = None,
        metadata: dict | None = None,
        temperature: float | None = None,
    ) -> tuple[str | None, list[str], list[dict]]:
        checkpoint_mgr = CheckpointManager(self.context.workspace)
        private = self._checkpoint_forbidden(session_key, metadata)
        if private and session_key:
            checkpoint_mgr.delete_checkpoint(session_key)
        checkpoint = None if private or not session_key else checkpoint_mgr.load_checkpoint(session_key)
        if checkpoint and checkpoint[0][0].get("role") != "system":
            checkpoint = None
        if checkpoint:
            messages, _saved_iteration, _checkpoint_meta = checkpoint
            fresh = next((item for item in reversed(initial_messages) if item.get("role") == "user"), None)
            if fresh and (
                not messages
                or messages[-1].get("role") != "user"
                or messages[-1].get("content") != fresh.get("content")
            ):
                messages.append(fresh)
            iteration = 0
            logger.info("Resuming session {} with a fresh iteration budget", session_key)
        else:
            messages = initial_messages
            iteration = 0
        final_content = None
        tools_used: list[str] = []
        loop_start = time.monotonic()
        hard_step_cap = HardStepCap(self.context.workspace)
        cost_circuit_breaker = CostCircuitBreaker(self.context.workspace)
        context_overflow_guard = ContextOverflowGuard(
            self.context.workspace, self.context_window_tokens
        )
        stuck_detector = StuckDetector()
        sre_monitor = SREMonitor()
        semantic_breaker = SemanticToolCircuitBreaker(self.context.workspace)
        tool_call_history: list[tuple[str, str]] = []
        executed_tool_calls: set[tuple[str, str]] = set()
        keep_checkpoint = False

        self.context.regenerate_nonce()
        static_prompt = self.context.build_static_prompt(
            skill_names,
            memory_max_prompt_tokens=self.memory_consolidator.memory_max_prompt_tokens,
            profile_id=profile_id,
        )
        active_model = model or self.model
        try:
            from shibaclaw.agent.profiles import ProfileManager

            profiles = ProfileManager(self.workspace)
            if profiles.get_allowed_models(profile_id) == [] or not profiles.model_allowed(profile_id, active_model):
                return f"Model `{active_model}` is not allowed for this profile.", tools_used, messages
        except Exception as exc:
            logger.warning("effective model allowlist check failed closed: {}", exc)
            return "Could not validate profile model allowlist.", tools_used, messages
        active_provider = self._resolve_provider_for_model(active_model)

        # Update context again just in case the provider needed to be resolved
        # and wasn't available when _set_tool_context was initially called
        self._set_tool_context(
            channel,
            chat_id,
            metadata.get("message_id") if metadata else None,
            session_key,
            model=active_model,
            provider=active_provider,
            metadata=metadata,
            parent_messages=messages,
            profile_id=profile_id,
        )

        if not active_provider:
            return "No provider is configured for the selected model.", tools_used, messages

        # Tool definitions don't change mid-loop; compute once.
        tool_defs = self._filter_tools_for_profile(
            self.tools.get_definitions(), profile_id
        )
        tool_defs = self._filter_tools_for_allowlist(tool_defs, metadata, channel)
        from shibaclaw.agent.tools.agent_send import hide_agent_send

        tool_defs = hide_agent_send(tool_defs, session_key)

        if session_key:
            self._steering_queues.setdefault(session_key, [])

        active_kbs = None
        try:
            from shibaclaw.agent.knowledge_manager import KnowledgeManager, is_rag_available
            import asyncio

            if is_rag_available():
                km = KnowledgeManager(self.context.workspace)
                all_collections = await asyncio.to_thread(km.list_collections)

            session_kb_ids = []
            kb_session_key = session_key or chat_id
            if kb_session_key and self.sessions:
                sess = await asyncio.to_thread(self.sessions.get_or_create, kb_session_key)
                session_kb_ids = sess.metadata.get("knowledge_bases", [])
                try:
                    from shibaclaw.agent.profiles import ProfileManager

                    pid = sess.metadata.get("profile_id") or profile_id
                    if ProfileManager(self.context.workspace).sync_session_knowledge_bases(
                        sess.metadata, pid, None
                    ):
                        await self.sessions.asave(sess)
                        session_kb_ids = sess.metadata.get("knowledge_bases", [])
                except Exception:
                    pass

            mentioned_kb_names = [
                k.lower() for k in (metadata.get("mentioned_kbs", []) if metadata else [])
            ]

            if all_collections and (session_kb_ids or mentioned_kb_names):
                active_kbs = []
                new_session_kb_ids = list(session_kb_ids)
                changed = False

                for col in all_collections:
                    col_id = col.get("id", "")
                    col_name = col.get("name", "")

                    is_mentioned = col_name.lower() in mentioned_kb_names
                    if is_mentioned and col_id not in new_session_kb_ids:
                        new_session_kb_ids.append(col_id)
                        changed = True

                    if col_id in new_session_kb_ids:
                        col_desc = col.get("description", "")
                        desc_part = f" - Desc: {col_desc}" if col_desc else ""
                        active_kbs.append(f"ID: {col_id} (Name: '{col_name}'){desc_part}")

                if changed and kb_session_key and self.sessions:
                    sess = await asyncio.to_thread(self.sessions.get_or_create, kb_session_key)
                    sess.metadata["knowledge_bases"] = new_session_kb_ids
                    await self.sessions.asave(sess)
        except Exception:
            pass

        live_block = self.context.build_runtime_block(
            channel=channel,
            chat_id=chat_id,
            iteration=1,
            max_iterations=self.max_iterations,
            available_channels=self._available_channels,
            active_kbs=active_kbs,
            metadata=metadata,
        )
        stable_system_prompt = static_prompt + "\n\n---\n\n" + live_block

        while self.max_iterations == 0 or iteration < self.max_iterations:
            if not hard_step_cap.check_step_limit(iteration):
                keep_checkpoint = True
                final_content = (
                    f"I reached the hard step cap ({hard_step_cap.hard_limit}) "
                    "and stopped to avoid a runaway loop."
                )
                break
            if session_key and session_key in self._steering_queues:
                steer_msgs = self._steering_queues[session_key]
                if steer_msgs:
                    logger.info("Steering loop with {} new messages", len(steer_msgs))
                    for msg in steer_msgs:
                        # Prefix the steering message so the LLM clearly understands it's an interruption
                        steer_text = f"**[USER INJECTION DURING TASK]**\n\n{msg['content']}"

                        # Properly construct content with media so the model can see the images
                        content = self.context._build_user_content(steer_text, msg.get("media"))

                        entry = {
                            "role": "user",
                            "content": content,
                        }
                        if msg.get("timestamp"):
                            entry["timestamp"] = msg.get("timestamp")

                        metadata = {}
                        if msg.get("media"):
                            metadata["media"] = msg["media"]
                        if msg.get("attachments"):
                            metadata["attachments"] = msg["attachments"]
                        if metadata:
                            entry["metadata"] = metadata

                        messages.append(entry)
                    self._steering_queues[session_key] = []
            # Wall-clock safety: abort if the loop has been running too long
            elapsed = time.monotonic() - loop_start
            if self.loop_wall_timeout > 0 and elapsed > self.loop_wall_timeout:
                logger.warning(
                    f"Session wall timeout ({self.loop_wall_timeout}s) reached after {elapsed:.1f}s."
                )
                keep_checkpoint = True
                final_content = (
                    f"I reached the maximum time limit for processing "
                    f"(elapsed: {elapsed:.0f}s, cap: {self.loop_wall_timeout}s). "
                    f"Try breaking the task into smaller steps."
                )
                break
            iteration += 1
            if session_key and not private:
                checkpoint_mgr.save_checkpoint(session_key, messages, iteration, metadata)

            messages[0] = {
                "role": "system",
                "content": stable_system_prompt,
            }

            session_reasoning_effort = None
            if session_key and hasattr(self, "sessions") and self.sessions:
                try:
                    sess = await asyncio.to_thread(self.sessions.get_or_create, session_key)
                    session_reasoning_effort = sess.metadata.get("reasoning_effort")
                except Exception:
                    pass

            call_kwargs = {}
            if session_reasoning_effort:
                call_kwargs["reasoning_effort"] = session_reasoning_effort
            if temperature is not None:
                call_kwargs["temperature"] = temperature

            # Mask a copy for the provider. The wake transcript keeps the real tool output.
            prompt_messages = context_overflow_guard.budget_context(
                context_overflow_guard.mask_observations(
                    [dict(item) for item in messages],
                    keep_recent_turns=3,
                )
            )

            response = await active_provider.chat_with_retry_streaming(
                messages=prompt_messages,
                on_token=on_response_token,
                tools=tool_defs,
                model=active_model,
                **call_kwargs,
            )

            if response.usage:
                prompt_tokens = response.usage.get("prompt_tokens", 0)
                completion_tokens = response.usage.get("completion_tokens", 0)
                cost_circuit_breaker.record_usage(
                    model_name=active_model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                )
                try:
                    overflow_action = context_overflow_guard.check_usage(
                        current_tokens=prompt_tokens + completion_tokens,
                        checkpoint_mgr=None if private else checkpoint_mgr,
                        session_key=session_key or "",
                    )
                    if overflow_action == "compress":
                        prompt_messages = context_overflow_guard.budget_context(
                            context_overflow_guard.mask_observations(
                                [dict(item) for item in messages],
                                keep_recent_turns=3,
                            )
                        )
                except ContextOverflowError as exc:
                    logger.error("ContextOverflowGuard hard limit: {}", exc)
                    keep_checkpoint = True
                    final_content = (
                        "I reached the context window hard limit and stopped. "
                        "An emergency checkpoint was saved."
                    )
                    break

            if cost_circuit_breaker.is_tripped():
                keep_checkpoint = True
                final_content = (
                    "I reached the session cost cap "
                    f"(${cost_circuit_breaker.cumulative_cost_usd:.4f} / "
                    f"${cost_circuit_breaker.max_cost_usd:.2f}) and stopped."
                )
                break

            if response.content and stuck_detector.add_response(response.content):
                messages.append(
                    stuck_detector.get_goal_reassessment_prompt("repeating response content")
                )
            if response.content:
                sre_monitor.add_response(response.content)

            if response.has_tool_calls:
                if on_progress:
                    thought = self._strip_think(response.content)
                    if thought:
                        await on_progress(thought)
                    tool_hint = self._tool_hint(response.tool_calls)
                    tool_hint = self._strip_think(tool_hint)
                    await on_progress(tool_hint, tool_hint=True)

                tool_call_dicts = [tc.to_openai_tool_call() for tc in response.tool_calls]
                messages = self.context.add_assistant_message(
                    messages,
                    response.content,
                    tool_call_dicts,
                    reasoning_content=response.reasoning_content,
                    reasoning_details=response.reasoning_details,
                    thinking_blocks=response.thinking_blocks,
                    content_blocks=response.content_blocks,
                )

                stop_turn = False
                tool_pivots: list[dict] = []
                answered_calls: set[str] = set()
                for tool_call in response.tool_calls:
                    tools_used.append(tool_call.name)
                    args_str = json.dumps(tool_call.arguments, ensure_ascii=False)
                    logger.debug("Tool call: {}({})", tool_call.name, args_str[:200])
                    call_key = (tool_call.name, args_str)
                    tool_call_history.append(call_key)
                    executed_tool_calls.add(call_key)
                    occurrences = tool_call_history.count(call_key)
                    if occurrences >= 3:
                        messages = self.context.add_tool_result(
                            messages,
                            tool_call.id,
                            tool_call.name,
                            (
                                f"Error: Infinite loop detected. You have called '{tool_call.name}' "
                                f"with the exact same arguments {occurrences} times. "
                                "Please reassess your goal and try a different approach."
                            ),
                        )
                        answered_calls.add(tool_call.id)
                        continue
                    if tool_call.name == "agent_send" and str(session_key or "").startswith("agent:"):
                        messages = self.context.add_tool_result(
                            messages,
                            tool_call.id,
                            tool_call.name,
                            "Error: agent_send is hidden on an agent session.",
                        )
                        answered_calls.add(tool_call.id)
                        continue
                    if self._tool_disabled_for_profile(tool_call.name, profile_id):
                        messages = self.context.add_tool_result(
                            messages,
                            tool_call.id,
                            tool_call.name,
                            (
                                f"Error: Tool '{tool_call.name}' is disabled "
                                f"for this profile."
                            ),
                        )
                        answered_calls.add(tool_call.id)
                        continue
                    if self._tool_blocked_for_non_allowlisted(
                        tool_call.name, metadata, channel
                    ):
                        messages = self.context.add_tool_result(
                            messages,
                            tool_call.id,
                            tool_call.name,
                            (
                                f"Error: Tool '{tool_call.name}' is allowlist-only. "
                                "Non-allowlisted senders may only use web_search/web_fetch."
                            ),
                        )
                        answered_calls.add(tool_call.id)
                        continue
                    preflight_res = ToolPreflightGuard.process(
                        tool_name=tool_call.name,
                        args=tool_call.arguments or {},
                        tool_instance=self.tools.get(tool_call.name),
                    )
                    if not preflight_res.success:
                        logger.warning(
                            "PreflightGuard blocked execution for tool '{}': {}",
                            tool_call.name,
                            preflight_res.error,
                        )
                        messages = self.context.add_tool_result(
                            messages, tool_call.id, tool_call.name, preflight_res.error
                        )
                        answered_calls.add(tool_call.id)
                        continue
                    tool_call.arguments = preflight_res.arguments
                    async def _run_tool(call: Any = tool_call) -> str:
                        result = ""
                        if call.name in {"spawn", "spawn_mea"}:
                            # Snapshot the current history, including completed work
                            # from this turn, in the invoking task's context.
                            tool = self.tools.get(call.name)
                            if tool is not None:
                                context_args = {
                                    "model": active_model,
                                    "provider": active_provider,
                                    "parent_messages": messages,
                                }
                                if call.name == "spawn_mea":
                                    context_args["ephemeral"] = private
                                tool.set_context(channel, chat_id, session_key, **context_args)
                        for tool_attempt in range(1, 4):
                            try:
                                tool_future = asyncio.ensure_future(
                                    self.tools.execute(call.name, call.arguments)
                                )
                                # Emit periodic "still working" progress while the
                                # tool runs, so the UI doesn't look stuck.
                                _heartbeat = 15  # seconds
                                _waited = 0
                                while not tool_future.done():
                                    remaining = self.tool_timeout - _waited
                                    if remaining <= 0 and self.tool_timeout > 0:
                                        break
                                    step_timeout = (
                                        max(0.1, min(float(_heartbeat), float(remaining)))
                                        if self.tool_timeout > 0
                                        else _heartbeat
                                    )
                                    try:
                                        await asyncio.wait_for(
                                            asyncio.shield(tool_future),
                                            timeout=step_timeout,
                                        )
                                    except asyncio.TimeoutError:
                                        _waited += _heartbeat
                                        if self.tool_timeout > 0 and _waited >= self.tool_timeout:
                                            break
                                        if on_progress:
                                            await on_progress(
                                                f"⏳ {call.name} still running ({_waited}s)…",
                                                tool_hint=True,
                                            )
                                        continue

                                if not tool_future.done():
                                    tool_future.cancel()
                                    result = (
                                        f"Error: Tool '{call.name}' timed out after "
                                        f"{_waited}s (cap: {self.tool_timeout}s)"
                                    )
                                else:
                                    result = tool_future.result()
                            except asyncio.CancelledError:
                                if not tool_future.done():
                                    tool_future.cancel()
                                    await asyncio.gather(tool_future, return_exceptions=True)
                                raise
                            except Exception as exc:
                                result = f"Error: Tool '{call.name}' failed: {exc}"

                            is_error = result.startswith("Error:")
                            is_transient = any(
                                marker in result.lower()
                                for marker in (
                                    "timeout",
                                    "connection",
                                    "500",
                                    "502",
                                    "503",
                                    "504",
                                    "temporarily unavailable",
                                )
                            )
                            is_safe = call.name in {
                                "web_search",
                                "web_fetch",
                                "read_file",
                                "list_dir",
                                "session_search",
                            }
                            if is_error and is_transient and is_safe and tool_attempt < 3:
                                base_delay = float(tool_attempt)
                                delay = base_delay / 2 + random.uniform(0, base_delay / 2)
                                logger.warning(
                                    "Tool '{}' transient error (attempt {}/3), retrying in {:.2f}s",
                                    call.name,
                                    tool_attempt,
                                    delay,
                                )
                                await asyncio.sleep(delay)
                                continue
                            break

                        if semantic_breaker.record_call(call.name, call.arguments, result):
                            result = semantic_breaker.get_tripped_message(call.name)
                        if result.startswith("Error:"):
                            if tool := self.tools.get(call.name):
                                from shibaclaw.agent.tools.error_feedback import (
                                    format_structured_error_feedback,
                                )

                                raw_err = result[len("Error:") :].strip()
                                result = format_structured_error_feedback(
                                    call.name, raw_err, tool.parameters
                                )
                        return result

                    journal = self._journal_for(session_key)
                    halt = False
                    try:
                        if journal is not None and session_key:
                            result, halt = await journal.execute_claimed(
                                session_key,
                                str(tool_call.id or tool_call.name),
                                tool_call.name,
                                _run_tool,
                            )
                        else:
                            result = await _run_tool()
                    except JournalError as exc:
                        logger.error("turn journal: {}", exc)
                        final_content = REFUSAL
                        stop_turn = True
                        break
                    if result.startswith("Error:"):
                        if stuck_detector.add_tool_error(tool_call.name, result):
                            tool_pivots.append(
                                stuck_detector.get_tool_error_pivot_prompt(tool_call.name, result)
                            )
                    if len(result) > self._TOOL_RESULT_LOOP_MAX_CHARS:
                        original = len(result)
                        half = self._TOOL_RESULT_LOOP_MAX_CHARS // 2
                        result = (
                            result[:half]
                            + f"\n...[TRUNCATED — {original} chars total]...\n"
                            + result[-half:]
                        )
                        if journal is not None and session_key:
                            journal.note_truncation(
                                session_key, tool_call.name, f"{original} chars"
                            )
                    messages = self.context.add_tool_result(
                        messages, tool_call.id, tool_call.name, result
                    )
                    answered_calls.add(tool_call.id)
                    if halt:
                        final_content = result
                        stop_turn = True
                        break
                if stop_turn:
                    for call in response.tool_calls:
                        if call.id not in answered_calls:
                            messages = self.context.add_tool_result(
                                messages, call.id, call.name,
                                final_content or "Stopped. This tool was not started.",
                            )
                messages.extend(tool_pivots)
                tool_names = [tc.name for tc in response.tool_calls]
                sre_monitor.add_tool_sequence(tool_names)
                sre_monitor.add_progress_metric(float(len(executed_tool_calls)))
                if stuck_detector.add_tool_sequence(tool_names):
                    messages.append(
                        stuck_detector.get_goal_reassessment_prompt("repeating tool sequence")
                    )
                if stuck_detector.add_progress_metric(len(executed_tool_calls)):
                    messages.append(
                        stuck_detector.get_goal_reassessment_prompt(
                            "lack of progress / flat progress metric"
                        )
                    )
                status = sre_monitor.get_status()
                logger.debug("SRE monitor iteration {}: {}", iteration, status)
                if stop_turn:
                    break
            else:
                # Strip think from logs/debug output, but keep full content for memory (so UI can reload it)
                clean = self._strip_think(response.content)
                # Don't persist error responses to session history — they can
                # poison the context and cause permanent 400 loops (#1303).
                if response.finish_reason == "error":
                    logger.error("LLM returned error: {}", (clean or "")[:200])
                    final_content = clean or "Sorry, I encountered an error calling the AI model."
                    break

                messages = self.context.add_assistant_message(
                    messages,
                    response.content,
                    reasoning_content=response.reasoning_content,
                    reasoning_details=response.reasoning_details,
                    thinking_blocks=response.thinking_blocks,
                    content_blocks=response.content_blocks,
                )
                # Preserve full content (including <think>) for the UI
                final_content = response.content

                # Check for steering messages: if we have some, continue the loop
                # instead of breaking, so the agent can respond to the injected message
                if session_key and self._steering_queues.get(session_key):
                    continue

                break

        if final_content is None and self.max_iterations > 0 and iteration >= self.max_iterations:
            logger.warning("Max iterations ({}) reached", self.max_iterations)
            keep_checkpoint = True
            final_content = (
                f"I reached the maximum number of tool call iterations ({self.max_iterations}) "
                "without completing the task. You can try breaking the task into smaller steps."
            )

        if session_key and not private:
            if keep_checkpoint:
                checkpoint_mgr.save_checkpoint(session_key, messages, iteration, metadata)
            else:
                checkpoint_mgr.delete_checkpoint(session_key)
        if session_key:
            self._steering_queues.pop(session_key, None)

        return final_content, tools_used, messages

    async def run(self) -> None:
        """Run the agent loop, dispatching messages as tasks to stay responsive to /stop."""
        self._running = True
        await self.mcp.connect()
        logger.debug("Agent loop started")

        while self._running:
            try:
                msg = await asyncio.wait_for(self.bus.consume_inbound(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if task and task.cancelling():
                    raise
                continue
            except Exception as e:
                logger.warning("Error while consuming inbound message: {}. Continuing.", e)
                continue

            cmd = msg.content.strip().lower()
            head = cmd.split()[0].split("@", 1)[0] if cmd else ""
            folded = " ".join(cmd.split())
            if head in {"/evolve", "/panic"}:
                await self.bus.publish_outbound(await self._handle_evolve_cmd(msg))
            elif folded == "/stop":
                content = await self._handle_stop(msg, msg.session_key, "hard")
                await self.bus.publish_outbound(
                    OutboundMessage(channel=msg.channel, chat_id=msg.chat_id, content=content)
                )
            elif folded in {"/stop idle", "/stop when_idle"}:
                content = await self._handle_stop(msg, msg.session_key, "when_idle")
                await self.bus.publish_outbound(
                    OutboundMessage(channel=msg.channel, chat_id=msg.chat_id, content=content)
                )
            elif cmd == "/restart":
                await self._handle_restart(msg)
            else:
                task = asyncio.create_task(self._dispatch(msg))
                self._active_tasks.setdefault(msg.session_key, []).append(task)
                task.add_done_callback(
                    lambda t, k=msg.session_key: self._remove_active_task(k, t)
                )

    def _remove_active_task(self, session_key: str, task: asyncio.Task) -> None:
        tasks = self._active_tasks.get(session_key)
        if tasks is not None:
            self._safe_remove_task(tasks, task)
            if not tasks:
                self._active_tasks.pop(session_key, None)
                lock = self._session_locks.get(session_key)
                if lock and not lock.locked():
                    self._session_locks.pop(session_key, None)

    async def _handle_evolve_cmd(self, msg: InboundMessage) -> OutboundMessage:
        """Owner /evolve and /panic. Does not restart the process."""
        parts = msg.content.strip().split()
        head = parts[0].lower().split("@", 1)[0] if parts else ""
        owners = telegram_owner_ids(self.channels_config)
        if not is_owner_surface(msg.channel, str(msg.sender_id), msg.metadata, owners):
            content = "Evolution commands are owner-only."
        else:
            if head == "/panic":
                current = asyncio.current_task()
                keys = [msg.session_key]
                if EVOLVE_SESSION_KEY not in keys:
                    keys.append(EVOLVE_SESSION_KEY)
                for key in keys:
                    pending = [
                        task
                        for task in self._active_tasks.get(key, [])
                        if task is not current and not task.done()
                    ]
                    kept = [
                        task
                        for task in self._active_tasks.get(key, [])
                        if task is current
                    ]
                    if kept:
                        self._active_tasks[key] = kept
                    else:
                        self._active_tasks.pop(key, None)
                    for task in pending:
                        task.cancel()
                    for task in pending:
                        try:
                            await task
                        except (asyncio.CancelledError, Exception):
                            pass
                    try:
                        await self.subagents.cancel_by_session(key)
                    except Exception:
                        pass
                action = "panic"
            else:
                action = parts[1].lower() if len(parts) > 1 else "status"
                if action not in {"on", "off", "status"}:
                    action = "status"
            content, _code = evolve_handle(
                action,
                workspace=self.workspace,
                automation=self.automation_service,
                owner=owner_chat(self.channels_config),
            )
        return OutboundMessage(channel=msg.channel, chat_id=msg.chat_id, content=content)

    def _journal_for(self, session_key: str | None) -> TurnJournal | None:
        if not session_key:
            return None
        try:
            session = self.sessions.get_or_create(session_key)
            meta = getattr(session, "metadata", None) or {}
        except Exception:
            logger.warning("turn journal lookup failed for {}", session_key)
            return self._ephemeral_journal
        if meta.get("incognito") or meta.get("ephemeral"):
            return self._ephemeral_journal
        return self.turn_journal

    def _screen_turn_input(
        self,
        msg: InboundMessage,
        session_key: str,
        *,
        channel: str | None = None,
        chat_id: str | None = None,
    ) -> bool | OutboundMessage | None:
        journal = self._journal_for(session_key)
        if journal is None:
            return True
        input_id = (msg.metadata or {}).get("input_id")
        try:
            fresh = journal.accept_input(session_key, None if input_id is None else str(input_id))
        except JournalError as exc:
            logger.error("turn journal: {}", exc)
            return OutboundMessage(
                channel=channel or msg.channel,
                chat_id=chat_id or msg.chat_id,
                content=REFUSAL,
            )
        if fresh:
            return True
        logger.info("Dropped duplicate input {} for {}", input_id, session_key)
        return None

    def _commit_journal_turn(self, session_key: str) -> None:
        journal = self._journal_for(session_key)
        if journal is None:
            return
        try:
            journal.commit_turn(session_key)
        except JournalError as exc:
            logger.error("turn journal: {}", exc)

    def _with_interrupt_note(self, session_key: str, messages: list[dict]) -> list[dict]:
        journal = self._journal_for(session_key)
        if journal is None:
            return messages
        note = journal.consume_interruptions(session_key)
        if not note:
            return messages
        messages.insert(max(len(messages) - 1, 0), {"role": "user", "content": note})
        return messages

    async def _handle_stop(self, msg: InboundMessage, session_key: str, mode: str) -> str:
        """Hard stop cancels the turn. Idle stop lets the current tool finish."""
        journal = self._journal_for(session_key)
        current = asyncio.current_task()
        tasks = [
            task for task in self._active_tasks.get(session_key, [])
            if task is not current and not task.done()
        ]
        if mode == "when_idle":
            if not tasks and not self.subagents.has_running_for_session(session_key):
                return "No active scent to stop."
            if journal is not None:
                journal.request_stop(session_key, "when_idle")
            self.subagents.request_stop(session_key, "when_idle")
            return "Stopping when the current tool finishes."
        self.subagents.request_stop(session_key, "hard")
        if journal is not None:
            try:
                journal.request_stop(session_key, "hard")
            except JournalError as exc:
                logger.error("turn journal: {}", exc)
        kept = [task for task in self._active_tasks.get(session_key, []) if task is current]
        if kept:
            self._active_tasks[session_key] = kept
        else:
            self._active_tasks.pop(session_key, None)
        cancelled = sum(1 for task in tasks if not task.done() and task.cancel())
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        sub_cancelled = await self.subagents.cancel_by_session(session_key)
        if journal is not None:
            try:
                journal.clear_stop(session_key)
            except JournalError as exc:
                logger.error("turn journal: {}", exc)
        total = cancelled + sub_cancelled
        return f"🐕 Halted {total} hunt(s)." if total else "No active scent to stop."

    _ALLOWED_SUBCOMMANDS = frozenset({"web", "gateway", "cli"})

    @staticmethod
    def _safe_argv() -> list[str]:
        """Return only trusted argv entries (flags + known subcommands)."""
        import sys

        if getattr(sys, "frozen", False):
            safe = [sys.executable]
            for arg in sys.argv[1:]:
                if arg.startswith("-") or arg in ShibaBrain._ALLOWED_SUBCOMMANDS:
                    safe.append(arg)
            return safe
        elif hasattr(sys, "orig_argv"):
            return sys.orig_argv
        else:
            return [sys.executable] + sys.argv

    async def _handle_restart(self, msg: InboundMessage) -> None:
        await self.bus.publish_outbound(
            OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content="🐕 Woof! Restarting the hunt...",
            )
        )

        safe_argv = self._safe_argv()

        async def _do_restart():
            await asyncio.sleep(1)
            import subprocess

            subprocess.Popen(safe_argv)
            os._exit(0)

        self._schedule_background(_do_restart())

    async def _dispatch(self, msg: InboundMessage) -> None:
        """Process a message under the per-session lock."""
        if msg.session_key not in self._session_locks:
            self._session_locks[msg.session_key] = asyncio.Lock()
        lock = self._session_locks[msg.session_key]
        async with lock:
            try:
                response = await self._process_message(msg)
                if response is not None:
                    await self.bus.publish_outbound(response)
                elif msg.channel == "cli":
                    await self.bus.publish_outbound(
                        OutboundMessage(
                            channel=msg.channel,
                            chat_id=msg.chat_id,
                            content="",
                            metadata=msg.metadata or {},
                        )
                    )
            except asyncio.CancelledError:
                logger.debug("Task cancelled for session {}", msg.session_key)
                raise
            except Exception:
                logger.exception("Error processing message for session {}", msg.session_key)
                await self.bus.publish_outbound(
                    OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content="Sorry, I encountered an error.",
                    )
                )

    async def close_mcp(self) -> None:
        """Drain pending background archives, then close MCP connections."""
        if self._background_tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._background_tasks, return_exceptions=True),
                    timeout=10.0,
                )
            except asyncio.TimeoutError:
                logger.warning("Timeout waiting for background tasks during MCP close; cancelling")
                for task in self._background_tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*self._background_tasks, return_exceptions=True)
            finally:
                self._background_tasks.clear()

        await self.mcp.close()

    def _schedule_background(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(lambda t: self._safe_remove_task(self._background_tasks, t))

    @staticmethod
    def _safe_remove_task(tasks: Any, task) -> None:
        if isinstance(tasks, set):
            tasks.discard(task)
        elif isinstance(tasks, list):
            try:
                tasks.remove(task)
            except ValueError:
                pass

    def stop(self) -> None:
        self._running = False
        logger.debug("Agent loop stopping")

    async def _process_message(
        self,
        msg: InboundMessage,
        session_key: str | None = None,
        on_progress: Callable[[str, bool], Awaitable[None]] | None = None,
        on_response_token: Callable[[str], Awaitable[None]] | None = None,
        profile_id_override: str | None = None,
        model_override: str | None = None,
    ) -> OutboundMessage | None:
        generation = (msg.metadata or {}).get("_delegation_generation")
        if generation is not None and generation != self.subagents.generations.get(msg.session_key, 0):
            return None
        cmd_head = msg.content.strip().lower().split()
        head = cmd_head[0].split("@", 1)[0] if cmd_head else ""
        if head in {"/evolve", "/panic"}:
            return await self._handle_evolve_cmd(msg)
        if self.provider is None:
            return OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content="🐕 Shiba is idle. Please configure an AI provider in the WebUI to start hunting!",
            )
        if msg.channel == "system":
            channel, chat_id = (
                msg.chat_id.split(":", 1) if ":" in msg.chat_id else ("cli", msg.chat_id)
            )
            logger.debug("Processing system message from {}", msg.sender_id)
            key = f"{channel}:{chat_id}"
            screened = self._screen_turn_input(msg, key, channel=channel, chat_id=chat_id)
            if screened is not True:
                return screened
            session = self.sessions.get_or_create(key)
            profile_id = session.metadata.get("profile_id") or None
            effective_model = model_override or self._resolve_model(profile_id, session.metadata, self.workspace)
            self._set_tool_context(
                channel,
                chat_id,
                msg.metadata.get("message_id"),
                session_key=key,
                model=effective_model,
                metadata=msg.metadata,
                profile_id=profile_id,
            )
            history = session.get_history(max_messages=0)
            current_role = "assistant" if msg.sender_id == "subagent" else "user"
            messages = self.context.build_messages(
                history=history,
                current_message=msg.content,
                channel=channel,
                chat_id=chat_id,
                current_role=current_role,
                memory_max_prompt_tokens=self.memory_consolidator.memory_max_prompt_tokens,
                available_channels=self._available_channels,
                profile_id=profile_id,
                defer_system=True,
            )
            try:
                messages = self._with_interrupt_note(key, messages)
            except JournalError as exc:
                logger.error("turn journal: {}", exc)
                return OutboundMessage(channel=channel, chat_id=chat_id, content=REFUSAL)
            _temp = self._resolve_temperature(
                profile_id, session.metadata, self.workspace
            )
            final_content, _, all_msgs = await self._run_agent_loop(
                messages,
                channel=channel,
                chat_id=chat_id,
                profile_id=profile_id,
                session_key=key,
                model=effective_model,
                metadata=msg.metadata,
                temperature=_temp,
            )
            self._save_turn(session, all_msgs, 1 + len(history))
            await self.sessions.asave(session)
            self._commit_journal_turn(key)
            self._schedule_background(self.memory_consolidator.maybe_consolidate_by_tokens(session))
            return OutboundMessage(
                channel=channel,
                chat_id=chat_id,
                content=final_content or "Background task completed.",
            )

        preview = msg.content[:80] + "..." if len(msg.content) > 80 else msg.content
        key = session_key or msg.session_key

        if self.session_router and not str(key).startswith("agent:"):
            if resolved_key := self.session_router.resolve(key):
                logger.info("Cross-session route: {} -> {}", key, resolved_key)
                key = resolved_key
        screened = self._screen_turn_input(msg, key)
        if screened is not True:
            return screened
        logger.debug(
            "Processing inbound message from {}:{} for session {}: {}",
            msg.channel,
            msg.sender_id,
            key,
            preview,
        )
        session = self.sessions.get_or_create(key)
        # Auto nicknames for Telegram sessions in the WebUI sessions list.
        if msg.channel == "telegram":
            try:
                from shibaclaw.integrations.telegram_labels import (
                    maybe_autolabel_session,
                    telegram_owner_ids,
                )

                if maybe_autolabel_session(
                    session,
                    msg.metadata or {},
                    self.workspace,
                    owner_ids=telegram_owner_ids(self.channels_config),
                ):
                    await self.sessions.asave(session)
            except Exception as e:
                logger.warning("telegram session autolabel failed: {}", e)
        profile_id = profile_id_override or session.metadata.get("profile_id") or None
        if profile_id_override and session.metadata.get("profile_id") != profile_id_override:
            session.metadata["profile_id"] = profile_id_override
            await self.sessions.asave(session)

        # Normalize model ID if present
        if model := session.metadata.get("model"):
            from shibaclaw.helpers.model_ids import canonicalize_model_id

            canonical = canonicalize_model_id(self.config, model)
            if canonical != model:
                session.metadata["model"] = canonical
                await self.sessions.asave(session)

        # Profile model allowlist — reject / clear disallowed session model.
        # Fail closed when an allowlist cannot be evaluated (auth boundary).
        if session.metadata.get("model"):
            try:
                from shibaclaw.agent.profiles import ProfileManager

                pm_prof = ProfileManager(self.workspace)
                allowed = pm_prof.get_allowed_models(profile_id)
                if allowed is not None and not pm_prof.model_allowed(
                    profile_id, session.metadata.get("model")
                ):
                    blocked = session.metadata.pop("model", None)
                    await self.sessions.asave(session)
                    return OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content=(
                            f"Model `{blocked}` is not allowed for this profile. "
                            "Cleared session model override — using profile/default."
                        ),
                    )
            except Exception as e:
                logger.warning("model allowlist check failed closed: {}", e)
                blocked = session.metadata.pop("model", None)
                await self.sessions.asave(session)
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=(
                        "Could not validate profile model allowlist"
                        + (f" for `{blocked}`" if blocked else "")
                        + ". Cleared session model override — using profile/default."
                    ),
                )

        cmd = msg.content.strip().lower()
        folded = " ".join(cmd.split())
        if folded == "/stop":
            content = await self._handle_stop(msg, key, "hard")
            return OutboundMessage(channel=msg.channel, chat_id=msg.chat_id, content=content)
        if folded in {"/stop idle", "/stop when_idle"}:
            content = await self._handle_stop(msg, key, "when_idle")
            return OutboundMessage(channel=msg.channel, chat_id=msg.chat_id, content=content)
        if cmd == "/new":
            await self._handle_stop(msg, key, "hard")
            CheckpointManager(self.context.workspace).delete_checkpoint(key)
            self._steering_queues.pop(key, None)
            snapshot = session.messages[session.last_consolidated :]
            incognito = bool(
                session.metadata.get("incognito") or session.metadata.get("ephemeral")
            )
            # Schedule archive while session (and incognito flag) still in cache.
            if snapshot and not incognito:
                self._schedule_background(
                    self.memory_consolidator.archive_snapshot(
                        snapshot, session_key=session.key
                    )
                )
            self.subagents.generations[key] = self.subagents.generations.get(key, 0) + 1
            self.subagents.runs.clear(key)
            session.clear()
            await self.sessions.asave(session)
            self.sessions.invalidate(session.key)

            return OutboundMessage(
                channel=msg.channel, chat_id=msg.chat_id, content="New session started."
            )
        if cmd == "/help":
            lines = [
                "🐕 shibaclaw commands:",
                "/new — Start a new conversation",
                "/evolve — Evolution on/off/status (owner)",
                "/panic — Stop evolution, no restart",
                "/stop — Stop the current task",
                "/stop idle — Finish the current tool, then stop",
                "/restart — Restart the bot",
                "/update — Check for and install updates",
                "/help — Show available commands",
            ]
            return OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content="\n".join(lines),
            )

        if cmd == "/update":
            await self.bus.publish_outbound(
                OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content="Checking for updates...",
                    metadata={"msg_type": "system"}
                )
            )
            try:
                from shibaclaw.updater.checker import check_for_update
                from shibaclaw.updater.apply import apply_update
                import asyncio
                
                loop = asyncio.get_event_loop()
                result = await loop.run_in_executor(None, check_for_update)
                
                if not result.get("update_available"):
                    return OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content=result.get("summary") or "You are already up to date.",
                    )
                
                if result.get("action_kind") != "automatic":
                    return OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content=f"An update is available ({result.get('latest')}), but it requires manual installation. Please check the WebUI for instructions.",
                    )
                
                await self.bus.publish_outbound(
                    OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content=f"Installing update: {result.get('latest')}...\nThis might take a minute.",
                        metadata={"msg_type": "system"}
                    )
                )
                
                workspace_root = self.workspace
                manifest_url = result.get("manifest_url")
                manifest = None
                if manifest_url:
                    try:
                        from shibaclaw.updater.manifest import fetch_manifest
                        manifest = await loop.run_in_executor(None, lambda: fetch_manifest(manifest_url))
                    except Exception as e:
                        logger.warning("Failed to fetch manifest: {}", e)

                report = await loop.run_in_executor(
                    None,
                    lambda: apply_update(result, workspace_root, manifest=manifest),
                )
                
                pip_result = report.get("pip") or {}
                exe_result = report.get("exe") or {}
                
                if pip_result.get("ok") or exe_result.get("ok"):
                    return OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content="✅ Update installed successfully!\n\n**IMPORTANT:** You must now restart ShibaClaw manually (e.g. from the terminal or WebUI) for the update to take effect.",
                    )
                else:
                    err = pip_result.get("output") or exe_result.get("output") or report.get("message") or "Unknown error"
                    return OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content=f"❌ Update failed:\n```text\n{err}\n```",
                    )
            except Exception as e:
                logger.exception("Update failed")
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=f"❌ Error checking for updates: {e}",
                )

        self._set_tool_context(
            msg.channel,
            msg.chat_id,
            msg.metadata.get("message_id"),
            session_key=key,
            model=model_override or self._resolve_model(profile_id, session.metadata, self.workspace),
            metadata=msg.metadata,
            profile_id=profile_id,
        )
        if message_tool := self.tools.get("message"):
            if isinstance(message_tool, MessageTool):
                message_tool.start_turn()

        message_metadata = msg.metadata or {}
        max_age_hours = self._history_max_age_hours(msg.channel)
        if message_metadata.get("secretary_summon") or message_metadata.get(
            "business_connection_id"
        ):
            max_age_hours = None
        history = session.get_history(max_messages=0, max_age_hours=max_age_hours)
        current_message = msg.content
        if message_metadata.get("is_guest") or message_metadata.get("secretary_summon"):
            try:
                from shibaclaw.agent.tools.secretary.preamble import (
                    build_guest_preamble,
                    build_secretary_preamble,
                )

                owner_ids = _telegram_allow_from_ids(self.channels_config)
                preamble = (
                    build_secretary_preamble(
                        self.sessions,
                        chat_id=str(msg.chat_id),
                        meta=message_metadata,
                        owner_ids=owner_ids,
                    )
                    if message_metadata.get("secretary_summon")
                    else build_guest_preamble(
                        self.sessions,
                        chat_id=str(msg.chat_id),
                        meta=message_metadata,
                        owner_ids=owner_ids,
                    )
                )
                current_message = preamble + (msg.content or "")
            except Exception as error:
                logger.warning("Guest/secretary preamble failed: {}", error)
        initial_messages = self.context.build_messages(
            history=history,
            current_message=current_message,
            media=msg.media if msg.media else None,
            channel=msg.channel,
            chat_id=msg.chat_id,
            memory_max_prompt_tokens=self.memory_consolidator.memory_max_prompt_tokens,
            available_channels=self._available_channels,
            profile_id=profile_id,
            defer_system=True,
        )

        _user_entry = {
            "role": "user",
            "content": msg.content,
            "timestamp": datetime.now().isoformat(),
        }
        metadata = {}
        if msg.metadata:
            metadata.update(msg.metadata)
        if msg.media:
            metadata["media"] = msg.media
        if metadata:
            _user_entry["metadata"] = metadata
        session.messages.append(_user_entry)
        await self.sessions.asave(session)

        if msg.metadata and msg.metadata.get("no_reply"):
            self._commit_journal_turn(key)
            return None
        try:
            initial_messages = self._with_interrupt_note(key, initial_messages)
        except JournalError as exc:
            logger.error("turn journal: {}", exc)
            return OutboundMessage(channel=msg.channel, chat_id=msg.chat_id, content=REFUSAL)
        _pre_saved_count = 1

        async def _bus_progress(content: str, *, tool_hint: bool = False) -> None:
            if msg.metadata and (msg.metadata.get("secretary_summon") or
                                 (msg.metadata.get("hidden") and msg.metadata.get("task_id"))):
                return
            meta = {"_progress": True, "_tool_hint": tool_hint, **(msg.metadata or {})}
            await self.bus.publish_outbound(
                OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=content,
                    metadata=meta,
                )
            )

        _temp = self._resolve_temperature(
            profile_id, session.metadata, self.workspace
        )
        final_content, _, all_msgs = await self._run_agent_loop(
            initial_messages,
            on_progress=on_progress or _bus_progress,
            on_response_token=on_response_token,
            channel=msg.channel,
            chat_id=msg.chat_id,
            profile_id=profile_id,
            model=model_override or self._resolve_model(profile_id, session.metadata, self.workspace),
            session_key=key,
            metadata=msg.metadata,
            temperature=_temp,
        )

        if final_content is None:
            final_content = ""

        self._save_turn(session, all_msgs, 1 + len(history) + _pre_saved_count)
        await self.sessions.asave(session)
        self._commit_journal_turn(key)
        self._schedule_background(self.memory_consolidator.maybe_consolidate_by_tokens(session))
        self._schedule_background(self.memory_consolidator.maybe_proactive_learn(session))

        if (mt := self.tools.get("message")) and isinstance(mt, MessageTool) and mt._sent_in_turn:
            return None

        media_list = []
        media_match = _MEDIA_RE.search(final_content)
        if media_match:
            try:
                media_json = json.loads(media_match.group(0))
                raw_media = media_json.get("media", [])
                media_list = [
                    str((self.workspace / p).resolve()) if not Path(p).is_absolute() else p
                    for p in raw_media
                ]
                final_content = final_content.replace(media_match.group(0), "").strip()
            except Exception as _e:
                logger.debug("Ignored error: {}", _e)

        final_content = (final_content or "").strip()
        if not final_content and not media_list:
            logger.debug(
                "Silent skip: no content/media for {}:{}",
                msg.channel,
                msg.sender_id,
            )
            return None

        preview = final_content[:120] + "..." if len(final_content) > 120 else final_content
        logger.debug("Response to {}:{}: {}", msg.channel, msg.sender_id, preview)

        out_metadata = dict(msg.metadata or {})
        out_metadata.pop("hidden", None)

        return OutboundMessage(
            channel=msg.channel,
            chat_id=msg.chat_id,
            content=final_content,
            media=media_list,
            metadata=out_metadata,
        )

    def _save_turn(self, session: Session, messages: list[dict], skip: int) -> None:

        for m in messages[skip:]:
            entry = dict(m)
            entry.pop("content_blocks", None)
            role, content = entry.get("role"), entry.get("content")
            if role == "assistant" and not content and not entry.get("tool_calls"):
                continue

            if role == "assistant" and entry.get("tool_calls"):
                mt = self.tools.get("message")
                if mt and isinstance(mt, MessageTool) and mt.latest_resolved_media_map:
                    entry["tool_calls"] = copy.deepcopy(entry["tool_calls"])
                    for tc in entry["tool_calls"]:
                        if tc.get("function", {}).get("name") == "message":
                            try:
                                args = json.loads(tc["function"]["arguments"])
                                if "media" in args and isinstance(args["media"], list):
                                    args["media"] = [
                                        mt.latest_resolved_media_map.get(p, p)
                                        for p in args["media"]
                                    ]
                                    tc["function"]["arguments"] = json.dumps(
                                        args, ensure_ascii=False
                                    )
                            except Exception as _e:
                                logger.debug("Ignored error: {}", _e)

            if role == "assistant" and isinstance(content, str):
                media_match = _MEDIA_RE.search(content)
                if media_match:
                    try:
                        media_json = json.loads(media_match.group(0))
                        entry.setdefault("metadata", {})["media"] = media_json.get("media", [])
                        entry["content"] = content.replace(media_match.group(0), "").strip()
                        content = entry["content"]
                    except Exception as _e:
                        logger.debug("Ignored error: {}", _e)

            if (
                role == "tool"
                and isinstance(content, str)
                and len(content) > self._TOOL_RESULT_MAX_CHARS
            ):
                entry["content"] = content[: self._TOOL_RESULT_MAX_CHARS] + "\n... (truncated)"
            elif role == "user":
                if isinstance(content, str):
                    if content.startswith("**[USER INJECTION DURING TASK]**\n\n"):
                        content = content.replace("**[USER INJECTION DURING TASK]**\n\n", "", 1)
                        entry["content"] = content
                    if content.startswith(
                        ScentBuilder._RUNTIME_CONTEXT_TAG
                    ):
                        parts = content.split("\n\n", 1)
                        if len(parts) > 1 and parts[1].strip():
                            entry["content"] = parts[1]
                        else:
                            continue
                if isinstance(content, list):
                    filtered = []
                    for c in content:
                        if (
                            c.get("type") == "text"
                            and isinstance(c.get("text"), str)
                            and c["text"].startswith(ScentBuilder._RUNTIME_CONTEXT_TAG)
                        ):
                            continue
                        if c.get("type") == "image_url" and c.get("image_url", {}).get(
                            "url", ""
                        ).startswith("data:image/"):
                            path = (c.get("_meta") or {}).get("path", "")
                            placeholder = f"[image: {path}]" if path else "[image]"
                            filtered.append({"type": "text", "text": placeholder})
                        else:
                            filtered.append(c)
                    if not filtered:
                        continue
                    entry["content"] = filtered
            entry.setdefault("timestamp", datetime.now().isoformat())
            session.messages.append(entry)
        session.updated_at = datetime.now()

    async def process_direct(
        self,
        content: str,
        session_key: str = "cli:direct",
        channel: str = "cli",
        chat_id: str = "direct",
        on_progress: Callable[[str, bool], Awaitable[None]] | None = None,
        on_response_token: Callable[[str], Awaitable[None]] | None = None,
        on_notify: Callable[..., Awaitable[None]] | None = None,
        media: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        profile_id: str | None = None,
        model: str | None = None,
    ) -> OutboundMessage | None:
        await self.mcp.connect()
        msg = InboundMessage(
            channel=channel,
            sender_id="user",
            chat_id=chat_id,
            content=content,
            media=media or [],
            metadata=metadata or {},
            session_key_override=session_key,
        )
        task = asyncio.current_task()
        if task is not None:
            self._active_tasks.setdefault(session_key, []).append(task)
        try:
            async def process():
                return await self._process_message(
                    msg, session_key=session_key, on_progress=on_progress,
                    on_response_token=on_response_token, profile_id_override=profile_id,
                    model_override=model,
                )
            if content.strip().lower() in {"/stop", "/stop idle", "/stop when_idle", "/new"}:
                return await process()
            lock = self._session_locks.setdefault(session_key, asyncio.Lock())
            async with lock:
                return await process()
        finally:
            if task is not None:
                self._remove_active_task(session_key, task)
