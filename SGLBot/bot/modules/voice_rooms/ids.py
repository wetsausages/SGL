from __future__ import annotations

import re
import secrets
import string

GENERATED_JOIN_CODE_LENGTH = 8
GENERATED_JOIN_CODE_GROUP_LENGTH = 4
GENERATED_JOIN_CODE_PATTERN = "XXXX-XXXX"
JOIN_CODE_ALPHABET = string.ascii_uppercase + string.digits
JOIN_CODE_PATTERN = re.compile(r"^[A-Z0-9-]{3,24}$")


class InvalidJoinCode(ValueError):
    pass


def generate_join_code() -> str:
    first = _generate_group()
    second = _generate_group()
    return f"{first}-{second}"


def normalize_join_code(value: str) -> str:
    normalized = value.strip().upper()
    if not JOIN_CODE_PATTERN.fullmatch(normalized):
        raise InvalidJoinCode("Join codes must be 3-24 characters using letters, numbers, and hyphens.")
    return normalized


def _generate_group() -> str:
    return "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(GENERATED_JOIN_CODE_GROUP_LENGTH))