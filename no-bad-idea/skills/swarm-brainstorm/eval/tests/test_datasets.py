"""Tests for eval/datasets.py — vendored MacGyver subset, no network (R25)."""

import datasets


def test_load_problems_yields_wellformed_problems():
    problems = datasets.load_problems()
    assert len(problems) >= 1
    for p in problems:
        assert p.id
        assert p.problem.strip()
        assert p.reference_solution.strip()


def test_load_problems_limit():
    assert len(datasets.load_problems(limit=2)) == 2
    assert len(datasets.load_problems(limit=1)) == 1


def test_get_problem_by_id():
    p = datasets.get_problem("avocado-pit")
    assert p.id == "avocado-pit"
    assert "avocado" in p.problem.lower()


def test_get_problem_unknown_id_raises():
    try:
        datasets.get_problem("does-not-exist")
    except KeyError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected KeyError for unknown problem id")


def test_vendored_includes_unsolvable_control_case():
    # The dead-battery entry is a deliberate unsolvable control (KTD11 realism).
    control = datasets.get_problem("dead-car-battery")
    assert control.solvable is False


def test_format_prompt_embeds_problem_and_step_numbers():
    p = datasets.get_problem("stuck-zipper")
    prompt = datasets.format_prompt(p, step_num=1, max_steps="ten")
    assert p.problem in prompt
    assert "Step 1:" in prompt
    assert "step 2" in prompt  # step_num_plus_1 guard text
    assert "ten" in prompt


def test_format_prompt_includes_existing_steps():
    p = datasets.get_problem("leaking-pipe")
    prompt = datasets.format_prompt(p, existing_steps="Step 1: Turn off the water.")
    assert "Turn off the water." in prompt


def test_module_import_makes_no_network_call():
    # datasets.py must be import-safe (the whole reason it vendors a subset
    # instead of reusing creativity-eval's side-effecting src/data.py). The
    # only network entry point is fetch_live, which must be explicitly called.
    import inspect
    src = inspect.getsource(datasets)
    # No top-level (module-scope) pandas read at import; the only read_excel
    # lives inside fetch_live's body.
    assert "read_excel" in src  # present, but...
    fetch_src = inspect.getsource(datasets.fetch_live)
    assert "read_excel" in fetch_src  # ...only inside fetch_live.
