"""Security utilities: secret redaction, filename sanitization, and URL validation."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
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
    """Validate that a remote provider URL uses http(s), has a host, and has no credentials."""
    parsed = urlparse(url.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(
            "Provider URL must use http or https with a valid host and no credentials."
        )
    return url.strip()


def validate_public_destination(
    url: str,
    *,
    require_https: bool = False,
    allowed_hosts: frozenset[str] | None = None,
    allowed_ports: frozenset[int] | None = None,
) -> str:
    """Validate URL scheme, port, allowlist membership, and that resolved IPs are public."""
    cleaned = validate_http_url(url)
    parsed = urlparse(cleaned)
    if require_https and parsed.scheme != "https":
        raise ValueError("Destination URL must use https.")

    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise ValueError("Destination URL has an invalid port.") from exc

    port = explicit_port if explicit_port is not None else (443 if parsed.scheme == "https" else 80)
    if allowed_ports is not None and port not in allowed_ports:
        raise ValueError(f"Destination port {port} is not permitted.")

    hostname = (parsed.hostname or "").lower()
    if allowed_hosts is not None and hostname not in allowed_hosts:
        raise ValueError(f"Destination host '{hostname}' is not in the permitted host allowlist.")

    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Failed to resolve destination host '{hostname}'.") from exc

    if not addr_infos:
        raise ValueError(f"No addresses resolved for destination host '{hostname}'.")

    for info in addr_infos:
        raw_ip = str(info[4][0]).split("%", 1)[0]
        ip_obj = ipaddress.ip_address(raw_ip)
        if (
            not ip_obj.is_global
            or ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError("Destination IP address is not a permitted public address.")

    return cleaned
