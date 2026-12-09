"""Reserve a loopback HTTP port compatible with Chromium's blocked-port policy."""
from __future__ import annotations

import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from random import SystemRandom

# Avoid Chromium's unsafe service ports even when Windows assigns low dynamic
# ports (observed 6666 and 6669). Bind directly, never probe then release.
_PORT_MIN = 49152
_PORT_MAX = 65534
_RNG = SystemRandom()


def browser_fixture_server(handler: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    for _ in range(64):
        port = _RNG.randint(_PORT_MIN, _PORT_MAX)
        try:
            return ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError as error:
            if error.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(
                error, "winerror", None
            ) not in (10013, 10048):
                raise
    raise RuntimeError("Could not reserve a Chromium-compatible loopback fixture port")
