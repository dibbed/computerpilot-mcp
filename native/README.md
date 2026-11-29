# Experimental native kernels

This is a benchmark-only PyO3/Maturin subproject. It is not imported by the
runtime, installed by the root requirements, included as a native wheel in a
release, or a prerequisite for normal ComputerPilot startup.

The two kernels are deliberately pure: changed byte span and JSON structural
depth. Python retains filesystem mutation, frame size and UTF-8 validation,
full JSON-RPC validation, cancellation, authorization, error types and all
durable state. The depth kernel accepts bytes only and is not a JSON parser.

From the repository root, with Rust and the normal development dependencies
installed:

```shell
python -m pip install "maturin>=1.9.4,<2"
python -m maturin build --release --manifest-path native/Cargo.toml --out native/dist
python -m pip install <built-wheel>
python -m native.verify --output native-benchmark.json
```

The CI experiment builds and tests locally installable wheels on Linux,
Windows and macOS; it does not publish wheels or claim five-target release
support. The Python benchmark uses the actual current Python implementations
as comparators, includes encoding at the depth-scan boundary, and tests
malformed structural strings and binary edit parity. Results are isolated
kernel measurements, not end-to-end gains.

Production activation remains a separate evidence gate: inspect parity on
supported platforms; review the generated Cargo.lock, pin the complete
dependency graph, audit licenses and provenance, measure MCP workload p95,
peak process-tree RSS, cancellation and event-loop behavior. Do not enable
the extension by default or weaken the existing Python fallback.
