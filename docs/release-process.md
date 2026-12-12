# Release Process

ComputerPilot MCP uses guarded, same-SHA release publication.

Contributors follow the [contributor contract](development/contributor-contract.md) and [testing standards](development/TESTING-STANDARDS.md). Master plans remain local to the operator and outside release checkouts; extension acceptance and independent review requirements do not waive the existing release gates below.

## Normal change flow

```text
focused branch
  ↓
tests / lint / typing / health
  ↓
pull request
  ↓
CI + applicable release gates
  ↓
merge to main
```

Do not rewrite published release history, force-push release branches, or modify existing release tags.

Use a short-lived branch for each milestone, push tested checkpoints, and create a PR against `main`; branch pushes alone do not trigger the current workflows. Merge after the current head's four CI jobs, two Platform Release Validation jobs, Release Packaging Smoke, and all applicable Native Backend Acceptance/Native Kernel Experiment jobs all succeed. Verify those workflows again on the resulting `main` SHA before starting the next milestone from current `origin/main`. Local, FreeBuff and Cloud work resume from that baseline and fetch the small active branch when needed. The full master plan must never be copied into a checkout; use the agent contract's brief handoff, source and current CI.

## Required GitHub gates

### CI

Runs on:

- Windows, Python 3.10 and 3.12
- Linux, Python 3.10 and 3.12

Each job runs dependency install, compileall, Ruff, mypy, startup check, health check, and pytest.

### Platform Release Validation

Runs on Windows and Linux with Python 3.12 and executes `scripts.platform_validation`.

The validation runner covers the real host launcher path plus deeper release checks such as Doctor, benchmark, durable jobs, and workflow restart/reconciliation behavior.

### Release Packaging Smoke

Runs deterministic packaging for all supported targets and validates `SHA256SUMS.txt`.

Targets:

- `windows-amd64`
- `linux-amd64`
- `linux-arm64`

Native Backend Acceptance uses exactly these three targets; Native Kernel Experiment uses Windows and Linux. macOS is experimental source compatibility only. Historical release artifacts and evidence remain unchanged.

## Packaging contract

`scripts/package_release.py` reads tracked Git blobs from an explicit ref.

It rejects forbidden tracked runtime/build-state paths, including local state, secrets, virtual environments, test caches, and generated output.

It also rejects upstream tunnel-runtime executable/archive names at repository root.

Each archive includes `RELEASE-MANIFEST.json` with the project, version, target, source commit, file count, and managed-runtime policy.

## Version preparation and evidence

Update both `pyproject.toml` and `core/config.py`, the active guides/changelog, versioned release notes and validation record. Preserve historical reports and state the tested SHA/configuration for reused measurements. Packaging validates both versions against the explicit Git ref, never dirty working files. Confirm migration/rollback notes before upgrading a live installation.

Except for the independently qualified v0.12.0 Stable path below, use a PR titled exactly `release: vX.Y.Z` (stable) or `release: vX.Y.Z-rc.N` (explicit release candidate) and squash-merge with that exact subject only after all applicable head checks pass; a conventional merge subject does not trigger publication. Record release-main SHA and all applicable same-SHA checks, then verify the publication workflow, immutable tag target, four assets (three archives plus checksum manifest), independently recomputed archive checksums and manifest source/version/targets. Post-publication evidence may land in a separate docs PR without moving the tag.

## Release trigger

The publication workflow recognizes a main-branch commit whose subject is exactly:

```text
release: vX.Y.Z
```

For an explicitly authorized release candidate, the runtime/archive/MCPB version uses SemVer `X.Y.Z-rc.N`, while Python distribution metadata and the root lock entry use canonical PEP 440 `X.Y.ZrcN`. RCs are GitHub prereleases, never latest, and must not generate registry advertisements. Stable publication requires separate authorization. The RC workflow checks existing tags and package versions before publication and never silently replaces them.

Before publication it requires a successful same-repository main-push Platform Release Validation event, and waits for the same SHA to have successful CI, Release Packaging Smoke, PyPI clean installation, MCPB clean installation, and Native Backend Acceptance. All waits share a bounded 40-minute budget. A failed, missing, mismatched, or timed-out gate prevents publication.

The release is built again from that exact SHA, checksums are re-verified, and a versioned release-notes file must exist. Native packaging requires all three supported artifacts from one completed successful same-SHA main-push acceptance run and its exact current attempt; partial re-runs cannot assemble a mixed-attempt matrix. The packager authenticates the API metadata, verifies artifact/wheel digests, independent build equality, parity and test reports, and tracked license notices before creating a target archive. A missing or incompatible artifact fails packaging rather than publishing a partial native release. Source-only packages remain available through the explicit manual packaging command without `--native-run-id`, but the guarded publisher always supplies it. On extracted releases, bootstrap stages a compatible wheel offline and leaves incompatible interpreters on Python. The manifest is integrity metadata, not a signature; authenticate the enclosing release archive independently.

### v0.12.0 Stable: exact-source owner publication

A commit subject alone cannot trigger v0.12.0 Stable publication. Complete all nine exact-source qualification workflows and run `verify-evidence` with their run IDs. Under the owner's explicit v0.12.0 policy amendment, independent human review and the manual documentation, rollback and soak-resource attestations are not mandatory release gates. Automated rollback and soak evidence remain mandatory; resource growth and documentation limitations must be disclosed. No independent review is claimed. The resulting authenticated report must have every required release gate true. Preserve the qualified PR head and its evidence. Do not squash or create a release-only commit: that changes the qualified SHA. With explicit owner authorization, promote the qualified SHA to `main` without rewriting history or bypassing branch protection; if promotion changes the SHA, qualify that new source before publication. Keep the qualified head available until verification finishes.

The repository owner explicitly dispatches **Publish Release** on `main` using `candidate_sha` and `verification_run` (the successful authenticated `verify-evidence` run ID). Both the dispatch SHA and current main must match the candidate. The workflow retains the existing main-push validation and native-wheel checks and, immediately before GitHub publication, authenticates the aggregate artifact, rechecks all nine run attempts and archive digests. Missing, stale, incomplete or failed machine evidence blocks publication. The owner-only dispatch is still mandatory. Other release versions retain the existing trigger. Dispatching qualification or opening the review PR is not authorization to publish or upgrade.

## Publication

A successful publication creates:

- tag `vX.Y.Z`;
- release title `ComputerPilot MCP vX.Y.Z - Cross-Platform Preview`;
- three platform archives;
- `SHA256SUMS.txt`.

If the tag/release already exists, the workflow leaves it unchanged instead of silently overwriting it.

## Release documentation

For a release `X.Y.Z`, keep:

- `docs/VX.Y.Z-RELEASE-NOTES.md`
- `docs/VX.Y.Z-VALIDATION.md`

Release evidence should state what was actually validated and avoid carrying architecture/platform claims forward without a new gate.

## Current naming compatibility

The public project/package/release identity is ComputerPilot MCP / `computerpilot-mcp`.

The protocol-level server identifier remains `ali_windows_agent_mcp` for backward compatibility unless a future migration explicitly changes that contract.
