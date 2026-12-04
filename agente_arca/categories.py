"""Deduction categories of SiRADIG F.572: rate, annual cap rule and detection keywords."""

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum

from .models.invoice import SiRADIGCategory


class CapBasis(str, Enum):
    MNI = "MNI"  # fraction of the annual ganancia no imponible
    NET_INCOME = "NET_INCOME"  # fraction of the taxpayer's annual net income
    INSURANCE = "INSURANCE"  # yearly amount published by ARCA for insurance premiums
    FIXED = "FIXED"  # fixed amount in ARS


@dataclass(frozen=True)
class CategoryRule:
    code: SiRADIGCategory
    label: str
    rate: float
    cap_basis: CapBasis | None = None
    cap_value: float = 1.0
    keywords: tuple[str, ...] = ()


_RULES = (
    CategoryRule(
        SiRADIGCategory.GASTOS_EDUCACION,
        "Gastos de educación",
        rate=1.0,
        cap_basis=CapBasis.MNI,
        cap_value=0.40,
        keywords=(
            "colegio",
            "escuela",
            "educacion",
            "arancel",
            "matricula",
            "universidad",
            "cuota escolar",
            "jardin",
            "guarderia",
            "uniforme",
        ),
    ),
    CategoryRule(
        SiRADIGCategory.CUOTA_MEDICO_ASSIST,
        "Cuotas médico-asistenciales",
        rate=1.0,
        cap_basis=CapBasis.NET_INCOME,
        cap_value=0.05,
        keywords=(
            "prepaga",
            "swiss medical",
            "osde",
            "galeno",
            "medife",
            "omint",
            "plan de salud",
            "cuota asistencial",
            "asistencia medica",
        ),
    ),
    CategoryRule(
        SiRADIGCategory.MEDICO_PARAMEDICO,
        "Gastos médicos y paramédicos",
        rate=0.40,
        cap_basis=CapBasis.NET_INCOME,
        cap_value=0.05,
        keywords=(
            "medico",
            "medica",
            "odontologo",
            "odontologia",
            "psicologo",
            "psicologia",
            "consulta",
            "clinica",
            "sanatorio",
            "laboratorio",
            "radiografia",
            "kinesiologia",
            "fonoaudiologia",
        ),
    ),
    CategoryRule(
        SiRADIGCategory.ALQUILER_HABITACION,
        "Alquiler de casa habitación",
        rate=0.40,
        cap_basis=CapBasis.MNI,
        cap_value=1.0,
        keywords=("alquiler", "locacion", "inmobiliaria", "arrendamiento"),
    ),
    CategoryRule(
        SiRADIGCategory.ALQUILER_ADICIONAL_10,
        "Alquiler - 10% adicional (contrato registrado)",
        rate=0.10,
    ),
    CategoryRule(
        SiRADIGCategory.INDUMENTARIA_EQUIPAMIENTO,
        "Indumentaria y equipamiento de uso exclusivo en el trabajo",
        rate=1.0,
        keywords=(),
    ),
    CategoryRule(
        SiRADIGCategory.CASAS_PARTICULARES,
        "Personal de casas particulares",
        rate=1.0,
        cap_basis=CapBasis.MNI,
        cap_value=1.0,
        keywords=("servicio domestico", "casas particulares", "f. 102"),
    ),
    CategoryRule(
        SiRADIGCategory.SEGUROS_VIDA_RETIRO,
        "Primas de seguro de vida y retiro",
        rate=1.0,
        cap_basis=CapBasis.INSURANCE,
        keywords=("seguro de vida", "seguro de retiro", "poliza de vida"),
    ),
    CategoryRule(
        SiRADIGCategory.GASTOS_SEPELIO,
        "Gastos de sepelio",
        rate=1.0,
        cap_basis=CapBasis.FIXED,
        cap_value=996.23,
        keywords=("sepelio", "servicios funebres", "inhumacion"),
    ),
    CategoryRule(
        SiRADIGCategory.DONACIONES,
        "Donaciones",
        rate=1.0,
        cap_basis=CapBasis.NET_INCOME,
        cap_value=0.05,
        keywords=("donacion",),
    ),
    CategoryRule(
        SiRADIGCategory.INTERES_HIPOTECARIO,
        "Intereses de créditos hipotecarios",
        rate=1.0,
        cap_basis=CapBasis.FIXED,
        cap_value=20000.00,
        keywords=("interes hipotecario", "intereses hipotecarios", "credito hipotecario", "prestamo hipotecario"),
    ),
)

CATEGORY_RULES: dict[str, CategoryRule] = {rule.code.value: rule for rule in _RULES}


def get_rule(code: str | SiRADIGCategory) -> CategoryRule:
    key = code.value if isinstance(code, SiRADIGCategory) else str(code)
    try:
        return CATEGORY_RULES[key]
    except KeyError:
        raise ValueError(f"'{key}' is not a deductible SiRADIG category") from None


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def detect_category(text: str) -> SiRADIGCategory:
    """Returns the category with most keyword hits, or UNKNOWN when nothing matches or there is a tie."""
    clean = _normalize(text)
    scores: dict[SiRADIGCategory, int] = {}
    for rule in _RULES:
        hits = sum(1 for kw in rule.keywords if re.search(rf"\b{re.escape(kw)}\b", clean))
        if hits:
            scores[rule.code] = hits
    if not scores:
        return SiRADIGCategory.UNKNOWN
    best = max(scores.values())
    winners = [code for code, hits in scores.items() if hits == best]
    return winners[0] if len(winners) == 1 else SiRADIGCategory.UNKNOWN
