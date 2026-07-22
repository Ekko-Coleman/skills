#!/usr/bin/env python3
"""Lennard-Jones 12-6 potential and force, with cutoff shifting and reduced units.

Pure standard library. Import the functions, or run as a CLI to print a V(r)/F(r)
table and verify the minimum sits at r = 2^(1/6)*sigma with depth -eps.

    python3 scripts/lj_force.py                # argon, SI-ish (eps in eV, sigma in Å)
    python3 scripts/lj_force.py --reduced      # reduced units (eps=sigma=1)
"""
from __future__ import annotations

import argparse
import math

# Canonical rare-gas LJ parameters: eps in eV, sigma in Angstrom, mass in amu.
RARE_GAS = {
    "Ne": {"eps_eV": 0.00332, "sigma_A": 2.786, "m_amu": 20.180, "eps_over_kB_K": 38.5},
    "Ar": {"eps_eV": 0.01032, "sigma_A": 3.405, "m_amu": 39.948, "eps_over_kB_K": 119.8},
    "Kr": {"eps_eV": 0.01378, "sigma_A": 3.639, "m_amu": 83.798, "eps_over_kB_K": 159.9},
    "Xe": {"eps_eV": 0.01904, "sigma_A": 3.962, "m_amu": 131.293, "eps_over_kB_K": 220.9},
}


def lj_potential(r: float, eps: float = 1.0, sigma: float = 1.0) -> float:
    """LJ 12-6 potential energy. Minimum -eps at r = 2^(1/6)*sigma."""
    sr6 = (sigma / r) ** 6
    return 4.0 * eps * (sr6 * sr6 - sr6)


def lj_force(r: float, eps: float = 1.0, sigma: float = 1.0) -> float:
    """Magnitude of the radial LJ force, F = -dV/dr. Positive = repulsive."""
    sr6 = (sigma / r) ** 6
    return 24.0 * eps / r * (2.0 * sr6 * sr6 - sr6)


def lj_potential_shifted(r: float, eps: float = 1.0, sigma: float = 1.0,
                         rc: float | None = None) -> float:
    """Cutoff-shifted potential: V(r) - V(rc) for r < rc, else 0. Default rc = 2.5*sigma."""
    if rc is None:
        rc = 2.5 * sigma
    if r >= rc:
        return 0.0
    return lj_potential(r, eps, sigma) - lj_potential(rc, eps, sigma)


def r_min(sigma: float = 1.0) -> float:
    return 2.0 ** (1.0 / 6.0) * sigma


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gas", default="Ar", choices=sorted(RARE_GAS))
    ap.add_argument("--reduced", action="store_true", help="use reduced units (eps=sigma=1)")
    args = ap.parse_args()

    if args.reduced:
        eps, sigma, label = 1.0, 1.0, "reduced (eps=sigma=1)"
    else:
        g = RARE_GAS[args.gas]
        eps, sigma, label = g["eps_eV"], g["sigma_A"], f"{args.gas} (eps in eV, sigma in A)"

    rm = r_min(sigma)
    print(f"# Lennard-Jones {label}")
    print(f"# minimum at r = 2^(1/6)*sigma = {rm:.6g}, V(r_min) = {lj_potential(rm, eps, sigma):.6g} (expect -eps = {-eps:.6g})")
    print(f"# {'r':>10} {'V(r)':>14} {'V_shifted':>14} {'F(r)':>14}")
    r = 0.9 * sigma
    while r <= 2.6 * sigma:
        print(f"  {r:>10.4f} {lj_potential(r, eps, sigma):>14.6g} "
              f"{lj_potential_shifted(r, eps, sigma):>14.6g} {lj_force(r, eps, sigma):>14.6g}")
        r += 0.1 * sigma

    assert abs(lj_potential(rm, eps, sigma) + eps) < 1e-9 * max(eps, 1.0), "minimum depth check failed"
    print("# OK: minimum depth matches -eps")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
