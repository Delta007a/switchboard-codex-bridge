"""Validation shared by the installer and the read-only GitHub mirror."""
import re


def repository(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}", value
    ) or value.lower().endswith((".git", ".")) or ".." in value:
        raise ValueError("Use GitHub owner/repository without a URL or .git suffix.")
    return value


def room_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}", value):
        raise ValueError("Use a Switchboard room name such as #team.")
    return value


def resolve(options, key, supplied, validator):
    existing = options.get(key)
    selected = validator(supplied if supplied is not None else existing)
    if existing is not None and existing != selected:
        raise ValueError(f"Current {key} differs. Use a separate profile for a different team.")
    return selected
