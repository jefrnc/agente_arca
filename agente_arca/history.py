"""Local archive of F.572 forms, one JSON per fiscal year, and what to carry into the next year."""

import json
import os
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from .models.f572 import DependentModel, F572Data

RECURRING_MIN_MONTHS = 3
ADULT_AGE = 18
EDUCATION_MAX_AGE = 24


def history_dir() -> Path:
    return Path(os.getenv("HISTORY_DIR", "history"))


def save_year(data: F572Data, pdf: bytes | None = None) -> Path:
    if not data.fiscal_year:
        raise ValueError("The form has no fiscal year; it cannot be archived.")
    folder = history_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if pdf:
        data.source_pdf = f"F572_{data.fiscal_year}.pdf"
        (folder / data.source_pdf).write_bytes(pdf)
    path = folder / f"{data.fiscal_year}.json"
    path.write_text(json.dumps(data.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def list_years() -> list[int]:
    return sorted(int(p.stem) for p in history_dir().glob("[0-9][0-9][0-9][0-9].json"))


def load_year(fiscal_year: int) -> F572Data:
    path = history_dir() / f"{fiscal_year}.json"
    if not path.exists():
        known = ", ".join(map(str, list_years())) or "none"
        raise ValueError(f"No archived F.572 for {fiscal_year} (archived years: {known}).")
    return F572Data(**json.loads(path.read_text(encoding="utf-8")))


def summarize_year(data: F572Data) -> dict[str, Any]:
    return {
        "fiscal_year": data.fiscal_year,
        "presentation": f"{data.presentation_type} {data.presentation_number or ''}".strip(),
        "presentation_date": data.presentation_date,
        "employer": f"{data.employer_cuit} {data.employer_name}".strip(),
        "dependents": [f"{d.full_name} ({d.relationship})" for d in data.dependents],
        "concept_totals": data.concept_totals,
        "warnings": data.warnings,
    }


def _age_on(birth_date: str, day: date) -> int | None:
    try:
        born = date.fromisoformat(birth_date)
    except ValueError:
        return None
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def _dependent_notes(dependent: DependentModel, next_year: int) -> list[str]:
    notes = []
    age = _age_on(dependent.birth_date, date(next_year, 12, 31))
    is_child = "hijo" in dependent.relationship.lower()
    if is_child and age is not None:
        if age == ADULT_AGE:
            notes.append(f"Turns {ADULT_AGE} during {next_year}: the family deduction ends that month.")
        elif age > ADULT_AGE:
            notes.append(f"Is {age} by the end of {next_year}: only deductible if unable to work.")
        if age > EDUCATION_MAX_AGE:
            notes.append(f"Over {EDUCATION_MAX_AGE}: education expenses are no longer deductible.")
    if dependent.valid_until and dependent.valid_until < f"{next_year}-12-31":
        notes.append(f"Deduction registered only until {dependent.valid_until}.")
    if "diciembre" not in dependent.period.lower():
        notes.append(f"Was declared only for '{dependent.period}'; confirm it still applies.")
    return notes


def plan_next_year(previous: F572Data) -> dict[str, Any]:
    """What from a closed fiscal year should be reviewed or repeated in the following one."""
    if not previous.fiscal_year:
        raise ValueError("The form has no fiscal year.")
    next_year = previous.fiscal_year + 1

    vendors: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: {"months": set(), "total": 0.0})
    for item in previous.loaded_invoices:
        entry = vendors[(item.concept, item.vendor_cuit)]
        entry["months"].add(item.month)
        entry["total"] += item.total_amount
        entry["name"] = item.vendor_name
        entry["section"] = item.section
        entry["category"] = item.category
        if item.dependent_cuit:
            entry.setdefault("dependents", set()).add(item.dependent_cuit)

    recurring = [
        {
            "concept": concept,
            "category": entry["category"],
            "section": entry["section"],
            "vendor_cuit": cuit,
            "vendor_name": entry["name"],
            "months_declared": len(entry["months"]),
            "total": round(entry["total"], 2),
            "dependents": sorted(entry.get("dependents", ())),
        }
        for (concept, cuit), entry in vendors.items()
        if len(entry["months"]) >= RECURRING_MIN_MONTHS
    ]
    recurring.sort(key=lambda r: (r["concept"], -r["total"]))

    return {
        "from_fiscal_year": previous.fiscal_year,
        "for_fiscal_year": next_year,
        "employer": {"cuit": previous.employer_cuit, "name": previous.employer_name},
        "dependents": [
            {
                **d.model_dump(include={"cuit", "first_name", "last_name", "relationship", "birth_date", "percentage"}),
                "review": _dependent_notes(d, next_year),
            }
            for d in previous.dependents
        ],
        "recurring": recurring,
        "one_off_concepts": sorted({i.concept for i in previous.loaded_invoices} - {r["concept"] for r in recurring}),
    }


def compare_years(base: F572Data, other: F572Data) -> dict[str, Any]:
    """Differences between two archived years: concept totals, vendors and dependents."""
    concepts = sorted(set(base.concept_totals) | set(other.concept_totals))
    base_vendors = {(i.concept, i.vendor_cuit): i.vendor_name for i in base.loaded_invoices}
    other_vendors = {(i.concept, i.vendor_cuit): i.vendor_name for i in other.loaded_invoices}
    base_deps = {d.cuit: d.full_name for d in base.dependents}
    other_deps = {d.cuit: d.full_name for d in other.dependents}

    def vendors(keys) -> list[dict[str, str]]:
        names = {**base_vendors, **other_vendors}
        return [{"concept": c, "vendor_cuit": v, "vendor_name": names[(c, v)] or ""} for c, v in sorted(keys)]

    return {
        "base_year": base.fiscal_year,
        "other_year": other.fiscal_year,
        "concept_totals": {
            c: {
                "base": base.concept_totals.get(c, 0.0),
                "other": other.concept_totals.get(c, 0.0),
                "difference": round(other.concept_totals.get(c, 0.0) - base.concept_totals.get(c, 0.0), 2),
            }
            for c in concepts
        },
        "vendors_only_in_base": vendors(set(base_vendors) - set(other_vendors)),
        "vendors_only_in_other": vendors(set(other_vendors) - set(base_vendors)),
        "dependents_removed": [base_deps[c] for c in sorted(set(base_deps) - set(other_deps))],
        "dependents_added": [other_deps[c] for c in sorted(set(other_deps) - set(base_deps))],
    }
