# Spec Plan — Automação de Leilões Imobiliários

Cross-cutting planning document for the auction-data automation system described in
`CLAUDE.md` and `Architecture.md`. Each module has its own spec set under
`docs/specs/{module}/` containing `requirements.md`, `design.md`, and `tasks.md`.

> **Status legend:** Phase 1 = Requirements, Phase 2 = Design, Phase 3 = Tasks.
> This README is built up progressively. Sections marked _(Phase 2)_ / _(Phase 3)_
> are completed once their phase is approved.

---

## Module inventory

| # | Spec folder        | Source file(s)                          | Responsibility (one line)                                              |
|---|--------------------|-----------------------------------------|------------------------------------------------------------------------|
| 1 | `config-settings`  | `config/settings.py`                    | Single source of truth: env vars, `ROW_MAP`, constants, tunables.      |
| 2 | `db-state`         | `db/state.py`                           | Persistent SQLite job queue (`jobs` table) via `aiosqlite`.            |
| 3 | `validator`        | `core/validator.py`                     | Pydantic schema, JSON parsing/coercion, confidence flags.             |
| 4 | `scraper`          | `core/scraper.py`                       | Playwright render, clean-text extraction, block/CAPTCHA detection.    |
| 5 | `extractor`        | `core/extractor.py`, `prompts/extractor.txt` | Claude API (Batch + sync), prompt assembly, raw JSON per URL.    |
| 6 | `complement`       | `core/complement.py`                    | QuintoAndar→VivaReal→OLX→Prefeitura cascade for m²/IPTU/condomínio.    |
| 7 | `writer`           | `core/writer.py`                        | openpyxl write into fixed `ROW_MAP`, hyperlinks, highlights, backup.  |
| 8 | `orchestrator`     | `core/orchestrator.py`                  | Queue/concurrency/retry/resume/progress; wires all modules.           |
| 9 | `cli`              | `main.py`                               | CLI entry: `queue`, `run --batch`, `run --url`, `status`.             |

---

## 1. Dependency graph

Build order is driven by *internal* dependencies (which module imports which). A module
can be built once everything it points to exists.

```mermaid
graph TD
    config[config-settings]
    db[db-state]
    val[validator]
    scr[scraper]
    ext[extractor]
    comp[complement]
    wr[writer]
    orch[orchestrator]
    cli[cli / main.py]

    config --> db
    config --> val
    config --> scr
    config --> ext
    config --> comp
    config --> wr

    val --> ext
    val --> wr

    db --> orch
    scr --> orch
    ext --> orch
    val --> orch
    comp --> orch
    wr --> orch

    orch --> cli
    config --> cli
    db --> cli
```

### Build tiers (what can be built in parallel)

| Tier | Modules                          | Can start once…                          |
|------|----------------------------------|------------------------------------------|
| 0    | `config-settings`                | immediately (no internal deps)           |
| 1    | `db-state`, `validator`, `scraper` | `config-settings` exists — **parallel**  |
| 2    | `extractor`, `writer`, `complement` | their Tier-0/1 deps exist — **parallel** |
| 3    | `orchestrator`                   | all of Tiers 0–2 exist                    |
| 4    | `cli`                            | `orchestrator` exists                     |

- `validator` is **pure** (no I/O) and depends only on the data contract → can be built
  in parallel with `config-settings` if the field list is frozen.
- `extractor` needs `validator` (to hand back parseable JSON the validator accepts).
- `writer` needs `validator` (consumes `LeilaoData`) and `config-settings` (`ROW_MAP`).
- `complement` reuses Playwright like `scraper` but does **not** import it — independent.

---

## 2. Task breakdown

Per-module task breakdown (exact inputs/outputs, external deps, edge cases, acceptance
criteria) lives in each module's `requirements.md` (the *what* + acceptance criteria) and
`tasks.md` (the *steps*). Type-level input/output contracts live in each `design.md`.

See:
- [`config-settings/`](./config-settings/) · [`db-state/`](./db-state/) · [`validator/`](./validator/)
- [`scraper/`](./scraper/) · [`extractor/`](./extractor/) · [`complement/`](./complement/)
- [`writer/`](./writer/) · [`orchestrator/`](./orchestrator/) · [`cli/`](./cli/)

---

## 3. Integration points (finalized contracts)

The end-to-end data contract that flows through the pipeline:

```
url ──scraper──▶ PageResult ──extractor──▶ ExtractionResult.raw_json
                                   │
                          validator ▼  parse_and_validate(raw)
                              LeilaoData (Pydantic)
                                   │
                        complement ▼ enrich(endereco, bairro)
                              ComplementData
                                   │
                            writer ▼ write_imovel(LeilaoData, ComplementData, url)
                              WriteResult + cells written to .xlsx
```

Each contract is a concrete type defined in the producer's `design.md`:

| From → To                   | Exact contract                                                                                                   |
|-----------------------------|------------------------------------------------------------------------------------------------------------------|
| `scraper` → `extractor`     | `PageResult{ url:str, text:str\|None, status:"ok"\|"blocked"\|"timeout"\|"error", block_reason:str\|None }`. Only `status=="ok"` carries usable `text`. |
| `extractor` → `validator`   | `ExtractionResult{ url:str, raw_json:str\|None, status:"ok"\|"failed", error:str\|None }`. Validator consumes `raw_json` via `parse_and_validate(raw)`. |
| `validator` → `writer`      | `LeilaoData` (Pydantic, fully typed: `area_util:float`, `data_2a_praca:date`, optionals normalized to `None`). Raises `LeilaoValidationError` on failure. |
| `validator` → `writer` (fmt)| `low_confidence_fields(data) -> set[str]` tells the writer which cells to fill `FFFF00`.                          |
| `complement` → `writer`     | `ComplementData{ valor_m2:float\|None, iptu:float\|None, condominio:float\|None, sources:dict[str,str] }`.        |
| `db/state` → `orchestrator` | `JobStore` async API: `init`, `enqueue(list[str])->EnqueueReport`, `next_pending()->Job\|None`, `set_status`, `set_result`, `set_col_idx`, `record_error`, `reset_in_progress`, `summary()->dict`. |
| `orchestrator` → `cli`      | `RunReport{ gravado:int, revisao:int, erro:int, total:int }`; `run_single(url)->Job`.                            |

**Contract test obligation:** for each row above, a test asserts the producer emits exactly
the type the consumer expects (see each `design.md` "Testing Strategy").

---

## 4. Implementation order

Ordered to maximize *isolated testability* — each step is verifiable with fixtures and
mocks, no live network or real spreadsheet required.

1. **`config-settings`** — pure constants + env loading. Trivially unit-testable; unblocks everything.
2. **`validator`** — pure Pydantic; fully testable with JSON string fixtures. Freezes the data contract early.
3. **`db-state`** — SQLite; testable against a temp/in-memory DB. No network.
4. **`writer`** — openpyxl; testable against a generated temp `.xlsx` fixture. No network.
5. **`scraper`** — Playwright; testable against local saved-HTML fixtures (no live sites).
6. **`extractor`** — Claude API; testable with a mocked Anthropic client + fixture HTML.
7. **`complement`** — portal cascade; testable with saved-HTML fixtures + mocked Playwright.
8. **`orchestrator`** — integrator; testable with all six collaborators mocked.
9. **`cli`** — thin shell; testable by invoking commands against a mocked orchestrator.

**Rationale:** pure/deterministic modules first (1–2), then I/O modules each isolatable
behind fixtures (3–7), then the wiring (8), then the user-facing shell (9). The data
contract (`LeilaoData`) is frozen at step 2 so every downstream consumer codes against a
stable type.

---

## 5. Risk areas

| # | Risk                                   | Likelihood | Impact | Mitigation                                                                                              |
|---|----------------------------------------|------------|--------|--------------------------------------------------------------------------------------------------------|
| R1| **Anti-bot / CAPTCHA** on auction sites | High      | High   | Persistent browser profile, humanized delays, real UA/locale; on CAPTCHA → `revisão` immediately (no retry); never hammer. |
| R2| **API JSON schema drift** (Claude returns prose/markdown, missing field, wrong type) | Med | High | Strict Pydantic validation; strip markdown fences; retry once at `temperature=0`; on failure → `revisão`, never write garbage. |
| R3| **Spreadsheet structure change** (rows shift, formulas move) | Low | Critical | `ROW_MAP` as single source of truth; hard `max_write_row` guard; backup before every write; assert label in column C matches expected before writing. |
| R4| **Complement portals block / no match** | High      | Med    | Cascade with per-step 15s timeout; bairro validation to avoid wrong listing; leave cell blank + mark "busca manual" rather than write a wrong number. |
| R5| **Concurrent xlsx writes / corruption** | Med       | High   | Serialize all workbook writes (single writer, async lock); save after each imóvel; backup file exists for recovery. |
| R6| **Locale parsing** (BR dates `dd/mm`, `R$ 1.234,56`) | Med | Med | Centralize parsing in `validator`/`complement`; `python-dateutil` + explicit BR number normalization; unit tests with BR-format fixtures. |
| R7| **`tipo` misclassification** (judicial vs extrajudicial) → wrong aba | Med | High | Confidence-gated; cross-field rule (processo↔judicial, banco↔extrajudicial); mismatch → `revisão`. |
| R8| **Batch API latency / partial failures** (up to 24h, some requests error) | Med | Med | Poll batch status; map per-request errors back to job rows; resumable via SQLite; never block on whole batch for one failure. |
| R9| **Data loss on crash mid-run**          | Low       | High   | Line-by-line save + per-job status in SQLite; jobs never deleted, only status-changed; resume picks up `pendente`/in-progress. |

---

## 6. Testing strategy

Global principles (no live network, no real spreadsheet in any test):

- **Fixtures over the wire:** saved HTML pages, canned JSON strings, generated temp `.xlsx`.
- **Mock all I/O boundaries:** Anthropic client, Playwright `page`, SQLite path → temp/in-memory.
- **Contract tests at handoffs:** assert the exact type each module emits matches what the
  next consumes (the table in §3).
- **Golden tests for the writer:** write into a fixture workbook, reload, assert cell
  values/links/fills and that rows past `max_write_row` are untouched.
- Per-module test plans are detailed in each `design.md` "Testing Strategy" section.
