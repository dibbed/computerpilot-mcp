# Experimental native kernels

The optional PyO3/Maturin subproject accelerates pure changed-byte-span and
JSON structural-depth computation. Python remains the authoritative fallback.
Root requirements, source release packages and MCP startup do not require a
native wheel. No wheel is automatically downloaded or built at runtime.

`MCP_NATIVE_BACKEND=auto` (default, including an unset or blank setting) prefers
Rust on the eligible execution paths when a compatible wheel is installed and
falls back to Python if import or API compatibility fails.
`MCP_NATIVE_BACKEND=python` explicitly disables native loading.
`MCP_NATIVE_BACKEND=rust` opts in strictly and reports unavailable/incompatible
kernels instead of silently substituting Python. Restart after changing
configuration or installing wheels. Kernel execution failures are not retried
with Python. These modes are experimental, not a released compatibility promise.
`server_health.native_backend` reports the configured mode and observed selection
without loading or probing native code. Before first use the selection is unknown.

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

Before merging this default-selection candidate or publishing wheels: audit
dependency licenses and provenance; validate MCP workload p95, peak process-tree
RSS, cancellation and event-loop behavior; verify Python and native full
integration suites, cross-architecture wheel builds, and packaging.
A microbenchmark alone is not sufficient.

## Native backend acceptance (experimental)

The separate Native Backend Acceptance workflow exercises the five supported
native host architectures rather than treating source archive generation as
native execution. It records the resolved Rust dependency license/source
inventory, toolchain versions, actual built wheel, independent clean rebuild
hashes, and installation/parity on Python 3.10 and 3.12. The full Python 3.12
suite runs with the default selection and an installed wheel; Python 3.10 exercises focused guarded
runtime and ABI checks. The dependency inventory is evidence for review, not a
completed license or vulnerability audit.

`python -m native.acceptance --output native-acceptance.json --runs 30`
compares fresh Python, explicit Rust and unset-default processes using committed source exports,
including actual in-memory MCP SDK file writes and extension frame decoding
plus SDK JSON-RPC validation. Output digests must agree. It reports latency
percentiles, CPU samples, sampled process-tree RSS and available I/O counters,
startup/catalog/health and first-use latency. This is not a live Tunnel
measurement; p99 is exploratory at the default sample count. The acceptance
workflow verifies that the default selects Rust when a compatible wheel exists,
but does not publish production wheels.
