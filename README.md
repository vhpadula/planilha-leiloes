# planilha-leiloes

Fills the auction spreadsheet (`Possíveis_Leilões.xlsx`) from auction links:
**link → scrape (Chrome) → Claude extraction → QuintoAndar market data → spreadsheet**.

It fills the columns that already hold a link and adds a new column for a link not in the
sheet yet. It only fills **empty cells**: values typed by hand are never overwritten.
Field rules and the sheet layout are in [`CLAUDE.md`](CLAUDE.md).

---

## Setup (once)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chrome          # real Google Chrome (asks for sudo)
cp .env.example .env               # then edit it
```

`.env`:

```bash
ANTHROPIC_API_KEY=sk-ant-...
PLANILHA_PATH=./Possíveis_Leilões.xlsx
DB_PATH=./leiloes.db
LOG_LEVEL=INFO
# Your Windows Chrome profile: logged-in cookies get past most Cloudflare checks
BROWSER_PROFILE_DIR=/mnt/c/Users/<you>/AppData/Local/Google/Chrome/User Data/Profile 1
```

---

## Everyday use

> **Before running:** close Chrome on Windows (the scraper opens your profile) and close
> the spreadsheet in Excel (the script saves it). A Chrome window will open; don't click in it
> unless a Cloudflare check needs solving by hand.

```bash
source .venv/bin/activate

python main.py queue                 # queue every hyperlinked address in the spreadsheet
python main.py queue --links f.txt   # or queue links from a file (one URL per line)
python main.py run --batch           # process everything pending (Batch API: 50% cheaper)
python main.py run --url "<link>"    # process one link now and print the result
python main.py status                # how many jobs per status
python check_revisao.py              # list jobs needing review, with the reason
python main.py requeue               # retry everything in review
```

`requeue` options: `--error TEXT` (only jobs whose error contains TEXT, e.g. `--error cloudflare`),
`--url TEXT` (only matching links), `--status gravado|revisão|removido|erro|all` (default `revisão`).
E.g. re-run one already-written link: `python main.py requeue --status gravado --url 56713`.

### Job statuses

| Status | Meaning | What to do |
|---|---|---|
| `pendente` | Waiting to run | `run --batch` |
| `gravado` | Written to the sheet | Check the yellow cells (low confidence) |
| `revisão` | Needs a look: blocked, empty page, or no property found | `check_revisao.py`; often just `requeue` later |
| `removido` | Auction page no longer exists (404, "lote não encontrado", redirect to catalogue) | Nothing — not retried by default |
| `erro` | Unexpected error | See the error, then `requeue --status erro` |

When an extraction fails, what Claude saw is saved to `.cache/pages/<job id>.txt`.

---

## Desktop app (for non-technical users)

A window in Portuguese: pick the spreadsheet, pick the output folder, click **Iniciar**.
It fills a **copy** saved in that folder (the original is never changed), processes only
links whose column has no bairro yet, shows per-auction progress, and can be stopped safely.
User guide (Portuguese): [`docs/guia/Guia_do_usuario.html`](docs/guia/Guia_do_usuario.html),
rendered to PDF by `python scripts/build_guide_pdf.py` (also attached to every release).

```bash
python leiloes_app.py      # run it from source
```

- **Windows `.exe`**: built by GitHub Actions (`Build Windows app`). Every merge to `main`
  publishes a GitHub Release `v1.0.<run>` with `PreencherLeiloes.exe` (latest:
  Releases → Latest); PRs only upload it as a run artifact for testing. The version shows
  in the window title.
- Needs Google Chrome installed. The API key is asked once and stored, with the app's own
  Chrome profile, logs and per-run databases, in `%APPDATA%\PlanilhaLeiloes\`
  (`~/.config/PlanilhaLeiloes/` on Linux).
- Uses the regular (non-batch) API so progress is visible per auction.

---

## Maintenance scripts

All of them **dry-run by default** (print what they would change); add `--apply` to write.
Every write makes a timestamped backup `leiloes_backup_YYYYMMDD_HHMMSS*.xlsx` first.

| Script | Use it to |
|---|---|
| `scripts/backfill_complement.py` | Fill valor m² / IPTU / condomínio (QuintoAndar) for rows already written. No scraping, no Claude cost. |
| `scripts/refresh_rows.py` | Re-scrape + re-extract written links and update cells that still hold the script's old values (after a prompt fix). `--only taba`, `--limit N`, `--rescrape`. |
| `scripts/refresh_rows.py --reformat` | Re-apply formatting rules (matrícula/apartamento as numbers, expanded address) without scraping. |
| `scripts/merge_duplicates.py` | Fold duplicate columns of the same link back into the original (leftmost) column. |

---

## How the fields are filled

- **Auction data** (rows Endereço … Processo/Banco): Claude (`claude-sonnet-5-5`) reads the page text,
  image labels (seller logos) and the first pages of the **edital PDF**. Rules live in
  [`prompts/extractor.txt`](prompts/extractor.txt):
  - Data/Valor 2ª Praça: the **closing** date of the 2ª praça; a *Praça Única* counts as the 2ª.
    When page and edital disagree, the page wins (editais go stale).
  - Banco: the bank that owns/sells the property (comitente / credor fiduciário), never the auctioneer.
  - Área: área útil → privativa → construída; never área do terreno.
- **Valor m²**: median sale price per m² of QuintoAndar listings on the same street (falls back to
  the bairro's apartments).
- **IPTU / Condomínio**: from a QuintoAndar listing in the **same building**, scaled to the unit's
  area — left blank when none is found (wrong data is worse than none).
- Low-confidence fields are painted **yellow** for review.

---

## Development

```bash
python -m pytest -q        # 300+ tests, no network
```

Code map: `core/scraper.py` (Playwright, block/removed-page detection, edital PDFs),
`core/extractor.py` (Claude API, sync + batch), `core/validator.py` (schema + normalization),
`core/complement.py` (QuintoAndar), `core/writer.py` (spreadsheet), `core/orchestrator.py`
(pipeline), `db/state.py` (SQLite job queue). Design notes: [`Architecture.md`](Architecture.md),
[`docs/specs/`](docs/specs/).

### Tunables (`config/settings.py`)

`CLAUDE_MODEL`, `EXTRACT_EFFORT` (thinking depth), `BATCH_THRESHOLD` (batch mode from N jobs),
scraper waits (`SCRAPE_TIMEOUT_S`, `LOAD_WAIT_S`, `IDLE_WAIT_S`, `SETTLE_MAX_S`), `HEADLESS`.
