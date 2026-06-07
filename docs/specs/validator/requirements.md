# Requirements Document — validator

## Introduction

`core/validator.py` turns the raw JSON string returned by the Claude API into a validated,
strongly-typed `LeilaoData` object, or fails cleanly so the job is routed to `revisão`. It
is a **pure** module (no network, no file, no DB) and therefore the most isolation-testable
piece. It also freezes the data contract every downstream consumer codes against.

## Requirements

### Requirement 1: Pydantic schema definition

**User Story:** As a developer, I want a single typed model for extracted data, so that the
writer and orchestrator share one contract.

#### Acceptance Criteria

1. THE module SHALL define `LeilaoData` and `ConfiancaModel` exactly matching the schema in `Architecture.md`.
2. THE `tipo` field SHALL be `Literal["judicial", "extrajudicial"]`.
3. THE `area_util` and `valor_2a_praca` fields SHALL be `float`.
4. THE `data_2a_praca` field SHALL be a `datetime.date`.
5. THE `apartamento`, `matricula`, `contribuinte`, `processo`, `banco` fields SHALL be `Optional[str]`.
6. THE `confianca` field SHALL be a `ConfiancaModel` with one of `"alta"|"media"|"baixa"` per field.

### Requirement 2: Parse raw model output tolerantly

**User Story:** As the orchestrator, I want the validator to cope with the model wrapping
JSON in markdown fences or stray whitespace, so that benign formatting doesn't fail a job.

#### Acceptance Criteria

1. WHEN the input string is a clean JSON object THE module SHALL parse it.
2. WHEN the input string is wrapped in ```` ```json ```` fences or has leading/trailing prose THE module SHALL extract and parse the JSON object.
3. WHEN no parseable JSON object can be found THE module SHALL raise a structured validation error (not a bare `JSONDecodeError`).

### Requirement 3: Type coercion and normalization

**User Story:** As a developer, I want messy numeric/date strings normalized, so that the
writer always receives `float`/`date`.

#### Acceptance Criteria

1. WHEN `area_util` or `valor_2a_praca` arrives as a string like `"67.5"` or `"186354.83"` THE module SHALL coerce it to `float`.
2. WHEN `data_2a_praca` arrives as `"YYYY-MM-DD"` THE module SHALL coerce it to `datetime.date`.
3. WHEN a nullable field arrives as `null`, `""`, `"N/A"`, or `"null"` THE module SHALL normalize it to `None`.
4. IF a required field cannot be coerced THE module SHALL raise a structured validation error.

### Requirement 4: Cross-field business rules

**User Story:** As the lawyer, I want judicial vs extrajudicial consistency enforced, so
that an item never lands in the wrong aba.

#### Acceptance Criteria

1. IF `tipo == "judicial"` THEN `processo` SHALL be present and `banco` SHALL be `None`.
2. IF `tipo == "extrajudicial"` THEN `banco` SHALL be present and `processo` SHALL be `None`.
3. WHEN a cross-field rule is violated THE module SHALL raise a structured validation error describing the conflict.

### Requirement 5: Confidence reporting

**User Story:** As the writer, I want to know which fields are low-confidence, so that I can
highlight them yellow.

#### Acceptance Criteria

1. THE module SHALL expose a helper returning the set of field names whose confidence is `"baixa"`.
2. THE helper SHALL only consider fields that are actually present (non-null) on the model.

### Requirement 6: Structured failure for routing

**User Story:** As the orchestrator, I want validation failures as a catchable, typed
error, so that I can move the job to `revisão` with a useful `erro` message.

#### Acceptance Criteria

1. WHEN validation fails for any reason THE module SHALL raise a single, well-defined exception type carrying a human-readable message.
2. THE exception message SHALL be safe to persist in the SQLite `erro` column (no secrets, bounded length).
