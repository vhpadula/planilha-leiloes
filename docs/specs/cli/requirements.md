# Requirements Document — cli

## Introduction

`main.py` is the thin command-line entry point. It parses subcommands, loads config, wires
the orchestrator + db-state, and prints human-readable output. It holds no business logic
of its own — every command delegates to the orchestrator or db-state.

## Requirements

### Requirement 1: `queue` command

**User Story:** As an operator, I want to load links into the queue from a file.

#### Acceptance Criteria

1. WHEN invoked as `python main.py queue --links links.txt` THE CLI SHALL read one URL per line and enqueue each via the orchestrator/db-state.
2. WHEN finished THE CLI SHALL print how many links were newly added vs already present.
3. IF the links file does not exist THE CLI SHALL exit non-zero with a clear message.

### Requirement 2: `run --batch` command

**User Story:** As an operator, I want to process the whole pending queue in batch mode.

#### Acceptance Criteria

1. WHEN invoked as `python main.py run --batch` THE CLI SHALL trigger the orchestrator in batch mode over all pending jobs.
2. THE CLI SHALL display progress and a final summary (gravado / revisão / erro counts).

### Requirement 3: `run --url` command

**User Story:** As an operator, I want to test a single link synchronously.

#### Acceptance Criteria

1. WHEN invoked as `python main.py run --url https://...` THE CLI SHALL enqueue (if needed) and process that one URL synchronously.
2. THE CLI SHALL print the extracted/validated result and the final job status.

### Requirement 4: `status` command

**User Story:** As an operator, I want to see queue health at a glance.

#### Acceptance Criteria

1. WHEN invoked as `python main.py status` THE CLI SHALL print counts grouped by status from `db-state.summary()`.

### Requirement 5: Robust CLI behavior

**User Story:** As an operator, I want predictable exit codes and helpful errors.

#### Acceptance Criteria

1. WHEN an unknown subcommand or missing required argument is given THE CLI SHALL print usage/help and exit non-zero.
2. WHEN a configuration error is raised (e.g. missing `ANTHROPIC_API_KEY`) THE CLI SHALL print the error clearly and exit non-zero before doing any work.
3. THE CLI SHALL exit `0` only when the requested command completed without a fatal error.
