# Design — writer

## Overview

`core/writer.py` writes one validated imóvel into the existing `.xlsx` via openpyxl,
strictly within `ROW_MAP` bounds. It backs up the file on first open, picks the right aba and
the next empty column, writes typed values (float/date/blank), hyperlinks the endereço,
highlights low-confidence cells yellow, verifies column-C labels before writing (drift
guard), and saves after each imóvel. The orchestrator holds a single `Writer` instance behind
a lock so writes are serialized.

## Architecture

```mermaid
graph TD
    open[load_workbook + backup once] --> aba[pick sheet by tipo]
    aba --> guard[assert col-C labels match ROW_MAP]
    guard --> col[find next empty col >= D]
    col --> write[write fields per ROW_MAP, row<=max_write_row]
    write --> link[hyperlink endereco]
    write --> hi[yellow-fill baixa fields]
    hi --> save[wb.save]
    save --> ret[WriteResult aba,col_idx,flagged]
```

## Components and Interfaces

```python
from dataclasses import dataclass

@dataclass
class WriteResult:
    aba: str
    col_idx: int
    flagged_fields: list[str]

class Writer:
    def __init__(self, settings: Settings): ...
    def open(self) -> None:
        """load_workbook(planilha_path); create leiloes_backup_YYYYMMDD.xlsx once.
        Raise FileNotFoundError if the planilha doesn't exist."""

    def verify_structure(self, aba: str) -> None:
        """Assert each ROW_MAP label appears in column C at its expected row;
        raise StructureMismatch otherwise (drift guard, risk R3)."""

    def next_empty_column(self, aba: str) -> int:
        """Lowest column index >= FIRST_DATA_COL whose data rows are all empty."""

    def write_imovel(
        self,
        data: LeilaoData,
        complement: ComplementData,
        url: str,
        *,
        overwrite: bool = False,
    ) -> WriteResult:
        """Write all applicable fields into the next empty column. Never writes a row
        > max_write_row. Hyperlink on endereço. Yellow fill for baixa fields.
        Raises CellOccupied if a target cell is non-empty and overwrite=False."""

    def save(self) -> None: ...
    def close(self) -> None: ...

class StructureMismatch(RuntimeError): ...
class CellOccupied(RuntimeError): ...
```

- **Inputs:** `LeilaoData`, `ComplementData`, `url`; `Settings` (path, color, ROW_MAP).
- **Outputs:** `WriteResult`; mutated+saved workbook; backup file.
- **Dependencies:** `openpyxl`, `config-settings`, `validator` (type), `complement` (type), `python-dateutil` (date already a `date`). System: write access to the planilha dir.

## Data Models

Field→row mapping comes only from `config.ROW_MAP[aba]["fields"]`. The writer maps
`LeilaoData`/`ComplementData` attributes to those keys:
`endereco, apartamento, bairro, area_util, matricula, contribuinte, data_2a_praca,
valor_2a_praca, processo|banco, valor_m2, iptu, condominio`. Keys absent from an aba's map
are skipped (e.g. `processo` on Extrajudiciais).

## Error Handling

| Scenario                                   | Behavior                                                  |
|--------------------------------------------|-----------------------------------------------------------|
| Planilha missing                           | `FileNotFoundError` on `open()` (no invention)            |
| Column-C label drift                       | `StructureMismatch` before any write                      |
| Computed row would exceed `max_write_row`  | refuse — assertion error (cannot happen via ROW_MAP, but guarded) |
| Target cell occupied, `overwrite=False`    | `CellOccupied` (orchestrator decides)                     |
| `None` field value                         | leave cell blank (no `"null"`)                            |
| Save failure (disk/lock)                   | surface to orchestrator; extracted data not lost (in DB)  |
| Existing formatting                        | only the written cell's value/fill/hyperlink touched      |

## Testing Strategy

- **Fixture workbook:** a test helper builds a minimal `.xlsx` with the correct column-C labels and the formula rows below, saved to `tmp_path`.
- **Golden test:** `write_imovel` a known `LeilaoData`+`ComplementData`; reload the file; assert each `ROW_MAP` cell has the expected value/type, the endereço cell carries the hyperlink, and `baixa` fields are filled `FFFF00`.
- **Bounds test:** assert no cell at row > `max_write_row` was modified (snapshot formula rows before/after).
- **Column test:** two consecutive writes land in columns D then E; pre-filling D forces the second to E.
- **Drift test:** corrupt a column-C label → `verify_structure` raises `StructureMismatch`.
- **No-overwrite test:** writing into an occupied column with `overwrite=False` raises `CellOccupied`.
- **Backup test:** `open()` produces `leiloes_backup_YYYYMMDD.xlsx`; original is unchanged until first `save`.
- Uses only `tmp_path` fixtures — never the real `Possíveis_Leilões.xlsx`.
