"""Canonical list of supported engineering branches for AttendAI."""

from __future__ import annotations

BRANCH_OPTIONS: list[dict[str, str]] = [
    {"code": "AIML", "name": "Artificial Intelligence & Machine Learning", "label": "Artificial Intelligence & Machine Learning (AIML)"},
    {"code": "CSE", "name": "Computer Science & Engineering", "label": "Computer Science & Engineering (CSE)"},
    {"code": "ISE", "name": "Information Science & Engineering", "label": "Information Science & Engineering (ISE)"},
    {"code": "ECE", "name": "Electronics & Communication Engineering", "label": "Electronics & Communication Engineering (ECE)"},
    {"code": "ME", "name": "Mechanical Engineering", "label": "Mechanical Engineering (ME)"},
    {"code": "CE", "name": "Civil Engineering", "label": "Civil Engineering (CE)"},
    {"code": "IoT", "name": "Internet of Things", "label": "Internet of Things (IoT)"},
]

BRANCH_CODES: tuple[str, ...] = tuple(item["code"] for item in BRANCH_OPTIONS)
BRANCH_BY_CODE: dict[str, dict[str, str]] = {item["code"]: item for item in BRANCH_OPTIONS}
_CODE_LOOKUP_LOWER: dict[str, str] = {item["code"].lower(): item["code"] for item in BRANCH_OPTIONS}
_NAME_LOOKUP_LOWER: dict[str, str] = {item["name"].lower(): item["code"] for item in BRANCH_OPTIONS}
_LABEL_LOOKUP_LOWER: dict[str, str] = {item["label"].lower(): item["code"] for item in BRANCH_OPTIONS}


def normalize_branch(raw: str) -> str:
    """Validate and return the canonical branch code (e.g. 'AIML', 'CSE', 'IoT').

    Strictly permits only the 7 approved engineering branches.
    """
    if raw is None:
        raise ValueError("Branch is required.")
    cleaned = " ".join(str(raw).strip().split())
    if not cleaned:
        raise ValueError("Branch is required.")
    lower = cleaned.lower()

    if lower in _CODE_LOOKUP_LOWER:
        return _CODE_LOOKUP_LOWER[lower]
    if lower in _NAME_LOOKUP_LOWER:
        return _NAME_LOOKUP_LOWER[lower]
    if lower in _LABEL_LOOKUP_LOWER:
        return _LABEL_LOOKUP_LOWER[lower]

    allowed = ", ".join(BRANCH_CODES)
    raise ValueError(f"Invalid branch '{cleaned}'. Allowed branches: {allowed}.")


def branch_label(code: str | None) -> str | None:
    if not code:
        return None
    item = BRANCH_BY_CODE.get(code)
    return item["label"] if item else code


def branch_full_name(code: str | None) -> str | None:
    if not code:
        return None
    item = BRANCH_BY_CODE.get(code)
    return item["name"] if item else code


def infer_branch_from_legacy(department: str | None = None, code: str | None = None) -> str:
    """Best-effort mapping of legacy department strings or VTU subject codes to one of the 7 branches."""
    dept = (department or "").strip().lower()
    if dept:
        if dept in _CODE_LOOKUP_LOWER:
            return _CODE_LOOKUP_LOWER[dept]
        if "internet of things" in dept or dept == "iot":
            return "IoT"
        if "artificial intelligence" in dept or "aiml" in dept or "machine learning" in dept:
            return "AIML"
        if "information science" in dept or "ise" in dept:
            return "ISE"
        if "electronics" in dept and "communication" in dept or dept == "ece":
            return "ECE"
        if "mechanical" in dept:
            return "ME"
        if "civil" in dept:
            return "CE"
        if "computer science" in dept or "cse" in dept:
            return "CSE"

    subj_code = (code or "").strip().upper()
    if subj_code.startswith(("BAI", "AIML")):
        return "AIML"
    if subj_code.startswith(("BIS", "ISE")):
        return "ISE"
    if subj_code.startswith(("BEC", "ECE")):
        return "ECE"
    if subj_code.startswith(("BME", "ME")):
        return "ME"
    if subj_code.startswith(("BCV", "CE")):
        return "CE"
    if subj_code.startswith(("BIO", "IOT")):
        return "IoT"
    return "CSE"
