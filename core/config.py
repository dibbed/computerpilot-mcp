"""Runtime configuration and path handling."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from core.authority_schema import state_database

if TYPE_CHECKING:
    from core.extensions.models import ExtensionLimits

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return min(max(value, minimum), maximum)


def _env_path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    return Path(raw).resolve() if raw else default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().casefold() not in {"0", "false", "no", "off", ""}


_DEFAULT_STATE_DIR = _env_path("MCP_RUNTIME_STATE_DIR", PROJECT_ROOT / ".agent_state")
_DEFAULT_MEMORY_DIR = _env_path("MCP_RUNTIME_MEMORY_DIR", PROJECT_ROOT / "memory")


@dataclass(frozen=True, slots=True)
class Settings:
    """Small immutable runtime configuration."""

    server_name: str = "ali_windows_agent_mcp"
    version: str = "0.12.0-rc.1"
    tool_profile: str = os.getenv("MCP_TOOL_PROFILE", "full")
    authority_mode: str = os.getenv("MCP_AUTHORITY_MODE", "split").strip().casefold()
    native_read_batch_enabled: bool = os.getenv("MCP_NATIVE_READ_BATCH_ENABLED", "").strip().casefold() in {"1", "true", "yes", "on"}
    extensions_enabled: bool = os.getenv("MCP_EXTENSIONS_ENABLED", "").strip().casefold() in {"1", "true", "yes", "on"}
    extensions_config: str | None = os.getenv("MCP_EXTENSIONS_CONFIG")
    persistent_enabled: bool = _env_bool("MCP_LSP_PERSISTENT_ENABLED", False)
    providers_config: str | None = os.getenv("MCP_LSP_PROVIDERS_CONFIG")
    interaction_preview_enabled: bool = _env_bool("MCP_INTERACTION_PREVIEW", False)
    execution_router_enabled: bool = _env_bool("MCP_EXECUTION_ROUTER_ENABLED", True)
    execution_router_policy: str = os.getenv("MCP_EXECUTION_ROUTER_POLICY", "deterministic-v1").strip().casefold() or "deterministic-v1"
    execution_router_explain: bool = _env_bool("MCP_EXECUTION_ROUTER_EXPLAIN", True)
    default_list_limit: int = _env_int("MCP_DEFAULT_LIST_LIMIT", 50, 1, 500)
    max_list_limit: int = _env_int("MCP_MAX_LIST_LIMIT", 500, 10, 5_000)
    max_file_write_chars: int = _env_int("MCP_MAX_FILE_WRITE_CHARS", 2_000_000, 1_024, 20_000_000)
    ast_cache_max_files: int = _env_int("MCP_AST_CACHE_MAX_FILES", 10_000, 1, 50_000)
    ast_cache_max_bytes: int = _env_int("MCP_AST_CACHE_MAX_BYTES", 64 * 1_024 * 1_024, 1_024, 2 * 1_024 * 1_024 * 1_024)
    search_snapshot_ttl_sec: int = _env_int("MCP_SEARCH_SNAPSHOT_TTL_SEC", 180, 30, 3_600)
    search_snapshot_max_bytes: int = _env_int("MCP_SEARCH_SNAPSHOT_MAX_BYTES", 128 * 1_024 * 1_024, 1_024, 2 * 1_024 * 1_024 * 1_024)
    search_snapshot_max_count: int = _env_int("MCP_SEARCH_SNAPSHOT_MAX_COUNT", 32, 1, 1_024)
    browser_idle_sec: int = _env_int("MCP_BROWSER_IDLE_SEC", 900, 1, 86_400)
    browser_pool_idle_sec: int = _env_int("MCP_BROWSER_POOL_IDLE_SEC", 120, 1, 86_400)
    browser_max_sessions: int = _env_int("MCP_BROWSER_MAX_SESSIONS", 20, 1, 1_000)
    browser_max_pools: int = _env_int("MCP_BROWSER_MAX_POOLS", 6, 1, 32)
    browser_semantic_max_nodes: int = _env_int("MCP_BROWSER_SEMANTIC_MAX_NODES", 500, 10, 5_000)
    browser_semantic_max_bytes: int = _env_int("MCP_BROWSER_SEMANTIC_MAX_BYTES", 256 * 1_024, 4_096, 4 * 1_024 * 1_024)
    browser_download_max_bytes: int = _env_int(
        "MCP_BROWSER_DOWNLOAD_MAX_BYTES",
        512 * 1_024 * 1_024,
        1_024,
        10 * 1_024 * 1_024 * 1_024,
    )
    vision_max_bytes: int = _env_int("MCP_VISION_MAX_BYTES", 8 * 1_024 * 1_024, 262_144, 64 * 1_024 * 1_024)
    vision_jpeg_quality: int = _env_int("MCP_VISION_JPEG_QUALITY", 88, 40, 95)
    max_running_jobs: int = _env_int("MCP_MAX_RUNNING_JOBS", 4, 1, 256)
    adaptive_job_capacity: bool = _env_bool("MCP_ADAPTIVE_JOB_CAPACITY", False)
    max_command_workers: int = _env_int("MCP_MAX_COMMAND_WORKERS", 40, 1, 256)
    workflow_dag_enabled: bool = _env_bool("MCP_WORKFLOW_DAG_ENABLED", False)
    workflow_max_parallel_steps: int = _env_int("MCP_WORKFLOW_MAX_PARALLEL_STEPS", 16, 1, 16)
    max_running_workflow_steps: int = _env_int("MCP_MAX_RUNNING_WORKFLOW_STEPS", 16, 1, 256)
    max_running_analyzers: int = _env_int("MCP_MAX_RUNNING_ANALYZERS", 3, 1, 64)
    max_runtime_admission_records: int = _env_int("MCP_MAX_RUNTIME_ADMISSION_RECORDS", 10_000, 1, 100_000)
    supervisor_drain_sec: int = _env_int("MCP_SUPERVISOR_DRAIN_SEC", 15, 1, 300)
    supervisor_watchdog_drain_sec: int = _env_int("MCP_SUPERVISOR_WATCHDOG_DRAIN_SEC", 2, 1, 30)
    transport_upstream_idle_sec: int = _env_int("MCP_TRANSPORT_UPSTREAM_IDLE_SEC", 300, 30, 86_400)
    tunnel_poll_stall_grace_sec: int = _env_int("MCP_TUNNEL_POLL_STALL_GRACE_SEC", 15, 1, 300)
    tunnel_poll_outage_sec: int = _env_int("MCP_TUNNEL_POLL_OUTAGE_SEC", 180, 30, 3600)
    tunnel_poll_stall_confirmations: int = _env_int("MCP_TUNNEL_POLL_STALL_CONFIRMATIONS", 3, 1, 20)
    tunnel_poll_watchdog_enabled: bool = _env_bool("MCP_TUNNEL_POLL_WATCHDOG", True)
    mcp_tool_stall_sec: int = _env_int("MCP_TOOL_STALL_SEC", 3_600, 60, 86_400)
    transport_history_interval_sec: int = _env_int("MCP_TRANSPORT_HISTORY_INTERVAL_SEC", 60, 5, 3_600)
    audit_batch_size: int = _env_int("MCP_AUDIT_BATCH_SIZE", 64, 1, 1_024)
    audit_flush_ms: int = _env_int("MCP_AUDIT_FLUSH_MS", 50, 1, 5_000)
    audit_queue_max: int = _env_int("MCP_AUDIT_QUEUE_MAX", 2_048, 64, 100_000)
    audit_max_file_bytes: int = _env_int("MCP_AUDIT_MAX_FILE_BYTES", 8 * 1_024 * 1_024, 65_536, 1_073_741_824)
    audit_keep_files: int = _env_int("MCP_AUDIT_KEEP_FILES", 5, 1, 100)
    backup_max_bytes: int = _env_int("MCP_BACKUP_MAX_BYTES", 256 * 1_024 * 1_024, 0, 100 * 1_024 * 1_024 * 1_024)
    backup_max_count: int = _env_int("MCP_BACKUP_MAX_COUNT", 0, 0, 1_000_000)
    backup_max_age_days: int = _env_int("MCP_BACKUP_MAX_AGE_DAYS", 30, 0, 3_650)
    backup_cleanup_interval_sec: int = _env_int("MCP_BACKUP_CLEANUP_INTERVAL_SEC", 5, 1, 3_600)
    artifact_max_bytes: int = _env_int("MCP_ARTIFACT_MAX_BYTES", 512 * 1_024 * 1_024, 0, 100 * 1_024 * 1_024 * 1_024)
    artifact_max_age_hours: int = _env_int("MCP_ARTIFACT_MAX_AGE_HOURS", 168, 0, 24 * 3_650)
    artifact_max_count: int = _env_int("MCP_ARTIFACT_MAX_COUNT", 512, 0, 1_000_000)
    artifact_cleanup_interval_sec: int = _env_int("MCP_ARTIFACT_CLEANUP_INTERVAL_SEC", 5, 1, 3_600)
    job_history_max_age_days: int = _env_int("MCP_JOB_HISTORY_MAX_AGE_DAYS", 30, 0, 3_650)
    job_history_max_count: int = _env_int("MCP_JOB_HISTORY_MAX_COUNT", 1_000, 0, 1_000_000)
    job_history_max_bytes: int = _env_int("MCP_JOB_HISTORY_MAX_BYTES", 1 * 1_024 * 1_024 * 1_024, 0, 100 * 1_024 * 1_024 * 1_024)
    job_history_cleanup_interval_sec: int = _env_int("MCP_JOB_HISTORY_CLEANUP_INTERVAL_SEC", 30, 1, 86_400)
    workflow_history_max_count: int = _env_int("MCP_WORKFLOW_HISTORY_MAX_COUNT", 1_000, 0, 1_000_000)
    workflow_history_max_age_days: int = _env_int("MCP_WORKFLOW_HISTORY_MAX_AGE_DAYS", 30, 0, 3_650)
    workflow_db_warn_bytes: int = _env_int("MCP_WORKFLOW_DB_WARN_BYTES", 256 * 1_024 * 1_024, 1_024, 100 * 1_024 * 1_024 * 1_024)
    workflow_cleanup_interval_sec: int = _env_int("MCP_WORKFLOW_CLEANUP_INTERVAL_SEC", 300, 1, 86_400)
    state_dir: Path = _DEFAULT_STATE_DIR
    memory_dir: Path = _DEFAULT_MEMORY_DIR

    @property
    def extension_limits(self) -> ExtensionLimits:
        from core.extensions.models import LIMITS

        return LIMITS

    @property
    def audit_log(self) -> Path:
        return self.state_dir / "audit.jsonl"

    @property
    def backup_dir(self) -> Path:
        return self.state_dir / "backups"

    @property
    def screenshot_dir(self) -> Path:
        return self.state_dir / "screenshots"

    @property
    def search_snapshot_dir(self) -> Path:
        return self.state_dir / "search_snapshots"

    @property
    def browser_download_dir(self) -> Path:
        return self.state_dir / "browser_downloads"

    @property
    def document_lock_dir(self) -> Path:
        return self.state_dir / "document_locks"

    @property
    def workflow_db(self) -> Path:
        return state_database(self.state_dir, self.authority_mode, "workflows")

    @property
    def job_db(self) -> Path:
        return state_database(self.state_dir, self.authority_mode, "jobs")

    def resource_budgets(self) -> dict[str, int]:
        """Expose configured resource ceilings from one immutable source of truth."""

        return {
            "ast_cache_max_files": self.ast_cache_max_files,
            "ast_cache_max_bytes": self.ast_cache_max_bytes,
            "search_snapshot_ttl_sec": self.search_snapshot_ttl_sec,
            "search_snapshot_max_count": self.search_snapshot_max_count,
            "search_snapshot_max_bytes": self.search_snapshot_max_bytes,
            "browser_idle_sec": self.browser_idle_sec,
            "browser_pool_idle_sec": self.browser_pool_idle_sec,
            "browser_max_sessions": self.browser_max_sessions,
            "browser_max_pools": self.browser_max_pools,
            "browser_semantic_max_nodes": self.browser_semantic_max_nodes,
            "browser_semantic_max_bytes": self.browser_semantic_max_bytes,
            "browser_download_max_bytes": self.browser_download_max_bytes,
            "vision_max_bytes": self.vision_max_bytes,
            "max_running_jobs": self.max_running_jobs,
            "max_command_workers": self.max_command_workers,
            "workflow_dag_enabled": self.workflow_dag_enabled,
            "workflow_max_parallel_steps": self.workflow_max_parallel_steps,
            "max_running_workflow_steps": self.max_running_workflow_steps,
            "max_running_analyzers": self.max_running_analyzers,
            "max_runtime_admission_records": self.max_runtime_admission_records,
            "artifact_max_count": self.artifact_max_count,
            "artifact_max_bytes": self.artifact_max_bytes,
            "artifact_max_age_hours": self.artifact_max_age_hours,
            "backup_max_bytes": self.backup_max_bytes,
            "backup_max_count": self.backup_max_count,
            "backup_max_age_days": self.backup_max_age_days,
            "job_history_max_count": self.job_history_max_count,
            "job_history_max_bytes": self.job_history_max_bytes,
            "job_history_max_age_days": self.job_history_max_age_days,
            "workflow_history_max_count": self.workflow_history_max_count,
            "workflow_history_max_age_days": self.workflow_history_max_age_days,
            "workflow_db_warn_bytes": self.workflow_db_warn_bytes,
            "audit_max_file_bytes": self.audit_max_file_bytes,
            "audit_keep_files": self.audit_keep_files,
        }


SETTINGS = Settings()


def ensure_runtime_dirs() -> None:
    """Create local state directories without touching user project paths."""

    # Reject mixed or unprepared layouts before creating runtime state.
    _ = SETTINGS.job_db, SETTINGS.workflow_db
    for path in (
        SETTINGS.state_dir,
        SETTINGS.backup_dir,
        SETTINGS.screenshot_dir,
        SETTINGS.search_snapshot_dir,
        SETTINGS.browser_download_dir,
        SETTINGS.document_lock_dir,
        SETTINGS.memory_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)


def resolve_path(value: str | Path, *, base: str | Path | None = None) -> Path:
    """Resolve absolute or project-relative paths without restricting full access."""

    expanded = Path(os.path.expandvars(os.path.expanduser(str(value))))
    if not expanded.is_absolute():
        root = Path(base) if base is not None else PROJECT_ROOT
        expanded = root / expanded
    return expanded.resolve(strict=False)
