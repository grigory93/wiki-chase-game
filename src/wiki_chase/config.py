"""Application settings loaded from environment variables."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for Wiki Chase."""

    model_config = SettingsConfigDict(
        env_prefix="WIKI_CHASE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = Field(default="0.0.0.0")  # noqa: S104
    app_port: int = Field(default=8000, ge=1, le=65535)

    # Strict allowlisted English Wikipedia Action API URL
    # Source: https://www.mediawiki.org/wiki/API:Main_page
    wiki_api_url: str = Field(default="https://en.wikipedia.org/w/api.php")
    # Descriptive Wikimedia-compliant User-Agent
    # Source: https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy
    wiki_user_agent: str = Field(
        default=(
            "WikiChase/0.1 "
            "(https://github.com/grigory93/wiki-chase-game; contact: wikigame@example.com)"
        )
    )
    wiki_request_timeout_seconds: float = Field(default=10.0, gt=0)
    wiki_max_retries: int = Field(default=2, ge=0, le=5)
    wiki_retry_backoff_seconds: float = Field(default=0.3, ge=0.0, le=5.0)
    wiki_cache_max_entries: int = Field(default=200, ge=10)
    wiki_cache_ttl_seconds: int = Field(default=1800, ge=60)

    min_outgoing_links: int = Field(default=10, ge=1)
    min_incoming_links: int = Field(default=10, ge=1)

    countdown_seconds: int = Field(default=3, ge=0, le=10)
    room_idle_ttl_seconds: int = Field(default=7200, ge=60)
    empty_room_ttl_seconds: int = Field(default=180, ge=30)
    room_cleanup_interval_seconds: int = Field(default=300, ge=10)
    max_rooms: int = Field(default=100, ge=1)
    max_players_per_room: int = Field(default=20, ge=2)
    max_moves_per_team: int = Field(default=500, ge=10)
    # Team Chess: cap on one Wikipedia fetch while the clock is paused, and on the total
    # pause time refunded per turn (bounds clock stalling via repeatedly failing links).
    chess_fetch_timeout_seconds: float = Field(default=15.0, gt=0.0, le=60.0)
    chess_max_pause_refund_ms_per_turn: int = Field(default=30_000, ge=0, le=300_000)
    max_wiki_response_bytes: int = Field(default=10 * 1024 * 1024, ge=65536)
    max_ws_message_bytes: int = Field(default=16384, ge=1024)
    ws_join_timeout_seconds: float = Field(default=10.0, gt=0.0, le=120.0)
    max_ws_connections_per_room: int = Field(default=28, ge=3, le=100)
    enable_openapi_docs: bool = Field(default=False)

    # Optional isolated access gate (disabled when both are empty)
    access_code: str = Field(default="")
    access_code_file: str = Field(default="")
    access_cookie_ttl_seconds: int = Field(default=2592000, ge=60)
    room_access_cookie_ttl_seconds: int = Field(default=14400, ge=60)
