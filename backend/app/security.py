"""Security utilities: secret redaction, filename sanitization, and URL validation."""

from __future__ import annotations

import logging
import re
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import urlparse

_URL_CREDS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/@:\s]+):([^/@\s]+)@")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|api_key|apikey|token|access_token|secret_key)\b"
    r"(\s*[=:]\s*)([^\s,;\"']+)"
)


def redact_secrets(text: str) -> str:
    """Redact URL credentials, bearer tokens, and common key/password assignments."""
    redacted = _URL_CREDS_RE.sub(r"\1***:***@", text)
    redacted = _BEARER_RE.sub(r"\1***", redacted)
    redacted = _KV_SECRET_RE.sub(r"\1\2***", redacted)
    return redacted


class SecretRedactingFilter(logging.Filter):
    """Logging filter that redacts credentials and secrets from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
        except Exception:
            formatted = str(record.msg)
        record.msg = redact_secrets(formatted)
        record.args = None
        return True


def sanitize_download_filename(raw: str, fallback: str = "report.pdf") -> str:
    """Return a safe single-segment download filename free of path traversal or control chars."""
    stripped = raw.strip().strip("\"'")
    if not stripped:
        return fallback
    # Take only the final path component across both POSIX and Windows separators
    leaf = PureWindowsPath(PurePosixPath(stripped).name).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", leaf).strip("._")
    if not cleaned or ".." in cleaned:
        return fallback
    return cleaned


def validate_http_url(url: str) -> str:
    """Validate that a remote provider URL uses http(s) and has a non-empty host."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Provider URL must use http or https with a valid host.")
    return url.strip()
