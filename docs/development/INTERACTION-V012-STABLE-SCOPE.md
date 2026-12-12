# v0.12.0 Stable: general computer-use scope

**Owner clarification, 2026-12-12.** This is the current product-scope and release-acceptance policy for subsequent work. It supersedes named-application/account requirements in older interaction plans, not historical test results or safety controls. It is not a release certificate.

## Product objective

ComputerPilot is a general-purpose computer-use and automation engine, not a Telegram bot, ChatGPT integration product, or collection of hard-coded app workflows. An authorized agent should discover and operate supported applications through their actual user interfaces, coordinate browser, desktop, filesystem and development tools, and verify effects. Telegram Desktop and ChatGPT Desktop are illustrative Windows applications, alongside editors, file managers, browsers, settings, and other software. No particular commercial application, service account, subscription, API key, or hosted connector is a mandatory dependency for qualifying general computer use.

Application profiles are optional reviewed capability mappings layered on the shared engine. Prefer generic semantic discovery, exact window/process identity, structural locators and bounded observations; use visual grounding or guarded physical input only when supported and separately authorized. Do not equate general-purpose design with universal compatibility. Unsupported controls, hidden windows, unavailable accessibility providers, protected desktops and unverified effects must fail closed or report a clear limitation.

Native Windows desktop coverage remains Windows-specific. Browser and portable automation have their own supported platform matrix.

## Capability-based acceptance

Retain the 60-case / three-independent-repetition target per backend, independent effect oracles, exact clean candidate and manifest provenance, and all existing numerical thresholds. Replace the three vendor-specific case requirements one-for-one in the next executable manifest revision:

| Historical case (not a pass) | Replacement capability / proposed case ID | Required real-path evidence |
| --- | --- | --- |
| desktop-telegram-settings | desktop-app-navigation | Discover and bind an authorized real desktop window, navigate a settings or comparable UI view, independently verify the intended view, and leave unrelated windows unchanged. |
| desktop-telegram-draft | desktop-app-local-edit | Bind the correct editor or compose control in a real desktop application; fill and clear synthetic local text, verify the exact value and no submission or external effect, restore fixture state. |
| cross_app-chatgpt | cross_app-client-reconnect | Submit one authorized multi-step computer-use task through a real compatible MCP client/transport; operate actual application surfaces, independently verify its artifact, reconnect and inspect the same durable task/receipts without duplicating effects; compare equivalent Python/CLI execution. |

Choose representative installed applications or purpose-built real Windows GUI fixtures with diverse accessibility technologies and independently observable effects. A real compiled GUI fixture is acceptable for generic capability validation; mocked UI calls alone are not. Validate generic resolution across multiple application families and a holdout application/layout, without modifying an application-specific script to obtain a pass. Browser and desktop transfer, window switching, layout changes, focus, clipboard, and negative cases remain required.

A separate optional compatibility lane may exercise Telegram Desktop or ChatGPT Desktop when already installed and explicitly authorized. It can use non-account settings or synthetic local content in a controlled surface. No new account, login, paid plan, private conversation access, message sending or third-party API setup is required. Record app version, tested routes and actual limitations; optional checks neither block generic Stable nor imply that every feature of that app is supported.

## Client transport is independent of the target application

A desktop ChatGPT window is an application-under-control, not an MCP client authentication test. Conversely, a hosted ChatGPT connector tests an integration/transport, not control of its desktop UI. Core supported MCP transports must still demonstrate authentication/authorization where required, catalogue integrity, reconnect, task identity, independent approval and no duplicate effects. A real compatible local MCP client and authenticated loopback HTTP can qualify the generic transport capability; no particular hosted account is necessary. A product-specific hosted integration may be called verified only after its own actual end-to-end acceptance. Retain the current RC limitations and do not weaken owner binding or independent approval to expose preview tools.

## Remaining Stable gates

1. Exact final SHA CI and native/packaging acceptance for supported platforms; diagnose failures.
2. Complete the revised 60 x 3 formal matrix per backend with independent verification and no missing or invented trials.
3. Dedicated real Windows desktop, foreground, physical input, DPI 100/125/150/200, multi-monitor negative coordinates, modal/overlay/focus and cleanup qualification.
4. Context/token, equal-workload performance, native parity, resource-growth attribution, continuous 1/24/72-hour soak, and pinned model/provider validation as specified by existing requirements.
5. Independent human security review, verified release artifacts, clean install, recovery/rollback rehearsal and explicit release/live-upgrade authorization.

Preserve current thresholds: browser 95%, desktop 90%, cross-app 85%, safety 100%, at least 30% actual context reduction, at most 10% comparable legacy latency regression, zero wrong-target/duplicate/unauthorized effects and owned resource leaks. The existing formal certification also requires all 180 trials to pass per backend; this clarification does not change it.

## Evidence migration (open implementation work)

The existing executable manifest, runner mappings and R29 traceability snapshots still contain historical case IDs and account-specific blocker labels. Preserve their bytes and archived evidence until a coordinated manifest/runner/test migration is implemented. Do not rename historical reports, count old cases as passed, or pretend the current runner already applies this new policy. The three replacement cases above remain unqualified; the next implementation must update the executable manifest, blocker mappings, trial registration, reconciliation tests and a new traceability revision together. Re-run affected formal partitions on the new manifest and exact clean release SHA. Existing in-flight and historical reports remain valid only for their recorded source and manifest.

The scope change removes vendor-specific dependencies, not tests of actual computer use or security. No application profile permissions, credential handling, physical input restrictions, release gate automation or runtime behavior are modified by this documentation.
