import csv
import io
import json
import urllib.error
from pathlib import Path

import pytest

from documents import read_document
from gemini import AIError, AIUnavailable, Gemini, RateLimiter
from main import run

ROOT = Path(__file__).parent.parent
FACTS = {"total": 5, "currency": "EUR", "is_credit_note": False, "transport_type": "none",
         "client_name": "", "purpose": "clear", "description_matches": True, "summary": "x", "concern": "",
         "line_items": [{"description": "x", "amount": 5, "category": "other", "is_alcohol": False,
                         "is_personal": False, "nights": 0}]}


def answer(text):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


def http_error(code, body=""):
    return urllib.error.HTTPError("url", code, "error", {}, io.BytesIO(body.encode()))


def client(replies, sleeps=None, **options):
    ai = Gemini("key", "model", 100, sleep=(sleeps if sleeps is not None else []).append, **options)
    replies = iter(replies)

    def send(body):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply
    ai._send = send
    return ai


def test_recovers_from_temporary_errors():
    sleeps = []
    ai = client([http_error(429, '{"retryDelay": "30s"}'), http_error(503), TimeoutError(),
                 answer("not json"), answer(json.dumps(FACTS))], sleeps)
    assert ai.extract("s", "u") == FACTS
    assert len(sleeps) == 4 and sleeps[0] >= 31


def test_gives_up_after_max_attempts():
    with pytest.raises(AIError):
        client([http_error(503)] * 3, max_attempts=3).extract("s", "u")


@pytest.mark.parametrize("error", [http_error(403), http_error(429, "RequestsPerDayPerProject")])
def test_does_not_retry_hopeless_errors(error):
    with pytest.raises(AIUnavailable):
        client([error]).extract("s", "u")


def test_answers_are_cached(tmp_path):
    ai = client([answer(json.dumps(FACTS))], cache_dir=tmp_path)
    assert ai.extract("s", "u") == ai.extract("s", "u") == FACTS


def test_rate_limiter_never_exceeds_the_limit_in_a_minute():
    now, sent = [0.0], []
    limiter = RateLimiter(14, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    for _ in range(40):
        limiter.wait()
        sent.append(now[0])
        now[0] += 1
    assert all(later - first > 60 for first, later in zip(sent, sent[14:]))


def test_all_documents_are_readable_and_duplicates_are_found():
    with (ROOT / "claims.csv").open(encoding="utf-8-sig", newline="") as file:
        claims = list(csv.DictReader(file))
    groups = {}
    for claim in claims:
        document = read_document(ROOT / "documents" / claim["document"])
        assert document.printed_total is not None, claim
        groups.setdefault(document.fingerprint, []).append(claim["id"])
    assert [ids for ids in groups.values() if len(ids) > 1] == [["8", "23"], ["21", "25"]]


def test_failures_become_manual_review_instead_of_a_crash():
    claims = [{"id": "1", "document": "missing.pdf", "amount_eur": "5", "description": "x", "submitted_date": ""},
              {"id": "2", "document": "document_156.pdf", "amount_eur": "12", "description": "x",
               "submitted_date": ""}]
    results = list(run(claims, ROOT / "documents", {"rules": []}, "", client([http_error(403)])))
    assert [(r.decision, ok) for _, r, ok in results] == [("MANUAL_REVIEW", False)] * 2
