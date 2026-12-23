# Expense claim pipeline

Reads `claims.csv`, the PDF documents and the expense policy, and writes a category, amount, decision and explanation for every claim to `results.csv`.

## How to run

Requires Python 3.10 or newer.

```
python -m venv .venv
.venv\Scripts\activate          # Windows; on Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

Create a free API key at https://aistudio.google.com/api-keys, copy `.env.example` to `.env` and paste the key there (or set the environment variable `GEMINI_API_KEY`). `.env` is in `.gitignore`.

```
python main.py                  # writes results.csv
python main.py --no-cache       # ask the AI again for every claim
```

A full run makes 40 requests. At 14 requests per minute it takes at least two minutes, and it pauses while it waits for the limit. `GEMINI_RPM` and `GEMINI_MODEL` can be changed in `.env`.

Tests need no API key: `pip install -r requirements-dev.txt`, then `python -m pytest`.

## AI model

Google Gemini, `gemini-flash-lite-latest`, called through its REST API. Its free tier (about 500 requests per day) is enough for many runs, it can be forced to answer in a fixed JSON schema, and reading a short receipt does not need a larger model.

## How the pipeline arrives at its results

**The AI reads and interprets; code decides.** Limits, sums and duplicates are exact rules, so they are in code, where they give the same answer every time and can be tested.

1. **Read** (`documents.py`): extracts the PDF text, the printed total, the time and a fingerprint (vendor + document number). The fingerprint finds the same document submitted under different file names.
2. **Interpret** (`gemini.py`, `prompt.txt`): one request per claim. The AI returns the line items with a category for each, marks alcohol and personal items, counts nights, and finds the type of transport and the client name. It also judges whether the business purpose is clear and whether the document matches the description. It does not see a request for a decision.
3. **Decide** (`rules.py`, `policy.json`), in this order:
   - duplicates and credit notes go to manual review;
   - if the AI's total, the printed total and the sum of the line items disagree, manual review;
   - a broken rule means rejected, with all broken rules listed;
   - more than 200 EUR of equipment, software and services, or an unclear purpose, goes to manual review;
   - everything else is approved.

The category is the one with the largest sum of line items, calculated in code.

**Errors.** Requests are limited in a sliding 60-second window. HTTP 429, 5xx, timeouts and invalid answers are retried with increasing delays, using the delay Google suggests when there is one. If a claim still cannot be processed, it goes to manual review with a note saying so, the run continues, and the exit code is 1. Successful answers are cached in `.cache/`, so a second run only repeats what failed.

### Where the policy leaves room

| Situation | Choice |
|---|---|
| Claimed amount differs from the document | Rejected, because the policy says it must match. `amount_eur` is the amount on the document. |
| Same document submitted twice | Both claims go to review, since either could be the valid one. |
| Purpose or items too vague ("misc", "Item 1") | Manual review: the employee may still be able to explain. |
| Taxi between 00:00 and 05:00 | Manual review, even with a business purpose stated. |
| Hotel bill with dinner and parking | Each limit applies to its own items: the room to the nightly limit, dinner to the meal limit. |
| Only part of a document is alcohol or personal | Manual review, to decide what part can be paid. |
| Meal over 30 EUR and no client named | Rejected. |
| Room rental in a hotel | `services`: the category follows what was bought, not who sold it. |

## What I would improve with more time

- OCR or sending the PDF itself to the model, for scanned receipts. Now they go to manual review.
- Currency conversion. Now documents not in EUR go to manual review.
- Duplicate detection against claims from earlier periods, not only within one file.
- A simple screen where a reviewer resolves the manual review cases, with those decisions feeding the test set below.

## Protecting against regressions

`tests/expected.csv` holds a hand-labelled category, amount and decision for all 40 claims. After a change to the prompt or the model:

1. `python -m pytest` checks the policy rules and error handling without calling the AI.
2. `python main.py --no-cache`, then `python check_results.py`, lists every difference from the labels.

With more time I would run this in CI on every change to the prompt, model or policy, and:

- block the change if any claim that should be rejected or reviewed becomes approved, as that is the costliest mistake, and set a minimum accuracy for categories;
- repeat each run several times, because model answers can vary;
- pin an exact model version, because `-latest` can change without any change on our side;
- add new labelled claims that the prompt was not written against, including every mistake found in real use. The current 40 were also used during development, so they catch regressions but do not measure accuracy on new claims.
