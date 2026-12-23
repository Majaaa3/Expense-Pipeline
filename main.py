"""Expense claim pipeline: claims.csv + PDF documents + policy -> results.csv"""
import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

from documents import read_document
from gemini import AIError, AIUnavailable, Gemini
from rules import MANUAL_REVIEW, Result, decide, money

ROOT = Path(__file__).resolve().parent


def load_env(path):
    """Read KEY=value lines from .env; real environment variables win."""
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.strip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def fallback(claim, document, problem):
    """The claim could not be processed: hand it to a person instead of guessing or crashing."""
    known = document is not None and document.printed_total is not None
    return Result("other", money(document.printed_total if known else claim["amount_eur"]), MANUAL_REVIEW,
                  f"Automatic processing failed: {problem}. Check the whole claim and its document by hand.")


def run(claims, folder, policy, prompt, ai):
    """Yield (claim, Result, ok) for every claim."""
    documents, errors, users = {}, {}, defaultdict(list)
    for claim in claims:
        try:
            documents[claim["id"]] = document = read_document(folder / claim["document"])
            users[document.fingerprint].append(claim["id"])
        except Exception as error:  # pypdf raises many types; one bad file must not stop the run
            errors[claim["id"]] = f"the document {claim['document']} could not be read ({error})"

    system = prompt.replace("{rules}", "\n".join(f"- {rule}" for rule in policy["rules"]))
    unavailable = None
    for claim in claims:
        document = documents.get(claim["id"])
        if document is None:
            yield claim, fallback(claim, None, errors[claim["id"]]), False
            continue
        user = (f"CLAIM\ndescription: {claim['description']}\nsubmitted: {claim['submitted_date']}\n"
                f"claimed amount: {claim['amount_eur']} EUR\n\nDOCUMENT\n{document.text}")
        try:
            if unavailable:
                raise unavailable
            facts = ai.extract(system, user)
        except AIError as error:
            if isinstance(error, AIUnavailable):
                unavailable = error
            print(f"    AI error: {error}", file=sys.stderr)
            yield claim, fallback(claim, document, "the AI service was not available"), False
            continue
        duplicates = [other for other in users[document.fingerprint] if other != claim["id"]]
        yield claim, decide(claim, document, facts, duplicates, policy), True


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claims", type=Path, default=ROOT / "claims.csv")
    parser.add_argument("--documents", type=Path, default=ROOT / "documents")
    parser.add_argument("--policy", type=Path, default=ROOT / "policy.json")
    parser.add_argument("--output", type=Path, default=ROOT / "results.csv")
    parser.add_argument("--no-cache", action="store_true", help="ask the AI again for every claim")
    args = parser.parse_args()

    load_env(ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        sys.exit("GEMINI_API_KEY is not set. Copy .env.example to .env and put your key there.")
    ai = Gemini(api_key, os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest"),
                int(os.environ.get("GEMINI_RPM", "14")),
                cache_dir=None if args.no_cache else ROOT / ".cache")

    with args.claims.open(encoding="utf-8-sig", newline="") as file:
        claims = list(csv.DictReader(file))
    policy = json.loads(args.policy.read_text(encoding="utf-8"))
    prompt = (ROOT / "prompt.txt").read_text(encoding="utf-8")

    decisions, failed = Counter(), 0
    with args.output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["id", "category", "amount_eur", "decision", "reasoning"])
        for claim, result, ok in run(claims, args.documents, policy, prompt, ai):
            writer.writerow([claim["id"], result.category, f"{result.amount:.2f}",
                             result.decision, result.reasoning])
            file.flush()
            decisions[result.decision] += 1
            failed += not ok
            print(f"[{claim['id']:>3}/{len(claims)}] {result.decision:<13} {result.category:<13} "
                  f"{result.amount:>8} EUR  {result.reasoning}", flush=True)
    print(f"\nSaved {args.output}: " + ", ".join(f"{n} {name}" for name, n in sorted(decisions.items())))
    if failed:
        sys.exit(f"{failed} claims could not be processed and were sent to manual review. "
                 "Run again to retry them; finished answers are cached.")


if __name__ == "__main__":
    main()
