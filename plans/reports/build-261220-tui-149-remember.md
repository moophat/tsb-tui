# TUI issue 149 — Remember after refusal

Status: DONE

## Outcome

Remember now unticks on a refused New session open and when selecting a telnet target hides its login fields. In device login it unticks when another prompt round arrives, the login ends, or the pane hides after success. A refused relay leaves it ticked, per Coder01's DEFAULT: the device has not refused the login and the prompt stays open. A later password is saved only after the person ticks Remember again. The existing field clearing, refusal text and save behavior are preserved.

## Places and red-first evidence

| Place and trigger | Red on main | Fixed |
| --- | --- | --- |
| New session: refused open | Checkbox remained ticked | Yes |
| New session: telnet hides login fields | Checkbox remained ticked | Yes |
| Device login: another password round, same or higher attempt | Checkbox remained ticked | Yes |
| Device login: non-password round hides the password | Checkbox remained ticked | Yes |
| Device login: refused result ends the login | Checkbox remained ticked | Yes |
| Device login: success hides the pane | Checkbox remained ticked | Yes; the chosen password is still saved |
| Device login: second password submitted without a new tick | It was saved | No save |
| Device login: TSB refuses a relay | Already passed on main | Still passes; tick remains |

The only login-associated Remember controls in the TUI are the two named above. The red pilot run produced five expected assertion failures and one pass for the refused-relay invariant (exit 1); the same-attempt retry was separately red (exit 1). The success-hide and no-new-tick save tests were also run against unchanged main and both failed as intended (exit 1). The final focused run passed all nine cases (exit 0).

## Verification

Tests used the repository fixture servers and pilot, with `NO_COLOR` unset, and the project's declared missing dependencies installed in a temporary test location. The copied contract sufficed; `make contract-init` was not needed for these tests.

- New session login and telnet, device-login pane, Remember, and login-save lifecycle files: **97 passed**, exit 0.
- New session login-keys and redesign files: **45 passed**, exit 0.
- Focused red/green pilots: **9 passed**, exit 0 after the fix.
- `ruff check` on both changed screens and the three changed test files: **All checks passed**, exit 0.
- `git diff --check`: exit 0.

An initial device pilot run could not import the missing dependencies; those failures were environmental, not red evidence. An additional screen-suite run with `NO_COLOR` set had 12 snapshot colour mismatches (exit 1); rerunning it with the repository-prescribed environment produced the 45 passes above. An earlier broader run was stopped after 41 passes (exit 2) when the implementation changed; it was replaced by the complete runs above.

## Diff

Two screen files and three test files changed, plus this report. No commit or push was made. The complete repository suite and frozen program submodule were not checked. All test processes exited.
