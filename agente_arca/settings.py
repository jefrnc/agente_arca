"""Runtime configuration read from the environment (.env)."""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from .models.f572 import DependentModel


def _load_dependents() -> list[DependentModel]:
    dependents = []
    index = 1
    while cuit := os.getenv(f"DEPENDENT_{index}_CUIT"):
        prefix = f"DEPENDENT_{index}_"
        dependents.append(
            DependentModel(
                cuit=cuit,
                first_name=os.getenv(prefix + "FIRST_NAME", ""),
                last_name=os.getenv(prefix + "LAST_NAME", ""),
                relationship=os.getenv(prefix + "RELATIONSHIP", "HIJO"),
                birth_date=os.getenv(prefix + "BIRTH_DATE", ""),
                percentage=int(os.getenv(prefix + "PERCENTAGE", "100")),
            )
        )
        index += 1
    return dependents


@dataclass(frozen=True)
class Settings:
    arca_cuil: str = ""
    arca_clave_fiscal: str = field(default="", repr=False)
    taxpayer_name: str = ""
    taxpayer_cuit: str = ""
    fiscal_year: int = 2026
    annual_net_income: float | None = None
    browser_slowmo_ms: int = 500
    dependents: list[DependentModel] = field(default_factory=list)


def get_settings(env_file: str = ".env") -> Settings:
    """Reads the settings fresh on every call, so changes written to .env are picked up."""
    load_dotenv(env_file, override=True)
    net_income = os.getenv("TAXPAYER_ANNUAL_NET_INCOME")
    return Settings(
        arca_cuil=os.getenv("ARCA_CUIL", ""),
        arca_clave_fiscal=os.getenv("ARCA_CLAVE_FISCAL", ""),
        taxpayer_name=os.getenv("TAXPAYER_NAME", ""),
        taxpayer_cuit=os.getenv("TAXPAYER_CUIT") or os.getenv("ARCA_CUIL") or "",
        fiscal_year=int(os.getenv("FISCAL_YEAR", "2026")),
        annual_net_income=float(net_income) if net_income else None,
        browser_slowmo_ms=int(os.getenv("BROWSER_SLOWMO_MS", "500")),
        dependents=_load_dependents(),
    )
