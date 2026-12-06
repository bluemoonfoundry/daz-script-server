# Dialog auto-dismiss rules: design

Issue: `daz-mcp-server-dhu.2` (epic `dhu`, Macro-engine upgrade). Depends on
`dhu.1` (`GET /dialog`, `POST /dialog/respond`), already merged on
`feat/macro-engine-dhu`.

## Why

An agent driving DAZ Studio hits the same Qt prompts over and over (a
joint-limits question, a "Usage:" box after an OBJ import). Today it can read
the dialog (`GET /dialog`) and click a button (`POST /dialog/respond`), but each
occurrence costs a failed call, a read, and a click, and a dialog that opens in
the middle of a long script stalls it until someone answers. The agent should be
able to say "next time this exact dialog opens, click this button", and the
plugin should do so without a round trip.

The danger is the obvious one: a loose rule that clicks through "Overwrite?",
"Missing Files" or a save prompt loses work silently. So the agent may write
rules, but only a person can switch auto-dismiss on.

## Goals

- Agents add, list and remove rules on the fly over HTTP (plugin), dazpy, and
  MCP.
- A rule is an exact dialog title plus one button label. No substring, prefix,
  regex or case-insensitive matching on the title or the button.
- Auto-dismiss is off by default. It is switched on only by a person, with a
  checkbox in the plugin's pane. No HTTP route can change it.
- With the switch on, a dialog whose title equals a rule's title, and which has
  exactly one visible, enabled button with the rule's label, is clicked.
  Anything else is left alone and reported as today.
- Every auto-click is audited: pane log, DAZ Studio's log.txt, a counter in
  `/metrics`, and a recent-entries list readable over HTTP.
- Rules and the switch survive a DAZ Studio restart, kept separately for DS4 and
  DS6. Named instances share their major version's list.

## Non-goals

- Native OS dialogs (Windows file pickers, `#32770`). They are not Qt widgets,
  `GET /dialog` never reports them, and rules never match them.
- Progress dialogs. They are excluded exactly as `respondableModal()` excludes
  them today.
- Rules that type into fields, tick checkboxes, or pick list items. A rule only
  clicks one button.
- Fixing the plugin's existing shared settings key (DS4 and DS6 both write
  `HKCU\Software\DAZ 3D\DazScriptServer` for port, auth, etc.). That is filed as
  a separate issue.

## Anti-goals (failure even if it works)

- Any server route by which an agent turns auto-dismiss on, directly or
  indirectly (e.g. by importing settings, or a rule flag that implies
  "enabled").

**Protection level (decided):** the bar is "no route writes the switch". An
agent that can run arbitrary DazScript (`/execute`) or Python (package runner)
could write the switch's registry value or toggle the pane checkbox from
script. That is a documented known limit, not something this design defends
against: such an agent can already click any dialog directly, so forging the
switch gives it nothing new. State the limit in the plugin docs and in the
pane checkbox's tooltip.
- A rule matching a dialog its author didn't name exactly (title or button).
- A click with no audit trail.
- A rule list from DS4 clicking dialogs in DS6, or the reverse.

## Behaviour

### Rule

```json
{ "title": "Joint Limits", "button": "No", "added_at": "2026-12-04T10:15:00Z" }
```

- `title`, `button`: non-empty strings, trimmed. Compared exactly (after trim)
  with the modal's `windowTitle().trimmed()` and with `normalizedButtonLabel()`
  (the same normalisation `GET /dialog` reports and `/dialog/respond` matches:
  trimmed, mnemonic `&` removed). An agent copies both straight from
  `GET /dialog`.
- One rule per title. Adding a rule for a title that already has one replaces
  its button (and `added_at`).
- Cap: 50 rules (builder's call on the exact number; refuse beyond it with a
  clear error).

### Protected dialogs (builder may tune the lists; my call)

`POST /dialog/rules` refuses a rule, with `409 DIALOG_RULE_PROTECTED` and a
detail naming the reason, when:

- the title contains, case-insensitively, any of: `overwrite`, `replace`,
  `missing`, `save`, `delete`, `discard`, `quit`, `exit`; or
- the button is, case-insensitively, one of: `Don't Save`, `Discard`,
  `Replace`, `Overwrite`, `Delete`, `Yes to All`, `Replace All`.

The deny side deliberately uses substring matching: it only ever makes the
plugin click less. The auto-click path checks the same lists again before
clicking, so a rule that got into storage some other way (hand-edited registry)
still never clicks a protected dialog.

### The switch

- Pane checkbox: "Auto-dismiss known dialogs using rules". Off by default.
- Persisted alongside the rules (see Storage). Read at startup.
- Not exposed to any write route. `GET /dialog/rules` reports it read-only as
  `enabled`.

### Auto-click

Runs in `sampleModal()` (main thread, every `PROGRESS_POLL_INTERVAL_MS`; the
poll timer keeps firing inside a modal's nested event loop, which is how
`/dialog/respond` already gets serviced while Studio is blocked).

When a *newly seen* modal (the existing `m_pActiveModal != modal` branch)
passes `respondableModal()`'s progress exclusion:

1. If the switch is off, do nothing more.
2. Look up the rule by exact trimmed title. None: do nothing more.
3. Re-check the protected lists. Hit: log `[DIALOG] rule for "<title>" not
   applied: protected`, do nothing more.
4. Find visible buttons with the rule's label. Exactly one, and enabled:
   continue. Otherwise log why (none / N matches / disabled, plus the available
   labels) and do nothing more. The dialog stays reported as blocking.
5. Audit (below), then click. Do the click outside `sampleModal()`'s own frame
   (e.g. `QTimer::singleShot(0, ...)` holding a `QPointer` to both dialog and
   button, re-verifying the title and button before clicking) so the click's
   side effects don't re-enter the sampler mid-update. Builder's call on the
   exact mechanism, but the re-verify must stay.
6. Re-sample after the click as `handleDialogRespond()` does, so `GET /dialog`
   doesn't report a closed dialog.

**Scope (decided):** rules fire on any matching dialog while the server is
running, whether an agent or the person in the UI caused it. No "agent request
in flight" gate: dialogs often open just after a call returns (the "Usage:" box
after an OBJ load). The poll timer only runs while the server is started, so
with the server stopped nothing is auto-clicked. The pane checkbox label and
tooltip say this ("…clicks matching dialogs whenever the server is running,
including ones you open yourself").

Each modal instance is considered once. A button that doesn't close its dialog
does not cause repeated clicks. A new dialog opened by the click is a new modal
and is considered on its own.

Share the button-matching code with `handleDialogRespond()` instead of
duplicating it (extract a helper returning the match or the reason).

### Audit

For each auto-click:

- Pane log and `dzApp->log`: `[DIALOG] auto-clicked "<button>" on "<title>"
  (<class_name>) by rule`.
- `/metrics`: new `dialog_auto_dismissed` integer, total since plugin start.
  Atomic, so the worker-thread JSON builder can read it.
- In-memory ring of the last 20 entries:
  `{ "title", "button", "class_name", "message", "at" }`, with `message` the
  snapshot message already truncated to `MODAL_MESSAGE_MAX_LEN`, `at` ISO-8601
  UTC. Readable via `GET /dialog/rules`. Not persisted.

`/dialog/respond` clicks keep their existing `[DIALOG] clicked ...` line and are
not counted or ringed: the counter and ring are for clicks nobody asked for in
that moment.

## HTTP

All three routes use the existing chains: GET on the read chain, POST/DELETE on
the write chain (auth, whitelist, rate limit). None checks main-thread busy: an
agent adds a rule exactly while a dialog is open.

### `GET /dialog/rules`

```json
{
  "success": true,
  "enabled": false,
  "scope": "Studio6",
  "rules": [ { "title": "...", "button": "...", "added_at": "..." } ],
  "recent": [ { "title": "...", "button": "...", "class_name": "...",
                "message": "...", "at": "..." } ],
  "auto_dismissed": 3
}
```

Answers while Studio is blocked: build it from a mutex-guarded snapshot with
`std::string` only, like `modalJson()`.

### `POST /dialog/rules`

Body `{ "title": "...", "button": "..." }`. Adds or replaces. Returns
`{ "success": true, "rule": {...}, "replaced": bool, "enabled": bool }`.
Errors: `400 MISSING_FIELD` / `INVALID_FIELD` (empty or non-string),
`409 DIALOG_RULE_PROTECTED`, `409 DIALOG_RULE_LIMIT` (cap reached).
`enabled` is in the response so the caller learns at once that its rule won't
fire until a person turns the switch on.

### `DELETE /dialog/rules`

Body `{ "title": "..." }` (or `?title=`; builder's call, pick one and document
it). Returns `{ "success": true, "removed": bool }`; removing a title with no
rule is not an error.

Writes (POST/DELETE) run on the main thread the way `DialogRespondHandler` does
(`checkBusy=false`, `runsDuringScript=true`), so the store and QSettings are
only written from one thread; the store also updates the snapshot GET reads.

### Also update

- `Capabilities.cpp` route table: the three routes. Add a `dialog_rules`
  feature flag if the features block lists comparable ones.
- `ErrorResponse`: `DIALOG_RULE_PROTECTED`, `DIALOG_RULE_LIMIT` with default
  messages and statuses.
- `openapi.yaml`: the three routes, the rule and audit schemas, the new error
  codes, `dialog_auto_dismissed` in `/metrics`.
- `CHANGELOG.md`, and the plugin's docs where `/dialog` is described.

## Storage

- `QSettings(SettingsService::ORG, SettingsService::APP)`, i.e. the existing
  `HKCU\Software\DAZ 3D\DazScriptServer` key, under a subgroup for the major
  version: `Studio4` or `Studio6`.
- The version is fixed at compile time: the DS4 build uses Qt4, the DS6 build
  Qt6 (`QT_VERSION_MAJOR`), so a named instance of DS4 (`Studio4[make_dbz]`)
  reads and writes the same `Studio4` group as plain DS4. No runtime detection.
- Keys in the group: `dialogAutoDismiss` (bool, default false), `dialogRules`
  (JSON array string of rule objects).
- Malformed `dialogRules` at load: log it, load no rules, and leave the stored
  value alone until the next successful write. A bad entry inside a valid array
  is skipped and logged.
- `GET /dialog/rules` reports the group name as `scope`.
- Settings export/import (`SettingsService`) leaves the rules and the switch
  out, both ways: an imported file can neither plant rules nor turn
  auto-dismiss on. Keep it that way explicitly (a test that an import file
  containing those keys changes neither), since `writeTo()`/`readFrom()` only
  happen to skip them today.

## Pane UI

Next to the existing settings:

- The checkbox (above). Changing it logs `[DIALOG] auto-dismiss enabled` /
  `disabled` and persists immediately.
- A read-only list of the current rules (`title → button`) with a "Remove"
  button for the selected rule, so a person can see and prune what agents
  added. Refreshes when rules change over HTTP.

## dazpy (same repo, `dazpy/`)

Sync `DazClient` and async `AsyncDazClient`, next to `dialog()` /
`respond_to_dialog()`:

- `dialog_rules() -> dict`: `GET /dialog/rules`.
- `add_dialog_rule(title: str, button: str) -> dict`: `POST`. `ValueError` on
  empty arguments.
- `remove_dialog_rule(title: str) -> dict`: `DELETE`.

Docstrings state that rules fire only while a person has switched auto-dismiss
on in the pane, and list the error codes. Unit tests with the existing fakes;
live tests in `tests/test_api.py` next to the `/dialog/respond` ones.

## MCP (`daz-mcp-server`, worktree on `feat/macro-engine-dhu`)

In `tools/utility.py`, next to `daz_get_dialog` / `daz_respond_to_dialog`:

- `daz_respond_to_dialog(button, title=None, remember=False)`: with
  `remember=True` (requires `title`), after a successful click add a rule for
  that title and button, and say in the result whether auto-dismiss is enabled.
  If the rule is refused (protected), the click still stands; report the
  refusal in the result rather than raising.
- `daz_dialog_rules(action="list", title=None, button=None)`: `list` | `add` |
  `remove`. Annotation: `EDIT` (writes plugin state, loses nothing).

Both docstrings tell the model: only remember a dialog whose answer will always
be right for this user, never one that can lose work, and that rules do nothing
until the user ticks the checkbox in the DazScriptServer pane.

Same profile tags as the existing dialog tools. Update tool counts, the guide
covering dialogs, and regenerate `docs/tools.md`. Needs the dazpy release that
ships these methods; until then the tools answer with the same upgrade hint the
existing dialog tools use (`dhu.21` tracks the pin bump).

## Acceptance

- Switch on, rule present: the listed dialog is clicked and audited (log line,
  `dialog_auto_dismissed` +1, entry in `recent`).
- A dialog not on the list is never clicked, with the switch on or off.
- Switch off: nothing is auto-clicked, even with matching rules.
- A rule for a protected title or button is refused at `POST`, and a protected
  rule planted in storage still doesn't click.
- Rules and the switch survive a Studio restart; DS4 and DS6 keep separate
  lists.
- No HTTP request can change the switch, and importing settings changes
  neither the switch nor the rules.
- With the server stopped, nothing is auto-clicked.

## Left to the builder

- Exact cap, exact protected word lists (stricter is fine), the click-deferral
  mechanism, `DELETE` body vs query, where the widgets sit in the pane.

## Calls I made (for the reader to check)

- One rule per title; a new rule for the same title replaces the old button.
- The protected title/button lists, matched by substring on the deny side only.
- The rules live under the existing settings key with a `Studio4`/`Studio6`
  subgroup, not a file.
- `/dialog/respond` clicks are not counted or ringed as auto-dismissals.
- MCP gets `remember=` on the existing respond tool plus one `daz_dialog_rules`
  tool, rather than three separate tools.
- The pane shows the rule list with a Remove button.
- Settings export/import excludes the rules and the switch.
