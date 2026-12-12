# Interaction v0.12.0-rc.1 release checkpoint

Date: 2026-12-11. Scope: explicit RC only, no stable v0.12.0 publication or production update.

## Repository and completed feature gates

- Repository: https://github.com/dibbed/computerpilot-mcp
- Hotfix PR #132 merged at 544e8e128615bc1fd2aa3b90ccdb39ae6dcea085.
- Feature PR #130 exact head a8e334b743ac69726faa2463f5e02c122c326184; seven workflows, 20 successful jobs: CI 48810571844, native 48810572131, packaging 48810571958, PyPI 48810572094, MCPB 48810572177, platform 48810571854, native experiment 48810571990.
- Feature merged normally at 83d670475dcca1737b6cfe19594eeb9ed120e096; tree fdfb2d39e5eacfe5b8ce912fe8dac16b9861a5fe equals tested feature tree.
- Main push gates for 83d6704: packaging 48814971394, MCPB 48814971189, platform 48814971436, PyPI 48814971386 succeeded. Native 48814971275 and CI 48814971364 were running at this checkpoint; re-query before release merge.
- Local Windows feature validation job 31c5a14e0f2f4694acf6b803f2a9fe11 exited zero: Python and Rust each 12 browser + 22 repair/vision tests, no failures or skips.
- Evidence directory: C:\Users\Meliodas\Downloads\tunnel-client-v0.0.11-windows-amd64\.worktrees\interaction-v012\.agent_state\rc1-a8e334b-verification
- JUnit SHA256: python-browser.xml EAD65B239D436E4B994CBFC5569725DA154654B479E6A4024EDB0DD412BCEFE3; python-repair-vision.xml EF71562373FADA5B19165804BBEE9CBF321FB4B039C57F885781AF7E6412EA2E; rust-browser.xml 64E36A65397B3A76D091256BF515AF0A666A70F15899A1B8F11305AA24159704; rust-repair-vision.xml 09251F70DCFC6194E4E8F23A91EEECEB20AD51EAA58F4EEFC63012CFAECD5275.

## Release preparation

- Isolated worktree: C:\Users\Meliodas\Downloads\tunnel-client-v0.0.11-windows-amd64\.worktrees\release-v012-rc1
- Branch: release/v0.12.0-rc.1, base 83d670475dcca1737b6cfe19594eeb9ed120e096.
- Commit 918ace1972c95118f4d1032b0b942f8035caad42: guarded SemVer/PEP440 release candidates, no RC registry metadata, same-SHA checks, explicit GitHub prerelease/non-latest flag, immutable tag protection, PyPI existing-version guard. Three expected red tests then 55 focused tests green, Ruff and mypy green.
- Commit d4099238f9b296cc3b55da3c09cf54a6dac807fc: explicit installed preview, observer rejection, full-preview catalog checks. 12 focused tests green, Ruff and mypy green. Actual clean package install still requires evidence.
- Runtime/archive/MCPB version 0.12.0-rc.1; PyPI and uv.lock root version 0.12.0rc1. Native ABI unchanged.
- Existing production remains 0.11.0. The unrelated main working tree modifications to scripts/supervisor.py and tests/test_supervisor.py were preserved. No production service restart or personal foreground automation performed.

## Remaining gates and exact continuation

**2026-12-12 scope clarification:** named accounts and hosted products in this historical checklist are optional examples, not required integrations. Follow the [current Stable scope](INTERACTION-V012-STABLE-SCOPE.md) for replacement generic desktop/client capabilities; the revised executable manifest requires fresh qualification. All independent safety, exact-source and release checks still apply.

1. Finish versioned candidate tests and source-only packaging/clean installs; commit version metadata and notes. Push only the release branch; open exact-subject PR `release: v0.12.0-rc.1`.
2. Verify exact release PR SHA and current main base, all required checks (including PyPI/MCPB and applicable native gates), then squash with the exact subject. Do not merge on pending or failed gates.
3. Verify new main SHA and all postmerge gates, guarded publication, tag target, three native archive targets, checksum manifest, MCPB, PyPI wheel/sdist and explicit prerelease status. No server.json RC advertisement; v0.11.0 remains default. Independently download public artifacts, verify hashes and provenance, and install exact published packages in clean isolated environments. Do not claim release completion without this evidence.
4. Resume formal headless qualification for exact candidate, dedicated GitHub-hosted Windows foreground/Explorer/soak when feasible; external accounts, pinned models, 24/72-hour soak and independent human security review remain open. Historical 26/60 cases (78/78 trials/backend) do not certify the new candidate. No personal desktop/account use.
5. Record release SHA, run IDs and independently observed artifacts/installation results in a follow-up validation record without changing published tags.

At creation of this document, no RC tag or public RC release had been made. This checkpoint is not a release certificate.
