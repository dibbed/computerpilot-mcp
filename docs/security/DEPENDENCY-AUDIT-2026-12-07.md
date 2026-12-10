# Dependency advisory validation, 2026-12-07

OSV querybatch queried all public registry-pinned name/version pairs in uv.lock, including development and platform-conditional entries, not only the active environment. The raw before and after reports contain advisory identifiers, which may be duplicate aliases; counts are not counts of distinct or exploitable vulnerabilities. The query did not send private source or credentials. This is a dependency inventory audit, not an independent application security review.

| Package | Before | Candidate |
| --- | --- | --- |
| MCP Python SDK | 2.0.1 | 2.2.0 |
| OpenTelemetry API | 1.45.1 | 1.46.1 |
| pypdf | 6.21.0 | 6.21.4 |
| Pillow | 12.3.0 | 13.0.0 for Python >=3.11; 12.3.0 for 3.10 |

Before: 63 package/version pairs; four matched package versions. After: 64 pairs; only Pillow 12.3.0 matched (62 advisory identifiers, including aliases). Pillow 13.0.0 requires Python >=3.11; PyPI listed no newer 12.x release at the time of the check. The Python 3.10 compatibility path is explicitly not security-cleared. Moving the supported minimum to Python 3.11 or adopting a verified upstream backport is a separate release decision; no silent compatibility removal is made here. Do not advertise a fully remediated distribution while the affected 3.10 path remains. Unlocked optional dependencies, bundled native libraries, operating system components and unknown advisories are outside this query.

Windows Python 3.12.8 in a fresh UV environment: 58 packages installed, expected upgraded versions verified, startup 157 unique tools, real stdio health check passed, 146 focused regression tests passed and 2 skipped. Full Ruff, Mypy (367 files) and complexity budget passed. The audit helper itself has three passing focused tests. Linux and Python 3.10 candidate acceptance remain distinct CI gates. The active runtime environment was not modified.

Reproduce with Python 3.11 or newer:

    python -m scripts.audit_locked_dependencies --output .agent_state/osv-audit.json

Exit 1 indicates at least one matched version. A failed network query or incomplete response is not a clean result. The reports hash exact checked-out lockfile bytes; line-ending transformations can affect the digest.

[Before report](evidence/2026-12-07/osv-before.json) | [After report](evidence/2026-12-07/osv-after.json)

Upstream references: https://github.com/modelcontextprotocol/python-sdk/security/advisories/ and https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html .


## 2026-12-08: approved Python 3.11 floor

The maintainer approved retiring Python 3.10 for v0.11.0. The source requirements, UV lock, installed distribution, launchers, MCPB and native release metadata now require Python 3.11 or newer. The repeat OSV query returned zero advisory matches across 59 exact registry name/version pairs in the new lock. [Raw follow-up report](evidence/2026-12-08/osv-python311.json). This supersedes the earlier Python 3.10 compatibility decision, not its historical evidence. Unlocked optional dependencies, native libraries and the OS remain outside this lock audit. Full application security and independent review are separate gates.


## 2026-12-10/11: v0.12.0 R29 repeat OSV query

A fresh live OSV querybatch verification against `uv.lock` (`sha256:61836e39974bed631395d3c51d5b3bf165e51066670ddfa952260a83efa41aea`, checked at `2026-12-10T21:08:22.538650+00:00`) returned zero advisory matches across all 59 locked PyPI name/version pairs (`{"packages": 59, "matched_versions": []}`). [Raw R29 report](evidence/2026-12-11/osv-python311-r29.json).
