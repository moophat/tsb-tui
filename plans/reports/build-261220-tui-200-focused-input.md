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
