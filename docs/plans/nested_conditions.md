# Plan: Nested Conditions

> Status: not started · #5 in [`whats_left.md`](../whats_left.md) · Checked against the code 2026-12-30

## Problem

`if_condition` holds one flat list of rules joined by `ANY` or `ALL`. "A AND (B OR C)" cannot be
expressed. The only operators are `equals`, `contains`, `exists`, `greater_than` and `less_than`.

## Backend

**1. Schema** (`workflow/schemas/condition_nodes.py`): add `starts_with`, `ends_with` and `regex`, and
let a group contain rules or other groups.

```python
class ConditionRule(BaseModel):
    variable: str
    operator: ConditionOperators
    value: Any = None  # not needed for `exists`


class ConditionGroup(BaseModel):
    match_type: Literal["ANY", "ALL"] = "ALL"
    rules: List[Union[ConditionRule, "ConditionGroup"]] = Field(
        ..., json_schema_extra={"widget": "rule_builder"}
    )


class IfConditionConfig(ConditionGroup):
    """The root group. A flat rule list saved today is still valid."""
```

A rule has `operator` and a group has `rules`, so Pydantic can tell them apart. If it picks the wrong
one, add a `kind` tag that defaults for old data.

**2. Evaluator** (`utils/evaluate_condition.py`): move the current loop body into `_eval_rule` and
recurse over groups.

```python
def _eval_group(group: ConditionGroup, ctx: Dict[str, Any]) -> bool:
    results = [
        _eval_group(child, ctx)
        if isinstance(child, ConditionGroup)
        else _eval_rule(child, ctx)
        for child in group.rules
    ]
    return any(results) if group.match_type == "ANY" else all(results)
```

- Keep the existing behavior of `equals` (email parsing), the numeric operators and `exists`.
- An invalid regex should make the rule false, not crash the run.
- A user's regex can be slow enough to hang the worker. Limit the pattern length or use an engine
  with a timeout.

## Frontend

The `rule_builder` widget needs an "add group" button and indented groups. This is most of the work.

## Tests

- `A AND (B OR C)` in every combination
- Each new operator, including an invalid regex
- An old flat payload still loads and gives the same result

## Not included

More than two outputs from one condition. Routing stays `true_path` and `false_path`.
