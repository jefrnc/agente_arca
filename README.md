# agente_arca

Assistant for the Argentine income tax form **F.572 Web (SiRADIG - Trabajador)**. It extracts deduction
invoices, validates them, computes the deductible amount of each one against its annual cap, and can load
them into SiRADIG as **draft**. It never submits the form to the employer.

It can be used as a CLI or as an MCP server from an LLM client.

## Install

Requires Python 3.10 or newer.

```bash
git clone https://github.com/jefrnc/agente_arca.git
cd agente_arca
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"          # everything, including OCR, browser and test tools
cp .env.example .env             # then fill in your data
```

For a lighter install use `pip install -e .` (engine, CLI and MCP server) and add `[ocr]` or `[browser]`
when needed.

**Scanned invoices** need the Tesseract program with Spanish data. Electronic invoices from ARCA carry text
and do not need it.

| OS | Command |
| --- | --- |
| Debian / Ubuntu | `sudo apt install tesseract-ocr tesseract-ocr-spa` |
| macOS | `brew install tesseract tesseract-lang` |
| Windows | `winget install UB-Mannheim.TesseractOCR` |

On Windows the installer only ships English. Download
[`spa.traineddata`](https://github.com/tesseract-ocr/tessdata_fast/raw/main/spa.traineddata) into the
`tessdata` folder of the install, or into any folder that also holds `eng.traineddata` and point
`TESSDATA_PREFIX` to it. The binary is found on the PATH or in its default folder; set `TESSERACT_CMD` if it
lives elsewhere. Without Spanish data OCR still runs in English with a warning.

**The SiRADIG upload** needs a browser: `playwright install chromium`.

Check the setup with `pytest`: every test should pass, and the OCR test is skipped only when Tesseract is
missing.

## Workflow

1. Put the F.572 "Vista Previa" PDF in `vistaprevia/` and the invoices (PDF or image) in `invoices/`.
   Both folders are git-ignored.
2. `agente-arca sync-f572` reads the export, writes taxpayer and dependents to `.env` and records which
   deductions are already loaded.
3. `agente-arca parse-invoices` writes one JSON per invoice. Extraction is heuristic: review each JSON,
   especially `total_amount`, `suggested_category` and `beneficiary_cuil`. Existing JSON files are kept on
   later runs; use `--force` to re-extract.
4. `agente-arca validate` skips duplicates, rejects invalid invoices and prints the computation.
5. `agente-arca upload-draft` loads the valid ones into SiRADIG and saves them as draft.

The upload skips what the form already has: invoices in the archived presentation of the year and entries
already present in the draft (same vendor, month and amount). `--dry-run` fills each form and takes a
screenshot without saving. An entry counts as saved only when SiRADIG answers that it accepted it; its
rejection reasons and observations are reported as they come, and observations are never confirmed.

`agente-arca pipeline [--upload-draft]` runs the steps in order. Use `--fiscal-year` to override
`FISCAL_YEAR`.

## History of previous years

`agente-arca download-f572` logs in to SiRADIG, opens "Consulta de Formularios Enviados" and archives the
latest presentation of every fiscal year in `history/`: the PDF and its extraction as JSON (employer,
dependents and every amount declared, by concept, vendor and month). It only reads; nothing is changed in
SiRADIG. Use `--years 2024 2025` to limit it. The folder is git-ignored.

- `agente-arca history` prints the archived years.
- `agente-arca plan-year` builds the carry-over for the next year from the latest archived one: dependents
  with what to review (children turning 18, partial periods, end dates) and the vendors declared in three
  or more months, which are expected again.

Each concept is checked against the total printed in the form, and a difference is reported as a warning.
Forms from 2022 and earlier use a layout where some amounts are attributed to the wrong concept; the
warning tells which totals to distrust.

## Family dependents

`agente-arca add-dependent` registers a relative in section 1 of the draft F.572 ("Detalles de las cargas
de familia"). It first checks the conditions of the form: resident, annual income up to the ganancia no
imponible, children under 18, a single spouse or partner. Then it prints the deduction for the months
declared and fills the form. SiRADIG resolves the name and birth date from the document number.

```bash
# spouse without income since April, reviewed before saving
agente-arca add-dependent 27042489943 --relationship CONYUGE --month-from 4     --union-date 2015-03-14 --income 1500000 --dry-run
```

With `--dry-run` the form is filled and captured in `screenshots/` without saving. Without it the
dependent is saved in the draft; sending the form to the employer is always done by hand in SiRADIG. If
there is no open draft, SiRADIG's "Crear Nuevo Borrador" is used, which copies the last presentation.

## Deduction rules

| Category | Deductible | Annual cap |
| --- | --- | --- |
| `GASTOS_EDUCACION` | 100% | 40% of the ganancia no imponible (GNI) |
| `MEDICO_PARAMEDICO` | 40% of what was not reimbursed | 5% of net income |
| `CUOTA_MEDICO_ASSIST` | 100% | 5% of net income |
| `DONACIONES` | 100% | 5% of net income |
| `ALQUILER_HABITACION` | 40% | GNI |
| `ALQUILER_ADICIONAL_10` | 10% (registered lease) | - |
| `CASAS_PARTICULARES` | 100% | GNI |
| `SEGUROS_VIDA_RETIRO` | 100% | amount published per year |
| `INTERES_HIPOTECARIO` | 100% | $20,000 |
| `GASTOS_SEPELIO` | 100% | $996.23 |

Rules live in `agente_arca/categories.py`; the yearly amounts (GNI, insurance cap) in
`agente_arca/engine/fiscal_parameters.py`, taken from ARCA's published tables. A fiscal year without an
entry there is an error, not an estimate.

The 5% caps depend on the taxpayer's annual net income, which the employer knows at settlement. Set
`TAXPAYER_ANNUAL_NET_INCOME` to have them applied; otherwise the result is flagged
`requires_employer_cap_check`. Credit notes subtract from their category.

## MCP server

```json
{
  "mcpServers": {
    "agente-arca": { "command": "agente-arca-mcp", "cwd": "/path/to/agente_arca" }
  }
}
```

| Tool | Purpose |
| --- | --- |
| `parse_and_extract_invoice` | Extract an invoice from a file path or raw text |
| `validate_deduction_eligibility` | Validate CUITs, receipt data, period, category and beneficiary |
| `compute_deductions_engine` | Deductible amount of one invoice |
| `compute_annual_summary` | All invoices of a year with cumulative caps |
| `generate_siradig_payload` | Draft payload for the F.572 |
| `list_deduction_categories` | Rates and caps for a fiscal year |
| `list_fiscal_history` | Archived years with dependents and concept totals |
| `get_fiscal_year_form` | Full archived F.572 of a year |
| `plan_next_fiscal_year` | Carry-over plan for the following year |
| `compare_fiscal_years` | Differences between two archived years |
| `check_dependent_eligibility` | Conditions and estimated deduction for a family dependent |
| `add_dependent_to_draft` | Fill the dependent form in SiRADIG; saves in the draft only with `save=true` |

The server reads defaults (fiscal year, dependents, taxpayer) from the `.env` in its working directory. It
does not log in to ARCA, with one exception: `add_dependent_to_draft` opens SiRADIG with the credentials in
`.env`. The invoice upload and the download of sent forms are only available from the CLI, and the history
tools read what the CLI archived.

## Layout

```
agente_arca/
  categories.py      category rules and keyword detection
  engine/            deduction computation and yearly parameters
  parser/            invoice and F.572 extraction
  validator/         invoice checks
  browser/           SiRADIG login, draft upload and download of sent forms (Playwright)
  history.py         yearly archive and carry-over plan
  models/            Pydantic models
  cli.py             agente-arca
  mcp_server.py      agente-arca-mcp
examples/            sample extracted invoices and F.572
tests/
```

## Development

```bash
pytest
ruff check . && ruff format .
```

CI runs both on every push and pull request.

Checked against the live site: login, navigation to SiRADIG, the download of sent forms, the family
dependent form and the education expenses form. The forms of the other categories (medical, rent, domestic
service) in `browser/siradig_automator.py` are only covered by tests with a mocked browser: run them with
`--dry-run` and a visible window before relying on them.

## License

[MIT](LICENSE) © 2026 Gabriel Benselum. PyMuPDF, an optional OCR dependency, is AGPL-3.0.
