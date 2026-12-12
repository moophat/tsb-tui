# U7 — E3b phase 11 in the TUI: own targets with a share list, vendor and prompt in the target form, the import screen

**AI-Model:** claude-opus-5-5  
**Date:** 2026-12-10  
**Status:** completed 2026-12-12: ruled by Coder01 (`plans/reports/rulings-261210-e3b-phase-11.md`) and built (phase 01 #162, phase 02 #163, phase 03 #167), released in tsb-tui v0.21.0. As drafted: Every question the contract leaves open is listed as
OPEN below and in its phase file, with options and no choice. No phase starts before Coder01 rules on its OPEN items.  
**Inputs:** tsb-core `plans/261201-e3b-inventory/phase-11-u7-tui.md` and that plan's `plan.md` (rows P5, F12, O13,
O14, R11, B1, B2, S1 and the fixture table), at tsb-core main `52a61dac25`; the contract at tsb-program **v0.32.2**
(`7a2eb1a`, surface tree `e1df35217b4f`), as `contract/` holds it on `chore/pin-v0.32.2`; the corpus at the same
release (`program/srs/storage-and-discovery-architecture.md` §3.6, `program/srs/open-decisions.md` §9).

This plan is written on `plan/e3b-phase-11`, from `main`, which still pins v0.32.1. The phases build on `main` after
the v0.32.2 pin PR merges. Between v0.32.1 and v0.32.2 nothing these phases use changed shape.

## Outcome and stop condition

A person using the TUI can:

1. create a target of their own with a share list (themselves always on it), edit its share list, delete it, and see
   a record's `share` and `owner`;
2. pick a target's vendor from the core's catalogue, see the vendor's template as the target's pattern, edit or clear
   the target's own pattern, and see the own pattern apart from the effective one;
3. import a Tabby, SecureCRT, MobaXterm or plain YAML export: choose the file and its format, shared or own with a
   share list, read the preview, then save, discard or abort, and resume a committed import by its ID.

The phase is done when the three phases below are merged, released, and tsb-tui's tests grade the four fixtures U7
owes (listed below) by stable file and test IDs. tsb-core then bumps `deploy/tui.pin` (U10, the orchestrator's PR)
before tsb-core phase 12's rigs drive the TUI. That release and pin bump are outside this plan.

**Stop condition for every builder:** if the plan, the phase file and the contract leave a behaviour, a value, an
ordering or an error path unspecified, stop and report the options; never choose one.

## What waits on what

| Phase | Gate in tsb-core (deployed on the lab) | Contract | State on 2026-12-10 |
|---|---|---|---|
| 01 own targets | phase 05 (own targets, share lists, generated IDs) | target-write § Share list and generated IDs | 05 merged on tsb-core main (#957); lab deploy not checked here |
| 02 vendor and prompt | phase 06 (vendor, own prompt, effective pattern, template reads) | target-write § Vendor prompt catalogue; inventory-list | 06 merged (#968); lab deploy not checked here |
| 03 import | phase 14 (the import route mounted, with 08, 09 and 10 behind it) | target-import | 08, 09, 10a, 10b merged; 14 not yet |

**P5 is met at v0.32.2.** tsb-core's phase file says the client at v0.26.1 has no import or template-read method.
The client at v0.32.2 has `preview_import`, `commit_import`, `abort_import`, `resume_import`,
`vendor_prompt_templates` and `get_vendor_prompt_template`, beside `create_target`, `get_target_definition`,
`replace_target` and `delete_target`. That risk line in the phase file is stale.

The tests need no broker: the contract's fixture server (`tsbc._serve`, the `serve` fixture in `tests/conftest.py`)
already serves `POST /target-imports` (with `vault_locked`, `key_file_reference`, `import_conflict` and
`import_preview_stale`), the two template reads, and target create, replace, delete and definition read with
`vendor`, `prompt_pattern`, `share`, `owner` and the effective pattern. Its fixture user holds `target.edit`,
`target.private` and `vault.admin`; `PEER` and `VIEWER` hold fewer rights. `tests/stub_server.py` serves none of them.

## Fixed by the contract and the corpus (not open)

- **Own and shared.** `share` present on create makes an own target under `target.private`; absent makes a shared
  one under `target.edit`. The owner must be on the list; no duplicates; usernames only, no `kind:` entries. An own
  create never supplies an ID. A supplied shared ID must not start `g-`. On replace, omitted `share` keeps the list;
  `share` on a shared target is 422; there is no move between shared and own and no change of owner
  (target-write § Share list and generated IDs).
- **Who may edit.** `target.edit` with matching filters for a shared target; `target.private` *as its owner* for an
  own target. A named non-owner is refused 403. A record is own exactly when it carries `share` and `owner` (the
  record schema requires both or neither); its `discovered_by` is a `private-…` source, not `tsb`.
- **Vendor and pattern** (Storage §3.6, open_decisions §9, target-write § Vendor prompt catalogue). The surface shows
  a vendor's template from the core, never from a list of its own. Picking a vendor shows that vendor's template as
  the target's pattern. An absent own pattern follows the template; a present one, empty included, detaches for good;
  clearing leaves a present, empty pattern and never restores following; the effective pattern is read-only and is
  never submitted as the target's own. A null `prompt_pattern` is invalid; a null `vendor` clears the vendor.
- **The import.** The format is declared, never guessed from a file name; the surface sends the export's raw bytes.
  The surface holds the export only for the active request, forgets it after the answer and reacquires it for
  commit; it never follows a key-file path. It keeps the `import_id` from the preview onward. When the preview lists
  credentials, save or discard is the person's explicit choice: the TUI never chooses. Org save needs `vault.admin`
  and an unlock class. A resume carries the ID alone. A save on a locked vault unlocks through the existing flow
  before the export is sent again. A mapping state `ambiguous` is rendered if it ever appears. Errors show the core's
  fixed text; progress (`import_progress`) is read as `detail.get("import_progress")`.
- **Sessions.** A principal allowed to see a session on a target that does not name it receives the target's ID
  only (`C1/target-private-session-disclosure`).

## Phases and merge order

| # | Phase | Main files | Fixture it grades |
|---|---|---|---|
| 01 | [Own targets in the target form, with the share list](phase-01-own-target-form.md) | `screens/target_form.py`, `screens/terminal.py`, `screens/target_details.py` | `C1/target-private-session-disclosure` |
| 02 | [Vendor and prompt in the target form](phase-02-vendor-prompt-form.md) | `screens/target_form.py`, `screens/target_details.py` | `C1/vendor-prompt-template-reads` |
| 03 | [The import screen](phase-03-import-screen.md) | new `screens/target_import.py`, `screens/terminal.py`, `screens/fleet_view.py` | `C1/target-import-surface-memory`, `C1/target-import-key-file-report` |

01 and 02 both change `target_form.py` and its snapshots: one after the other, never in parallel. 03 needs the share
list control from 01 and may start once 01 has merged. Each phase is its own PR and keeps CI green on its own.

## The fixtures U7 owes, and how they reach the grader

tsb-core phase 13 (F12, O13 ruled (a)) runs tsb-tui's suite from the source of the pinned TUI release and passes its
JUnit XML to `tsbc verify`, matching a case by file and test ID; the collector refuses a case whose file also exists
in tsb-core. The four tests therefore live in one file whose name tsb-core does not have, under names that do not
change across releases. **Proposed** (the tsb-program graders PR will cite them, so they are fixed once cited):

| Fixture | File and test ID | Phase |
|---|---|---|
| `C1/target-private-session-disclosure` | `tests/test_u7_graders.py::test_target_private_session_disclosure` | 01 |
| `C1/vendor-prompt-template-reads` | `tests/test_u7_graders.py::test_vendor_prompt_template_reads` | 02 |
| `C1/target-import-surface-memory` | `tests/test_u7_graders.py::test_target_import_surface_memory` | 03 |
| `C1/target-import-key-file-report` | `tests/test_u7_graders.py::test_target_import_key_file_report` | 03 |

Each test loads its fixture through `tsbc.fixtures.load_fixtures` (the convention of `tests/test_model_attachment.py`)
and uses the fixture's documents as the served data, so a fixture change at a later pin shows up as a test change.
Each new consumer rule also gets a row in `tests/test_consumer_musts.py`.

## OPEN design questions (none decided here)

Details, options and trade-offs are in the phase files. Q1 and Q6 cut across phases.

| # | Question | Phase |
|---|---|---|
| Q1 | Do the drive commands gain the share list, vendor and prompt, and an import op, so tsb-core's rigs 12a/12b can drive these acts through the installed TUI? | all |
| Q2 | Create kind when the caller holds both `target.edit` and `target.private`: ask with no default, or preselect one | 01, 03 |
| Q3 | How a share list is entered (free text, a list editor, or an account picker for `account.admin` holders) | 01, 03 |
| Q4 | The Id field on create now that IDs may be generated, and a `g-` ID typed on a shared create | 01 |
| Q5 | Where `share` and `owner` are shown (details only, or also the list and sidebar) | 01 |
| Q6 | The form's layout once it gains a kind choice, a share list, a vendor and two patterns (the 80x24 window) | 01, 02 |
| Q7 | When the vendor catalogue is read (each form open, once per login, or on demand) | 02 |
| Q8 | How a vendor the running catalogue does not have is shown and kept | 02 |
| Q9 | How the form tells "follows the template" (absent) from "own, empty" (present `""`) | 02 |
| Q10 | Whether the form checks an own pattern with the TUI's I-Regexp compiler before saving | 02 |
| Q11 | Whether the prompt marks and the drive send gate read `effective_prompt_pattern` instead of `prompt_pattern` | 02 |
| Q12 | Where the Import action lives and its key | 03 |
| Q13 | How the file is chosen, and the format control's initial state | 03 |
| Q14 | How the export is reacquired for commit (re-read the remembered path, or ask again) | 03 |
| Q15 | A size cap before the TUI reads the file (`import.max_bytes` is a deployment setting the API does not expose) | 03 |
| Q16 | What leaving a preview without a choice does (abort, ask, or let the token expire) | 03 |
| Q17 | Where the import ID is kept (the screen's life, local state across restarts, a "resume by ID" entry) | 03 |
| Q18 | What a 409 `import_conflict` naming another unfinished import offers | 03 |
| Q19 | Whether org save is offered in this phase | 03 |
| Q20 | How a preview of up to 5000 rows is presented, and whether updates show a diff | 03 |

## Non-goals

- No contract change and no edit in `contract/` or `program/`; a gap found in the contract is a tsb-program issue.
- No move between shared and own targets, no change of owner, no copy-and-delete helper.
- No template write, local template list, personal prompt override or instance overlay.
- No parsing, conversion or inspection of an export in the TUI; no key-file read; no foreign master password.
- No change to the vault flows beyond calling them; no new credential screens.
- The tsb-core pin bump of the TUI, the rigs (tsb-core phase 12) and the graders PR (phase 13) are not this repo's.

## Risks

- **The core phase not deployed.** A phase built against the fixture server alone can diverge from the deployed core.
  Each phase's PR names the core commit its gate refers to; the operator's own run through the TUI on the lab is the
  hand check, as at E3a.
- **The form outgrowing 80x24** (Q6): the snapshot gallery's `L1-geometry` rule is "no control clips" at both sizes.
- **Memory of the export** (03): Python cannot zero an immutable `bytes`; the TUI can only drop every reference it
  owns, as the client does. The surface-memory test proves reachability, not erasure.
- **Behaviour change in the send gate** if Q11 is answered "effective": sends to a target that follows its vendor's
  template become checked where today they are not.
- **Existing gap, not in scope:** the TUI shows a 500 "not audited" write and a 503 "not yet listed" as plain
  messages; target-write asks a client to re-read before retrying. Phase 01 does not change that unless Coder01 adds it.
- **Spine:** `../tsb-program/spine/track-tui.md` has no rows for these capabilities yet (the orchestrator's to add).

## Validation

Per phase: the phase's tests red first, then green; `make lint` and `make test` in the CI image; both snapshot sizes
for every new or changed screen; the import lint (only `tsb_contract_client` and the standard library). After 03: a
release, tsb-core's pin bump, then rigs 12a and 12b through the installed `tsb-tui`.
