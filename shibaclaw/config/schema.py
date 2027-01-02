"""Configuration schema using Pydantic."""

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from shibaclaw.thinkers.registry import ProviderSpec


class Base(BaseModel):
    """Base model that accepts both camelCase and snake_case keys."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class ChannelsConfig(Base):
    """Configuration for chat channels.

    Built-in and plugin channel configs are stored as extra fields (dicts).
    Each channel parses its own config in __init__.
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="allow",
    )

    send_progress: bool = True
    send_tool_hints: bool = False


class AgentDefaults(Base):
    """Default agent configuration."""

    workspace: str = "~/.shibaclaw/workspace"
    model: str = ""
    provider: str = "auto"
    max_tokens: int = 8192
    context_window_tokens: int = 65_536
    temperature: float = 0.1
    max_tool_iterations: int = 40
    tool_timeout: int = 0
    loop_wall_timeout: int = 0
    subagent_timeout: int = 0
    reasoning_effort: str | None = None
    learning_enabled: bool = True
    learning_interval: int = 10
    memory_max_prompt_tokens: int = 2000
    memory_compact_threshold_tokens: int = 1600
    consolidation_model: str | None = None
    pinned_skills: list[str] = Field(default_factory=list)
    max_pinned_skills: int = 5


class AgentsConfig(Base):
    """Agent configuration."""

    defaults: AgentDefaults = Field(default_factory=AgentDefaults)


class ProviderConfig(Base):
    """LLM provider configuration."""

    api_base: str | None = None
    extra_headers: dict[str, str] | None = None
    enabled: bool = True
    name: str = ""

    @field_validator("api_base", mode="before")
    @classmethod
    def _normalize_api_base(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    def resolve_api_key(self, provider_name: str = "") -> str:
        """Return the API key from the encrypted vault."""
        if provider_name:
            try:
                from shibaclaw.security.credential_manager import get_credential_manager
                cm = get_credential_manager()
                vault_key = cm.get_secret("providers", f"{provider_name}.api_key")
                if vault_key and isinstance(vault_key, str):
                    return vault_key
                camel = to_camel(provider_name)
                if camel != provider_name:
                    vault_key = cm.get_secret("providers", f"{camel}.api_key")
                    if vault_key and isinstance(vault_key, str):
                        return vault_key
            except Exception:
                pass
            try:
                from shibaclaw.security.credential_manager import get_credential_manager
                vault_token = get_credential_manager().get_secret("oauth_tokens", provider_name)
                if vault_token and isinstance(vault_token, dict) and vault_token.get("access_token"):
                    return vault_token["access_token"]
            except Exception:
                pass
        return ""


class ProviderEndpointConfig(ProviderConfig):
    """An independently configured instance of an API provider."""

    provider: str = "custom"
    api_key: str = Field(default="", repr=False)

    def resolve_api_key(self, provider_name: str = "") -> str:
        return super().resolve_api_key(provider_name) or self.api_key

    @field_validator("provider")
    @classmethod
    def _validate_provider(cls, value: str) -> str:
        from shibaclaw.thinkers.registry import find_by_name

        value = value.strip().lower().replace("-", "_")
        spec = find_by_name(value)
        if not spec or (spec.is_oauth and value not in {"anthropic", "xai"}):
            raise ValueError("Endpoint provider must be a registered API provider")
        return value


class ProvidersConfig(Base):
    """Configuration for LLM providers."""

    custom: ProviderConfig = Field(default_factory=ProviderConfig)
    azure_openai: ProviderConfig = Field(default_factory=ProviderConfig)
    anthropic: ProviderConfig = Field(default_factory=ProviderConfig)
    openai: ProviderConfig = Field(default_factory=ProviderConfig)
    openrouter: ProviderConfig = Field(
        default_factory=lambda: ProviderConfig(
            extra_headers={
                "HTTP-Referer": "https://github.com/RikyZ90/ShibaClaw",
                "X-Title": "ShibaClaw",
            }
        )
    )
    nvidia: ProviderConfig = Field(default_factory=ProviderConfig)
    deepseek: ProviderConfig = Field(default_factory=ProviderConfig)
    groq: ProviderConfig = Field(default_factory=ProviderConfig)
    zhipu: ProviderConfig = Field(default_factory=ProviderConfig)
    dashscope: ProviderConfig = Field(default_factory=ProviderConfig)
    vllm: ProviderConfig = Field(default_factory=ProviderConfig)
    ollama: ProviderConfig = Field(default_factory=ProviderConfig)
    gemini: ProviderConfig = Field(default_factory=ProviderConfig)
    moonshot: ProviderConfig = Field(default_factory=ProviderConfig)
    minimax: ProviderConfig = Field(default_factory=ProviderConfig)
    aihubmix: ProviderConfig = Field(default_factory=ProviderConfig)
    siliconflow: ProviderConfig = Field(default_factory=ProviderConfig)
    volcengine: ProviderConfig = Field(default_factory=ProviderConfig)
    volcengine_coding_plan: ProviderConfig = Field(default_factory=ProviderConfig)
    byteplus: ProviderConfig = Field(default_factory=ProviderConfig)
    byteplus_coding_plan: ProviderConfig = Field(default_factory=ProviderConfig)
    openai_codex: ProviderConfig = Field(default_factory=ProviderConfig)
    github_copilot: ProviderConfig = Field(default_factory=ProviderConfig)
    google_gemini_cli: ProviderConfig = Field(default_factory=ProviderConfig)
    xai: ProviderConfig = Field(default_factory=ProviderConfig)
    qwen_oauth: ProviderConfig = Field(default_factory=ProviderConfig)
    minimax_portal: ProviderConfig = Field(default_factory=ProviderConfig)
    z_ai: ProviderConfig = Field(default_factory=ProviderConfig)
    opencode_zen: ProviderConfig = Field(default_factory=ProviderConfig)
    opencode_go: ProviderConfig = Field(default_factory=ProviderConfig)
    aiapi_network: ProviderConfig = Field(default_factory=ProviderConfig)


class HeartbeatConfig(Base):
    """Heartbeat service configuration."""

    enabled: bool = True
    interval_min: int = 30
    model: str | None = None
    session_key: str = "heartbeat:default"
    targets: dict[str, str] = Field(default_factory=dict)
    profile_id: str | None = None


class GatewayConfig(Base):
    """Gateway/server configuration."""

    host: str = "127.0.0.1"
    port: int = 19999
    ws_port: int = 19998
    heartbeat: HeartbeatConfig = Field(default_factory=HeartbeatConfig)
    rate_limit_per_minute: int = 0


class WebSearchConfig(Base):
    """Web search tool configuration."""

    provider: str = "brave"
    base_url: str = ""
    max_results: int = 5

    def resolve_api_key(self) -> str:
        """Return the API key from the encrypted vault."""
        try:
            from shibaclaw.security.credential_manager import get_credential_manager
            vault_key = get_credential_manager().get_secret("tools", "web_search.api_key")
            if vault_key and isinstance(vault_key, str):
                return vault_key
        except Exception:
            pass
        return ""


class AudioConfig(Base):
    """Configuration for Speech capabilities (STT/TTS)."""

    provider_url: str | None = None
    model: str = "whisper-large-v3-turbo"
    tts_enabled: bool = False
    tts_provider: str = "browser"
    tts_voice: str = "en_female"
    tts_speed: float = 1.0
    tts_lang: str = "en"
    tts_model_path: str | None = None

    def resolve_api_key(self) -> str | None:
        """Return the API key from the encrypted vault."""
        try:
            from shibaclaw.security.credential_manager import get_credential_manager
            vault_key = get_credential_manager().get_secret("audio", "api_key")
            if vault_key and isinstance(vault_key, str):
                return vault_key
        except Exception:
            pass
        return None


class WebToolsConfig(Base):
    """Web tools configuration."""

    proxy: str | None = None
    search: WebSearchConfig = Field(default_factory=WebSearchConfig)


class ExecToolConfig(Base):
    """Shell exec tool configuration."""

    enable: bool = True
    timeout: int = 0
    path_append: str = ""
    install_audit: bool = True
    install_audit_timeout: int = 0
    install_audit_block_severity: str = "high"


class VerificationCheckConfig(Base):
    """An operator-configured command; commands are never supplied by a model."""

    name: str = Field(min_length=1, max_length=120)
    command: str = Field(min_length=1, max_length=2000)
    timeout: int = Field(default=120, ge=1, le=600)


class VerificationProjectConfig(Base):
    path: str = Field(default=".", min_length=1)
    checks: list[VerificationCheckConfig] = Field(min_length=1, max_length=10)


class VerificationConfig(Base):
    projects: dict[str, VerificationProjectConfig] = Field(default_factory=dict)


class RagConfig(Base):
    """RAG (Retrieval-Augmented Generation) configuration."""

    provider: str = "local"  # "local", "gemini", "openrouter", "openai"
    api_base: str = ""
    model: str = ""

    def resolve_api_key(self) -> str | None:
        """Return the dedicated RAG API key from the encrypted vault."""
        try:
            from shibaclaw.security.credential_manager import get_credential_manager
            vault_key = get_credential_manager().get_secret("rag", "api_key")
            if vault_key and isinstance(vault_key, str):
                return vault_key
        except Exception:
            pass
        return None


class MCPOAuthConfig(Base):
    """
    OAuth 2.0 Authorization Code + PKCE configuration for a remote MCP server.

    Example config.json::

        "mcp_servers": {
          "notion": {
            "type": "streamableHttp",
            "url": "https://mcp.notion.com/mcp",
            "oauth": {
              "authUrl": "https://api.notion.com/v1/oauth/authorize",
              "tokenUrl": "https://api.notion.com/v1/oauth/token",
              "clientId": "<your-notion-integration-client-id>",
              "scopes": ["read_content", "update_content"]
            }
          }
        }
    """

    auth_url: str = Field(..., description="Provider's authorisation endpoint URL.")
    token_url: str = Field(..., description="Provider's token exchange endpoint URL.")
    client_id: str = Field(..., description="OAuth application client ID.")
    scopes: list[str] = Field(default_factory=list)
    callback_timeout: float = Field(default=0.0)

    def resolve_client_secret(self, server_name: str) -> str | None:
        """Return the client secret from the encrypted vault."""
        try:
            from shibaclaw.security.credential_manager import get_credential_manager
            vault_secret = get_credential_manager().get_secret("mcp_servers", f"{server_name}.client_secret")
            if vault_secret and isinstance(vault_secret, str):
                return vault_secret
        except Exception:
            pass
        return None


class MCPServerConfig(Base):
    """MCP server connection configuration (stdio or HTTP)."""

    type: Literal["stdio", "sse", "streamableHttp"] | None = None
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    oauth: MCPOAuthConfig | None = Field(default=None)
    tool_timeout: int = 0
    enabled_tools: list[str] = Field(default_factory=lambda: ["*"])
    klavis_app: str | None = Field(default=None, description="Connected App ID on Klavis Strata.")


class ToolsConfig(Base):
    """Tools configuration."""

    web: WebToolsConfig = Field(default_factory=WebToolsConfig)
    exec: ExecToolConfig = Field(default_factory=ExecToolConfig)
    verification: VerificationConfig = Field(default_factory=VerificationConfig)
    restrict_to_workspace: bool = True
    mcp_servers: dict[str, MCPServerConfig] = Field(default_factory=dict)


class DesktopConfig(Base):
    """Desktop / native-launcher preferences."""

    close_behavior: str = "hide"
    start_hidden: bool = False
    auto_start_enabled: bool = False
    window_width: int = 920
    window_height: int = 1048


class ConnectedAppsConfig(Base):
    """Connected Apps (Klavis Strata) state storage.

    All dynamic keys (app states, __strata__, __backend__) are stored as Pydantic
    extra fields.
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="allow",
    )

    def get_extra(self, key: str) -> Any:
        """Helper to retrieve a dynamic extra field by key."""
        return self.model_extra.get(key) if self.model_extra else None


class Config(BaseSettings):
    """Root configuration for shibaclaw."""

    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)
    provider_endpoints: dict[
        Annotated[str, Field(pattern=r"^endpoint_[a-z0-9][a-z0-9_-]*$")], ProviderEndpointConfig
    ] = Field(default_factory=dict)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    desktop: DesktopConfig = Field(default_factory=DesktopConfig)
    rag: RagConfig = Field(default_factory=RagConfig)
    connected_apps: ConnectedAppsConfig = Field(
        default_factory=ConnectedAppsConfig,
        description="Connected Apps state — app OAuth status and Klavis Strata session metadata.",
    )
    apps: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="Installed Apps marketplace state and metadata.",
    )

    @property
    def workspace_path(self) -> Path:
        """Get expanded workspace path."""
        return Path(self.agents.defaults.workspace).expanduser()

    @staticmethod
    def _provider_has_credentials(
        provider: "ProviderConfig | None", spec: "ProviderSpec | None"
    ) -> bool:
        if not provider or not provider.enabled:
            return False
        if spec:
            resolved = provider.resolve_api_key(spec.name)
            if resolved:
                return True
        return bool(spec and spec.env_key and os.environ.get(spec.env_key))

    def _match_provider(
        self, model: str | None = None
    ) -> "tuple[ProviderConfig | None, str | None]":
        from shibaclaw.thinkers.registry import PROVIDERS

        model_value = (model or self.agents.defaults.model).strip()
        endpoint_id = model_value.split("/", 1)[0]
        if endpoint_id.startswith("endpoint_"):
            endpoint = self.provider_endpoints.get(endpoint_id)
            return (endpoint, endpoint_id) if endpoint and endpoint.enabled else (None, None)

        forced = self.agents.defaults.provider
        if forced != "auto":
            p = self.provider_endpoints.get(forced) or getattr(self.providers, forced, None)
            return (p, forced) if p and p.enabled else (None, None)

        model_lower = model_value.lower()
        model_normalized = model_lower.replace("-", "_")
        model_prefix = model_lower.split("/", 1)[0] if "/" in model_lower else ""
        normalized_prefix = model_prefix.replace("-", "_")

        def _kw_matches(kw: str) -> bool:
            kw = kw.lower()
            return kw in model_lower or kw.replace("-", "_") in model_normalized

        def _get_valid_provider(spec: "ProviderSpec") -> "ProviderConfig | None":
            p = getattr(self.providers, spec.name, None)
            if p and p.enabled and (p.api_base or spec.is_oauth or spec.is_local or self._provider_has_credentials(p, spec)):
                return p
            return None

        if model_prefix:
            for spec in PROVIDERS:
                if normalized_prefix == spec.name:
                    configured = getattr(self.providers, spec.name, None)
                    if configured and not configured.enabled:
                        return None, None
                    p = _get_valid_provider(spec)
                    if p:
                        return p, spec.name

        for spec in PROVIDERS:
            if any(_kw_matches(kw) for kw in spec.keywords):
                p = _get_valid_provider(spec)
                if p:
                    return p, spec.name

        local_fallback: "tuple[ProviderConfig, str] | None" = None
        for spec in PROVIDERS:
            if not spec.is_local:
                continue
            p = getattr(self.providers, spec.name, None)
            if not (p and p.enabled and p.api_base):
                continue
            if spec.detect_by_base_keyword and spec.detect_by_base_keyword in p.api_base:
                return p, spec.name
            if local_fallback is None:
                local_fallback = (p, spec.name)
        if local_fallback:
            return local_fallback

        for spec in PROVIDERS:
            if spec.is_oauth:
                continue
            p = getattr(self.providers, spec.name, None)
            if p and p.enabled and (p.api_base or self._provider_has_credentials(p, spec)):
                return p, spec.name
        for endpoint_id, endpoint in self.provider_endpoints.items():
            if endpoint.enabled and (endpoint.api_base or endpoint.resolve_api_key(endpoint_id)):
                return endpoint, endpoint_id
        return None, None

    def get_provider(self, model: str | None = None) -> "ProviderConfig | None":
        p, _ = self._match_provider(model)
        return p

    def get_provider_name(self, model: str | None = None) -> "str | None":
        _, name = self._match_provider(model)
        return name

    def get_api_key(self, model: str | None = None) -> "str | None":
        p, name = self._match_provider(model)
        if not p:
            return None
        return p.resolve_api_key(name or "") or None

    def get_api_base(self, model: str | None = None) -> "str | None":
        from shibaclaw.thinkers.registry import find_by_name

        p, name = self._match_provider(model)
        if p and p.api_base:
            return p.api_base
        if name:
            endpoint = self.provider_endpoints.get(name)
            spec = find_by_name(endpoint.provider if endpoint else name)
            if (
                spec
                and spec.default_api_base
                and (spec.is_gateway or spec.is_local or spec.name == "gemini")
            ):
                return spec.default_api_base
        return None

    model_config = SettingsConfigDict(
        env_prefix="SHIBACLAW_",
        env_nested_delimiter="__",
        extra="ignore",
        alias_generator=to_camel,
        populate_by_name=True,
    )
