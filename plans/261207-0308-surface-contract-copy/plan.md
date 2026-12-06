# U7 — The contract copy becomes the surface contract

**AI-Model:** claude-opus-5-5 (from **coder03**, the licensing session)
**Date:** 2026-12-07
**Status:** draft plan, nothing applied. It waits on the program's licensing decision. Once that decision lands, it also waits on the first program release that carries the surface contract.
**Inputs:** main `ad84f63`; program `v0.27.0` pinned in `contract.pin`.

## Outcome

tsb-tui's `contract/` directory keeps exactly what a surface builds against: the surface contract. The surface contract is these parts of the contract:
- the surface-to-core protocols;
- the REST and WebSocket schemas and the OpenAPI;
- the C1, C2 and C7 fixtures;
- the thin client;
- the fixture server (`tsbc serve`).

These things keep working, unchanged:
- the TUI's tests run from this repo alone;
- the release job builds the contract wheel, the tarball and the zips from the copy.

This is the TUI's part of a wider plan, which is held with the program. That plan also narrows the copies in tsb-web and tsb-webterminal the same way.

## Steps

### 1. Terminal goldens owned by the TUI

`tests/test_term_engine.py` checks the TUI's own engine against the contract's C4 golden fixtures, decoded with the contract's codec. What the test needs is output bytes and an expected screen, so it should not depend on the C4 format.

- A one-off script, `tools/convert-c4-goldens.py`, is kept for the record. For each golden at the pinned release, it writes `tests/data/term/<name>.json`: the steps in order (output bytes and resizes) and the expected screen.
- The test then reads only `tests/data/term/` and imports nothing from the contract's codecs.
- Red first: the new test fails before the data exists. It also fails when one expected cell is changed.

### 2. The swap

Once the program release that carries the surface contract exists:

- `tools/contract-pin.sh copy` writes the surface contract at that release into `contract/`, and records its tree id in `contract.pin` as `surface-tree:`.
- `copy-check` stays offline and compares the index's `contract/` tree with `surface-tree:`, so any clone can verify its own copy.
- `contract/tools/build-tarball.sh` ships the surface tree, and `.github/scripts/tests/test_contract_tarball.py` follows its list.
- `make test`, `make lint` and `make contract-copy-check` pass on the swap PR.
- The release job (`release.yml`) and `packaging/assemble.py` work unchanged on the narrowed copy. The first release after the swap is checked by building the wheel, the tarball and each zip.

### 3. Public text

Remove or reword the README lines that link into private repos: `README.md:275`, `:326`, `:329`, `:348` and `:428`, plus `packaging/engine/README.md:15` and `:46`. These lines point readers at harness and deploy scripts that an outside reader cannot open. `README.md:622-624` stays: it is the repo's extraction history and links nowhere.

## Validation

- The steps above, each with its check.
- An anonymous clone builds and runs the full test suite with no private access.

## Not here

The licensing decision itself, and anything outside this repository. tsb-tui's licence stays Apache-2.0 (`LICENSE`, `NOTICE`).
