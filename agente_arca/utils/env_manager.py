from pathlib import Path
from typing import Any

from dotenv import set_key

from .logger import logger


def safe_update_env(updates: dict[str, Any], env_file_path: str = ".env") -> bool:
    """Sets the given keys in a .env file, leaving comments and other variables untouched."""
    env_path = Path(env_file_path).resolve()
    try:
        if not env_path.exists():
            env_path.write_text("# ARCA / AFIP SiRADIG F.572 Environment Configuration\n", encoding="utf-8")
        for key, value in updates.items():
            set_key(str(env_path), key, "" if value is None else str(value), quote_mode="never")
        logger.info(f"Updated {len(updates)} variables in {env_path.name}")
        return True
    except OSError as e:
        logger.error(f"Could not update {env_path}: {e}")
        return False
