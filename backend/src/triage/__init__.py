"""Triage: AI-assisted customer-support ticket triage."""

import os
from importlib.metadata import PackageNotFoundError, version

# LiteLLM's default "DEV" mode calls dotenv.load_dotenv() at import time: it walks up from
# its install directory, finds the repository's .env and copies every variable (API keys
# included) into os.environ. Configuration must come from pydantic-settings only, and the
# Gemini key must never be exported to the process environment. Set before any import.
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

try:
    __version__ = version("triage")
except PackageNotFoundError:  # pragma: no cover - only when running from a non-installed tree
    __version__ = "0.0.0+unknown"
