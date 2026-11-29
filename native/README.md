# Experimental native kernels

The optional PyO3/Maturin subproject accelerates pure changed-byte-span and
JSON structural-depth computation. Python remains the default, and root
requirements, release packages and MCP startup do not require a native wheel.

`MCP_NATIVE_BACKEND=python` (default) never imports the native module.
`MCP_NATIVE_BACKEND=auto` opts in when a compatible wheel is installed and
falls back to Python if import or API compatibility fails.
`MCP_NATIVE_BACKEND=rust` opts in strictly and reports unavailable/incompatible
kernels instead of silently substituting Python. Restart after changing
configuration or installing wheels. Kernel execution failures are not retried
with Python. These modes are experimental, not a released compatibility promise.

Python retains filesystem mutation, frame size and UTF-8 validation, full
JSON-RPC validation, cancellation, authorization, error types and durable
state. The depth kernel is not a JSON parser. Changed span is calculated
before backup and publication, so a native failure cannot occur after the
file replacement. Native byte slices are borrowed only for bounded pure
computation; the extension has no process, file or state access.

From the repository root, with Rust and normal development dependencies:

```shell
python -m pip install "maturin>=1.9.4,<2"
python -m maturin build --locked --release --manifest-path native/Cargo.toml --out native/dist
python -m pip install <built-wheel>
python -m native.verify --output native-benchmark.json
```

The CI experiment builds and tests locally installable wheels on Linux,
Windows and macOS, using the committed Cargo.lock. It exercises real opted-in
frame and atomic-write paths, compares pure kernel output against Python,
and measures kernel latency including UTF-8 encoding at the scanner boundary.
It does not publish wheels or claim five-target release support.

Before default activation or release: audit dependency licenses and
provenance; measure MCP workload p95, peak process-tree RSS, cancellation
and event-loop behavior; verify Python and native full integration suites,
cross-architecture wheel builds, and packaging. A microbenchmark alone is
not sufficient.
