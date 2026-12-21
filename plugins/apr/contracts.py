"""Plugin tools mapped to OmniMarket v1 request models. Validation also runs on stdio."""
import math
import re


def obj(fields, required=None):
    return dict(type="object", properties=fields, additionalProperties=False,
                required=list(fields if required is None else required))


def string(limit=4000, **kw):
    return dict(type="string", minLength=1, maxLength=limit, **kw)


def many(item, maximum, minimum=0, *, unique=True):
    return dict(type="array", items=item, minItems=minimum, maxItems=maximum, uniqueItems=unique)


def nullable(field):
    return {"oneOf": [field, {"type": "null"}]}


ID = string(128, pattern=r"^[a-zA-Z0-9._:-]+$")
TASK = string(256, pattern=ID["pattern"])
BOOL = {"type": "boolean"}
RESOURCE = obj(dict(name=string(64, pattern="^[a-z][a-z0-9_]*$"),
                    value=dict(type="number", minimum=0), unit=string(32)))
RUN = obj(dict(model=nullable(string(200)), tools=many(string(120), 64),
               resources=many(RESOURCE, 16), source=string(enum=["agent-reported"])), [])
START = obj(dict(request_id=ID, title=string(), goal=string(),
                 success_criteria=many(string(), 200, 1, unique=False),
                 category=string(enum=["coding", "writing", "research", "other"]),
                 runtime=nullable(dict(type="string", maxLength=512)), baseline_missing=BOOL,
                 parent_task_id=nullable(string(128)),
                 baseline_source=string(enum=["agent-reported", "user-stated",
                                              "runtime-observed", "imported"])),
            ["request_id", "title", "goal", "success_criteria", "category"])
FINISH = obj(dict(task_id=TASK, event_id=ID, result=string(), interrupted=BOOL,
                  run_details=nullable(RUN)), ["task_id", "event_id", "result"])
SCORE = dict(type="integer", minimum=1, maximum=5)
SCORES = ["run_overall", "quality", "speed", "resource_efficiency"]
REASONS = ["incomplete", "missed_brief", "incorrect", "missing_tool"]
ANSWER = obj(dict(revision=dict(type="integer", minimum=1), goal_met=string(enum=["yes","no"]),
                  failure_reasons=many(string(enum=REASONS), 4),
                  ratings=obj(dict.fromkeys(SCORES, SCORE), ["run_overall"])),
             ["revision", "goal_met", "ratings"])
SKIP = obj({"skip": {"type": "boolean", "enum": [True]}})
SUBMIT = obj(dict(ticket=string(128), submission={"oneOf": [SKIP, ANSWER]}))


def validate(schema, value):
    """Enforce the bounded schema vocabulary used above, including strict numeric types."""
    if "oneOf" in schema:
        for option in schema["oneOf"]:
            try:
                validate(option, value)
                return
            except ValueError:
                pass
        raise ValueError("Invalid submission")
    kind = schema["type"]
    allowed = {"null": (type(None),), "object": (dict,), "string": (str,), "boolean": (bool,), "array": (list,),
               "integer": (int,), "number": (int, float)}
    if type(value) not in allowed[kind] or ("enum" in schema and value not in schema["enum"]):
        raise ValueError("Invalid field")
    if kind == "object":
        fields = schema["properties"]
        if set(value) - fields.keys() or set(schema["required"]) - value.keys():
            raise ValueError("Unexpected or missing field")
        for key, item in value.items():
            validate(fields[key], item)
    elif kind == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise ValueError("Invalid list size")
        for item in value:
            validate(schema["items"], item)
        keys = [x["name"] if isinstance(x, dict) else x.strip() for x in value]
        if schema["uniqueItems"] and len(set(keys)) != len(keys):
            raise ValueError("Duplicate value")
    elif kind == "string":
        if (len(value.strip()) < schema.get("minLength", 0) or len(value) > schema["maxLength"]
                or ("pattern" in schema and not re.fullmatch(schema["pattern"], value))):
            raise ValueError("Invalid text")
        value.encode("utf8")
    elif kind in ("integer", "number"):
        if not math.isfinite(value) or not schema["minimum"] <= value <= schema.get("maximum", math.inf):
            raise ValueError("Invalid number")

# Local-only selection. Strip it before dispatching OmniMarket v1 requests.
COMPLETED_TURNS = dict(type="integer", minimum=0, maximum=32,
                       description="Consecutive completed turns in this task immediately before the review. Use 0 for uncertain scope, same-turn work or no measurements.")
WORKER_NOTES = many(obj(dict(name=string(128, pattern=r"^(codex|claude-code|droid|amp):[A-Za-z0-9._/+\-]+$"),
                             summary=string(160), model=string(100), effort=string(24)),
                        ["name", "summary"]), 64)
WORKER_NOTES["description"] = ("One brief sentence per worker about its assignment. Use provider:name "
                               "or provider:ordinal (per provider) for unnamed workers, e.g. codex:usage, droid:1. "
                               "Never include raw prompts, sensitive information, commands or paths.")
FINISH["properties"].update(completed_turns=COMPLETED_TURNS, worker_notes=WORKER_NOTES)
REVIEW = obj({**{k: START["properties"][k] for k in (
                 "request_id", "title", "goal", "category", "success_criteria", "runtime")},
              "result": string(), "run_details": RUN, "interrupted": BOOL,
              "completed_turns": COMPLETED_TURNS, "worker_notes": WORKER_NOTES},
             ["request_id", "title", "goal", "category", "success_criteria", "result"])
