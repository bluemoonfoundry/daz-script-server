# Dialog Auto-Dismiss Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Agents save "this exact dialog title → click this button" rules; the plugin clicks matching Qt dialogs automatically, but only after a person ticks a pane checkbox, and audits every click.

**Architecture:** A main-thread `DialogRules` store (rules, switch, audit ring, counter) persisted in the plugin's QSettings key under a compile-time `Studio4`/`Studio6` group. HTTP routes `GET/POST/DELETE /dialog/rules` read a prebuilt JSON snapshot (worker-safe) and mutate through `callOnMainThread` like `/dialog/respond`. `sampleModal()` consults the store on each newly seen modal and clicks through a button-matching helper shared with `/dialog/respond`. dazpy and the MCP server get thin wrappers.

**Tech Stack:** C++ / Qt4 (DS4) and Qt6 (DS6), cpp-httplib, Python 3.12 (dazpy, pytest, unittest), FastMCP.

**Spec:** `docs/superpowers/specs/2026-12-04-dialog-auto-dismiss-rules-design.md` (read it; this plan argues from it).

**Repos and branches:**
- Tasks 1–6: `Y:/working/BlueMoonFoundry/daz-script-server`, branch `feat/macro-engine-dhu` (already checked out).
- Task 7: `Y:/working/BlueMoonFoundry/daz-mcp-server-dhu`, branch `feat/macro-engine-dhu` (its `pyproject.toml` already points dazpy at `../daz-script-server`, editable; leave that uncommitted line alone).

## Global Constraints

- Matching is exact: `windowTitle().trimmed()` == rule title, and `normalizedButtonLabel()` == rule button. No substring/regex/case-folding on the match side.
- Protected (deny) side, case-insensitive substring on title: `overwrite`, `replace`, `missing`, `save`, `delete`, `discard`, `quit`, `exit`. Case-insensitive equality on button: `Don't Save`, `Discard`, `Replace`, `Overwrite`, `Delete`, `Yes to All`, `Replace All`. Checked at add time and again before every click.
- Max 50 rules; one rule per title (re-adding replaces the button). Audit ring: last 20 entries, not persisted.
- Switch default off; written only by the pane checkbox. No HTTP route, and no settings import, writes it.
- Storage: `QSettings(SettingsService::ORG, SettingsService::APP)` group `Studio6` when `QT_VERSION_MAJOR >= 6`, else `Studio4`. Keys `dialogAutoDismiss` (bool), `dialogRules` (JSON array string of `{title, button, added_at}`).
- New error codes, both HTTP 409: `DIALOG_RULE_PROTECTED`, `DIALOG_RULE_LIMIT`.
- Auto-click log line: `[DIALOG] auto-clicked "<button>" on "<title>" (<class_name>) by rule`. `/dialog/respond` clicks are not counted or ringed.
- Code that runs on httplib worker threads builds JSON with `std::string` only (existing rule in this codebase; see `getHealthJson()`).
- Both SDK builds must compile: `./build.sh build --clean` (DS4) and `./build.sh build --sdk-version 6 --clean` (DS6).
- Unit suite: `python tests.py unit` (no server). Live: `DAZ_LIVE_TESTS=1 python -m pytest tests/test_api.py -k DialogRules` against a running Studio with the freshly installed plugin.

## Review Focus

1. A rule whose title differs only in case or trailing text from the open dialog ("Joint Limits" vs "Joint limits") → never clicked. Pinned by the live test in Task 3.
2. A dialog that a click doesn't close (button ignores the click) → clicked once, not every poll tick. No portable script opens such a dialog, so it's pinned structurally: Task 3's static test asserts `tryAutoDismiss(` is called only inside `sampleModal()`'s newly-seen branch, and the reviewer checks it.
3. Rule added for a protected title by hand-editing the registry (bypassing POST) → not clicked, log line says protected. Pinned in Task 1 (load keeps it, `protectedReason` non-empty) and Task 3 (click path re-checks).
4. Malformed `dialogRules` value in the registry (not JSON, or an entry missing `button`) → plugin starts, loads the valid entries, logs the rest, and does not overwrite the stored value until the next successful write. Pinned in Task 1.
5. Agent adds a rule while a dialog is already open and the switch is on → the already-open dialog is not clicked retroactively (it was already "seen"); the next occurrence is. Pinned by Task 3's `test_rule_added_after_open_not_retroactive`.

---

### Task 1: `DialogRules` store

**Files:**
- Create: `include/DialogRules.h`, `src/DialogRules.cpp`
- Modify: `src/CMakeLists.txt` (add the source), `include/DzScriptServerPane.h` (member `DialogRules m_dialogRules;`), `src/DzScriptServerPane.cpp` (call `m_dialogRules.load(msgs)` where settings are loaded at startup; append `msgs` to the pane log)
- Test: `tests/test_dialog_rules_static.py` (new, unit, no server)

**Interfaces:**
- Produces (all main-thread except `json()` and `autoDismissedCount()`):

```cpp
struct DialogRule { QString title; QString button; QString addedAt; };   // addedAt ISO-8601 UTC
struct DialogAuditEntry { QString title, button, className, message, at; };

class DialogRules {
public:
    static const int MAX_RULES = 50;
    static const int AUDIT_SIZE = 20;
    enum AddResult { Added, Replaced, Protected, LimitReached, Invalid };

    static const char* scopeName();                       // "Studio4" | "Studio6", compile time
    static QString protectedReason(const QString& title, const QString& button); // "" = allowed

    void load(QStringList& outMessages);                  // reads switch + rules from QSettings
    bool enabled() const;
    void setEnabled(bool on);                             // persists; ONLY PaneUi.cpp calls it
    AddResult add(const QString& title, const QString& button, QString* why, DialogRule* out);
    bool remove(const QString& title);                    // persists; false if no rule
    QList<DialogRule> rules() const;
    bool lookup(const QString& title, QString* button) const;  // exact trimmed title
    void recordAutoClick(const DialogAuditEntry& e);     // ring + counter, rebuilds snapshot
    int autoDismissedCount() const;                       // std::atomic<int>, worker-safe
    std::string json() const;                             // GET /dialog/rules body, worker-safe
};
```

`json()` returns a `std::string` rebuilt (on the main thread) by every mutator and by `load()`, guarded by a mutex; shape exactly as the spec's `GET /dialog/rules` example (`success`, `enabled`, `scope`, `rules`, `recent`, `auto_dismissed`). `add()` trims both fields; empty → `Invalid`; protected → `Protected` with `*why` naming the matched word or button; new title at 50 rules → `LimitReached`. `load()` skips (and reports in `outMessages`) array entries lacking a non-empty string `title`/`button`; a non-JSON value loads zero rules, reports it, and sets a flag so nothing is written back until the next successful `add`/`remove`. Protected entries found in storage load normally (the click path refuses them; Task 3).

- [ ] **Step 1: Write the failing static test** `tests/test_dialog_rules_static.py`, regex checks over sources in the style of `tests/test_route_security.py`:
  - `test_set_enabled_called_only_from_pane_ui`: every `m_dialogRules.setEnabled(` / `.setEnabled(` on the store appears only in `src/PaneUi.cpp` (scan all `src/*.cpp` except `DialogRules.cpp`).
  - `test_settings_import_export_ignore_dialog_keys`: `src/SettingsService.cpp` contains neither `dialogAutoDismiss` nor `dialogRules`.
  - `test_scope_is_compile_time`: `src/DialogRules.cpp` contains `QT_VERSION_MAJOR` and both `"Studio4"` and `"Studio6"`.
  - `test_protected_lists_match_spec`: `src/DialogRules.cpp` contains each title word and each button label from Global Constraints as a string literal.
- [ ] **Step 2: Run** `python -m pytest tests/test_dialog_rules_static.py -v`. Expected: FAIL (file `src/DialogRules.cpp` missing).
- [ ] **Step 3: Implement** `include/DialogRules.h` / `src/DialogRules.cpp` per the interface above; wire `load()` into startup.
- [ ] **Step 4: Run** the static test (PASS) and `python tests.py unit` (all PASS).
- [ ] **Step 5: Build** both SDKs (`./build.sh build --clean`, `./build.sh build --sdk-version 6 --clean`). Expected: both succeed with no new warnings in `DialogRules.cpp`.
- [ ] **Step 6: Commit**

```bash
git add include/DialogRules.h src/DialogRules.cpp src/CMakeLists.txt include/DzScriptServerPane.h src/DzScriptServerPane.cpp tests/test_dialog_rules_static.py
git commit -m "feat: DialogRules store for dialog auto-dismiss rules (dhu.2)"
```

### Task 2: `GET/POST/DELETE /dialog/rules`

**Files:**
- Modify: `include/ErrorResponse.h`, `src/ErrorResponse.cpp` (two codes, names, default messages, 409 in the status switch next to `DIALOG_BUTTON_UNAVAILABLE`)
- Modify: `include/DzScriptServerPane.h`, `src/DzScriptServerPane.cpp` (`HttpResult handleDialogRuleAdd(const QByteArray& body)`, `HttpResult handleDialogRuleRemove(const QString& title)`, `std::string dialogRulesJson() const` → `m_dialogRules.json()`)
- Modify: `include/RequestHandler.h`, `src/RequestHandlers.cpp` (`DialogRulesHandler` GET, `DialogRuleAddHandler` POST, `DialogRuleRemoveHandler` DELETE; the two writers use `callOnMainThread(..., /*checkBusy=*/false, /*runsDuringScript=*/true)` exactly like `DialogRespondHandler`)
- Modify: `src/PaneRoutes.cpp` (routes beside `/dialog/respond`: GET on read chain, POST/DELETE on write chain; DELETE reads `req.get_param_value("title")`)
- Modify: `src/Capabilities.cpp` (route rows `GET /dialog/rules`, `POST /dialog/rules`, `DELETE /dialog/rules`; feature `features["dialog_rules"] = true;`)
- Modify: `openapi.yaml` (three operations; schemas `DialogRule`, `DialogAuditEntry`, `DialogRules`; error codes; `dialog_auto_dismissed` added in Task 3). The `/dialog/rules` description states: rules fire only while a person has ticked the pane switch, no route changes it, and a script run through `/execute` or the package runner could still change it (known limit).
- Modify: the plugin docs that describe `/dialog` and `/dialog/respond` (grep `README.md`, `ARCHITECTURE.md`, `docs/*.md`): add `/dialog/rules` with the same known-limit sentence.
- Test: `tests/test_api.py` (new live class `TestDialogRules`)

**Interfaces:**
- Consumes: Task 1 `DialogRules::add/remove/json/enabled`.
- Produces: HTTP contract from the spec. `POST` body `{title, button}` → 200 `{success, rule:{title,button,added_at}, replaced, enabled}`; 400 `MISSING_FIELD`/`INVALID_FIELD`; 409 `DIALOG_RULE_PROTECTED`/`DIALOG_RULE_LIMIT`. `DELETE /dialog/rules?title=<urlencoded>` → 200 `{success, removed}`; missing/empty `title` → 400 `MISSING_FIELD`.

- [ ] **Step 1: Write failing live tests** in `TestDialogRules` (each test removes the titles it adds in `finally`; titles use `f"dhu2-{uuid.uuid4().hex[:8]}"`):
  - `test_get_shape`: keys `success, enabled, scope, rules, recent, auto_dismissed`; `scope in ("Studio4", "Studio6")`.
  - `test_add_list_remove`: POST `{title:t, button:"Beta"}` → 200, `replaced is False`, `rule["button"] == "Beta"`; GET lists it; POST same title with `"Alpha"` → `replaced is True`, list has one entry for `t` with `"Alpha"`; DELETE `?title=t` → `removed is True`; again → `removed is False`.
  - `test_protected_title_refused`: POST `{title:"Overwrite Existing?", button:"No"}` → 409 `DIALOG_RULE_PROTECTED`, `"overwrite" in detail.lower()`; not listed.
  - `test_protected_button_refused`: POST `{title:t, button:"Don't Save"}` → 409 `DIALOG_RULE_PROTECTED`.
  - `test_invalid_bodies`: `{}` → 400 `MISSING_FIELD`; `{title:"", button:"OK"}` and `{title:5, button:"OK"}` → 400 `INVALID_FIELD`; DELETE without `title` → 400 `MISSING_FIELD`.
  - `test_limit`: add rules until 50 total (count existing first), the 51st new title → 409 `DIALOG_RULE_LIMIT`; replacing an existing title at 50 still → 200.
  - `test_switch_not_writable`: POST `{title:t, button:"OK", enabled:true}` → `enabled` in the response equals the GET value from before the call.
  - `test_works_while_dialog_open`: open a `MessageBox.question` via `/execute/async` as `TestDialogRespond` does, POST a rule for an unrelated title → 200 (not 423/503), then answer the dialog in `finally`.
- [ ] **Step 2: Build/install DS6, run** `DAZ_LIVE_TESTS=1 python -m pytest tests/test_api.py -k TestDialogRules -v`. Expected: FAIL (404 on `/dialog/rules`).
- [ ] **Step 3: Implement** error codes, pane handlers, request handlers, routes, capabilities rows/feature, openapi.
- [ ] **Step 4: Run** `python tests.py unit` (openapi parity and route security PASS) and rebuild/install, then the live class. Expected: all PASS.
- [ ] **Step 5: Commit**

```bash
git add include/ErrorResponse.h src/ErrorResponse.cpp include/DzScriptServerPane.h src/DzScriptServerPane.cpp include/RequestHandler.h src/RequestHandlers.cpp src/PaneRoutes.cpp src/Capabilities.cpp openapi.yaml tests/test_api.py README.md ARCHITECTURE.md docs
git commit -m "feat: GET/POST/DELETE /dialog/rules (dhu.2)"
```

### Task 3: Auto-click in `sampleModal()`, audit, `/metrics`

**Files:**
- Modify: `src/DzScriptServerPane.cpp`: extract `static QAbstractButton* findDialogButton(QWidget* modal, const QString& label, std::string* why)` from `handleDialogRespond()` (returns the single visible enabled match or null with `why` = the existing "no button labelled… / N buttons… / disabled; buttons: …" text); `handleDialogRespond()` uses it unchanged in behaviour. Add `void tryAutoDismiss(QWidget* modal, const ModalSnapshot& snap)` called from `sampleModal()` inside the `m_pActiveModal.data() != modal` branch after the snapshot is stored.
- Modify: `include/DzScriptServerPane.h` (declare `tryAutoDismiss`), `include/MetricsCollector.h`, `src/MetricsCollector.cpp` (`std::string toJson(int activeRequests, int dialogAutoDismissed) const` emitting `"dialog_auto_dismissed"`; `getMetricsJson()` passes `m_dialogRules.autoDismissedCount()`)
- Modify: `openapi.yaml` (`dialog_auto_dismissed` in the metrics schema)
- Test: `tests/test_api.py` (`TestDialogRules` additions), existing `TestDialogRespond` must stay green

**Interfaces:**
- Consumes: Task 1 `enabled()`, `lookup()`, `protectedReason()`, `recordAutoClick()`, `autoDismissedCount()`; existing `respondableModal()` exclusion, `normalizedButtonLabel()`, `sampleModal()`.
- Produces: the auto-click behaviour; `/metrics.dialog_auto_dismissed`; `GET /dialog/rules.recent` entries.

`tryAutoDismiss` order (spec "Auto-click" 1–6): switch off → return; no rule for exact title → return; `protectedReason` non-empty → log `[DIALOG] rule for "<title>" not applied: protected (<reason>)`, return; `findDialogButton` null → log `[DIALOG] rule for "<title>" not applied: <why>`, return; else `QTimer::singleShot(0, ...)` with `QPointer`s to dialog and button that, when fired, re-checks the dialog is still `respondableModal()` with the same title and the button is still the `findDialogButton` match, then `appendLog` + `dzApp->log` the Global Constraints line, `recordAutoClick({title, button, className, snap.message, nowIsoUtc})`, `button->click()`, and `sampleModal(steadyNowMs(), DzBackgroundProgress::isActive() || DzProgress::isActive())`. The once-per-modal guarantee comes from only calling it in the "newly seen" branch.

- [ ] **Step 1: Write live tests** (they adapt to the switch, because no route can turn it on; read `enabled` from GET first):
  - `test_switch_off_never_clicks` (skip if `enabled`): add rule `{t, "Beta"}`, open `MessageBox.question("Pick one", t, "Alpha", "Beta")`, wait 2 s (≥ 4 poll ticks), assert GET `/dialog` still active with title `t`; answer it in `finally`; assert `auto_dismissed` unchanged.
  - `test_switch_on_clicks_and_audits` (skip unless `enabled`; print "tick 'Auto-dismiss' in the pane to run this"): record `/metrics.dialog_auto_dismissed`; add rule `{t, "Beta"}`; open the dialog; async job completes with result `1` within 10 s without any `/dialog/respond`; `/metrics` value +1; `recent[0]` has `title == t`, `button == "Beta"`, `message` contains `"Pick one"`.
  - `test_unlisted_dialog_not_clicked` (runs either way): rule for `t + "-other"`; open dialog titled `t`; still active after 2 s.
  - `test_case_mismatch_not_clicked` (skip unless `enabled`): rule `{t.upper(), "Beta"}`; dialog titled `t`; still active after 2 s.
  - `test_missing_button_not_clicked` (skip unless `enabled`): rule `{t, "Gamma"}`; dialog with Alpha/Beta still active after 2 s.
  - `test_respond_not_counted`: answer a dialog via `/dialog/respond`; `auto_dismissed` and `recent` unchanged.
  - `test_rule_added_after_open_not_retroactive` (skip unless `enabled`): open dialog `t`, wait until GET `/dialog` reports it, then add rule `{t, "Beta"}`; still active after 2 s; answer it in `finally`.
  - Static, in `tests/test_dialog_rules_static.py`: `test_auto_dismiss_only_on_new_modal`: in `src/DzScriptServerPane.cpp`, `tryAutoDismiss(` is called exactly once, and that call sits inside the `if (m_pActiveModal.data() != modal)` block of `sampleModal`.
- [ ] **Step 2: Run** the live class with the switch off, then tick it in the pane and run again. Expected before implementation: the "switch on" tests FAIL (dialog stays open, metric absent).
- [ ] **Step 3: Implement** `findDialogButton`, `tryAutoDismiss`, metrics field, openapi.
- [ ] **Step 4: Run** `python tests.py unit`; build both SDKs; install DS6; live `-k "TestDialogRules or TestDialogRespond"` with the switch off, then on. Expected: all PASS (skips only as designed).
- [ ] **Step 5: Commit**

```bash
git add src/DzScriptServerPane.cpp include/DzScriptServerPane.h include/MetricsCollector.h src/MetricsCollector.cpp openapi.yaml tests/test_api.py tests/test_dialog_rules_static.py
git commit -m "feat: auto-dismiss dialogs by rule, with audit and metrics (dhu.2)"
```

### Task 4: Pane UI

**Files:**
- Modify: `src/PaneUi.cpp`, `include/DzScriptServerPane.h` (members `QCheckBox* m_pDialogAutoDismissCheck; QListWidget* m_pDialogRulesList; QPushButton* m_pDialogRuleRemoveBtn;`, slots `onDialogAutoDismissToggled(bool)`, `onDialogRuleRemoveClicked()`, method `refreshDialogRulesList()`)
- Modify: `src/DzScriptServerPane.cpp` (call `refreshDialogRulesList()` after successful add/remove in Task 2's handlers; they already run on the main thread)
- Test: extend `tests/test_dialog_rules_static.py`

New `QGroupBox(tr("Dialog Rules"))` after "Rate Limiting". Checkbox text `tr("Auto-dismiss known dialogs using rules")`, initial state `m_dialogRules.enabled()`, tooltip: `tr("Clicks a dialog whose title exactly matches a saved rule, whenever the server is running, including dialogs you open yourself. Agents can add rules but cannot turn this on over HTTP. A script run through the server could still change it.")`. Toggle → `m_dialogRules.setEnabled(on)` and log `[DIALOG] auto-dismiss enabled` / `disabled`. List rows `"<title>  →  <button>"`; Remove deletes the selected title via `m_dialogRules.remove()`, logs `[DIALOG] rule for "<title>" removed in pane`, refreshes. The checkbox gets no `setObjectName`.

- [ ] **Step 1: Add static test** `test_pane_checkbox_and_tooltip`: `src/PaneUi.cpp` contains `"Auto-dismiss known dialogs using rules"`, `"including dialogs you open yourself"`, and `m_dialogRules.setEnabled(`. Run: FAIL.
- [ ] **Step 2: Implement** the group box, slots and refresh.
- [ ] **Step 3: Run** `python tests.py unit` (PASS); build both SDKs; install DS6 and check by hand: checkbox starts unchecked on a fresh `Studio6` group; adding a rule over HTTP shows in the list without reopening the pane; Remove deletes it (GET no longer lists it); toggle survives a Studio restart.
- [ ] **Step 4: Commit**

```bash
git add src/PaneUi.cpp include/DzScriptServerPane.h src/DzScriptServerPane.cpp tests/test_dialog_rules_static.py
git commit -m "feat: Dialog Rules group in the pane (dhu.2)"
```

### Task 5: dazpy client methods

**Files:**
- Modify: `dazpy/_client.py`, `dazpy/_client_aio.py` (beside `dialog()` / `respond_to_dialog()`)
- Test: `tests/test_dazpy_client.py`, `tests/test_dazpy_aio.py` (beside the existing dialog tests, same fakes)

**Interfaces:**
- Produces (sync and async, same names and returns):
  - `dialog_rules() -> dict` → `GET /dialog/rules`
  - `add_dialog_rule(title: str, button: str) -> dict` → `POST /dialog/rules` with `{"title", "button"}` (stripped); `ValueError` if either is empty after strip
  - `remove_dialog_rule(title: str) -> dict` → `DELETE /dialog/rules?title=<urllib.parse.quote(title, safe="")>`; `ValueError` if empty

Docstrings: rules fire only while a person has ticked "Auto-dismiss known dialogs using rules" in the DazScriptServer pane; `add_dialog_rule` returns `enabled` so callers can tell; raises `ServerResponseError` 409 `DIALOG_RULE_PROTECTED` / `DIALOG_RULE_LIMIT`, 400 on bad input, 404 on a plugin without the route.

- [ ] **Step 1: Write failing unit tests**: `test_dialog_rules_get` (URL `http://127.0.0.1:18811/dialog/rules`); `test_add_dialog_rule_posts_stripped` (`add_dialog_rule(" Joint Limits ", " No ")` → json `{"title": "Joint Limits", "button": "No"}`); `test_add_dialog_rule_empty_raises` (`ValueError`, no HTTP call); `test_remove_dialog_rule_encodes_title` (`"A & B?"` → URL ends `/dialog/rules?title=A%20%26%20B%3F`); `test_add_dialog_rule_protected_maps_409` (`ServerResponseError`, `error_code == "DIALOG_RULE_PROTECTED"`). Async mirrors of the first four in `TestAsyncDialog`.
- [ ] **Step 2: Run** `python -m pytest tests/test_dazpy_client.py tests/test_dazpy_aio.py -k dialog -v`. Expected: FAIL (AttributeError).
- [ ] **Step 3: Implement** the six methods.
- [ ] **Step 4: Run** the same command, then `python tests.py unit`. Expected: PASS.
- [ ] **Step 5: Add** the three methods to the dazpy API docs page that lists `respond_to_dialog` (grep `docs/` for it) and a `CHANGELOG.md` "Unreleased" entry covering Tasks 1–5 (routes, pane switch, metrics field, dazpy methods, the script-access limit).
- [ ] **Step 6: Commit**

```bash
git add dazpy/_client.py dazpy/_client_aio.py tests/test_dazpy_client.py tests/test_dazpy_aio.py docs CHANGELOG.md
git commit -m "feat(dazpy): dialog_rules, add_dialog_rule, remove_dialog_rule (dhu.2)"
```

### Task 6: Cross-version and restart check (DS4 + DS6, manual)

No code unless a check fails (then fix in the owning task's files and re-run).

- [ ] **Step 1:** Install both builds (`./build.sh install --clean` with Studio 4 closed; `./build.sh install --sdk-version 6 --clean` with Studio 6 closed).
- [ ] **Step 2:** In DS6 add rule `{"dhu2-ds6", "OK"}` via POST; in DS4 GET `/dialog/rules`: `scope == "Studio4"`, rule absent. Add `{"dhu2-ds4", "OK"}` in DS4; DS6 doesn't list it.
- [ ] **Step 3:** Restart DS6: its rule and switch state are back. Check `reg query "HKCU\Software\DAZ 3D\DazScriptServer\Studio6"` shows `dialogRules` and `dialogAutoDismiss`.
- [ ] **Step 4:** Settings export from the pane, add a hand-written `[Studio6]` `dialogAutoDismiss=true` and `dialogRules=...` to the exported file, import it: switch and rules unchanged.
- [ ] **Step 5:** Stop the server in the pane with the switch on and a matching rule; open the dialog via the Script IDE: not clicked. Start the server: the next occurrence is clicked.
- [ ] **Step 6:** Remove the test rules. Record results in the commit message of any fix, or in the `bd` close note.

### Task 7: MCP tools (`daz-mcp-server-dhu`)

**Files:**
- Modify: `src/daz_mcp_server/tools/utility.py` (`daz_respond_to_dialog` gains `remember`; new `daz_dialog_rules`; `_dialog_client()` also requires `add_dialog_rule` for the new paths)
- Modify: `src/daz_mcp_server/guides/scene.md` (the `daz_get_dialog` / `daz_respond_to_dialog` bullet), tool counts in `CLAUDE.md`, `README.md`, `SKILL_DEVELOPMENT.md` (185 → 186), `CHANGELOG.md` Unreleased, `docs/tools.md` (regenerate), `tests/test_profile_budget.py` (raise the expert budget by the measured growth, with a comment naming dhu.2, following the existing dhu.1 comment)
- Test: `tests/test_dialog_tools.py`

**Interfaces:**
- Consumes: Task 5's `AsyncDazClient.dialog_rules() / add_dialog_rule(title, button) / remove_dialog_rule(title)`.
- Produces:
  - `daz_respond_to_dialog(button: str, title: str | None = None, remember: bool = False) -> dict`: `remember=True` without `title` → `ToolError` before any click. After a successful click with `remember`, call `add_dialog_rule(title, button)`; result gains `"rule": {"saved": True, "enabled": <bool>}` or, on `DIALOG_RULE_PROTECTED`/`DIALOG_RULE_LIMIT`, `"rule": {"saved": False, "reason": <detail>}` (the click still stands; no raise).
  - `@mcp.tool(annotations=EDIT) daz_dialog_rules(action: Literal["list", "add", "remove"] = "list", title: str | None = None, button: str | None = None) -> dict`: `add` needs both, `remove` needs `title` (else `ToolError`); returns the client's dict; 409s become `ToolError("Rule not saved. <detail>")`. No profile tag (same visibility as the existing dialog tools).
  - Docstring sentences (both tools): remember only dialogs whose answer is always right for this user and that can't lose work; rules do nothing until the user ticks "Auto-dismiss known dialogs using rules" in the DazScriptServer pane; check `enabled` in the result and tell the user if it's off.

- [ ] **Step 1: Write failing tests** in `tests/test_dialog_tools.py` (extend `_client` spec list with the three new methods): `test_remember_requires_title` (ToolError, `respond_to_dialog` not awaited); `test_remember_saves_rule` (`add_dialog_rule` awaited once with `("Save Changes?", "No")`, result `rule == {"saved": True, "enabled": False}` from a mocked `{"enabled": False, ...}`); `test_remember_protected_keeps_click` (`add_dialog_rule` raises 409 `DIALOG_RULE_PROTECTED` → result has `clicked` and `rule["saved"] is False`); `test_dialog_rules_list`, `test_dialog_rules_add_needs_button`, `test_dialog_rules_remove_calls_client`, `test_dialog_rules_limit_is_tool_error`; `test_old_dazpy_hint` (client without `add_dialog_rule` → the upgrade-hint ToolError).
- [ ] **Step 2: Run** `uv run pytest tests/test_dialog_tools.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** both tools.
- [ ] **Step 4: Update** the guide bullet, counts, CHANGELOG; run `uv run python scripts/gen_tool_docs.py`; adjust the profile budget.
- [ ] **Step 5: Run** `uv run pytest tests/ -m "not integration and not slow" -q`. Expected: PASS (version consistency, guides, tool docs, annotations, profile budget included).
- [ ] **Step 6: Commit** (do not stage the local dazpy path line in `pyproject.toml` or `uv.lock`)

```bash
git add src/daz_mcp_server/tools/utility.py src/daz_mcp_server/guides/scene.md CLAUDE.md README.md SKILL_DEVELOPMENT.md CHANGELOG.md docs/tools.md tests/test_dialog_tools.py tests/test_profile_budget.py
git commit -m "feat: remember dialog answers as auto-dismiss rules (dhu.2)"
```
