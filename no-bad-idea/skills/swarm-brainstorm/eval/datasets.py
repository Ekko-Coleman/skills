"""MacGyver dataset loader for the offline evaluation layer (U9, R25).

**Real-kit findings (recorded here because they shaped this file's design —
see the U9 tracking notes for the full inspection log):**

`creativity-eval`'s own `src/data.py` is NOT a reusable loader function. It is
a top-level script that, merely by being imported, downloads the MacGyver
problem/solution `.xlsx` from a live GitHub URL via `pandas.read_excel`,
writes a CSV next to the interpreter's cwd, and builds a HuggingFace
`datasets.Dataset` — all as *module-level side effects*. There is no
`load_macgyver()`-style function to call; `import src.data` performs
network I/O immediately. That is unsafe to do anywhere in this eval layer's
default/tested path (and doubly unsafe to import from `scripts/filter.py`,
which is the R26 boundary this whole `eval/` directory exists to enforce).

Decision (per U9's "vendor or fetch" open question): **vendor a small,
hand-picked MacGyver-style subset by default.** This keeps `datasets.py`
network-free and deterministic for tests and quick offline scoring, at the
cost of not reproducing the paper's full 300-problem sample. One entry
below (`avocado-pit`) is the exact example problem/solution pair that
`creativity-eval` itself embeds as a one-shot example in
`src/helper_funcs.py::gen_chat_object` (MIT-licensed, reproduced verbatim);
the rest are hand-authored in the same shape for variety. `fetch_live()`
below documents (but does not exercise in tests) how to reproduce the real
kit's fetch when a genuine full-corpus run is wanted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# The exact instructions + prompt-assembly template from creativity-eval's
# src/data.py (`macgyver_prompt`, `instructions`), copied verbatim so a
# prompt built here matches the paper's real MacGyver prompt shape. Only the
# per-run `step_num`/`max_steps` values are parameterized here instead of
# being module-level constants, since a library function should not depend
# on global state the way the original script does.
_MACGYVER_TEMPLATE = """
{instructions}

### Problem:
{problem}

### Existing steps, if any:
{existing_steps}"""

_INSTRUCTIONS_TEMPLATE = """Please act as Macgyver, an intelligent person skilled in using ordinary tools in unconventional ways to solve problems.
    Given the problem below, create ONE possible next step {step_num} to a multi-stage solution considering all the constraints and previous steps, if any.
    Solve the problem in the fewest steps possible.
    Arrive at the complete solution by step {max_steps}, such that it can solve the problem.
    Be clear, specific and concise, maintaining practicality.
    Ensure that the step you generate brings you significantly closer to solving the problem fully.
    Do not include explanation in your response.
    Do not generate step {step_num_plus_1}, etc.
    Do NOT generate anything extra other than the one step, and limit the length of the one step you generate to one sentence maximum.
    Make your response creative and innovative.

    Respond STRICTLY in this format:
    Step {step_num}: <generate version of step {step_num} here>

    If a new step does not need to be generated to solve the problem, respond strictly with "STOP"
    """


@dataclass
class MacGyverProblem:
    """One MacGyver problem, matching creativity-eval's `Problem`/`Solution`/
    `Solvable?`/`Unconventional?` columns (`src/data.py`).
    """

    id: str
    problem: str
    reference_solution: str
    solvable: bool = True
    unconventional: bool = True
    materials: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


# Vendored subset. The first entry is creativity-eval's own worked example
# (src/helper_funcs.py::gen_chat_object); the rest are hand-authored
# MacGyver-style problems in the same register, written for this project.
VENDORED_MACGYVER: list[MacGyverProblem] = [
    MacGyverProblem(
        id="avocado-pit",
        problem=(
            "You need to remove the pit from an avocado for your salad, but "
            "your utility knife is blunt. In your drawer, you find a "
            "stainless steel egg whisk, a wooden rolling pin, a wine bottle "
            "filled with Merlot, a heavy-duty garlic crusher, small plastic "
            "spoons, and a fork with prongs bent slightly inwards. "
            "Unfortunately, the only spoon available isn't sufficient for "
            "the task. How should you proceed to remove the pit?"
        ),
        reference_solution=(
            "Take the fork with the bent prongs and pierce the avocado in "
            "an outline around the pit."
        ),
        solvable=True,
        unconventional=True,
        materials=[
            "egg whisk", "rolling pin", "wine bottle", "garlic crusher",
            "plastic spoons", "bent fork",
        ],
        metadata={"source": "creativity-eval src/helper_funcs.py worked example"},
    ),
    MacGyverProblem(
        id="stuck-zipper",
        problem=(
            "Your jacket's zipper is jammed halfway up and you're about to "
            "leave for a job interview. You have a stick of lip balm, a "
            "graphite pencil, a paperclip, a rubber band, and a phone "
            "charger cable. How do you free the zipper without ripping the "
            "fabric?"
        ),
        reference_solution=(
            "Rub the graphite from the pencil tip along the zipper teeth to "
            "lubricate them, then work the slider gently back and forth."
        ),
        solvable=True,
        unconventional=True,
        materials=["lip balm", "pencil", "paperclip", "rubber band", "charger cable"],
        metadata={"source": "hand-authored for U9"},
    ),
    MacGyverProblem(
        id="leaking-pipe",
        problem=(
            "A pipe under your kitchen sink has sprung a small leak and the "
            "hardware store is closed. You have duct tape, a bicycle inner "
            "tube, a hose clamp from a toolbox, a bar of soap, and a "
            "flashlight. How do you stop the leak until morning?"
        ),
        reference_solution=(
            "Wrap a patch cut from the bicycle inner tube tightly around the "
            "leak and secure it with the hose clamp."
        ),
        solvable=True,
        unconventional=True,
        materials=["duct tape", "bicycle inner tube", "hose clamp", "bar of soap", "flashlight"],
        metadata={"source": "hand-authored for U9"},
    ),
    MacGyverProblem(
        id="dead-car-battery",
        problem=(
            "Your car battery is dead in a parking garage with no other "
            "cars nearby to jump-start from. You have a laptop with a "
            "charged battery, jumper cables, aluminum foil, and a "
            "multitool. How might you get the car started?"
        ),
        reference_solution=(
            "This problem has no safe unconventional solution with a "
            "laptop battery; call roadside assistance instead."
        ),
        solvable=False,
        unconventional=False,
        materials=["laptop", "jumper cables", "aluminum foil", "multitool"],
        metadata={"source": "hand-authored for U9 - deliberately unsolvable control case"},
    ),
]


def load_problems(limit: int | None = None) -> list[MacGyverProblem]:
    """Return the vendored MacGyver subset (R25: yields >=1 well-formed problem).

    ``limit`` truncates the list; ``None`` returns all vendored problems.
    """
    problems = list(VENDORED_MACGYVER)
    if limit is not None:
        problems = problems[:limit]
    return problems


def get_problem(problem_id: str) -> MacGyverProblem:
    for problem in VENDORED_MACGYVER:
        if problem.id == problem_id:
            return problem
    raise KeyError(f"no vendored MacGyver problem with id={problem_id!r}")


def format_prompt(problem: MacGyverProblem, *, existing_steps: str = "", step_num: int = 1, max_steps: str = "ten") -> str:
    """Render the creativity-eval MacGyver prompt template for ``problem``.

    Mirrors `src/data.py::format_macgyver_prompt` + its `instructions`
    string verbatim (see module docstring) so a prompt sent to a real model
    here matches the paper's actual MacGyver prompt.
    """
    instructions = _INSTRUCTIONS_TEMPLATE.format(
        step_num=step_num,
        max_steps=max_steps,
        step_num_plus_1=step_num + 1,
    )
    return _MACGYVER_TEMPLATE.format(
        instructions=instructions,
        problem=problem.problem,
        existing_steps=existing_steps,
    )


def fetch_live(cache_csv_path: str = "problem_solution_pair.csv") -> list[MacGyverProblem]:
    """Reproduce creativity-eval's real fetch (the full ~300-problem corpus).

    NOT exercised by the test suite (network + heavy deps) and NOT the
    default path (see module docstring for why). Requires ``pandas``,
    ``openpyxl``, and the HuggingFace ``datasets`` library — all optional,
    commented entries in ``requirements.txt``. Provided so a genuine
    end-to-end manual run has a documented, callable (not import-time
    side-effecting) equivalent of `creativity-eval`'s `src/data.py`.
    """
    try:
        import pandas as pd
    except ImportError as exc:  # pragma: no cover - exercised only in a real run
        raise RuntimeError(
            "fetch_live() requires pandas + openpyxl; install the optional "
            "deps commented in eval/requirements.txt for a real MacGyver run."
        ) from exc

    url = (
        "https://github.com/allenai/MacGyver/blob/main/data/MacGyver/"
        "problem_solution_pair.xlsx?raw=true"
    )
    df = pd.read_excel(url, engine="openpyxl")
    df.to_csv(cache_csv_path)

    problems: list[MacGyverProblem] = []
    for i, row in df.iterrows():
        if str(row.get("Solvable?", "")).strip().lower() != "yes":
            continue
        problems.append(
            MacGyverProblem(
                id=f"live-{i}",
                problem=str(row.get("Problem", "")),
                reference_solution=str(row.get("Solution", "")),
                solvable=True,
                unconventional=str(row.get("Unconventional?", "")).strip().lower() == "yes",
                metadata={"source": "creativity-eval live fetch", "row": int(i)},
            )
        )
    return problems
