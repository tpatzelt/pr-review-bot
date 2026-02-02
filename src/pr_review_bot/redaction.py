"""Secret detection and redaction utilities.

Detects and redacts:
- API keys (AWS, GCP, Azure, GitHub, etc.)
- Private keys (RSA, EC, PGP)
- Tokens (JWT, OAuth, bearer tokens)
- Database connection strings
- Environment variable assignments with sensitive values

NEVER stores or logs raw secrets.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pydantic import SecretStr

# Patterns for common secret types
SECRET_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    # AWS
    (
        "AWS Access Key",
        re.compile(
            r"(?:A3T[A-Z0-9]|AKIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16}"
        ),
        "AWS_KEY_REDACTED",
    ),
    (
        "AWS Secret Key",
        re.compile(
            r"(?i)aws[_\-]?secret[_\-]?(?:access[_\-]?)?key['\"]?\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{40})"
        ),
        "AWS_SECRET_REDACTED",
    ),
    # GitHub
    (
        "GitHub Token",
        re.compile(r"gh[pousr]_[A-Za-z0-9_]{36,}"),
        "GITHUB_TOKEN_REDACTED",
    ),
    (
        "GitHub OAuth",
        re.compile(r"gho_[A-Za-z0-9_]{36,}"),
        "GITHUB_OAUTH_REDACTED",
    ),
    (
        "GitHub App Token",
        re.compile(r"(?:ghu|ghs)_[A-Za-z0-9_]{36,}"),
        "GITHUB_APP_TOKEN_REDACTED",
    ),
    # Generic API keys
    (
        "Generic API Key",
        re.compile(
            r"(?i)(?:api[_\-]?key|apikey)['\"]?\s*[:=]\s*['\"]?([A-Za-z0-9_\-]{20,})"
        ),
        "API_KEY_REDACTED",
    ),
    (
        "Bearer Token",
        re.compile(r"(?i)bearer\s+[A-Za-z0-9_\-\.=]{20,}"),
        "BEARER_TOKEN_REDACTED",
    ),
    # Private keys
    (
        "RSA Private Key",
        re.compile(r"-----BEGIN (?:RSA )?PRIVATE KEY-----"),
        "PRIVATE_KEY_REDACTED",
    ),
    (
        "EC Private Key",
        re.compile(r"-----BEGIN EC PRIVATE KEY-----"),
        "EC_PRIVATE_KEY_REDACTED",
    ),
    (
        "PGP Private Key",
        re.compile(r"-----BEGIN PGP PRIVATE KEY BLOCK-----"),
        "PGP_PRIVATE_KEY_REDACTED",
    ),
    (
        "OpenSSH Private Key",
        re.compile(r"-----BEGIN OPENSSH PRIVATE KEY-----"),
        "OPENSSH_PRIVATE_KEY_REDACTED",
    ),
    # Database connection strings
    (
        "Database URL",
        re.compile(
            r"(?i)(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s'\"<>]{10,}"
        ),
        "DATABASE_URL_REDACTED",
    ),
    # JWT tokens
    (
        "JWT Token",
        re.compile(r"eyJ[A-Za-z0-9_-]*\.eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*"),
        "JWT_TOKEN_REDACTED",
    ),
    # Slack
    (
        "Slack Token",
        re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
        "SLACK_TOKEN_REDACTED",
    ),
    (
        "Slack Webhook",
        re.compile(
            r"https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]+"
        ),
        "SLACK_WEBHOOK_REDACTED",
    ),
    # Google
    (
        "Google API Key",
        re.compile(r"AIza[0-9A-Za-z_-]{35}"),
        "GOOGLE_API_KEY_REDACTED",
    ),
    (
        "Google OAuth",
        re.compile(r"[0-9]+-[A-Za-z0-9_]{32}\.apps\.googleusercontent\.com"),
        "GOOGLE_OAUTH_REDACTED",
    ),
    # Azure
    (
        "Azure Storage Key",
        re.compile(
            r"(?i)(?:account[_\-]?key|storage[_\-]?key)['\"]?\s*[:=]\s*['\"]?([A-Za-z0-9+/=]{88})"
        ),
        "AZURE_STORAGE_KEY_REDACTED",
    ),
    # Generic secrets in environment variables
    (
        "Environment Secret",
        re.compile(
            r"(?i)(?:password|passwd|pwd|secret|token|api_key|apikey|auth|credential)['\"]?\s*[:=]\s*['\"]?([^\s'\"]{8,})"
        ),
        "ENV_SECRET_REDACTED",
    ),
    # Stripe
    (
        "Stripe API Key",
        re.compile(r"(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{24,}"),
        "STRIPE_KEY_REDACTED",
    ),
    # SendGrid
    (
        "SendGrid API Key",
        re.compile(r"SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"),
        "SENDGRID_KEY_REDACTED",
    ),
    # Twilio
    (
        "Twilio API Key",
        re.compile(r"SK[A-Za-z0-9]{32}"),
        "TWILIO_KEY_REDACTED",
    ),
    # NPM
    (
        "NPM Token",
        re.compile(r"npm_[A-Za-z0-9]{36}"),
        "NPM_TOKEN_REDACTED",
    ),
    # PyPI
    (
        "PyPI Token",
        re.compile(r"pypi-[A-Za-z0-9_-]{32,}"),
        "PYPI_TOKEN_REDACTED",
    ),
    # Hex-encoded secrets (32+ chars)
    (
        "Hex Secret",
        re.compile(
            r"(?i)(?:secret|key|token|password)['\"]?\s*[:=]\s*['\"]?([a-f0-9]{32,})"
        ),
        "HEX_SECRET_REDACTED",
    ),
]

# Additional high-entropy patterns (checked separately for performance)
HIGH_ENTROPY_MIN_LENGTH = 20


@dataclass
class SecretMatch:
    """A detected secret match."""

    secret_type: str
    matched_text: str
    redacted_text: str
    start: int
    end: int


def detect_secrets(text: str) -> list[SecretMatch]:
    """Detect potential secrets in text.

    Returns a list of SecretMatch objects for each detected secret.
    Does NOT modify the input text.
    """
    matches: list[SecretMatch] = []
    seen_positions: set[tuple[int, int]] = set()

    for secret_type, pattern, redacted in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.start(), match.end()

            # Avoid overlapping matches
            if any(s <= start < e or s < end <= e for s, e in seen_positions):
                continue

            seen_positions.add((start, end))
            matches.append(
                SecretMatch(
                    secret_type=secret_type,
                    matched_text=match.group(0),
                    redacted_text=f"[{redacted}]",
                    start=start,
                    end=end,
                )
            )

    # Sort by position
    matches.sort(key=lambda m: m.start)
    return matches


def redact_secrets(text: str) -> tuple[str, list[SecretMatch]]:
    """Redact all detected secrets from text.

    Returns:
        Tuple of (redacted_text, list of SecretMatch objects)
    """
    matches = detect_secrets(text)
    if not matches:
        return text, []

    # Build redacted text by replacing matches from end to start
    result = text
    for match in reversed(matches):
        result = result[: match.start] + match.redacted_text + result[match.end :]

    return result, matches


def redact_secrets_simple(text: str) -> str:
    """Redact all detected secrets from text, returning only the result."""
    result, _ = redact_secrets(text)
    return result


def _mask_string(value: str, visible_chars: int = 4) -> str:
    if not value:
        return value
    if len(value) <= visible_chars:
        return "*" * len(value)
    return value[:visible_chars] + "*" * (len(value) - visible_chars)


def mask_secret(value: str, visible_chars: int = 4) -> SecretStr:
    """Mask a known secret value and wrap it in SecretStr for safe logging.

    Example: "ghp_abc123xyz" -> SecretStr("ghp_****")
    """
    masked = _mask_string(value, visible_chars)
    return SecretStr(masked)


def is_likely_secret(text: str) -> bool:
    """Quick check if text appears to contain secrets.

    Useful for fast pre-filtering before full detection.
    """
    # Quick keyword check
    secret_keywords = (
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "private_key",
        "credential",
        "auth",
        "bearer",
        "-----BEGIN",
    )
    text_lower = text.lower()
    if any(kw in text_lower for kw in secret_keywords):
        return True

    # Check for common token patterns
    if re.search(r"(gh[pousr]_|sk_live_|pk_live_|eyJ|xox[baprs]-)", text):
        return True

    return False


def create_secret_filter(
    additional_patterns: list[tuple[str, str, str]] | None = None,
) -> Callable[[str], str]:
    """Create a secret filter function with optional additional patterns.

    Args:
        additional_patterns: List of (name, regex_pattern, redacted_text) tuples

    Returns:
        A function that takes text and returns redacted text
    """
    patterns = list(SECRET_PATTERNS)

    if additional_patterns:
        for name, pattern_str, redacted in additional_patterns:
            patterns.append((name, re.compile(pattern_str), redacted))

    def filter_func(text: str) -> str:
        result = text
        for _, pattern, redacted in patterns:
            result = pattern.sub(f"[{redacted}]", result)
        return result

    return filter_func


def redact_from_dict(data: dict, keys_to_redact: set[str] | None = None) -> dict:
    """Recursively redact secrets from a dictionary.

    Args:
        data: Dictionary to redact
        keys_to_redact: Set of key names that should always be redacted

    Returns:
        New dictionary with secrets redacted
    """
    if keys_to_redact is None:
        keys_to_redact = {
            "password",
            "passwd",
            "pwd",
            "secret",
            "token",
            "api_key",
            "apikey",
            "auth",
            "credential",
            "private_key",
            "access_key",
            "secret_key",
            "authorization",
        }

    def _redact(obj, path=""):
        if isinstance(obj, dict):
            return {k: _redact(v, f"{path}.{k}") for k, v in obj.items()}
        elif isinstance(obj, list):
            return [_redact(item, f"{path}[{i}]") for i, item in enumerate(obj)]
        elif isinstance(obj, str):
            # Check if key should be redacted
            key_name = path.split(".")[-1].lower() if path else ""
            if key_name in keys_to_redact:
                return mask_secret(obj)
            # Check for secrets in value
            return redact_secrets_simple(obj)
        else:
            return obj

    return _redact(data)
