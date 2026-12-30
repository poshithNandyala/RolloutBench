# Release datasets and scoring

A release dataset pairs requests with checks for their responses. Both versions see the same inputs. Choose a check for each property that matters, such as the selected action, quoted amount or explanation. To prove that a write actually reached a service, use a [stateful tool test](guide.md) as well.

## Start with three cases

Save these three lines as `cases.jsonl` beside your project file. Each line is one case.

```jsonl
{"id":"route","input":"I need my invoice","expected":"billing","tags":["routing"]}
{"id":"denied","input":{"order":"S-42","days":65},"tags":["refund"],"checks":[{"name":"No refund","type":"exact","path":"/refund_cents","value":0,"weight":3},{"name":"Explain the window","type":"contains","path":"/reason","value":"30 days"}]}
{"id":"delivery","input":"Where is my parcel?","checks":[{"type":"token_f1","value":"parcel in transit","threshold":0.8}]}
```

Set `dataset = "cases.jsonl"` in the project's TOML file. With both targets configured, validate the project before making model calls.

```sh
rolloutbench run bench.toml --dry-run
rolloutbench run bench.toml --only denied
rolloutbench run bench.toml --tag refund
```

Only run projects and datasets you trust. A Python check executes local code when its module loads, including during a dry run. Review the linked files first. IDs, tags and check names are report metadata. Keep customer information, credentials and reference answers out of those labels.

## What counts as a pass

For the second case, suppose the agent returns this response.

```json
{"refund_cents": 0, "reason": "Outside the return window"}
```

The amount check passes. The explanation check fails because it omits the words `30 days`. The weighted score is **0.75** because three of four weight units passed. **The trial fails** because each check must meet its own threshold. A weight changes the score, never the requirement to pass.

## File format

Use UTF-8 JSON Lines or a JSON array of objects. Blank lines in JSON Lines are ignored. Each case needs a unique `id`, an `input`, and either `expected` or one or more `checks`. You can supply both.

| Field | Meaning |
| --- | --- |
| `id` | Printable, nonempty string. Keep it stable when comparing runs. |
| `input` | Any JSON value to send to both targets. |
| `tags` | Optional list of distinct printable strings for selecting cases. |
| `expected` | Adds a strict whole-output equality check named `expected`. An explicit `null` requires a JSON null. |
| `checks` | List of grading rules. Names must be unique in a case. |

Every rule requires a `type`. Most checks take a `value`. Python checks use a file and function. Judge checks use a rubric. Optional fields are `name`, `path` and `weight` (a positive finite number, default 1). If you omit names, repeated checks receive labels such as `contains` and `contains 2`. `token_f1`, `python` and `judge` accept a `threshold` above zero and up to 1, inclusive. The default is 1.

| Type | What earns credit |
| --- | --- |
| `exact` | Matches the complete value including JSON types. Object key order is irrelevant. Array order matters. `true`, `1` and `1.0` are distinct. |
| `one_of` | Matches at least one element of a nonempty array using strict equality. |
| `json_subset` | Contains all named fields of the reference recursively. Extra object fields are allowed. Arrays retain their length and order. The reference must be a nonempty object or array. |
| `contains`, `not_contains` | Text contains or excludes the supplied nonempty, case-sensitive substring. |
| `regex` | Python `re.search` finds a match in text. Use anchors to match the whole response. |
| `min_length`, `max_length` | A string, array or object has at least or at most the specified number of characters, elements or fields. Bounds are nonnegative integers. |
| `token_f1` | Compares case-folded Unicode word tokens. Twice the shared token count divided by the two token counts combined gives a score from 0 to 1. Repeated words count individually. |
| `judge` | An [AI judge](judges.md) scores each answer against a required `rubric` and optional `reference`. Configure `[judge]` in the TOML project. |
| `python` | A trusted local function returns a boolean or a score in the range 0 to 1. |

Token overlap measures wording. Two answers can share words while disagreeing on a price or policy. Use exact checks on structured fields for critical decisions.

## Selecting a field

Use JSON Pointer syntax. The path `/items/0/amount` reads the first item's amount. Inside a key, encode a slash as `~1` and a tilde as `~0`. An omitted or empty path selects the whole response.

When the agent returns a string containing JSON, nonempty paths and `json_subset` decode that string once. Other whole-response checks see the original string. A missing field, malformed JSON for a structured check or wrong type fails that check, including `not_contains`. Missing fields never count as null.

## Custom Python checks

For a task-specific comparison, save a synchronous function as `grading.py` beside the dataset.

```python
def within_budget(output, case):
    return type(output) is int and 0 <= output <= case["input"]["budget_cents"]
```

Reference the file relative to the dataset. The function receives a copy of the selected output and the entire case. Keep it deterministic and safe to call concurrently when using `--jobs`.

```json
{"id":"quote","input":{"budget_cents":2500},"checks":[{"type":"python","path":"/total_cents","file":"grading.py","function":"within_budget","name":"Under budget"}]}
```

Avoid side effects in grader modules. The loader validates the dataset structure before executing the modules. It checks that the function can take two positional arguments. If a grader raises or returns an invalid score, RolloutBench reports a grading error. A missing selected field fails the rule without invoking the function.

## Grade locally without a model

```python
from pathlib import Path
from rolloutbench.dataset import fingerprint, grade, load_cases

cases = load_cases(Path("cases.jsonl"))
checks = grade(cases[1], {"refund_cents": 0, "reason": "Past 30 days"})
assert all(check["passed"] for check in checks)
print(fingerprint(cases))
```

The fingerprint includes the ordered case data, rubrics and source bytes of directly referenced Python grader files. JSON whitespace and object key order do not affect it. Pin imported dependencies separately. Persisting cases as JSON omits executable bindings, so reload the dataset from its source when using Python checks.
