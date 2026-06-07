# Design — cli

## Overview

`main.py` is a thin `argparse` front end. It loads `Settings` (failing fast on config
errors), constructs the collaborators and the `Orchestrator`, dispatches the chosen
subcommand, prints human-readable output, and returns a process exit code. It contains no
business logic.

## Architecture

```mermaid
graph TD
    argv --> parse[argparse: queue|run|status]
    parse --> cfg[load_settings → fail fast]
    cfg --> wire[construct JobStore, Scraper, Extractor, Complementer, Writer, Orchestrator]
    wire --> disp{subcommand}
    disp -- queue --> q[orch.build_queue_from_file]
    disp -- run --batch --> rb[orch.run batch=True]
    disp -- run --url --> ru[orch.run_single]
    disp -- status --> st[store.summary]
    q & rb & ru & st --> out[print + exit code]
```

## Components and Interfaces

```python
def build_parser() -> argparse.ArgumentParser:
    """queue --links FILE | run [--batch | --url URL] | status"""

async def cmd_queue(orch: Orchestrator, links: Path) -> int
async def cmd_run(orch: Orchestrator, *, batch: bool, url: str | None) -> int
async def cmd_status(store: JobStore) -> int

def main(argv: list[str] | None = None) -> int:
    """Parse args, load_settings (ConfigError → print+exit 2), wire deps,
    asyncio.run the chosen command, return exit code."""
```

- **Inputs:** `argv` (list of strings; defaults to `sys.argv[1:]`).
- **Outputs:** process exit code (`int`); stdout/stderr text. Delegates all work.
- **Dependencies:** `argparse`, `asyncio`, `config-settings`, `orchestrator`, `db-state`.

## Data Models

None of its own. Renders `EnqueueReport`, `RunReport`, and `summary()` dicts to text.

## Error Handling

| Scenario                        | Behavior                                              |
|---------------------------------|-------------------------------------------------------|
| Missing/unknown subcommand/arg  | argparse prints usage; exit `2`                       |
| `ConfigError` (e.g. no API key) | print message to stderr; exit `2`; no work attempted  |
| `--links` file missing          | print clear error; exit `1`                           |
| Command completes               | print summary; exit `0`                               |
| Orchestrator surfaces erro count| still exit `0` (run completed); counts shown in summary|

## Testing Strategy

- **Mock the orchestrator/store** — CLI tests never touch network/DB/xlsx.
- **Unit:** `build_parser()` accepts `queue --links x`, `run --batch`, `run --url U`, `status`; rejects unknown commands (exit 2).
- **Unit:** `main([])` / bad args → non-zero exit, usage printed.
- **Unit:** `main(["status"])` with a mocked store prints the summary dict.
- **Unit:** a `ConfigError` from `load_settings` → exit 2, message on stderr, no orchestrator constructed.
- **Unit:** `main(["queue","--links","missing.txt"])` → exit 1 with a clear message.
