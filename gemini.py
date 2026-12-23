"""Small Gemini REST client: structured output, rate limiting, retries and a disk cache."""
import hashlib
import json
import random
import re
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

CATEGORIES = ["meal", "transport", "accommodation", "equipment", "software", "services", "other"]
RETRYABLE = {408, 429, 500, 502, 503, 504}


def _object(properties):
    return {"type": "OBJECT", "properties": properties, "required": list(properties)}


def _enum(*values):
    return {"type": "STRING", "enum": list(values)}


STRING, NUMBER, BOOLEAN = {"type": "STRING"}, {"type": "NUMBER"}, {"type": "BOOLEAN"}
SCHEMA = _object({
    "total": NUMBER,
    "currency": STRING,
    "is_credit_note": BOOLEAN,
    "line_items": {"type": "ARRAY", "items": _object({
        "description": STRING,
        "amount": NUMBER,
        "category": _enum(*CATEGORIES),
        "is_alcohol": BOOLEAN,
        "is_personal": BOOLEAN,
        "nights": {"type": "INTEGER"},
    })},
    "transport_type": _enum("taxi", "public", "other", "none"),
    "client_name": STRING,
    "description_matches": BOOLEAN,
    "concern": STRING,
    "purpose": _enum("clear", "unclear", "doubtful"),
    "summary": STRING,
})


class AIError(Exception):
    """This request failed for good."""


class AIUnavailable(AIError):
    """No further request can succeed in this run (bad key, daily quota used up)."""


def validate(data):
    """The API enforces the schema, but a truncated or odd answer must not reach the rules."""
    if not isinstance(data, dict) or any(key not in data for key in SCHEMA["required"]):
        raise ValueError("missing fields")
    if not data["line_items"]:
        raise ValueError("no line items")
    item_fields = SCHEMA["properties"]["line_items"]["items"]["required"]
    for item in data["line_items"]:
        if any(key not in item for key in item_fields) or item["category"] not in CATEGORIES:
            raise ValueError("invalid line item")
        float(item["amount"])
    float(data["total"])
    return data


class RateLimiter:
    """At most `limit` requests in any 60-second window."""

    def __init__(self, limit, clock=time.monotonic, sleep=time.sleep):
        self.limit, self.clock, self.sleep = limit, clock, sleep
        self.sent = deque()

    def wait(self):
        if len(self.sent) >= self.limit:
            delay = 60.5 - (self.clock() - self.sent[0])
            if delay > 0:
                self.sleep(delay)
            self.sent.popleft()
        self.sent.append(self.clock())


class Gemini:
    def __init__(self, api_key, model, rpm, cache_dir=None, max_attempts=6, sleep=time.sleep):
        self.api_key, self.model = api_key, model
        self.limiter = RateLimiter(rpm, sleep=sleep)
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.max_attempts, self.sleep = max_attempts, sleep

    def _send(self, body):
        request = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    def extract(self, system, user):
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": SCHEMA,
            },
        }
        cache_file = None
        if self.cache_dir:
            key = hashlib.sha256(json.dumps([self.model, body], sort_keys=True).encode()).hexdigest()
            cache_file = self.cache_dir / f"{key}.json"
            if cache_file.exists():
                return json.loads(cache_file.read_text(encoding="utf-8"))

        data = self._request_with_retries(body)
        if cache_file:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def _request_with_retries(self, body):
        problem = ""
        for attempt in range(self.max_attempts):
            self.limiter.wait()
            delay = min(60, 2 ** (attempt + 1)) + random.random()
            try:
                answer = self._send(body)
                parts = answer["candidates"][0]["content"]["parts"]
                return validate(json.loads("".join(p.get("text", "") for p in parts)))
            except urllib.error.HTTPError as error:
                detail = error.read().decode("utf-8", "replace")
                problem = f"HTTP {error.code}"
                if error.code == 429 and "PerDay" in detail:
                    raise AIUnavailable("the daily API quota is used up") from error
                if error.code not in RETRYABLE:
                    message = f"{problem}: {' '.join(detail.split())[:200]}"
                    kind = AIUnavailable if error.code in (400, 401, 403, 404) else AIError
                    raise kind(message) from error
                hint = re.search(r'"retryDelay":\s*"(\d+)', detail)
                if hint:
                    delay = max(delay, int(hint.group(1)) + 1)
            except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
                problem = f"{type(error).__name__}: {error}"
            if attempt + 1 < self.max_attempts:
                print(f"    temporary problem ({problem}), retrying in {delay:.0f}s", flush=True)
                self.sleep(delay)
        raise AIError(f"no usable answer after {self.max_attempts} attempts ({problem})")
