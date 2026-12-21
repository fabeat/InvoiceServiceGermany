from typing import Any

_STRIP_SPACE = r"[\u0009-\u000d\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]"
_END = r"(?![\s\S])"


def trimmed_pattern(pattern: str) -> str:
    # Pydantic strips Unicode whitespace before applying these field constraints.
    return rf"^{_STRIP_SPACE}*{pattern}{_STRIP_SPACE}*{_END}"


def label_pattern(label: dict[str, Any]) -> str:
    # Label is a single repeated character class. Derive the raw-input pattern
    # from it so that profile and patch constraints cannot drift independently.
    pattern = label["pattern"]
    if not pattern.startswith("^[") or not pattern.endswith("]+$") or label["minLength"] != 1:
        raise ValueError("Unsupported label schema")
    char = pattern[1:-2]
    nonspace = rf"(?!{_STRIP_SPACE}){char}"
    interior = label["maxLength"] - 2
    return trimmed_pattern(rf"{nonspace}(?:{char}{{0,{interior}}}{nonspace})?")
