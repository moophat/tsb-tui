# Issue 200: focused inputs

The compact import and search inputs grew to two rows on focus. The import screen's Resume click missed when the input blurred and the layout moved. Both screens now use issue 199's focused-input rule: one row, no border, and the accent background tint. New session's more specific rules already keep its filter and login fields to one row; the app's login-row width rule applies to those same fields. Neither file needed a product change.

| Place | Red on main | Fixed | Pilot observation on unchanged code |
|---|---|---|---|
| Target import | Yes | Yes | Height 2; click on Resume import missed |
| New session filter | No | No | Height 1; click on reuse choice reached it |
| New session login row | No | No | Username and password each height 1; click on Remember reached it |
| Search prompt | Yes | Yes | Height 2; Enter returned the query and Escape returned None |
| App login-row width rule | No | No | The same New session username and password pilots passed |

The search prompt has no control below its input. Per Coder01's ruling, its pilot checks height and Enter/Escape instead of a click.

Verification (all with `NO_COLOR` unset):

- On unchanged product code, `pytest -q -p no:cacheprovider tests/test_focused_input_rows.py`: 2 failed, 3 passed, exit 1. The failures were import height 2/click missed and search height 2; search Enter/Escape passed.
- After the CSS change, the same command: 5 passed, exit 0.
- `pytest -q -p no:cacheprovider tests/test_target_import.py tests/test_scroll_search.py tests/test_new_session_login.py`: 99 passed, exit 0.
- `ruff check tsb_tui/screens/target_import.py tsb_tui/screens/chrome_dialogs.py tests/test_focused_input_rows.py`: all checks passed, exit 0.

Tests used the contract fixture server and pinned project dependencies. No real target was used. The full suite was not run. No process started for this work remains running. No commit or push was made.

Status: DONE

## Snapshot follow-up — BLOCKED

Regenerated the six requested gallery baselines using the gallery's `TSB_TUI_SNAPSHOT_DIR` mechanism and the six exact parametrized cases. The regeneration run passed: 6 passed, exit 0. This gallery test calls `settle_snapshot` with `regen_env`, not `update_env`.

Comparison of committed and regenerated SVGs, including rendered pixel rows and text:

| Snapshot | Observed changes |
|---|---|
| target-import-80x24.svg | Focused path input border disappears and the one-row tinted input shows its placeholder; controls below move up one row. |
| target-import-160x45.svg | Same focused input and one-row upward shift. |
| target-import-preview-80x24.svg | Focused filter becomes one row, its border disappears, and the table below moves up; independently, randomly generated import, target, and credential IDs change, including the heading above the filter and credential row. |
| target-import-preview-160x45.svg | Same input and table change; independently, generated IDs change in the heading, target rows and credential row. |
| scroll-search-80x24.svg | The focused search line loses its border and shows the placeholder with the tint. |
| scroll-search-160x45.svg | The same focused search-line change. |

The gallery's `IMPORT_IDS` normalizer masks these random identifiers for assertions, but the raw committed SVGs and rendered images do contain differences outside the permitted regions. Stopped at that finding as instructed. The six regenerated SVGs remain in the working tree for inspection; the two preview files include these unrelated identifier changes. The requested PNGs and post-regeneration verification were not produced or run after the stop. No commit or push was made.

Status: BLOCKED

## Snapshot follow-up — completion

Coder01 accepted the generated-ID differences in the two import-preview SVGs; the six regenerated baselines are retained. CairoSVG rendered the old and new 80×24 target-import and scroll-search snapshots to the four `200-*-old.png` and `200-*-new.png` files in this report directory (exit 0).

Verification with `NO_COLOR` unset and regeneration disabled:

- Six exact `test_every_manifest_entry_is_reachable_by_keys` cases for target-import, target-import-preview and scroll-search at both sizes: 6 passed, exit 0.
- `tests/test_focused_input_rows.py`: 5 passed, exit 0.

No commit or push was made. No process started for this follow-up remains running.

Status: DONE
