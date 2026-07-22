#!/usr/bin/env python3
"""Conservation-law checks for the canonical collision test cases.

Pure standard library. Verifies momentum/energy conservation for 1D elastic and
inelastic collisions against the closed-form results in references/test_cases.md.

    python3 scripts/check_conservation.py            # run the built-in test cases
    python3 scripts/check_conservation.py --self-test # same, with pass/fail summary + exit code
"""
from __future__ import annotations

import argparse

TOL = 1e-12


def elastic_1d(m1: float, v1: float, m2: float, v2: float) -> tuple[float, float]:
    """Closed-form 1D elastic collision final velocities."""
    v1p = ((m1 - m2) * v1 + 2 * m2 * v2) / (m1 + m2)
    v2p = ((m2 - m1) * v2 + 2 * m1 * v1) / (m1 + m2)
    return v1p, v2p


def restitution_1d(m1: float, v1: float, m2: float, v2: float, e: float) -> tuple[float, float]:
    """1D collision with coefficient of restitution e (e=1 elastic, e=0 perfectly inelastic).

    Solves momentum conservation + (v2'-v1') = -e*(v2-v1).
    """
    total_p = m1 * v1 + m2 * v2
    v_rel = v2 - v1
    # v1' = (total_p - m2*e*v_rel... ) derived from the two linear equations:
    v1p = (total_p - m2 * e * (-v_rel)) / (m1 + m2)  # note v2-v1 relative
    # cleaner: use the standard result
    v1p = (m1 * v1 + m2 * v2 + m2 * e * (v2 - v1)) / (m1 + m2)
    v2p = (m1 * v1 + m2 * v2 + m1 * e * (v1 - v2)) / (m1 + m2)
    return v1p, v2p


def momentum(m1, v1, m2, v2):
    return m1 * v1 + m2 * v2


def kinetic(m1, v1, m2, v2):
    return 0.5 * m1 * v1 ** 2 + 0.5 * m2 * v2 ** 2


def _check(name: str, ok: bool, detail: str, results: list) -> None:
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def run(results: list) -> None:
    # Case 2: elastic, equal masses exchange velocities.
    v1p, v2p = elastic_1d(1.0, 3.0, 1.0, -1.0)
    _check("elastic equal-mass exchange", abs(v1p - (-1.0)) < TOL and abs(v2p - 3.0) < TOL,
           f"v1'={v1p}, v2'={v2p} (expect -1, 3)", results)

    # Case 2: elastic conserves p and KE.
    m1, u1, m2, u2 = 2.0, 5.0, 3.0, -2.0
    v1p, v2p = elastic_1d(m1, u1, m2, u2)
    _check("elastic momentum", abs(momentum(m1, u1, m2, u2) - momentum(m1, v1p, m2, v2p)) < TOL,
           f"p={momentum(m1, u1, m2, u2)} -> {momentum(m1, v1p, m2, v2p)}", results)
    _check("elastic kinetic energy", abs(kinetic(m1, u1, m2, u2) - kinetic(m1, v1p, m2, v2p)) < TOL,
           f"KE={kinetic(m1, u1, m2, u2)} -> {kinetic(m1, v1p, m2, v2p)}", results)

    # Case 3: inelastic conserves momentum; KE drops by 0.5*mu*(1-e^2)*v_rel^2.
    e = 0.6
    v1p, v2p = restitution_1d(m1, u1, m2, u2, e)
    _check("inelastic momentum", abs(momentum(m1, u1, m2, u2) - momentum(m1, v1p, m2, v2p)) < TOL,
           f"p={momentum(m1, u1, m2, u2)} -> {momentum(m1, v1p, m2, v2p)}", results)
    mu = m1 * m2 / (m1 + m2)
    v_rel = u2 - u1
    expected_loss = 0.5 * mu * (1 - e ** 2) * v_rel ** 2
    actual_loss = kinetic(m1, u1, m2, u2) - kinetic(m1, v1p, m2, v2p)
    _check("inelastic KE loss", abs(actual_loss - expected_loss) < 1e-9,
           f"loss={actual_loss:.6g} (expect {expected_loss:.6g})", results)

    # Case 3: perfectly inelastic (e=0) -> common center-of-mass velocity.
    v1p, v2p = restitution_1d(m1, u1, m2, u2, 0.0)
    v_cm = momentum(m1, u1, m2, u2) / (m1 + m2)
    _check("perfectly inelastic common velocity", abs(v1p - v_cm) < TOL and abs(v2p - v_cm) < TOL,
           f"v1'={v1p:.6g}, v2'={v2p:.6g}, v_cm={v_cm:.6g}", results)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true", help="exit nonzero if any check fails")
    args = ap.parse_args()

    print("Conservation-law checks (references/test_cases.md, cases 2-3):")
    results: list = []
    run(results)
    passed, total = sum(results), len(results)
    print(f"\n{passed}/{total} checks passed.")
    if args.self_test:
        return 0 if passed == total else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
