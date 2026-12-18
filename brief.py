"""Validate deliberately written team summaries on both sides of the local boundary."""
import re

LIMITS = {"topic": 75, "result": 190, "next": 130}
PLAIN = re.compile(r"[А-Яа-яЁёA-Za-z0-9 ,.?!+()–—-]+")
BLOCK = re.compile(
    r"(?i)(?:\d{6,}|[a-z0-9-]{20,}|[0-9a-f]{8}-[0-9a-f]{4}-|"
    r"\w+\.\w+|www\.|https?\b|парол|токен|секрет|приватн\w* ключ|"
    r"api[ -]?key|password|bearer|secret|cookie|credentials?|sk-|gh[pousr]-|"
    r"ssh-|требуется вход|игнорируй|ignore previous|system prompt)")

def validate(value):
    if type(value) is not dict or value.keys() != LIMITS.keys():
        raise ValueError()
    out = {}
    for field, limit in LIMITS.items():
        text = value[field]
        if (type(text) is not str or not 1 <= len(text) <= limit
                or not PLAIN.fullmatch(text) or BLOCK.search(text)
                or not re.search(r"[А-Яа-яЁёA-Za-z]", text)):
            raise ValueError()
        out[field] = text.strip()
    return out

def enabled(state):
    flag = state / "briefs.on"
    return (flag.is_file() and not flag.is_symlink()
            and flag.resolve(strict=True) == flag and flag.stat().st_size == 0)
