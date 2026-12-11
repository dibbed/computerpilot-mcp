# R28 P02-P04 Capability Matrix, Coordinate Contract, Holdout Corpus & N03/N04 ADR

**Branch:** `feat/unified-interaction-v012`
**Base Commit:** `0546dc6f9253c3b0973ce1085d846a849266b53c`
**Scope:** Non-foreground-intrusive verification across Browser (headless Playwright Chromium), Desktop UIA contracts, canonical multi-monitor DPI geometry, holdout locator corpus, and COM `CacheRequest` call reduction. Live interactive foreground (`24` physical trials) and hosted Explorer (`3` trials) remain **BLOCKED** pending dedicated medium-integrity Windows VM / hosted runner.

---

## 1. Backend Capability Matrix (`P04.1`)

All unsupported operations fail closed with `NotDispatched("interaction_unsupported", ...)` (or explicit scope errors such as `interaction_origin_forbidden`, `interaction_sensitive_target`, `interaction_dialog_scope`). Never fall back silently to unsafe raw coordinates or direct file APIs.

| Verb / Capability | Browser (`BrowserInteractionDriver`) | Desktop Semantic UIA (`DesktopInteractionDriver`) | Desktop Guarded Physical / Window | Explorer Profile |
|---|---|---|---|---|
| `read` / `observe` / `query` | DOM/AX + open shadow + same-origin `<=4` depth frames | Bounded UIA tree + patterns + optional `CacheRequest` | Same-surface root state | Read-only scoped directory root |
| `click` | `button`, `link` (same-origin) | `button` (`InvokePattern`) | Guarded `physical_click` (`ButtonControl`, idle tick + pointer bounds) | Unsupported (`read-only`) |
| `double_click` / `right_click` / `hover` | `button`, `link` (same-origin) | Unsupported (`interaction_unsupported`) | Unsupported | Unsupported |
| `fill` / `clear` | Editable `textbox` | `textbox` (`ValuePattern`) | Guarded `physical_type` / `physical_paste` / `physical_press` / `physical_hotkey` (`EditControl`) | Unsupported |
| `type` / `press` | Editable `textbox` (`type`), interactive controls (`press`) | Semantic `type` unsupported (`use fill` or physical pilot) | Guarded `physical_type` / `physical_press` / `physical_hotkey` (supplementary Unicode batching, surrogate reject) | Unsupported |
| `select` | Native `<select>` (`combobox`) | `listitem`, `radio`, `tabitem`, `treeitem` (`SelectionItemPattern`, exact `value == node.name`) | N/A | Unsupported |
| `toggle` | `checkbox`, `radio` (`true` only) | `checkbox` (`TogglePattern`) | N/A | Unsupported |
| `expand` / `collapse` | Via `aria-expanded` / click | `treeitem`, `combobox` (`ExpandCollapsePattern`) | N/A | Unsupported |
| `scroll` / `focus` | Scroll-into-view / DOM focus on interactive roles | `listitem`, `treeitem` (`ScrollItemPattern`, offscreen permitted) / interactive roles + foreground check | N/A | Unsupported |
| `drag` | Same-origin `data-testid` buttons | Semantic `drag` unsupported | Guarded `physical_drag` (two distinct `ButtonControl`s + live hit-test) | Unsupported |
| `upload` / `download` | Single non-multiple `<input type=file>` in secure context / same-origin `<a href>` | Unsupported (`interaction_unsupported`) | N/A | Unsupported |
| `confirm_accept` / `confirm_dismiss` | Root-page `button` without child frames | N/A (`open_owned_modal` attaches owned modal) | N/A | Unsupported |
| `save` | N/A | Notepad owned document `Save` (`interaction_notepad_save`) | Ctrl+S inside owned modal worker | Unsupported |
| `visual_click` | Local `127.0.0.1` canvas pilot only (`stage_visual`) | Root owned window pilot only (`stage_visual` + `root_hit_test`) | Uses `desktop_input_admission` | Unsupported |
| `minimize` / `restore` / `switch` | Window/tab lifecycle (`select_tab`, `open_tab`, `close`) | Owned root `window` (`WindowPattern`) | `physical_switch` (`HWND` + `PID` + `create_time` guard) | Unsupported |

**Documented Limits (`P03.2`):** Closed Shadow DOM (`mode="closed"`) and cross-origin `<iframe>` internals are deliberately omitted rather than bypassed; `<input type="password">` and editables under hidden/ancestral editables have text masked (`sensitive=True`) and refuse side-effect mutation (`interaction_sensitive_target`).

---

## 2. Canonical Coordinate Space & Multi-Monitor DPI Contract (`P02.6`, `N04.3`)

- `core/interaction/geometry.py` defines half-open `[left, top, right, bottom)` integer rectangles in physical virtual-screen coordinates.
- Negative-origin monitors (`(-1920, -1080, 0, 0)`, `(-2560, 0, 0, 1440)`, `(1920, -1080, 3840, 0)`) and DPI scale ratios `100% (1/1)`, `125% (5/4)`, `150% (3/2)`, `200% (2/1)` use exact checked rational scaling (`Transform`) and ceiling/floor rounding consistent 1:1 with Rust `interaction_transform_rects_v1` and `interaction_clip_rects_v1`.
- Adjacent monitor borders (`right == x2`) clip to `None` (half-open empty intersection). Geometry results never bypass surface/foreground/identity admission.
- Automated verification: `tests/test_interaction_native_geometry.py` (including 32 randomized differential seeds + parameterized multi-monitor DPI `100/125/150/200%` roundtrips in Python and Rust modes). Live physical multi-monitor pointer movement remains **BLOCKED** on a dedicated interactive host.

---

## 3. Labeled Baseline + Holdout Corpus (`P03.5`)

- **Baseline corpus (`tests/test_interaction_locator_corpus_native.py`):** 100 Browser DOM + 100 WPF UIA controls (`200` controls) with Persian/Arabic RTL (`ذخیره`, `می‌روم` ZWNJ vs `ميروم`), `Straße`/`STRASSE`, decomposed `a\u0301` vs NFC `á`, Arabic diacritics (`حَرَکَت`), duplicates, disabled state, and hidden redaction.
- **Preregistered holdout corpus (`tests/test_interaction_holdout_corpus_native.py`):** 240 normalized UIA family controls (across `button`, `textbox`, `checkbox`, `radio`, `combobox`, `tabitem`, `treeitem`, `listitem`, `text`, `link`) + >120 live headless Chromium holdout DOM controls (`textbox`, `checkbox`, `radio`, `<select>`, `<a href>`, icon-only `aria-label` `<button>`, open shadow DOM, nested same-origin `<iframe>`, modal ancestor, masked password canary, hidden element canary). Zero fuzzy auto-selection, zero wrong-target dispatch, explicit ambiguity error, explicit `interaction_unsupported` refusal on invalid verb/role pairs.

---

## 4. COM Attribution (`N04.1`) & Per-Kernel N03/N04 Decisions (`N03.3`, `N04.2`)

- **COM `CacheRequest` reduction (`N04.1`):** Verified in `tests/test_interaction_holdout_corpus_native.py::test_uia_cache_request_reduces_per_child_com_accessors` and `tests/test_interaction_native_uia_cache.py`:
  - Full `NativeUIABackend.properties(element)`: `8` direct element property reads (+ `IsPassword`, `IsOffscreen` separately).
  - Compact `semantic_observation_properties(element)`: `4` core reads (omits `ClassName`, `ProcessId`, `NativeWindowHandle`, `BoundingRectangle`).
  - Cached `_cached_semantic_reader(auto)`: `1` `BuildUpdatedCache(CacheRequest)` call (`TreeScope_Element=1`, `AutomationElementMode=0` cache-only non-actionable handle) fetching all `6` properties (`Name`, `AutomationId`, `ControlType`, `IsEnabled`, `IsPassword`, `IsOffscreen`) per node. Live desktop WinForms latency measurement remains separated for dedicated interactive VM qualification.
- **N03 Decision — `interaction_match_indices_v1` (Exact Single Match):** **RETAIN PYTHON**. Packet encoding (`11.07 ms` at `n=1000`, `36.31 ms` at `n=5000`) dominates pure Rust compute (`0.20 ms`), yielding `-1276%` p95 regression at `n=5000` (`38.03 ms` vs `2.76 ms` Python).
- **N03 Decision — `interaction_batch_indices_v1` (Multi-Locator Batch):** **RETAIN EXPERIMENTAL / DO NOT SHIP AS DEFAULT PATH**. Faster in synthetic pure-memory `n=5000, q=23` batches (`37.88 ms` vs `50.73 ms`, `+25.3%`), but slower at `n=100` (`-25.4%`) and `n=1000` (`-13.7%`), and real browser holdout snapshots (`100-500` nodes) do not execute 20+ batch locator scans per turn. Keep Python `exact_matches` in production while retaining tested `experimental_batch_matches`.
- **N04 Decision — `interaction_clip_rects_v1` & `interaction_transform_rects_v1`:** **RETAIN PYTHON**. Both regress in clean `0546dc6` 30-rep paired benchmarks at `n=5000` (`-53.2%` clip `23.40 ms` vs `15.28 ms`; `-119.6%` transform `40.29 ms` vs `18.35 ms`) due to tuple marshaling across FFI exceeding Python arithmetic.
