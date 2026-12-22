"""Validation for APR plugin records."""
import re


class ValidationError(ValueError):
    """Invalid task data or unsafe data that must not be persisted."""


SECRET_KEY_NAMES = {"password", "passwd", "secret", "credential", "credentials",
                    "apikey", "accesskey", "privatekey", "authorization", "auth",
                    "authheader", "authorizationheader", "bearer", "cookie",
                    "setcookie", "token", "accesstoken", "refreshtoken", "idtoken",
                    "authtoken", "sessiontoken"}
SECRET_KEY_SUFFIXES = ("apikey", "accesskey", "privatekey", "secret", "credential",
                       "credentials", "accesstoken", "refreshtoken", "idtoken",
                       "authtoken", "sessiontoken", "token", "authorization",
                       "bearer", "auth")
SECRET_VALUE = re.compile(r"(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{12,}|github_pat_[A-Za-z0-9_]{12,}|sb_secret_[A-Za-z0-9_-]{12,}|xox[baprs]-[A-Za-z0-9-]{12,}|Bearer\s+\S+|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})", re.I)


def is_credential_key(key):
    """Recognize credential fields without matching ordinary words like author."""
    if not isinstance(key, str):
        return False
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return (normalized in SECRET_KEY_NAMES
            or any(normalized.endswith(suffix) for suffix in SECRET_KEY_SUFFIXES))


def reject_credentials(value, trail="data"):
    """Reject credential-shaped fields and recognizable secret values only.

    This deliberately does not search narrative text or transcripts for loose
    keyword mentions.
    """
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValidationError(f"{trail} object keys must be strings")
            if is_credential_key(key):
                raise ValidationError(f"credential-shaped key rejected at {trail}.{key}")
            reject_credentials(child, f"{trail}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            reject_credentials(child, f"{trail}[{index}]")
    elif isinstance(value, str) and SECRET_VALUE.search(value):
        raise ValidationError(f"obvious secret value rejected at {trail}")
    elif isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        raise ValidationError(f"non-finite number rejected at {trail}")
