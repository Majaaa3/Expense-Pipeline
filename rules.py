"""The expense policy as plain code. Input: a claim, its document and the facts found by the AI."""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

APPROVED, REJECTED, MANUAL_REVIEW = "APPROVED", "REJECTED", "MANUAL_REVIEW"
CENT = Decimal("0.01")


@dataclass
class Result:
    category: str
    amount: Decimal
    decision: str
    reasoning: str


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


def category_totals(items):
    totals = {}
    for item in items:
        totals[item["category"]] = totals.get(item["category"], Decimal(0)) + money(item["amount"])
    return totals


def sentence(text):
    text = text.strip()
    return text[:1].upper() + text[1:].rstrip(".") + "." if text else ""


def decide(claim, document, facts, duplicate_ids, policy) -> Result:
    limits = {name: money(value) for name, value in policy["limits"].items()}
    items = facts["line_items"]
    totals = category_totals(items)
    category = max(totals, key=lambda name: abs(totals[name]))
    ai_total = money(facts["total"])
    amount = money(document.printed_total) if document.printed_total is not None else ai_total
    claimed = money(claim["amount_eur"])

    def result(decision, reasoning):
        return Result(category, amount, decision, reasoning)

    # 1. Cases the policy always sends to a person.
    if duplicate_ids:
        others = ", ".join(duplicate_ids)
        return result(MANUAL_REVIEW, f"The same document is also attached to claim {others}. "
                      "Check which claim is valid and make sure it is paid only once.")
    if amount < 0 or facts["is_credit_note"]:
        return result(MANUAL_REVIEW, f"This is a credit note for {amount} EUR. Check that the original "
                      "purchase was reimbursed and that the refund is settled against it.")

    # 2. Facts we cannot rely on: no automatic decision.
    if facts["currency"].upper() != "EUR":
        return result(MANUAL_REVIEW, f"The document is in {facts['currency']}, not EUR. "
                      "Check the exchange rate and the amount in EUR.")
    if ai_total != amount or sum(totals.values()) != amount:
        return result(MANUAL_REVIEW, "The line items and the total could not be reconciled automatically. "
                      "Check the amounts on the document.")

    # 3. Policy violations. Collect all of them, so the employee sees every reason at once.
    violations, reviews = [], []
    if claimed != amount:
        violations.append(f"the claim is for {claimed} EUR but the document shows {amount} EUR")
    for flag, label in (("is_alcohol", "alcohol"), ("is_personal", "personal items")):
        flagged = [item for item in items if item[flag]]
        names = ", ".join(item["description"] for item in flagged)
        if len(flagged) == len(items):
            violations.append(f"the document contains only {label} ({names}), which is not reimbursed")
        elif flagged:
            reviews.append(f"Part of the document is {label} ({names}), which is not reimbursed. "
                           "Check what part of the claim can be paid")

    meal = totals.get("meal", Decimal(0))
    client = facts["client_name"].strip()
    # Trust the client name only if the employee really wrote it.
    has_client = bool(client) and client.lower() in claim["description"].lower()
    meal_limit = limits["client_meal_eur"] if has_client else limits["meal_eur"]
    if meal > meal_limit:
        kind = f"a meal with a client ({client})" if has_client else "a meal without a named client"
        violations.append(f"the meal cost {meal} EUR and the limit for {kind} is {meal_limit} EUR")

    for item in items:
        if item["category"] != "accommodation":
            continue
        if item["nights"] < 1:
            reviews.append("The number of nights is not clear. Check the price per night against the "
                           f"{limits['accommodation_per_night_eur']} EUR limit")
            continue
        per_night = money(money(item["amount"]) / item["nights"])
        if per_night > limits["accommodation_per_night_eur"]:
            violations.append(f"accommodation costs {per_night} EUR per night and the limit is "
                              f"{limits['accommodation_per_night_eur']} EUR")
            break

    if violations:
        return result(REJECTED, sentence("; ".join(violations)))

    # 4. Things a person has to judge.
    purchases = sum((totals.get(name, Decimal(0)) for name in ("equipment", "software", "services")), Decimal(0))
    if purchases > limits["auto_approve_eur"]:
        reviews.append(f"Equipment, software and services total {purchases} EUR, over the "
                       f"{limits['auto_approve_eur']} EUR limit for automatic approval. "
                       "Check that the purchase was needed and agreed in advance")
    start, end = policy["night_taxi_hours"]
    public_transport = category == "transport" and facts["transport_type"] == "public"
    if facts["transport_type"] == "taxi" and document.hour is not None and start <= document.hour < end:
        reviews.append("The taxi ride was in the middle of the night, which does not fit the stated "
                       f"purpose \"{claim['description']}\". Check with the employee what the ride was for")
    elif not facts["description_matches"]:
        reviews.append(f"{sentence(facts['concern'])} Check that the right document is attached")
    elif facts["purpose"] != "clear" and not public_transport:
        reviews.append(f"{sentence(facts['concern'])} Ask the employee what was bought and for what "
                       "business purpose")
    if reviews:
        return result(MANUAL_REVIEW, " ".join(sentence(text) for text in reviews))

    # 5. Nothing stands in the way.
    checks = []
    if public_transport:
        checks.append("public transport is always approved")
    elif facts["transport_type"] == "taxi":
        checks.append("the taxi ride has a business purpose")
    if meal:
        checks.append(f"the meal is within the {meal_limit} EUR limit"
                      + (f" for a client meal ({client})" if has_client and meal > limits["meal_eur"] else ""))
    if "accommodation" in totals:
        checks.append(f"the room is within {limits['accommodation_per_night_eur']} EUR per night")
    if purchases:
        checks.append(f"the purchase is within the {limits['auto_approve_eur']} EUR limit")
    checks.append("the amount matches the document")
    return result(APPROVED, f"{sentence(facts['summary'])} {sentence(', and '.join(checks))}")
