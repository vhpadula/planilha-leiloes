# Implementation Plan — cli

> Build order: **#9** (last). Thin shell over the orchestrator; tested by invoking commands
> against a mocked orchestrator/store. No network/DB/xlsx.

- [ ] 1. Implement the argument parser
  - Create `main.py`; write `build_parser()` for `queue --links FILE`, `run [--batch | --url URL]`, `status`
  - Test: valid commands parse; unknown command/missing arg → argparse exits `2`
  - _Requirements: 1.1, 2.1, 3.1, 4.1, 5.1_

- [ ] 2. Implement config loading + dependency wiring in `main`
  - [ ] 2.1 Write `main(argv=None)` that calls `load_settings` and wires deps, with a test
    - `ConfigError` → print to stderr, exit `2`, no orchestrator constructed; otherwise construct `JobStore`/`Scraper`/`Extractor`/`Complementer`/`Writer`/`Orchestrator`
    - _Requirements: 5.2, 5.3_

- [ ] 3. Implement the command handlers
  - [ ] 3.1 Write `cmd_queue` and a test (mocked orchestrator)
    - Read one URL per line; print added vs skipped; missing file → exit `1` with clear message
    - _Requirements: 1.1, 1.2, 1.3_
  - [ ] 3.2 Write `cmd_run` and tests
    - `--batch` → `orch.run(batch=True)`; `--url` → `orch.run_single`; print progress + final summary (`gravado`/`revisão`/`erro`); completed run exits `0` even with `erro` counts
    - _Requirements: 2.1, 2.2, 3.1, 3.2, 5.3_
  - [ ] 3.3 Write `cmd_status` and a test
    - Print counts from `store.summary()`
    - _Requirements: 4.1_
