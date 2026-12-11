# Experimental native kernels

The optional PyO3/Maturin subproject accelerates pure changed-byte-span and
JSON structural-depth computation. Python remains the authoritative fallback.
Root requirements and MCP startup do not require a native wheel.
Managed releases may bundle a wheel; no wheel is downloaded or built at runtime.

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

The CI experiment builds and tests locally installable wheels on Linux
and Windows, using the committed Cargo.lock. It exercises real opted-in
frame and atomic-write paths, compares pure kernel output against Python,
and measures kernel latency including UTF-8 encoding at the scanner boundary.
It does not publish wheels. macOS remains experimental source compatibility only, without official CI or release wheels.

Before merging this default-selection candidate or publishing wheels: audit
dependency licenses and provenance; validate MCP workload p95, peak process-tree
RSS, cancellation and event-loop behavior; verify Python and native full
integration suites, cross-architecture wheel builds, and packaging.
A microbenchmark alone is not sufficient.

## Native backend acceptance (experimental)

The separate Native Backend Acceptance workflow exercises the three supported
native host architectures (Windows amd64 and Linux amd64/arm64) rather than treating source archive generation as
native execution. It records the resolved Rust dependency license/source
inventory, toolchain versions, actual built wheel, independent clean rebuild
hashes, and installation/parity on Python 3.11 and 3.12. The full Python 3.12
suite runs with the default selection and an installed wheel; Python 3.11 exercises focused guarded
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

## Managed release wheel staging

A schema-2 release manifest binds a platform wheel to its source SHA, digest
and acceptance provenance. Bootstrap validates the bundle and actual Python
compatibility tags, stages the wheel with offline pip into
`.venv/managed-native/<wheel-sha256>`, and verifies installed files against
the original wheel. The release archive must be authenticated independently
by the operator; its manifest is not a cryptographic signature. No native
code is loaded during staging, discovery or health checks.

For extracted releases, a missing/incompatible selection cannot reuse a
stale site-packages wheel. Source checkouts retain explicit installed-wheel
experimentation. Managed native loading is lazy, rechecks the selected
bundle and does not mutate sys.path or generate bytecode in the staged
directory. The default selects only a compatible verified managed wheel;
otherwise it falls back to Python. Explicit strict Rust mode fails closed.

The native wheel must include the exact tracked LICENSE and NOTICE.txt.
The notice records the complete license texts from the SHA-256-verified
locked crate archives. license-inventory.json binds these files and Cargo.lock
to the reviewed RustSec database revision. Any lock or notice change requires
a refreshed review; the historical audit is not a current release clearance.


## v0.12 interaction candidate API (qualification only)

The six new pure functions are separately versioned by INTERACTION_CANDIDATE_API
and per-symbol revision constants. They cover exact match, batch query indexing,
delta reuse, rectangle clipping, rational coordinate transforms, and mask-plane
rasterization. Old API_VERSION=1 wheels still work for the two original kernels.
Only packet-local equality tokens and bounded numeric data cross the new FFI
boundary; no UI strings, executable handles or screenshot pixels. Existing
production interaction remains Python pending measured per-kernel qualification.
Use a fresh candidate build and isolated environment; a historical wheel with
the same package filename is not evidence for the new capability.

See docs/development/INTERACTION-V012-R20-RUST-CODE-ONLY.md for the source map,
deferred commands and gate policy. Candidate profiling is internal, not an MCP
raw-kernel endpoint. No new runtime or dependency has been introduced.
