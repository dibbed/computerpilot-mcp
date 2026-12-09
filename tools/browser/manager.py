"""Long-lived, lazily imported Playwright sessions."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from core.config import SETTINGS
from core.errors import ToolError

BrowserName = Literal["chromium", "firefox", "webkit"]


@dataclass(frozen=True, slots=True)
class PoolKey:
    browser_name: BrowserName
    headless: bool
    launch_config: tuple[tuple[str, str], ...] = ()


@dataclass(slots=True)
class BrowserPool:
    key: PoolKey
    browser: Any
    active_contexts: int = 0
    pending_contexts: int = 0
    last_used: float = 0.0
    dead: bool = False


@dataclass(slots=True)
class Session:
    pool_key: PoolKey
    context: Any
    page: Any
    browser_name: BrowserName
    headless: bool
    last_used: float = 0.0
    pool: BrowserPool | None = None
    stale: bool = False
    generation: int = 0
    semantic_refs: dict[str, dict[str, Any]] = field(default_factory=dict)
    page_refs: dict[str, Any] = field(default_factory=dict)
    next_page_id: int = 1
    scope_token: str | None = field(default=None, repr=False)


class BrowserManager:
    def __init__(
        self,
        *,
        session_idle_sec: float | None = None,
        pool_idle_sec: float | None = None,
        max_sessions: int | None = None,
        max_pools: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._playwright: Any = None
        self._sessions: dict[str, Session] = {}
        self._pools: dict[PoolKey, BrowserPool] = {}
        self._runtime_lock = asyncio.Lock()
        self._pool_lock = asyncio.Lock()
        self._capacity_lock = asyncio.Lock()
        self._cleanup_lock = asyncio.Lock()
        self._lifecycle_lock = asyncio.Lock()
        self._lifecycle_users = 0
        self._shutdown_incomplete = False
        self._session_locks: dict[str, tuple[asyncio.Lock, int]] = {}
        self._cleanup_task: asyncio.Task[None] | None = None
        self._pending_sessions = 0
        self._semantic_snapshots_total = 0
        self._semantic_snapshot_ms_total = 0.0
        self._semantic_snapshot_nodes_total = 0
        self._semantic_snapshot_truncations = 0
        self._semantic_action_success = 0
        self._semantic_action_failure = 0
        self._semantic_stale_ref_failures = 0
        self._browser_download_bytes = 0
        self._session_idle_sec = float(SETTINGS.browser_idle_sec if session_idle_sec is None else session_idle_sec)
        self._pool_idle_sec = float(SETTINGS.browser_pool_idle_sec if pool_idle_sec is None else pool_idle_sec)
        self._max_sessions = SETTINGS.browser_max_sessions if max_sessions is None else max_sessions
        self._max_pools = SETTINGS.browser_max_pools if max_pools is None else max_pools
        if self._max_sessions < 1 or self._max_pools < 1:
            raise ValueError("Browser session and pool budgets must be positive.")
        self._cleanup_interval_sec = max(0.01, min(30.0, self._session_idle_sec / 2, self._pool_idle_sec / 2))
        self._clock = clock

    async def start_lifespan(self) -> None:
        async with self._lifecycle_lock:
            if self._shutdown_incomplete:
                await self._shutdown_resources()
                self._shutdown_incomplete = False
            self._lifecycle_users += 1

    async def stop_lifespan(self) -> None:
        async with self._lifecycle_lock:
            if self._lifecycle_users < 1:
                raise RuntimeError("Browser runtime lifecycle is not active.")
            self._lifecycle_users -= 1
            if self._lifecycle_users == 0:
                self._shutdown_incomplete = True
                await self._shutdown_resources()
                self._shutdown_incomplete = False

    async def _shutdown_resources(self) -> None:
        task = self._cleanup_task
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self._cleanup_task is task:
                self._cleanup_task = None
        async with self._cleanup_lock:
            failed = False
            for session_id in set(self._sessions) | set(self._session_locks):
                async with self.session(session_id, touch=False, allow_shutdown=True):
                    session = self._sessions.get(session_id)
                    if session is not None:
                        try:
                            await self._close_session_context(session)
                        except Exception:
                            failed = True
            for pool in list(self._pools.values()):
                try:
                    await pool.browser.close()
                except Exception:
                    failed = True
            async with self._runtime_lock:
                if self._playwright is not None:
                    try:
                        await self._playwright.stop()
                    except Exception:
                        raise RuntimeError("Browser resource shutdown was incomplete.") from None
                    self._playwright = None
            if failed:
                raise RuntimeError("Browser resource shutdown was incomplete.")
            self._sessions.clear()
            self._pools.clear()

    def _touch_session(self, session_id: str) -> None:
        session = self._sessions.get(session_id)
        if session is not None:
            session.last_used = self._clock()

    @asynccontextmanager
    async def session(
        self, session_id: str, *, touch: bool = True, allow_shutdown: bool = False, scope_token: str | None = None,
    ) -> AsyncIterator[None]:
        if self._shutdown_incomplete and not allow_shutdown:
            raise ToolError("browser_runtime_stopping", "Browser runtime cleanup is in progress.")
        # Map bookkeeping has no await and is atomic on the owning event loop.
        lock, users = self._session_locks.get(session_id, (asyncio.Lock(), 0))
        self._session_locks[session_id] = (lock, users + 1)
        try:
            async with lock:
                existing = self._sessions.get(session_id)
                if (not allow_shutdown and existing is not None and existing.scope_token is not None
                        and existing.scope_token != scope_token):
                    raise ToolError("browser_session_owner_required", "This session is reserved for its interaction owner.")
                if self._shutdown_incomplete and not allow_shutdown:
                    raise ToolError("browser_runtime_stopping", "Browser runtime cleanup is in progress.")
                if touch:
                    self._touch_session(session_id)
                try:
                    yield
                finally:
                    if touch:
                        self._touch_session(session_id)
        finally:
            users = self._session_locks[session_id][1] - 1
            if users:
                self._session_locks[session_id] = (lock, users)
            else:
                del self._session_locks[session_id]

    async def _runtime(self) -> Any:
        async with self._runtime_lock:
            if self._playwright is not None:
                return self._playwright
            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:
                raise ToolError(
                    "playwright_not_installed",
                    "Optional Playwright support is not installed.",
                    hint=(
                        "Run .venv\\Scripts\\python.exe -m pip install -r requirements-browser.txt, "
                        "then python -m playwright install chromium."
                    ),
                ) from exc
            self._playwright = await async_playwright().start()
            return self._playwright

    @staticmethod
    def _pool_key(browser_name: BrowserName, headless: bool) -> PoolKey:
        # launch_config is intentionally part of PoolKey so future launch-affecting
        # options cannot accidentally reuse an incompatible browser process.
        return PoolKey(browser_name=browser_name, headless=headless)

    @staticmethod
    def _browser_connected(browser: Any) -> bool:
        checker = getattr(browser, "is_connected", None)
        if checker is None:
            return True
        try:
            return bool(checker())
        except Exception:
            return False

    @staticmethod
    def _page_closed(page: Any) -> bool:
        checker = getattr(page, "is_closed", None)
        if checker is None:
            return False
        try:
            return bool(checker())
        except Exception:
            return True

    def _mark_pool_dead(self, pool: BrowserPool) -> None:
        if pool.dead:
            return
        pool.dead = True
        if self._pools.get(pool.key) is pool:
            self._pools.pop(pool.key, None)
        for session in self._sessions.values():
            if session.pool is pool:
                session.stale = True

    def _watch_pool(self, pool: BrowserPool) -> None:
        on = getattr(pool.browser, "on", None)
        if not callable(on):
            return
        try:
            on("disconnected", lambda *args: self._mark_pool_dead(pool))
        except Exception:
            pass

    def _session_usable(self, session: Session) -> bool:
        if session.stale:
            return False
        if self._page_closed(session.page):
            session.stale = True
            return False
        pool = session.pool
        if pool is None:
            return True
        if pool.dead or self._pools.get(pool.key) is not pool or not self._browser_connected(pool.browser):
            self._mark_pool_dead(pool)
            session.stale = True
            return False
        return True

    def _ensure_cleanup_task(self) -> None:
        if self._cleanup_task is None or self._cleanup_task.done():
            self._cleanup_task = asyncio.create_task(self._cleanup_loop(), name="browser-idle-cleanup")

    async def _cleanup_loop(self) -> None:
        try:
            while self._pools or self._sessions:
                await asyncio.sleep(self._cleanup_interval_sec)
                await self.cleanup_idle()
        except asyncio.CancelledError:
            raise
        finally:
            current = asyncio.current_task()
            if self._cleanup_task is current:
                self._cleanup_task = None

    async def _acquire_pool_for_context(self, browser_name: BrowserName, headless: bool) -> BrowserPool:
        key = self._pool_key(browser_name, headless)
        runtime = await self._runtime()
        async with self._pool_lock:
            existing = self._pools.get(key)
            if existing is not None and (existing.dead or not self._browser_connected(existing.browser)):
                self._mark_pool_dead(existing)
                existing = None
            if existing is not None:
                existing.pending_contexts += 1
                existing.last_used = self._clock()
                return existing
            if len(self._pools) >= self._max_pools:
                raise ToolError(
                    "browser_pool_limit",
                    f"Browser pool limit reached ({self._max_pools}).",
                    hint="Close unused browser sessions or wait for idle pool cleanup before retrying.",
                )
            try:
                browser = await getattr(runtime, browser_name).launch(headless=headless)
            except Exception as exc:
                message = str(exc)
                if "Executable doesn't exist" in message or "playwright install" in message:
                    raise ToolError(
                        "browser_runtime_missing",
                        f"{browser_name} runtime is not installed.",
                        hint=f"Run .venv\\Scripts\\python.exe -m playwright install {browser_name}.",
                    ) from exc
                raise
            pool = BrowserPool(
                key=key,
                browser=browser,
                pending_contexts=1,
                last_used=self._clock(),
            )
            self._pools[key] = pool
            self._watch_pool(pool)
            self._ensure_cleanup_task()
            return pool

    async def _new_session(
        self,
        *,
        browser_name: BrowserName,
        headless: bool,
    ) -> Session:
        pool = await self._acquire_pool_for_context(browser_name, headless)
        context: Any = None
        try:
            context = await pool.browser.new_context()
            page = await context.new_page()
        except BaseException:
            async with self._pool_lock:
                pool.pending_contexts = max(0, pool.pending_contexts - 1)
                pool.last_used = self._clock()
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            raise

        invalid_pool = False
        async with self._pool_lock:
            pool.pending_contexts = max(0, pool.pending_contexts - 1)
            pool.last_used = self._clock()
            if pool.dead or self._pools.get(pool.key) is not pool or not self._browser_connected(pool.browser):
                self._mark_pool_dead(pool)
                invalid_pool = True
            else:
                pool.active_contexts += 1

        if invalid_pool:
            try:
                await context.close()
            except Exception:
                pass
            raise ToolError(
                "browser_disconnected",
                f"{browser_name} browser disconnected while opening a session.",
                hint="Retry browser_open_page to recreate the browser pool.",
            )

        return Session(
            pool_key=pool.key,
            context=context,
            page=page,
            browser_name=browser_name,
            headless=headless,
            last_used=self._clock(),
            pool=pool,
        )

    async def _close_session_context(self, session: Session, *, suppress_errors: bool = False) -> None:
        close_error: Exception | None = None
        try:
            await session.context.close()
        except Exception as exc:
            close_error = exc
        finally:
            async with self._pool_lock:
                pool = session.pool or self._pools.get(session.pool_key)
                if pool is not None:
                    if pool.active_contexts > 0:
                        pool.active_contexts -= 1
                    pool.last_used = self._clock()
        if close_error is not None and not suppress_errors:
            raise close_error

    @staticmethod
    def _compatible(session: Session, *, browser_name: BrowserName, headless: bool) -> bool:
        return session.pool_key == BrowserManager._pool_key(browser_name, headless)

    @staticmethod
    async def _navigate(session: Session, url: str, *, timeout_ms: int, wait_until: str) -> dict[str, Any]:
        session.page.set_default_timeout(timeout_ms)
        response = await session.page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        session.generation += 1
        session.semantic_refs.clear()
        return {
            "ok": True,
            "url": session.page.url,
            "url_truncated": False,
            "title": await session.page.title(),
            "status": response.status if response else None,
            "browser": session.browser_name,
            "headless": session.headless,
            "generation": session.generation,
        }

    async def open(
        self,
        session_id: str,
        url: str,
        *,
        browser_name: BrowserName,
        headless: bool,
        timeout_ms: int,
        wait_until: str,
        scope_token: str | None = None,
    ) -> dict[str, Any]:
        async with self.session(session_id, scope_token=scope_token):
            existing = self._sessions.get(session_id)
            if existing is not None and existing.scope_token != scope_token:
                raise ToolError("browser_session_owner_required", "Cannot change an existing session owner.")
            if (
                existing is not None
                and self._compatible(existing, browser_name=browser_name, headless=headless)
                and self._session_usable(existing)
            ):
                try:
                    result = await self._navigate(existing, url, timeout_ms=timeout_ms, wait_until=wait_until)
                except Exception as exc:
                    if not self._session_usable(existing):
                        pool = existing.pool
                        browser_alive = pool is None or (not pool.dead and self._browser_connected(pool.browser))
                        if browser_alive:
                            raise ToolError(
                                "browser_session_stale",
                                f"Browser session {session_id!r} lost its page or context.",
                                hint="Retry browser_open_page to recreate the session context.",
                            ) from exc
                        raise ToolError(
                            "browser_disconnected",
                            f"Browser session {session_id!r} lost its browser process.",
                            hint="Retry browser_open_page to recreate the browser pool.",
                        ) from exc
                    raise
                existing.last_used = self._clock()
                return {"session_id": session_id, **result}

            reserved_slot = False
            if existing is None:
                if len(self._sessions) + self._pending_sessions >= self._max_sessions:
                    await self.cleanup_idle()
                async with self._capacity_lock:
                    if len(self._sessions) + self._pending_sessions >= self._max_sessions:
                        raise ToolError(
                            "browser_session_limit",
                            f"Browser session limit reached ({self._max_sessions}).",
                            hint="Close an unused browser session or wait for idle cleanup before retrying.",
                        )
                    self._pending_sessions += 1
                    reserved_slot = True
            try:
                replacement = await self._new_session(browser_name=browser_name, headless=headless)
                replacement.scope_token = scope_token
                try:
                    result = await self._navigate(replacement, url, timeout_ms=timeout_ms, wait_until=wait_until)
                except BaseException:
                    await self._close_session_context(replacement)
                    raise

                # Publish only after the replacement has navigated successfully. This keeps
                # the existing session usable if launch/context/navigation fails.
                replacement.last_used = self._clock()
                self._sessions[session_id] = replacement
                if existing is not None:
                    await self._close_session_context(existing, suppress_errors=True)
                return {"session_id": session_id, **result}
            finally:
                if reserved_slot:
                    async with self._capacity_lock:
                        self._pending_sessions = max(0, self._pending_sessions - 1)

    def page(self, session_id: str) -> Any:
        session = self._sessions.get(session_id)
        if session is None:
            raise ToolError(
                "browser_session_not_found",
                f"Browser session {session_id!r} is not open.",
                hint="Call browser_open_page first.",
            )
        if not self._session_usable(session):
            raise ToolError(
                "browser_session_stale",
                f"Browser session {session_id!r} lost its browser process.",
                hint="Call browser_open_page to recreate the session.",
            )
        return session.page

    def semantic_generation(self, session_id: str) -> int:
        session = self._sessions.get(session_id)
        if session is None:
            raise ToolError(
                "browser_session_not_found",
                f"Browser session {session_id!r} is not open.",
                hint="Call browser_open_page first.",
            )
        if not self._session_usable(session):
            raise ToolError(
                "browser_session_stale",
                f"Browser session {session_id!r} lost its browser process.",
                hint="Call browser_open_page to recreate the session.",
            )
        return session.generation

    def invalidate_semantics(self, session_id: str) -> int:
        session = self._sessions.get(session_id)
        if session is None:
            raise ToolError(
                "browser_session_not_found",
                f"Browser session {session_id!r} is not open.",
                hint="Call browser_open_page first.",
            )
        session.generation += 1
        session.semantic_refs.clear()
        return session.generation

    def remember_semantic_refs(self, session_id: str, generation: int, nodes: list[dict[str, Any]]) -> None:
        session = self._sessions.get(session_id)
        if session is None:
            raise ToolError(
                "browser_session_not_found",
                f"Browser session {session_id!r} is not open.",
                hint="Call browser_open_page first.",
            )
        if generation != session.generation:
            raise ToolError(
                "browser_stale_ref",
                f"Semantic generation {generation} is stale for browser session {session_id!r}.",
                hint="Take a new browser_snapshot before using node references.",
            )
        session.semantic_refs = {
            str(node["ref"]): dict(node)
            for node in nodes
            if isinstance(node, dict) and isinstance(node.get("ref"), str)
        }

    def semantic_ref(self, session_id: str, node_ref: str, generation: int) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise ToolError(
                "browser_session_not_found",
                f"Browser session {session_id!r} is not open.",
                hint="Call browser_open_page first.",
            )
        if generation != session.generation:
            self.record_stale_ref_failure()
            raise ToolError(
                "browser_stale_ref",
                f"Semantic node reference {node_ref!r} belongs to stale generation {generation}.",
                hint="Take a new browser_snapshot and retry with its generation.",
            )
        node = session.semantic_refs.get(node_ref)
        if node is None:
            raise ToolError(
                "browser_ref_not_found",
                f"Semantic node reference {node_ref!r} is not known for generation {generation}.",
                hint="Take a new browser_snapshot or browser_query and use a returned ref.",
            )
        return dict(node)

    def _sync_session_pages(self, session: Session) -> list[tuple[str, Any]]:
        raw_pages = getattr(session.context, "pages", None)
        pages = list(raw_pages) if raw_pages is not None else [session.page]
        pages = [page for page in pages if not self._page_closed(page)]

        for page_id, known_page in list(session.page_refs.items()):
            if not any(known_page is page for page in pages):
                session.page_refs.pop(page_id, None)

        for page in pages:
            if any(known_page is page for known_page in session.page_refs.values()):
                continue
            page_id = f"p{session.next_page_id}"
            session.next_page_id += 1
            session.page_refs[page_id] = page

        if pages and not any(session.page is page for page in pages):
            session.page = pages[0]

        return [
            (page_id, page)
            for page_id, page in session.page_refs.items()
            if any(page is current for current in pages)
        ]

    def _owned_pages(
        self, session_id: str, scope_token: str, current_page: Any, allowed: Callable[[Any], bool],
    ) -> tuple[Session, dict[str, Any]]:
        session = self._sessions.get(session_id)
        if session is None or session.scope_token is None or session.scope_token != scope_token:
            raise ToolError("browser_session_owner_required", "An owned browser session is required.")
        if not self._session_usable(session) or session.page is not current_page or not allowed(current_page):
            raise ToolError("interaction_stale_surface", "The bound browser page or origin changed.")
        raw_pages = getattr(session.context, "pages", None)
        if raw_pages is not None and len(raw_pages) > 64:
            raise ToolError("interaction_tab_limit", "Owned tab enumeration exceeds the supported bound.")
        pages = dict(self._sync_session_pages(session))
        if session.page is not current_page:
            raise ToolError("interaction_stale_surface", "The bound browser page changed.")
        return session, {key: page for key, page in pages.items() if allowed(page)}

    async def list_owned_tabs(
        self, session_id: str, scope_token: str, current_page: Any, allowed: Callable[[Any], bool],
    ) -> tuple[tuple[str, bool], ...]:
        """Internal scoped metadata only; never enumerate another origin's title or URL."""
        async with self.session(session_id, scope_token=scope_token):
            session, pages = self._owned_pages(session_id, scope_token, current_page, allowed)
            return tuple((key, page is session.page) for key, page in pages.items())

    async def select_owned_tab(
        self, session_id: str, scope_token: str, current_page: Any, allowed: Callable[[Any], bool], page_id: str,
    ) -> Any:
        """Logical selection only, not a physical foreground/focus operation."""
        async with self.session(session_id, scope_token=scope_token):
            session, pages = self._owned_pages(session_id, scope_token, current_page, allowed)
            page = pages.get(page_id)
            if page is None:
                raise ToolError("interaction_tab_unavailable", "The tab is missing or outside the allowed origin.")
            session.page = page
            self.invalidate_semantics(session_id)
            return page

    async def tabs(self, session_id: str) -> list[dict[str, Any]]:
        async with self.session(session_id):
            session = self._sessions.get(session_id)
            if session is None:
                raise ToolError(
                    "browser_session_not_found",
                    f"Browser session {session_id!r} is not open.",
                    hint="Call browser_open_page first.",
                )
            items: list[dict[str, Any]] = []
            for page_id, page in self._sync_session_pages(session):
                items.append(
                    {
                        "page_id": page_id,
                        "url": str(getattr(page, "url", "")),
                        "title": str(await page.title()),
                        "active": page is session.page,
                    }
                )
            return items

    async def activate_tab(self, session_id: str, page_id: str) -> dict[str, Any]:
        async with self.session(session_id):
            session = self._sessions.get(session_id)
            if session is None:
                raise ToolError(
                    "browser_session_not_found",
                    f"Browser session {session_id!r} is not open.",
                    hint="Call browser_open_page first.",
                )
            pages = dict(self._sync_session_pages(session))
            page = pages.get(page_id)
            if page is None:
                raise ToolError(
                    "browser_tab_not_found",
                    f"Browser tab {page_id!r} is not available.",
                    hint="List browser_tabs again and use a current page_id.",
                )
            bring_to_front = getattr(page, "bring_to_front", None)
            if callable(bring_to_front):
                await bring_to_front()
            session.page = page
            generation = self.invalidate_semantics(session_id)
            return {
                "ok": True,
                "session_id": session_id,
                "active_page_id": page_id,
                "generation": generation,
                "url": str(getattr(page, "url", "")),
            }

    async def close_tab(self, session_id: str, page_id: str) -> dict[str, Any]:
        async with self.session(session_id):
            session = self._sessions.get(session_id)
            if session is None:
                raise ToolError(
                    "browser_session_not_found",
                    f"Browser session {session_id!r} is not open.",
                    hint="Call browser_open_page first.",
                )
            pages = dict(self._sync_session_pages(session))
            page = pages.get(page_id)
            if page is None:
                raise ToolError(
                    "browser_tab_not_found",
                    f"Browser tab {page_id!r} is not available.",
                    hint="List browser_tabs again and use a current page_id.",
                )
            was_active = page is session.page
            await page.close()
            remaining = self._sync_session_pages(session)
            active_page_id: str | None = None
            if remaining:
                if was_active or not any(session.page is current for _, current in remaining):
                    active_page_id, session.page = remaining[0]
                else:
                    active_page_id = next(
                        (candidate_id for candidate_id, current in remaining if current is session.page),
                        None,
                    )
                session.stale = False
            else:
                session.stale = True
            generation = self.invalidate_semantics(session_id)
            return {
                "ok": True,
                "session_id": session_id,
                "closed": True,
                "page_id": page_id,
                "active_page_id": active_page_id,
                "generation": generation,
            }

    async def close(self, session_id: str, *, scope_token: str | None = None) -> dict[str, Any]:
        async with self.session(session_id, scope_token=scope_token):
            session = self._sessions.pop(session_id, None)
            if session is None:
                return {"ok": True, "session_id": session_id, "closed": False, "reason": "not_found"}
            await self._close_session_context(session, suppress_errors=session.stale)
            return {"ok": True, "session_id": session_id, "closed": True}

    def record_semantic_snapshot(self, *, duration_ms: float, node_count: int, truncated: bool) -> None:
        self._semantic_snapshots_total += 1
        self._semantic_snapshot_ms_total += max(0.0, float(duration_ms))
        self._semantic_snapshot_nodes_total += max(0, int(node_count))
        if truncated:
            self._semantic_snapshot_truncations += 1

    def record_semantic_action(self, *, success: bool) -> None:
        if success:
            self._semantic_action_success += 1
        else:
            self._semantic_action_failure += 1

    def record_stale_ref_failure(self) -> None:
        self._semantic_stale_ref_failures += 1

    def record_download_bytes(self, byte_count: int) -> None:
        self._browser_download_bytes += max(0, int(byte_count))

    async def stats(self) -> dict[str, int | float]:
        """Return bounded browser resource usage and semantic counters without starting Playwright."""

        async with self._capacity_lock:
            async with self._pool_lock:
                return {
                    "active_sessions": len(self._sessions),
                    "pending_sessions": self._pending_sessions,
                    "max_sessions": self._max_sessions,
                    "active_pools": len(self._pools),
                    "max_pools": self._max_pools,
                    "active_contexts": sum(pool.active_contexts for pool in self._pools.values()),
                    "pending_contexts": sum(pool.pending_contexts for pool in self._pools.values()),
                    "semantic_snapshots_total": self._semantic_snapshots_total,
                    "semantic_snapshot_ms_total": round(self._semantic_snapshot_ms_total, 3),
                    "semantic_snapshot_nodes_total": self._semantic_snapshot_nodes_total,
                    "semantic_snapshot_truncations": self._semantic_snapshot_truncations,
                    "semantic_action_success": self._semantic_action_success,
                    "semantic_action_failure": self._semantic_action_failure,
                    "semantic_stale_ref_failures": self._semantic_stale_ref_failures,
                    "browser_download_bytes": self._browser_download_bytes,
                }

    async def cleanup_idle(self) -> dict[str, Any]:
        if self._cleanup_lock.locked():
            return {"ok": True, "skipped": True, "reason": "cleanup_in_progress"}

        async with self._cleanup_lock:
            evicted_sessions = 0
            now = self._clock()

            for session_id, candidate in list(self._sessions.items()):
                stale = not self._session_usable(candidate)
                if not stale and now - candidate.last_used < self._session_idle_sec:
                    continue
                async with self.session(session_id, touch=False, scope_token=candidate.scope_token):
                    current = self._sessions.get(session_id)
                    if current is not candidate:
                        continue
                    stale = not self._session_usable(current)
                    if not stale and self._clock() - current.last_used < self._session_idle_sec:
                        continue
                    self._sessions.pop(session_id, None)
                    await self._close_session_context(current, suppress_errors=True)
                    evicted_sessions += 1

            pools_to_close: list[BrowserPool] = []
            now = self._clock()
            async with self._pool_lock:
                for key, pool in list(self._pools.items()):
                    if pool.active_contexts != 0 or pool.pending_contexts != 0:
                        continue
                    if now - pool.last_used < self._pool_idle_sec:
                        continue
                    if self._pools.get(key) is pool:
                        self._pools.pop(key)
                        pools_to_close.append(pool)

            closed_pools = 0
            pool_close_errors = 0
            for pool in pools_to_close:
                try:
                    await pool.browser.close()
                except Exception:
                    pool_close_errors += 1
                finally:
                    pool.dead = True
                    closed_pools += 1

            return {
                "ok": True,
                "skipped": False,
                "evicted_sessions": evicted_sessions,
                "closed_pools": closed_pools,
                "pool_close_errors": pool_close_errors,
                "active_sessions": len(self._sessions),
                "active_pools": len(self._pools),
            }


MANAGER = BrowserManager()
