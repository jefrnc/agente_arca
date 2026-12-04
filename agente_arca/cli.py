"""Command line interface: sync the F.572 export, extract invoices, validate, compute and upload drafts."""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from . import history
from .browser.f572_downloader import download_sent_forms
from .browser.siradig_automator import SiRADIGAutomator
from .engine.deduction_calculator import compute_batch_deductions
from .models.f572 import F572Data
from .parser.f572_parser import is_invoice_already_in_f572, process_vistaprevia_f572, sync_f572_to_env
from .parser.invoice_parser import IMAGE_EXTENSIONS, process_pdf_invoice
from .settings import get_settings
from .utils.logger import setup_logging
from .validator.legal_validator import validate_invoice_detailed

INVOICE_EXTENSIONS = {".pdf", *IMAGE_EXTENSIONS}


def _fiscal_year(args) -> int:
    return args.fiscal_year or get_settings().fiscal_year


def cmd_sync_f572(args) -> int:
    pdf_files = sorted(Path(args.vistaprevia_dir).glob("*.pdf"))
    if not pdf_files:
        print(f"No F.572 PDF found in {args.vistaprevia_dir}/.")
        return 1
    for pdf_file in pdf_files:
        data = process_vistaprevia_f572(str(pdf_file), sync_env=True)
        if data.fiscal_year:
            history.save_year(data)
        print(
            f"[SYNCED] {pdf_file.name}: {data.taxpayer_name} (CUIL {data.taxpayer_cuit}), period {data.fiscal_year}, "
            f"{len(data.dependents)} dependents, {len(data.loaded_invoices)} deductions already loaded"
        )
    return 0


def cmd_download_f572(args) -> int:
    settings = get_settings()
    forms = download_sent_forms(
        settings.arca_cuil,
        settings.arca_clave_fiscal,
        years=args.years,
        headless=args.headless,
        slow_mo=settings.browser_slowmo_ms,
    )
    for form in forms:
        print(
            f"[ARCHIVED] {form.fiscal_year}: {form.presentation_type.lower()} no. {form.presentation_number}, "
            f"{len(form.dependents)} dependents, {len(form.loaded_invoices)} amounts"
        )
        for warning in form.warnings:
            print(f"    - {warning}")
    if forms and not args.no_sync:
        latest = max(forms, key=lambda f: f.fiscal_year or 0)
        sync_f572_to_env(latest)
        print(f"Taxpayer and dependents of {latest.fiscal_year} synced to .env")
    print(f"{len(forms)} forms saved in {history.history_dir()}/")
    return 0


def cmd_history(args) -> int:
    years = history.list_years()
    if not years:
        print(f"No archived forms in {history.history_dir()}/. Run `agente-arca download-f572`.")
        return 1
    for year in years:
        form = history.load_year(year)
        print(f"\n{year}  {form.presentation_type.lower()} {form.presentation_number or ''}  {form.presentation_date}")
        print(f"  Employer: {form.employer_cuit} {form.employer_name}")
        for dependent in form.dependents:
            print(f"  Dependent: {dependent.full_name} ({dependent.relationship}, {dependent.period})")
        for concept, total in form.concept_totals.items():
            print(f"  ${total:>15,.2f}  {concept}")
    return 0


def cmd_plan_year(args) -> int:
    years = history.list_years()
    source = args.from_year or (years[-1] if years else None)
    if source is None:
        print(f"No archived forms in {history.history_dir()}/. Run `agente-arca download-f572`.")
        return 1
    plan = history.plan_next_year(history.load_year(source))
    print(f"Plan for fiscal year {plan['for_fiscal_year']}, based on {plan['from_fiscal_year']}")
    print(f"\nEmployer: {plan['employer']['cuit']} {plan['employer']['name']}")
    print("\nDependents")
    for dependent in plan["dependents"]:
        print(f"  {dependent['first_name']} {dependent['last_name']} ({dependent['relationship']})")
        for note in dependent["review"]:
            print(f"    ! {note}")
    print("\nRecurring amounts to expect again")
    for item in plan["recurring"]:
        print(
            f"  {item['months_declared']:>2} months  ${item['total']:>14,.2f}  "
            f"{item['vendor_name']}  [{item['category'] or item['concept'][:45]}]"
        )
    if plan["one_off_concepts"]:
        print("\nConcepts declared without a recurring vendor")
        for concept in plan["one_off_concepts"]:
            print(f"  {concept}")
    if args.output_json:
        with open(args.output_json, "w", encoding="utf-8") as f:
            json.dump(plan, f, indent=2, ensure_ascii=False)
    return 0


def cmd_parse_invoices(args) -> int:
    folder = Path(args.invoices_dir)
    files = sorted(f for f in folder.iterdir() if f.suffix.lower() in INVOICE_EXTENSIONS) if folder.is_dir() else []
    if not files:
        print(f"No invoice files found in {folder}/.")
        return 1
    for file in files:
        res = process_pdf_invoice(str(file), overwrite=getattr(args, "force", False))
        inv = res.invoice
        if res.success and inv:
            print(
                f"[EXTRACTED] {file.name}: {inv.receipt_type.value} {inv.suggested_category.value} "
                f"${inv.total_amount:,.2f} CUIT {inv.vendor_cuit}"
            )
        else:
            print(f"[INCOMPLETE] {file.name}: {'; '.join(res.errors + res.warnings)}")
        for warning in res.warnings if res.success else []:
            print(f"    - {warning}")
    return 0


def _load_f572(vistaprevia_dir: str) -> F572Data | None:
    """Merges every F.572 extraction found, so duplicates are checked against all of them."""
    merged = None
    for path in sorted(Path(vistaprevia_dir).glob("*.json")):
        with open(path, encoding="utf-8") as f:
            data = F572Data(**json.load(f))
        if merged is None:
            merged = data
        else:
            merged.loaded_invoices.extend(data.loaded_invoices)
    return merged


def collect_validated_invoices(args, verbose: bool = True) -> list[dict]:
    """Returns the extracted invoices that are not already in the F.572 and pass validation."""
    settings = get_settings()
    fiscal_year = args.fiscal_year or settings.fiscal_year
    f572 = _load_f572(args.vistaprevia_dir)
    say = print if verbose else (lambda *_: None)

    valid = []
    for path in sorted(Path(args.invoices_dir).glob("*.json")):
        with open(path, encoding="utf-8") as f:
            invoice = json.load(f)
        if f572 and is_invoice_already_in_f572(invoice, f572):
            say(f"[DUPLICATE] {path.name}: already loaded in F.572")
            continue
        result = validate_invoice_detailed(invoice, settings.dependents, fiscal_year, settings.taxpayer_cuit)
        if not result.is_valid:
            say(f"[REJECTED] {path.name}: {'; '.join(result.errors)}")
            continue
        say(f"[VALID] {path.name}: CUIT {invoice.get('vendor_cuit')} ${invoice.get('total_amount', 0):,.2f}")
        for warning in result.warnings:
            say(f"    - {warning}")
        valid.append(invoice)
    return valid


def cmd_validate_and_compute(args) -> int:
    invoices = collect_validated_invoices(args)
    if not invoices:
        print("No eligible invoices to compute.")
        return 0

    settings = get_settings()
    summary = compute_batch_deductions(invoices, _fiscal_year(args), settings.annual_net_income)
    print(f"\nDeductions for fiscal year {summary.fiscal_year}")
    for code, category in summary.category_breakdown.items():
        print(
            f"  {code:<24} {category.count:>3} invoices  gross ${category.gross_total:>14,.2f}  "
            f"computable ${category.computable_total:>14,.2f}"
        )
    print(f"  Total computable: ${summary.total_computable_deductions:,.2f}")
    for warning in summary.warnings:
        print(f"  ! {warning}")

    if getattr(args, "output_json", None):
        with open(args.output_json, "w", encoding="utf-8") as f:
            json.dump(summary.model_dump(mode="json"), f, indent=2, ensure_ascii=False)
        print(f"Summary written to {args.output_json}")
    return 0


def cmd_upload_draft(args) -> int:
    invoices = collect_validated_invoices(args)
    if not invoices:
        print("No validated invoices to upload.")
        return 0

    settings = get_settings()
    automator = SiRADIGAutomator(
        cuil=settings.arca_cuil,
        clave_fiscal=settings.arca_clave_fiscal,
        headless=getattr(args, "headless", False),
        slow_mo=settings.browser_slowmo_ms,
    )
    result = automator.run_draft_upload(fiscal_year=_fiscal_year(args), deductions=invoices)
    print(f"[UPLOAD] saved {result.saved_count}/{result.processed_count} as draft")
    if result.error:
        print(f"[ERROR] {result.error}")
    return 0 if result.success else 1


def cmd_pipeline(args) -> int:
    cmd_sync_f572(args)
    cmd_parse_invoices(args)
    status = cmd_validate_and_compute(args)
    if status == 0 and getattr(args, "upload_draft", False):
        return cmd_upload_draft(args)
    return status


COMMANDS = {
    "sync-f572": cmd_sync_f572,
    "download-f572": cmd_download_f572,
    "history": cmd_history,
    "plan-year": cmd_plan_year,
    "parse-invoices": cmd_parse_invoices,
    "validate": cmd_validate_and_compute,
    "upload-draft": cmd_upload_draft,
    "pipeline": cmd_pipeline,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agente-arca", description="SiRADIG F.572 deductions assistant")
    parser.add_argument("--vistaprevia-dir", default="vistaprevia", help="Folder with the F.572 PDF export")
    parser.add_argument("--invoices-dir", default="invoices", help="Folder with invoice files")
    parser.add_argument("--fiscal-year", type=int, help="Fiscal year (default: FISCAL_YEAR from .env)")
    parser.add_argument("--log-level", default="INFO")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("sync-f572", help="Read the F.572 export and sync taxpayer and dependents to .env")
    download = sub.add_parser("download-f572", help="Archive the forms already sent, straight from SiRADIG")
    download.add_argument("--years", type=int, nargs="*", help="Fiscal years to download (default: all)")
    download.add_argument("--no-sync", action="store_true", help="Do not update .env with the latest form")
    sub.add_parser("history", help="Show the archived forms, year by year")
    plan = sub.add_parser("plan-year", help="What to carry over from an archived year into the next one")
    plan.add_argument("--from-year", type=int, help="Archived year to start from (default: the latest)")
    plan.add_argument("--output-json", help="Write the plan to this file")
    parse = sub.add_parser("parse-invoices", help="Extract invoice files to JSON")
    validate = sub.add_parser("validate", help="Validate invoices and compute deductions")
    upload = sub.add_parser("upload-draft", help="Load validated invoices into SiRADIG as draft")
    pipeline = sub.add_parser("pipeline", help="Run sync, extraction, validation and optionally the upload")
    pipeline.add_argument("--upload-draft", action="store_true", help="Also load the drafts into SiRADIG")

    for p in (parse, pipeline):
        p.add_argument("--force", action="store_true", help="Re-extract invoices that already have a JSON")
    for p in (validate, pipeline):
        p.add_argument("--output-json", help="Write the computation summary to this file")
    for p in (upload, pipeline, download):
        p.add_argument("--headless", action="store_true", help="Run the browser without a window")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 1
    load_dotenv()
    setup_logging(args.log_level)
    try:
        return COMMANDS[args.command](args)
    except (ValueError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
