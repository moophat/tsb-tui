# TSB chrome theme lane report

**AI-Model:** codex
**Status:** BLOCKED

## Contract and steps

Implement the dark `tsb` chrome theme from the seven brand tokens, preserving the default and suggested `tsb-default` scheme. No mark, parser, picker, config, ledger or existing baseline changes. The lane brief’s later rulings supersede adoption-plan display-name, README/mark and gallery instructions.

- [x] Read the brief, supplied brand inputs, parser, themes, picker and owning tests; baseline `make lint` exited 0 (123 passed).
- [x] Add all 20 roles with recorded mixes and extend the two theme lists.
- [x] Capture the main screen, picker and About at 80×24 and 160×45 using existing fixture/capture helpers.
- [x] Run the required tests, final lint and scope checks; inspect generated snapshots.
- [ ] Resolve the exported SVG page-background blocker below; gate 2 is not satisfied.

Acceptance: existing gates pass; each requested SVG contains charcoal background and bone text; only allowed paths change. No commit: the orchestrator owns committing.

## Baseline

`make lint` — exit 0: ruff passed; 123 tests passed in 90.67s; import lint clean; docs-branch guard no-op outside a PR event; environment check explicitly skipped on this lane (maintainers’ side); all engine hashes verified.

## STOP: exported page background

The brief requires each SVG to contain CHARCOAL **as the page background**. All six generated SVGs contain CHARCOAL TUI background rectangles and BONE text, but their outer page rectangle is `#292929`. Textual 8.2.8 `App.export_screenshot` creates a Rich console and calls `console.export_svg(title=...)` without a terminal theme. The existing `shoot` fixture calls that exporter unchanged. Merely grepping for the brand colours passes while this page-background requirement fails. The new focused test currently checks content rectangles and text, not the outer page rectangle; it must not be treated as proof of that requirement.

No capture, parser or application changes were made after identifying this gap. The six SVGs and matching text captures remain reviewable, uncommitted artifacts. Nothing has been staged or committed. All commands have exited; no process remains running from this task.

Options for the operator/orchestrator:

1. Accept the standard Rich export frame (`#292929`) and clarify gate 2 to require CHARCOAL in the actual TUI chrome background. This preserves the existing capture helper exactly.
2. Authorize a theme-aware export for this focused gallery test, using Rich’s terminal-theme argument through an explicitly scoped capture-helper extension in `tests/test_snapshots.py`. Keep production export and existing snapshots unchanged; regenerate only new `tsb` files and assert the outer page rectangle is CHARCOAL. Recommended if “page background” is literal.
3. Authorize a production screenshot exporter change in `tsb_tui/app.py` so exported pages follow the selected theme. This expands the allowed paths and affects other screenshot consumers.

The brief does not specify which capture contract to change, and requires a STOP for an unspecified design decision. Gate 2 remains blocked pending that choice. The default terminal scheme background remains `#0a0a0a`, as specified by `scheme = "tsb-default"`; it has not been recoloured to disguise the export frame.

## Recorded mixes

Channel interpolation is `round(A + (B - A) * percentage / 100)` independently for each sRGB byte channel, matching the token sheet’s examples. These formulas also appear in the theme header.

| Role | Mix | Result |
|---|---|---|
| surface | CHARCOAL → SLATE 41 % | `#282E33` |
| surface_2 | CHARCOAL → SLATE 25 % | `#23282D` |
| surface_3 | CHARCOAL → SLATE 40 % | `#272D33` |
| text_faint | STEEL → CHARCOAL 5 % | `#969CA8` |
| accent_soft | CHARCOAL → AMBER 8 % | `#2D2D27` |
| accent_hot | AMBER → BONE 15 % | `#FCCC6B` |
| warn | PHOSPHOR → AMBER 75 % | `#DED467` |
| danger | AMBER → BONE 25 % | `#F9D079` |
| rec | AMBER → BONE 25 % | `#F9D079` |
| steel | SLATE BLUE → BONE 4 % | `#7C96B8` |

The file surface equals the runtime computed surface. No other role required the steel exception. Steel’s whole-percent scan toward BONE gives surface ratios 4.3482, 4.3984, 4.4546, 4.4642 and 4.5209 at 0, 1, 2, 3 and 4 percent respectively: 4 percent is the first passing mix.

## Contrast evidence

Measured with `config.load(..., environ={}, overrides=['theme.name=tsb'])`, `role_colours` and `contrast_ratio`; also asserted runtime roles equal every parsed file role.

| Role | On bg | On surface |
|---|---:|---:|
| text | 13.2732 | 10.9989 |
| text_muted | 6.5291 | 5.4104 |
| text_faint | 6.0130 | 4.9827 |
| accent | 10.7757 | 8.9293 |
| steel | 5.4557 | 4.5209 |
| ok | 12.3255 | 10.2135 |
| warn | 10.8292 | 8.9737 |
| danger | 11.3085 | 9.3709 |

`on_accent` on `accent`: 10.7757:1. The existing contrast tests additionally passed all their 4.5:1 text/state pairs on bg, surface, surface_2, surface_3 and accent_soft, plus rendered menu and rail checks.

## Commands and results

`$PYTHON` below denotes the existing project test environment’s Python 3.12.3 interpreter (Textual 8.2.8, pytest 9.1.1). The machine-specific interpreter location is intentionally omitted per the brief. Commands were run serially in the foreground and awaited through exit.

- `env -u NO_COLOR python3 -m pytest tests/test_packaged_looks.py tests/test_redesign_contrast.py tests/test_chrome_themes.py tests/test_theme_picker.py -p no:cacheprovider` — exit 2 during collection: system Python lacks `argon2`; no test results claimed for that attempt.
- `env -u NO_COLOR "$PYTHON" -m pytest tests/test_packaged_looks.py tests/test_redesign_contrast.py tests/test_chrome_themes.py tests/test_theme_picker.py -p no:cacheprovider` — exit 0, **96 passed in 175.48s**, no skips.
- `env -u NO_COLOR TSB_TUI_SNAPSHOT_DIR=tests/snapshots "$PYTHON" -m pytest tests/test_snapshots.py -k tsb_gallery_main_picker_and_about -p no:cacheprovider` — exit 0, **2 passed, 91 deselected in 4.22s**, no skips. Generated the requested six SVGs and their six text captures.
- `env -u NO_COLOR "$PYTHON" -m pytest tests/test_snapshots.py -k gallery -p no:cacheprovider` — exit 0, **14 passed, 79 deselected in 23.15s**, no skips. Includes the existing gallery with `tsb` added; output used the fixture’s temporary directory, so other baselines were untouched.
- `make lint PYTHON="$PYTHON"` — exit 0: **123 passed in 85.16s**; ruff passed; import lint clean (218 files); docs-branch guard no-op outside a PR event; lane environment check explicitly skipped on the maintainers’ side; engine shared object and all header hashes verified.
- `git diff --check` — exit 0, no whitespace errors.
- `git diff --stat` — exit 0, tracked changes shown below; no default config change. New files are untracked, so scope was additionally checked using `git diff --name-only` plus `git ls-files --others --exclude-standard`: **16 changed/new files, all allowed; default unchanged**.

```text
 tests/test_chrome_themes.py |  4 ++--
 tests/test_snapshots.py     | 58 ++++++++++++++++++++++++++++++++++++++++++---
 2 files changed, 57 insertions(+), 5 deletions(-)
```

The complete suite (`make test`) was not run: the current lane brief specifies the focused gate set above. No existing test or gate was weakened. The focused gallery’s generic assertions pass, but the separately inspected page background fails gate 2.

## SVG colour counts

Command: `for colour in '#1B1F23' '#E8E6DF'; do grep -oi "$colour" tests/snapshots/tsb-*.svg | sort | uniq -c; done` — exit 0. Matching is case-insensitive because the parser normalizes hex values to lowercase. Counts are occurrences, including styles; they do not prove the outer-page background.

```text
    179 tests/snapshots/tsb-about-160x45.svg:#1b1f23
     55 tests/snapshots/tsb-about-80x24.svg:#1b1f23
    179 tests/snapshots/tsb-main-160x45.svg:#1b1f23
     95 tests/snapshots/tsb-main-80x24.svg:#1b1f23
     93 tests/snapshots/tsb-picker-160x45.svg:#1b1f23
     48 tests/snapshots/tsb-picker-80x24.svg:#1b1f23
      2 tests/snapshots/tsb-about-160x45.svg:#e8e6df
      2 tests/snapshots/tsb-about-80x24.svg:#e8e6df
      1 tests/snapshots/tsb-main-160x45.svg:#e8e6df
      1 tests/snapshots/tsb-main-80x24.svg:#e8e6df
      2 tests/snapshots/tsb-picker-160x45.svg:#e8e6df
      2 tests/snapshots/tsb-picker-80x24.svg:#e8e6df
```

Parsed with `xml.etree.ElementTree`: the first root-level SVG rectangle has `fill="#292929"` in **all six files**. This is the unresolved evidence, not a passing gate.

## Review checkpoint

Theme lookup is glob-based; picker and parser stay unchanged. All 20 roles are present, Q5’s accent/ok/on_accent are exact, and the suggested scheme is `tsb-default`. No README, mark, docs, ledgers, program pin, default config or redesign-gallery baselines changed. Capture assertions verify a real session prompt, the selected theme row, About content and brand-colour presence. Resolving the page-background requirement and strengthening its assertion remain pending.

## Ruling (the orchestrator, 2026-12-02 16:1x)

Option 1. The grey `#292929` outer rectangle is the export window Rich draws around every screenshot: all 146
snapshots already in `tests/snapshots/` carry it, whatever their theme. Gate 2 meant the theme's own background,
which is CHARCOAL in all six files and is what the focused test asserts. No further change; the stop was right,
because the brief's wording named the wrong rectangle.

## Round 2 (review on PR #141)

Two review findings from the orchestrator, both confirmed true, and the snapshot regeneration they required.

### Changes

- `tests/test_snapshots.py`, `test_tsb_gallery_main_picker_and_about`: after `screen.close_sidebar()` the test shot
  before Textual’s next layout pass returned the sidebar’s width to the canvas, so `tsb-main-80x24` still carried the
  Targets sidebar. Added, immediately after `close_sidebar()`, the same wait the existing test in this file uses
  (`"the canvas to take the width the closed sidebar gave back"`), guarding on `not screen.sidebar_open`,
  `screen.canvas is not None` and `screen.canvas.size.width == size[0] - screen.rail.size.width - 4`. Every other wait
  and assertion is unchanged.
- `tsb_tui/themes/tsb.toml`: the header line now reads `... rounded to nearest, halves to even (Python's round):`.
  `accent_hot`’s green channel is exactly 204.5 and the file holds 204, which Python’s round resolves to even. No colour
  value changed.

### Regenerated files

Only the two `80x24` main captures changed; the other ten `tsb-*` snapshots were regenerated byte-identical.

- `tests/snapshots/tsb-main-80x24.txt`
- `tests/snapshots/tsb-main-80x24.svg`

First three lines of `tests/snapshots/tsb-main-80x24.txt` — the rail, then the session frame, no sidebar:

```text
▸  │┏━ 1 · rtr-core-01 · live · yours · you type · recorded ━━━━━━━━━━━━━━━━━━━┓
▦  │┃ rtr-core-01#show clock                                                   ┃
◆  │┃ *14:02:07.311 ICT Sat Oct 10 2026                                        ┃
```

### Results

- Regenerate (`TSB_TUI_SNAPSHOT_DIR=tests/snapshots`, `-k tsb_gallery_main_picker_and_about`): `2 passed, 91 deselected`.
- Focused test without `TSB_TUI_SNAPSHOT_DIR`: `2 passed, 91 deselected`.
- `pytest tests/test_snapshots.py -k gallery`: `14 passed, 79 deselected`.
- `pytest tests/test_chrome_themes.py tests/test_theme_picker.py`: `59 passed`.
- `make lint`: exit 0 — `All checks passed!`, `123 passed`, `import-lint: clean (./ 218 files)`, engine check `object matches PIN`.

No existing test or gate was weakened. Nothing outside the allowed paths changed.

## Round 3 (verify the steel fix round on PR #141)

CI on head `b6de3bcb` failed six tests: `tests/test_redesign_rail_tint_keys.py:155` (the `tsb` theme's
`steel` below 4.5 on the sessions tint), the snapshot tests behind `redesign-p6/theme-picker-{80x24,160x45}.svg`,
and the credential captures (`credentials-80x24.svg` / `credentials-160x45.svg`). A prior lane (DeepSeek, model
stalled before its report) left uncommitted changes to `tsb_tui/themes/tsb.toml` and four picker SVGs. This round
verifies that fix without regenerating anything. **AI-Model:** strata.

### Steel change (`git diff tsb_tui/themes/tsb.toml`)

- Mix: `steel = SLATE BLUE → BONE`, **old 4 % → `#7C96B8`**, **new 13 % → `#879EBB`**.
- Header line, old: `# steel       = SLATE BLUE → BONE at 4 %, giving #7C96B8`.
- Header line, new: `# steel       = SLATE BLUE → BONE at 13 %, giving #879EBB`, plus the note
  `... reaching 4.5:1 on both the surface and the sessions tint (#2E353A) is 13 % (5.00:1 on #282E33 and
  4.53:1 on #2E353A), as ruled for the steel role.`
- Interpolation check (`round(A + (B - A) * pct / 100)` per sRGB byte, `A = SLATE BLUE #7893B6`, `B = BONE #E8E6DF`):
  at 13 % R `120+112·0.13=134.56→135 (0x87)`, G `147+83·0.13=157.79→158 (0x9E)`,
  B `182+41·0.13=187.33→187 (0xBB)` = `#879EBB`; at 4 % R/G/B → `#7C96B8`. The recorded value matches the formula.

### Steel contrast, from the test's own formula (`tsb_tui/theme.py:contrast_ratio`, `_walk` in
`test_redesign_rail_tint_keys.py`)

The sessions tint is `_walk(surface #282E33, dark, 1.1) = #2e353a` (tint/bg 1.3312, tint/surface 1.1031).
Surface and tint ratios for `steel`:

| steel | on surface #282E33 | on sessions tint #2e353a | verdict |
|---|---:|---:|---|
| OLD `#7C96B8` (4 %) | 4.5209 | **4.0982** | fails the tint (< 4.5) — the CI failure at line 155 |
| NEW `#879EBB` (13 %) | 4.9963 | 4.5292 | passes both |

Whole-percent scan toward BONE (first passing mix is 13 %): p=12 tint 4.4694 (fail), **p=13 tint 4.5292
(first pass)**, p=14 4.5848, p=15 4.5948. So 13 % is the smallest whole percent that reaches 4.5 on both the
surface and the sessions tint. The header's rounded figures (5.00 / 4.53) match these.

### Commands and results (`$PYTHON` = the project test environment's Python 3.12.3, as in Rounds 1–2)

- `env -u NO_COLOR "$PYTHON" -m pytest "tests/test_redesign_rail_tint_keys.py::test_targets_keep_the_surface_and_sessions_walk_one_step_further" -p no:cacheprovider` — **12 passed in 41.46s** (all six themes × two sizes; the `tsb` steel/tint case now passes). The whole file is covered by the full suite below (a foreground run of the full file exceeded a 120 s cap).
- `env -u NO_COLOR "$PYTHON" -m pytest tests/test_redesign_contrast.py tests/test_packaged_looks.py tests/test_chrome_themes.py -p no:cacheprovider` — **54 passed in 57.98s**, no skips.
- `env -u NO_COLOR "$PYTHON" -m pytest tests/test_redesign_gallery.py -k theme-picker -p no:cacheprovider` — **2 passed, 74 deselected in 8.52s**.
- `env -u NO_COLOR "$PYTHON" -m pytest tests/test_redesign_gallery.py -k credentials -p no:cacheprovider` — **2 passed, 74 deselected in 7.95s** (the credential captures, entry `credentials`).
- `env -u NO_COLOR "$PYTHON" -m pytest tests/test_snapshots.py -k tsb -p no:cacheprovider` — **4 passed, 89 deselected in 7.37s**.
- `make test PYTHON="$PYTHON"` (whole suite) — exit 0: **2843 passed, 3 skipped in 1:08:30**. The 3 skips are
  `tests/test_installers.py` (`run in the CI image for the hash-pinned pwsh and Pester inputs`), documented and
  unrelated to this change. No test failed.
- `make lint PYTHON="$PYTHON"` — exit 0: `SKIP: ruff — not installed` (allowed outside CI), `123 passed in 84.68s`,
  `import-lint: clean (./ 218 files)`, `docs_branch_guard: no event, not pull_request — no-op`, leak-check ran,
  `engine-check: shared object and all headers verified; object matches PIN`.

No test was run with `TSB_TUI_SNAPSHOT_DIR` set, so nothing was regenerated; the snapshot tests compared the live
render against the four already-changed SVGs on disk.

### Why each changed SVG changed (HEAD vs working tree, occurrence counts)

- `tests/snapshots/redesign-p6/theme-picker-80x24.svg` and `-160x45.svg`: the picker's theme list now includes
  the `tsb` theme. Added lines carry the new row `tsb` / `TSB Default` / `dark · TSB` and tsb's steel as a preview
  swatch. Counts (`'tsb'`, old steel `#7c96b8`, new steel `#879ebb`): `'tsb'` **4 → 5**; `#7c96b8` **0 → 0**;
  `#879ebb` **0 → 1**. Cause: the theme's existence in the picker list.
- `tests/snapshots/tsb-picker-80x24.svg` and `-160x45.svg`: rendered in the `tsb` theme, so only steel's hex
  moved. Counts: `#7c96b8` **1 → 0** (removed), `#879ebb` **0 → 1** (added); `'tsb'` unchanged at 6. Cause:
  steel's new hex.

The credential captures (`credentials-80x24.svg` / `credentials-160x45.svg`) did **not** change and were not
regenerated: the redesign-p6 gallery renders in the default `terracotta` theme, so tsb's steel does not touch them;
per the brief rule the lane correctly STOPped on them. They pass in this tree.

### `_regen_check/`

`tests/snapshots/_regen_check/` (credential / probe-credential / probe-update-credential / theme-picker scratch
SVGs) is untracked, referenced by no test, code, config or manifest (`grep -rIl "_regen_check"` → no hits). It is
scratch left by the prior lane. Deleted. `git diff --name-only` now lists only the allowed paths:
`tsb_tui/themes/tsb.toml`, `tests/snapshots/redesign-p6/theme-picker-{80x24,160x45}.svg`,
`tests/snapshots/tsb-picker-{80x24,160x45}.svg`.

### Round 3 result

Every named test, the whole suite, and lint pass on the working tree with the lane's uncommitted fix. The steel
13 % mix is the smallest whole percent that clears 4.5 on both the surface and the sessions tint; the four picker
SVGs changed for the recorded reasons; the credential captures are correctly untouched; the scratch dir is removed.
Nothing outside the allowed paths changed, and nothing was committed. No process remains running.
