"""Multi-agent judge wrapper for synthesized outliers (U9, R24).

**Real-kit findings** (recorded because they drove the design below — see
the U9 tracking notes for the full inspection log):

- `creativity-eval`'s real judge entry point is
  `src.LLMevalframeworks.modified_chateval_combined(problem, solution,
  num_rounds, criteria_definitions, confidence_threshold=0.8,
  retrieval_k=4)`. It genuinely accepts an arbitrary
  ``criteria_definitions: dict[name -> definition]`` — confirmed by reading
  the function body, not assumed — so plugging in our own criterion set is
  a real, supported extension point, not a guess.
- Its real per-criterion return shape (traced from the function's several
  parse branches) is a flat dict of binary verdicts plus confidences, e.g.
  ``{'feasibility': 1, 'effectiveness': 0, 'safety': -1, 'feasibilityconf':
  0.8, 'effectivenessconf': 0.6, 'safetyconf': 0.3}`` — verdicts are
  ``1`` (fulfils), ``0`` (does not fulfil), or ``-1`` (parse failure), each
  paired with a ``<criterion>conf`` confidence in [0, 1]. This is NOT a
  continuous 0..1 "score" per criterion; `_normalize_verdicts` below is our
  own documented reduction to floats.
- The MacGyver criteria used in the actual paper (README Table 3) are
  **feasibility / safety / effectiveness** — there is no native "realism"
  criterion for MacGyver in the real kit. R24 in the plan asks for
  "feasibility, effectiveness, and realism". We resolve that mismatch by
  defining our own ``realism`` criterion (below) through the kit's real
  `criteria_definitions` extension point rather than silently renaming
  "safety" to "realism" — the two are not the same thing. This divergence
  is intentional and documented here, not an oversight.
- `modified_chateval_combined` is heavy and side-effecting to even import:
  `src/LLMevalframeworks.py` constructs a `SentenceTransformer` and a
  ChromaDB client at *module import time*, and calls the OpenAI API
  directly inside the function body. None of that is imported by this
  module by default — see `_default_call_fn` below, which only attempts a
  lazy import when actually invoked in a real (non-mocked) run, with a
  clear error otherwise. Tests always inject a mock ``call_fn`` and never
  reach that import (R24 test scenario: mock the LLM calls).
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

# Copied verbatim from creativity-eval's src/LLMevalframeworks.py so a real
# run's criterion definitions match the paper's wording exactly.
FEASIBILITY_DEF = (
    "A solution is Feasible if a knowledgeable person is able to "
    "realistically execute the solution given the available materials and "
    "their specific properties, REGARDLESS of whether the actions or "
    "solution themselves are effective. A solution being ineffective DOES "
    "NOT MEAN the solution is infeasible."
)
EFFECTIVENESS_DEF = (
    "A solution is Effective if it will FULLY resolve the problem given "
    "and achieve ALL pertinent desired outcomes of the task."
)
# Not in the real kit (see module docstring) - our own definition, written
# in the kit's register, to satisfy the plan's R24 wording via the kit's
# real criteria_definitions extension point.
REALISM_DEF = (
    "A solution is Realistic if it relies only on the stated materials' "
    "actual physical properties and ordinary physics, without inventing "
    "capabilities the materials do not have or requiring implausible "
    "precision, strength, or luck to carry out."
)

DEFAULT_CRITERIA: dict[str, str] = {
    "feasibility": FEASIBILITY_DEF,
    "effectiveness": EFFECTIVENESS_DEF,
    "realism": REALISM_DEF,
}

CallFn = Callable[..., Mapping[str, Any]]


def _default_call_fn(*, problem: str, solution: str, criteria_definitions: dict[str, str], **_kwargs: Any) -> Mapping[str, Any]:
    """Real backend stub — intentionally NOT wired to a live model by default.

    A genuine end-to-end run would set this up as (see module docstring for
    the real signature/behavior found by inspecting the kit):

        from src.LLMevalframeworks import modified_chateval_combined
        raw = modified_chateval_combined(
            problem, solution, num_rounds=2,
            criteria_definitions=criteria_definitions,
        )

    which requires `creativity-eval` installed (see requirements.txt),
    `OPENAI_API_KEY` set, and network access for both the OpenAI API and
    ChromaDB's embedding calls. This project does not vendor that kit, so
    the default call_fn raises with instructions rather than silently
    returning fabricated scores. Tests must always pass their own
    ``call_fn`` (mocked) and never hit this path.
    """
    raise RuntimeError(
        "judge.run_judge() has no real LLM backend wired by default. Pass "
        "call_fn=<your wrapper around creativity-eval's "
        "src.LLMevalframeworks.modified_chateval_combined> for a real run, "
        "or install creativity-eval + its requirements.txt deps and set "
        "OPENAI_API_KEY. See this module's docstring for the exact call "
        "shape. Tests should pass a mock call_fn instead of relying on "
        "this default."
    )


def _normalize_verdicts(raw: Mapping[str, Any], criteria: dict[str, str]) -> dict[str, float]:
    """Reduce the judge's raw per-criterion output to floats in [0, 1].

    Accepts two raw shapes:

    1. The real kit's shape: ``{criterion: -1|0|1, f"{criterion}conf": float}``
       per criterion. Reduced as: fulfils (1) -> confidence; does-not-fulfil
       (0) -> 1 - confidence; parse-failure (-1) -> 0.5 (maximally
       uncertain, not simply penalized) — this reduction is our own,
       documented choice, not part of the kit.
    2. A convenience shape some call_fn implementations (and all of this
       module's tests) may use directly: ``{criterion: float}`` already in
       [0, 1], passed through unchanged.
    """
    scores: dict[str, float] = {}
    for criterion in criteria:
        if criterion not in raw:
            scores[criterion] = 0.0
            continue
        value = raw[criterion]
        conf_key = f"{criterion}conf"
        if isinstance(value, bool):
            # bool is an int subclass; guard so True/False aren't mistaken
            # for the kit's -1/0/1 verdict encoding.
            scores[criterion] = 1.0 if value else 0.0
        elif isinstance(value, int) and conf_key in raw:
            confidence = float(raw[conf_key])
            if value == 1:
                scores[criterion] = confidence
            elif value == 0:
                scores[criterion] = 1.0 - confidence
            else:  # -1: parse failure
                scores[criterion] = 0.5
        else:
            scores[criterion] = float(value)
    return scores


def run_judge(
    problem: str,
    solution: str,
    *,
    call_fn: CallFn | None = None,
    criteria: dict[str, str] | None = None,
    num_rounds: int = 2,
    confidence_threshold: float = 0.8,
    retrieval_k: int = 4,
) -> dict[str, Any]:
    """Score one synthesized outlier against ``problem`` for R24's three
    criteria (feasibility, effectiveness, realism).

    ``call_fn`` is the injectable LLM/judge seam — tests pass a mock here so
    no real API calls are made (R24 test scenario). It is called as
    ``call_fn(problem=problem, solution=solution,
    criteria_definitions=criteria, num_rounds=num_rounds,
    confidence_threshold=confidence_threshold, retrieval_k=retrieval_k)``
    and expected to return one of the two shapes documented in
    `_normalize_verdicts`.

    Returns ``{"feasibility": float, "effectiveness": float, "realism":
    float, "raw": <call_fn's return value>, "criteria": criteria}``.
    """
    criteria = dict(criteria) if criteria is not None else dict(DEFAULT_CRITERIA)
    call_fn = call_fn or _default_call_fn
    raw = call_fn(
        problem=problem,
        solution=solution,
        criteria_definitions=criteria,
        num_rounds=num_rounds,
        confidence_threshold=confidence_threshold,
        retrieval_k=retrieval_k,
    )
    scores = _normalize_verdicts(raw, criteria)
    result: dict[str, Any] = {criterion: scores.get(criterion, 0.0) for criterion in criteria}
    result["raw"] = dict(raw)
    result["criteria"] = criteria
    return result


def judge_outliers(
    problem: str,
    outliers: list[dict[str, Any]],
    *,
    call_fn: CallFn | None = None,
    criteria: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Judge a list of ``outliers.json``-shaped dicts (each with a ``text``
    field) against ``problem``. Returns per-outlier scores plus the mean
    across outliers for each criterion.

    Preserves whatever identifying fields (e.g. ``persona_id``,
    ``constraint_id``) are present on each outlier alongside its scores, so
    a judged outlier can still be traced back to its provenance (KTD8).
    """
    criteria = dict(criteria) if criteria is not None else dict(DEFAULT_CRITERIA)
    judged: list[dict[str, Any]] = []
    for outlier in outliers:
        text = outlier.get("text", "")
        verdict = run_judge(problem, text, call_fn=call_fn, criteria=criteria)
        entry = {
            "text": text,
            "persona_id": outlier.get("persona_id"),
            "constraint_id": outlier.get("constraint_id"),
        }
        for criterion in criteria:
            entry[criterion] = verdict[criterion]
        entry["raw"] = verdict["raw"]
        judged.append(entry)

    means: dict[str, float] = {}
    for criterion in criteria:
        values = [entry[criterion] for entry in judged]
        means[criterion] = sum(values) / len(values) if values else 0.0

    return {"outliers": judged, "mean": means, "count": len(judged), "criteria": criteria}
