"""Hosted-only diagnostic profile; no changes to browser action behavior."""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import statistics
import time
from collections import defaultdict
from contextlib import ExitStack
from functools import wraps
from pathlib import Path
from typing import Any
from unittest.mock import patch


def main() -> None:
    assert os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    root = Path(os.environ["RUNNER_TEMP"]) / "cp-profile"
    root.mkdir(exist_ok=False)
    os.environ.update(MCP_RUNTIME_STATE_DIR=str(root/"state"), MCP_RUNTIME_MEMORY_DIR=str(root/"memory"),
                      MCP_EXTENSIONS_ENABLED="0", MCP_NATIVE_BACKEND="python")
    from core import recovery
    from scripts.interaction_benchmark import run
    from tools.browser import interaction_adapter as browser

    timings: dict[str, list[float]] = defaultdict(list)

    def wrap_call(original: Any, label: str) -> Any:
        if inspect.iscoroutinefunction(original):
            @wraps(original)
            async def wrapped(*args: Any, **kwargs: Any) -> Any:
                start = time.perf_counter()
                try:
                    return await original(*args, **kwargs)
                finally:
                    timings[label].append((time.perf_counter()-start)*1000)
            return wrapped

        @wraps(original)
        def wrapped_sync(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                timings[label].append((time.perf_counter()-start)*1000)
        return wrapped_sync

    with ExitStack() as stack:
        for owner, names in [
            (browser.BrowserInteractionDriver, ("prepare", "_live_locator", "_revalidate", "_check_capability",
                                                "_check_precondition", "_verify_transition", "_perform", "dispatch")),
            (recovery.OperationRecoveryJournal, ("begin", "checkpoint_interaction_browser", "finish",
                                                "interaction_replay", "_interaction_key", "_append_unlocked_file", "_state")),
            (recovery, ("journal_key",)),
            (browser, ("_matches_expected",)),
        ]:
            for name in names:
                descriptor = inspect.getattr_static(owner, name)
                original = getattr(owner, name)
                label = getattr(owner, "__name__", "")+"."+name
                wrapped = wrap_call(original, label)
                if isinstance(descriptor, staticmethod):
                    wrapped = staticmethod(wrapped)
                stack.enter_context(patch.object(owner, name, wrapped))
        report = asyncio.run(run(root, 10))
    profile = {k: {"count":len(v), "sum_ms":sum(v), "median_ms":statistics.median(v),
                   "max_ms":max(v)} for k,v in sorted(timings.items())}
    result = {"scope":"inclusive nested diagnostic timings, not additive or release benchmark",
              "source":report["source_sha"], "benchmark":report,"profile":profile}
    (root/"profile.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({"profile":profile,"summary":report["summary"]}), flush=True)


if __name__ == "__main__":
    main()
