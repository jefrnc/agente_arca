# Skill: SiRADIG F.572 deductions

Use this repository to prepare the deductions of an Argentine employee's F.572 Web form: extract invoices,
validate them, compute what is deductible and leave them loaded in SiRADIG as draft.

## Rules

- Never submit the form ("Enviar al empleador"). The upload only clicks "Guardar".
- Credentials and taxpayer data live in `.env`. Do not print the Clave Fiscal or commit files from
  `invoices/`, `vistaprevia/` or `history/`.
- Extraction is heuristic. Show the user the extracted amount, category and beneficiary and get the
  corrections into the invoice JSON before validating.
- An invoice with category `UNKNOWN` is not deductible until the user assigns a category.
- Education expenses need `beneficiary_cuil` set to a registered dependent aged 24 or less.
- Caps defined as 5% of net income are applied only when the annual net income is known; otherwise tell the
  user the employer applies them.

## Steps

1. `agente-arca sync-f572` - read the F.572 export in `vistaprevia/`.
2. `agente-arca parse-invoices` - one JSON per file in `invoices/`.
3. Review and fix the JSON files with the user.
4. `agente-arca validate --output-json summary.json` - duplicates, validation and computation.
5. `agente-arca upload-draft` - only when the user asks for it; run it with a visible browser.

At the start of a fiscal year, or when closing one, run `agente-arca download-f572` and `agente-arca
plan-year` to recover dependents and recurring deductions from the forms already sent.

A relative who became a dependent during the year (for example a spouse who stopped working) is declared
with `agente-arca add-dependent`, from the month the situation started. Run it with `--dry-run` first.

Through MCP the equivalent tools are `parse_and_extract_invoice`, `validate_deduction_eligibility`,
`compute_annual_summary` and `generate_siradig_payload`; `list_deduction_categories` returns the rates and
caps in force. See `README.md` for the rule table.
