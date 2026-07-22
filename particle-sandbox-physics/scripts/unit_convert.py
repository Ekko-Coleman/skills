#!/usr/bin/env python3
"""Unit conversions and Lennard-Jones reduced <-> SI helpers (references/units.md).

Pure standard library. Catches the most common silent bug in a physics engine: mixing
unit systems. Import the functions or run the CLI for a conversion demo.

    python3 scripts/unit_convert.py            # demo conversions + LJ argon reduced units
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

_C = json.loads((Path(__file__).resolve().parent.parent / "data" / "constants.json").read_text())["constants"]
K_B = _C["boltzmann"]["value"]
U_AMU = _C["atomic_mass_unit"]["value"]
EV = _C["electron_volt"]["value"]

# Scalar factors to SI base units.
ANGSTROM = 1e-10       # m
FEMTOSECOND = 1e-15    # s
BAR = 1e5              # Pa
ATM = 101325.0         # Pa
KCAL_PER_MOL = 4184.0  # J/mol


def angstrom_to_m(x: float) -> float: return x * ANGSTROM
def m_to_angstrom(x: float) -> float: return x / ANGSTROM
def amu_to_kg(x: float) -> float: return x * U_AMU
def kg_to_amu(x: float) -> float: return x / U_AMU
def ev_to_joule(x: float) -> float: return x * EV
def joule_to_ev(x: float) -> float: return x / EV
def energy_to_temperature(e_joule: float) -> float: return e_joule / K_B  # E = k_B*T
def temperature_to_energy(t_kelvin: float) -> float: return K_B * t_kelvin


def lj_time_unit(eps_joule: float, sigma_m: float, mass_kg: float) -> float:
    """tau = sigma*sqrt(m/eps) in seconds."""
    return sigma_m * math.sqrt(mass_kg / eps_joule)


def lj_reduced_temperature(t_kelvin: float, eps_over_kB_kelvin: float) -> float:
    """T* = k_B*T/eps = T / (eps/k_B)."""
    return t_kelvin / eps_over_kB_kelvin


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()

    print("General conversions:")
    print(f"  3.405 A          = {angstrom_to_m(3.405):.4e} m")
    print(f"  39.948 amu       = {amu_to_kg(39.948):.4e} kg")
    print(f"  0.01032 eV       = {ev_to_joule(0.01032):.4e} J")
    print(f"  k_B*T at 300 K   = {temperature_to_energy(300):.4e} J = {joule_to_ev(temperature_to_energy(300)):.6f} eV")

    print("\nLennard-Jones argon reduced units:")
    eps_over_kB = 119.8  # K
    eps_J = temperature_to_energy(eps_over_kB)
    sigma = angstrom_to_m(3.405)
    mass = amu_to_kg(39.948)
    tau = lj_time_unit(eps_J, sigma, mass)
    print(f"  eps = 119.8*k_B  = {eps_J:.4e} J")
    print(f"  tau              = {tau:.4e} s = {tau / 1e-12:.3f} ps   (expect ~2.16 ps)")
    print(f"  dt = 0.002*tau   = {0.002 * tau / 1e-15:.3f} fs        (expect ~4 fs)")
    print(f"  T* at 84 K       = {lj_reduced_temperature(84, eps_over_kB):.3f}    (expect ~0.70, melting)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
