# Rulings on the E3b phase 11 plan's OPEN questions

Coder01 (claude-opus-5-5), 2026-12-10 10:0x. Each is a DEFAULT; the operator may veto it by number. The plan is
`plans/261210-0855-e3b-phase-11/`; the options are in its phase files.

| # | Ruling | Why |
|---|---|---|
| Q1 | (a) Each phase adds its drive part: `share` on `target_new`/`target_edit` (01); `vendor` and `prompt_pattern` (02); a `target_import` op with preview, commit, abort and resume (03). Under drive, a save on a locked vault answers the core's `vault_locked` and sends nothing more; drive gains no unlock here. How rig 12b reaches an unlocked save is tsb-core phase 12's. | Every end-to-end proof goes through the installed TUI first; the rigs drive what the TUI has. |
| Q2 | (b) Own preselected, its list naming only the caller (private). Shared is one choice away. With one right only, the kind is fixed and shown. | The narrowest visibility is the safe starting point; a mistaken private target exposes nothing. |
| Q3 | (a) A comma-separated usernames input, like Tags, the caller shown as fixed and always sent. | Most callers cannot list accounts (`GET /accounts` needs `account.admin`). A picker can come later. |
| Q4 | (c) Id optional on a shared create (blank: the core generates one), hidden on an own create, and a `g-` Id refused in the form before sending; the core's 422 is still shown if one gets through. | The guardrail mirrors the contract's rule; the core stays the control. |
| Q5 | (c) `share` and `owner` in the details dialog, plus an "own" marker in list rows. | The list stays narrow at 80x24; the full list is one action away. |
| Q6 | (a) The panel scrolls (`VerticalScroll`); no control clips at either size, some fields below the fold at 80x24. | The least new layout code; the gallery's no-clip rule holds. |
| Q7 | (b) Once per login, kept for the app's life; on failure (i): the vendor control is disabled with the reason and the rest of the form saves without sending `vendor`. | Logins live in the core's memory, so a new core release ends every login and the next login reads the new catalogue. |
| Q8 | (a) Shown as the selected value with a note that this release has no template for it, and kept unless the person changes it. | Never drop stored data silently. |
| Q9 | (b) A three-state control: "Follow the vendor's template", "Own pattern" (text), "No detection" (own, empty). "Follow" is offered only while the record's own field is absent. Text typed back to exactly the template's is still own (detached). | The corpus makes absent versus present the state; an explicit control shows it plainly, and detaching is for good. |
| Q10 | (b) The form compiles an own pattern with the TUI's I-Regexp compiler; a pattern it cannot build is saved only after the person confirms a warning that names the compiler's error. | The core stores any pattern; the TUI is a guardrail, never the arbiter of stored data. |
| Q11 | (a) Both the prompt marks and the drive send gate read `effective_prompt_pattern`. The release notes say a target that follows its vendor's template now gets prompt marks and send-gate checks. | Storage §3.6 defines detection by the effective pattern: an unedited target takes its vendor's template. |
| Q12 | (c) `I` on the Targets tab and `I` on the leader, and the menu palette entry, shown only to a login holding `target.edit` or `target.private` (a guardrail). | The palette lists every action; both keys are free. |
| Q13 | (a) A path input, `~` expanded; the format control starts with nothing selected (i), and Preview stays disabled until a format is chosen. | The format is declared, never guessed. |
| Q14 | (a) Re-read the remembered path silently. If the bytes changed, the core answers `import_preview_stale`; the TUI says so and offers a new preview. | The contract binds the commit to the previewed bytes; the core catches a change. |
| Q15 | (c) A cap in the TUI's `config.toml`, `import.max_file_bytes`, default 16 MiB (four times the core's default bound); a larger file is refused locally with fixed text. | Guards the TUI's memory without hard-coding a deployment's setting. |
| Q16 | (a) Leaving a preview sends abort. | A preview writes nothing, so abort loses nothing, and it spends the token. |
| Q17 | (c) with (b): the ID shown on screen, kept in the TUI's local state per login until a complete result arrives, and a "Resume import…" entry that takes a typed ID. | The contract asks the surface to keep it; a restart must not lose a committed import. The ID is public. |
| Q18 | (a) Offer to resume that import directly, its ID shown. | The conflict answer carries what resuming needs. |
| Q19 | (a) Offered to `vault.admin` holders, with destination and unlock class asked and no class preselected. | Credential §8.2: the unlock class is an explicit choice, never a default. |
| Q20 | (b) Counts first (create, update, skipped, credentials), then a filterable list; updates show (i) the planned record only. | 5000 rows; a field diff needs a read per updated target. |

The plan's line "P5 … risk line in the phase file is stale" is accepted; tsb-core's phase 11 file is corrected by the
orchestrator. The track-tui rows for these capabilities are the orchestrator's to add in tsb-program.

## Phase 01's build gaps (Coder01, 2026-12-10 11:1x, answered in the worker's pane; recorded 14:0x)

| # | Ruling |
|---|---|
| G1 | Drive `target_new` with `share`: an `id` beside it is `bad_request` and nothing is sent; an own target's id is generated, read from `target.id`. `id` keeps one meaning. |
| G2 | Drive `target_new` without `share` and without `id`: allowed, generated by the core, as the form's blank Id; a `g-` id is refused locally. |
| G3 | The "own" marker is `own · ` at the start of the NAME cell, on the Targets tab only (not the sidebar), so it survives truncation at 80x24. |
| G4 | New session's Add row and `a` follow either right (`target.edit` or `target.private`), like every other Add. |
| G5 | A sidebar session row whose target name is cut to `…` is acceptable: the existing layout, not this phase's. |
| G6 | A row the caller may not write for want of the right (a shared `tsb` row without `target.edit`, the caller's own row without `target.private`): `e` and `D` are not offered and no reason line shows, as the TUI does today for a login with no write right. The other-source reason and another owner's reason show as built. (The web's O5 (c) draws the owner's case disabled with words; each surface draws its own guardrail.) |
| G7 | The details dialog lists `owner` then `share`, after `tags`, as built. |

## Phase 02's build questions (Coder01, 2026-12-10 18:2x; DEFAULTs, veto by number)

| # | Ruling |
|---|---|
| G8 | An empty effective pattern is no detection: no prompt marks, no send-gate prompt check and no warning, as a target with no pattern (Storage §3.6: "an empty value means no detection, even with a vendor"). Not "prompt pattern ignored" and not `prompt_unusable`. |
| G9 | Q10's confirm. Form: the compiler's error on the error line and Save becomes "Save anyway" (no dialog). Drive: a pattern the compiler refuses is `bad_request` unless the command carries `confirm: true`. |
| G10 | "Own pattern" with empty text is refused locally ("Type a pattern, or choose No detection."); `""` is sent only by "No detection". Drive's `prompt_pattern: ""` stays no detection. |
| G11 | Follow → Own prefills the template's text, as the web does (its O10 (a)); clearing it and saving still sends `""` only through "No detection" (G10). |
| G12 | Drive's `vendor` outside the catalogue, or any `vendor` change while the catalogue is unreadable: `bad_request`, as built (drive drives the form). |
| G13 | Q7's read happens lazily, at the first form open or drive target write, and is kept for the login: as built; it is still once per login. |
| G14 | The readings listed under the worker's question 7 (the single-template read on pick and for the record's vendor, a 404 shown as "no template"; the vendor select with "No vendor" first, then the core's order; Follow preselected on a create; drive `prompt_pattern` string, `""`, absent and `null` as built; `vendor: null` clears it): confirmed. |

## Phase 02's review (Codex, 2026-12-10 20:2x: 0 blockers, 3 should-fix), ruled 20:3x

| # | Ruling |
|---|---|
| G12 (refined) | An explicit drive `vendor` equal to the target's stored vendor is the unchanged value, allowed, even when the catalogue lacks it; any other vendor outside the catalogue is `bad_request`. A test pins both. |
| G15 | Q7/G13's "once per login" caches a successful catalogue read only. A failed read disables the control with its reason (Q7 (i)) and is tried again at the next form open, so a passing 503 does not disable vendors for the whole login. A test pins it. |
| G16 | Follow → Own with the template read still pending: when the template arrives and the person has typed nothing into the field, the field is filled with it (G11). A test with a delayed template response pins it. |

## Phase 03's build questions (c01-worker3's P1–P5, ruled 2026-12-10 21:5x; DEFAULTs, veto by number)

| # | Ruling |
|---|---|
| G17 (P1) | One drive op, `target_import`, with `step`: `preview` (`path`, `format`, optional `share`), `commit` (`choice`, plus `destination` and `class` for an org save), `abort`, `resume` (`import_id`). `commit` and `abort` act on the preview the screen holds; the preview token never leaves the TUI; the reply is the core's answer without the token, or the error with `import_progress`. |
| G18 (P2) | The kept import IDs live in `$XDG_STATE_HOME/tsb-tui/imports.json`, keyed by core base URL and username. An ID is written once a commit has been sent; removed on a `written` result (commit or resume), on `aborted`, and on a resume answered `import_preview_stale`; kept on a 500, a 503 or a network error. "Resume import…" lists the kept IDs to pick from and takes a typed one. |
| G19 (P3) | Leaving the preview screen closes it at once and sends abort in the background; a failed abort shows as a toast. Quitting the app with a preview open sends abort and waits at most 2 seconds, then quits. |
| G20 (P4) | Nothing preselected: "Save", "Save to org…" (to `vault.admin` holders only), "Discard" and "Abort"; "Save to org…" then asks the unlock class, none selected; no default and no focus that commits on Enter. |
| G21 (P5) | The readings are confirmed: "skipped" counts `not_carried` issues of kind `row`; the filter matches name, source reference and planned target ID, case-insensitive substring, rows in the core's order; "Resume import…" is a palette entry and a button behind Import's guardrail; the local refusals' fixed text is the builder's. |
