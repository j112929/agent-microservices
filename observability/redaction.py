import re

SENSITIVE = re.compile(r"password|secret|authorization|api[_-]?key|access[_-]?token", re.I)


def redact(value):
    """Redact named credential fields at response boundaries; never log raw prompts."""
    if isinstance(value, dict):
        return {key: "[REDACTED]" if SENSITIVE.search(key) else redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value
