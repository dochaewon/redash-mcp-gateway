"""PII masking applied to every row before it is returned to the LLM.

Two layers:
  * Column rules — columns whose name looks like personal data are masked
    entirely according to their type (name, phone, email, ...).
  * Value rules — every remaining string value is scanned for phone numbers,
    e-mail addresses, Korean resident registration numbers and card numbers,
    so PII hidden in free-text columns (memos, notes) is masked too.

The goal is that raw PII never enters the model's context window.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

# --- value patterns --------------------------------------------------------

RRN_RE = re.compile(r"\b(\d{6})[-\s]?([1-4])\d{6}\b")                  # 주민등록번호
PHONE_RE = re.compile(r"\b(01[016789])[-.\s]?(\d{3,4})[-.\s]?(\d{4})\b")  # 휴대폰
LANDLINE_RE = re.compile(r"\b(0\d{1,2})[-.\s](\d{3,4})[-.\s](\d{4})\b")    # 일반전화
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
CARD_RE = re.compile(r"\b(\d{4})[-\s]?\d{4}[-\s]?\d{4}[-\s]?(\d{4})\b")


def mask_phone(v: str) -> str:
    v = PHONE_RE.sub(lambda m: f"{m.group(1)}-****-{m.group(3)}", v)
    return LANDLINE_RE.sub(lambda m: f"{m.group(1)}-****-{m.group(3)}", v)


def mask_email(v: str) -> str:
    return EMAIL_RE.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", v)


def mask_rrn(v: str) -> str:
    return RRN_RE.sub(lambda m: f"{m.group(1)}-{m.group(2)}******", v)


def mask_card(v: str) -> str:
    return CARD_RE.sub(lambda m: f"{m.group(1)}-****-****-{m.group(2)}", v)


def mask_name(v: str) -> str:
    v = v.strip()
    if len(v) <= 1:
        return "*"
    if len(v) == 2:
        return v[0] + "*"
    return v[0] + "*" * (len(v) - 2) + v[-1]


def mask_address(v: str) -> str:
    # keep the first two tokens (시/도, 시/군/구), drop the detail
    parts = v.split()
    return " ".join(parts[:2] + ["***"]) if len(parts) > 2 else "***"


def mask_all(_: str) -> str:
    return "***"


def scrub_text(v: str) -> str:
    """Mask every PII pattern found inside a free-text value."""
    for fn in (mask_rrn, mask_card, mask_phone, mask_email):
        v = fn(v)
    return v


# --- column rules ------------------------------------------------------------

COLUMN_RULES: list[tuple[tuple[str, ...], Callable[[str], str]]] = [
    (("rrn", "ssn", "resident_no", "jumin"), lambda v: mask_rrn(v) if RRN_RE.search(v) else "***"),
    (("phone", "mobile", "tel", "hp", "contact"), lambda v: mask_phone(v) if (PHONE_RE.search(v) or LANDLINE_RE.search(v)) else "***"),
    (("email", "e_mail", "mail"), lambda v: mask_email(v) if EMAIL_RE.search(v) else "***"),
    (("card_no", "card_number", "account_no", "bank_account"), mask_all),
    (("address", "addr"), mask_address),
    (("birth", "dob", "birthday"), lambda v: v[:4] + "-**-**" if len(v) >= 4 else "***"),
    (("customer_name", "user_name", "full_name", "name_kr"), mask_name),
]

# Exact column names that are names of people (not e.g. "car_name").
EXACT_NAME_COLUMNS = {"name", "username"}


def _rule_for(column: str, extra: set[str]) -> Callable[[str], str] | None:
    col = column.lower()
    if col in extra:
        return mask_all
    if col in EXACT_NAME_COLUMNS:
        return mask_name
    for keys, fn in COLUMN_RULES:
        if any(k == col or col.endswith("_" + k) or col.startswith(k + "_") or k in col.split("_") for k in keys):
            return fn
    return None


@dataclass
class MaskReport:
    masked_columns: set[str] = field(default_factory=set)
    masked_values: int = 0


def mask_rows(
    columns: list[str],
    rows: list[dict[str, Any]],
    extra_pii_columns: list[str] | None = None,
) -> tuple[list[dict[str, Any]], MaskReport]:
    extra = {c.lower() for c in (extra_pii_columns or [])}
    rules = {c: _rule_for(c, extra) for c in columns}
    report = MaskReport()
    out: list[dict[str, Any]] = []
    for row in rows:
        new_row: dict[str, Any] = {}
        for col, val in row.items():
            if val is None or not isinstance(val, (str, int)):
                new_row[col] = val
                continue
            text = str(val)
            rule = rules.get(col) or _rule_for(col, extra)
            masked = rule(text) if rule else scrub_text(text)
            if masked != text:
                report.masked_values += 1
                if rule:
                    report.masked_columns.add(col)
                new_row[col] = masked
            else:
                new_row[col] = val
        out.append(new_row)
    return out, report
