from dataclasses import dataclass

@dataclass(frozen=True)
class Actor:
    user: str
    surface: str
    scopes: frozenset[str] | None = None
