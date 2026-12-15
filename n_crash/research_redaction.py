"""Shared redaction for research and provider-facing text."""

import re


SECRET_TEXT = re.compile(
    r"(?i)\b(?:bearer\s+[A-Za-z0-9_.~+/=-]{6,}|sk-[A-Za-z0-9_-]{12,}|"
    r"(?:api[-_ ]?key|cookie|password|secret|token|authorization)\s*[:=]\s*[^\s,;]+)"
)
PATH_TEXT = re.compile(r"(?i)\b[A-Z]:\\[^\r\n\t\"<>|]+")


def redact(text):
    return PATH_TEXT.sub("[local path withheld]", SECRET_TEXT.sub("[credential withheld]", text))
