import json
from pathlib import Path

import pytest

from documents import parse_document
from rules import decide

POLICY = json.loads((Path(__file__).parent.parent / "policy.json").read_text(encoding="utf-8"))


def item(amount, category, **extra):
    return {"description": "thing", "amount": amount, "category": category,
            "is_alcohol": False, "is_personal": False, "nights": 0} | extra


def check(items, claimed=None, description="Work, Beta Ltd", time="12:00", duplicates=(), **facts):
    total = sum(i["amount"] for i in items)
    document = parse_document(f"Shop\nNo. 1/2026\nTime: {time}\nTOTAL {total:.2f} EUR")
    claim = {"amount_eur": str(total if claimed is None else claimed), "description": description}
    facts = {"total": total, "currency": "EUR", "is_credit_note": False, "line_items": items,
             "transport_type": "none", "client_name": "", "purpose": "clear",
             "description_matches": True, "summary": "A thing", "concern": "Too vague"} | facts
    return decide(claim, document, facts, list(duplicates), POLICY)


@pytest.mark.parametrize("expected, items, extra", [
    ("APPROVED", [item(30, "meal")], {}),
    ("REJECTED", [item(30.01, "meal")], {}),
    ("APPROVED", [item(80, "meal")], {"client_name": "Beta Ltd"}),
    ("REJECTED", [item(80.01, "meal")], {"client_name": "Beta Ltd"}),
    ("REJECTED", [item(60, "meal")], {"client_name": "Invented Ltd"}),
    ("REJECTED", [item(22, "meal", is_alcohol=True)], {"client_name": "Beta Ltd"}),
    ("MANUAL_REVIEW", [item(10, "meal"), item(5, "meal", is_alcohol=True)], {}),
    ("REJECTED", [item(90, "other", is_personal=True)], {"description_matches": False}),
    ("APPROVED", [item(240, "accommodation", nights=2)], {}),
    ("REJECTED", [item(150, "accommodation", nights=1)] * 2, {}),
    ("MANUAL_REVIEW", [item(100, "accommodation")], {}),
    ("APPROVED", [item(110, "accommodation", nights=1), item(20, "meal"), item(10, "transport")], {}),
    ("APPROVED", [item(140, "equipment"), item(60, "equipment")], {}),
    ("MANUAL_REVIEW", [item(200.01, "software")], {}),
    ("REJECTED", [item(10, "transport")], {"claimed": 30, "transport_type": "public"}),
    ("APPROVED", [item(10, "transport")], {"transport_type": "public", "purpose": "unclear"}),
    ("APPROVED", [item(14, "transport")], {"transport_type": "taxi"}),
    ("MANUAL_REVIEW", [item(14, "transport")], {"transport_type": "taxi", "time": "03:10"}),
    ("MANUAL_REVIEW", [item(14, "transport")], {"transport_type": "taxi", "purpose": "unclear"}),
    ("MANUAL_REVIEW", [item(60, "services")], {"purpose": "unclear"}),
    ("MANUAL_REVIEW", [item(-20, "equipment")], {"is_credit_note": True}),
    ("MANUAL_REVIEW", [item(18, "meal")], {"duplicates": ["23"]}),
    ("MANUAL_REVIEW", [item(18, "meal")], {"total": 19}),
    ("MANUAL_REVIEW", [item(18, "meal")], {"currency": "RSD"}),
])
def test_decision(expected, items, extra):
    assert check(items, **extra).decision == expected


def test_category_is_the_one_with_the_largest_total():
    items = [item(100, "software"), item(60, "equipment"), item(60, "equipment")]
    assert check(items).category == "equipment"


def test_mismatch_reports_the_document_amount():
    assert str(check([item(10, "transport")], claimed=30).amount) == "10.00"
