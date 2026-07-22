#!/usr/bin/env python3
"""Regenerate data/constants.json with CODATA fundamental-constant values.

Licensing posture (see LICENSES.md): constant *values* are facts and are freely
reproduced by open packages. When scipy is installed we re-package its
`scipy.constants` values (itself sourced from CODATA); otherwise we keep the
hand-curated CODATA 2022 table already committed in data/constants.json. We never
scrape or embed a NIST Standard Reference Data compilation.

Usage:
    python3 scripts/gen_constants.py            # print what would change
    python3 scripts/gen_constants.py --write     # rewrite data/constants.json from scipy
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "constants.json"

# scipy.constants.physical_constants key -> (our key, symbol) for the values we track.
SCIPY_MAP = {
    "speed of light in vacuum": ("speed_of_light", "c"),
    "Planck constant": ("planck", "h"),
    "reduced Planck constant": ("reduced_planck", "hbar"),
    "elementary charge": ("elementary_charge", "e"),
    "Boltzmann constant": ("boltzmann", "k_B"),
    "Avogadro constant": ("avogadro", "N_A"),
    "molar gas constant": ("gas_constant", "R"),
    "electron mass": ("electron_mass", "m_e"),
    "proton mass": ("proton_mass", "m_p"),
    "neutron mass": ("neutron_mass", "m_n"),
    "atomic mass constant": ("atomic_mass_unit", "u"),
    "vacuum electric permittivity": ("vacuum_permittivity", "epsilon_0"),
    "vacuum mag. permeability": ("vacuum_permeability", "mu_0"),
    "Newtonian constant of gravitation": ("gravitational_constant", "G"),
    "fine-structure constant": ("fine_structure", "alpha"),
    "Bohr radius": ("bohr_radius", "a_0"),
    "Rydberg constant": ("rydberg", "R_inf"),
    "Stefan-Boltzmann constant": ("stefan_boltzmann", "sigma"),
    "standard acceleration of gravity": ("standard_gravity", "g_0"),
    "electron volt": ("electron_volt", "eV"),
    "Hartree energy": ("hartree_energy", "E_h"),
}


def from_scipy() -> dict | None:
    try:
        from scipy import constants as sc
    except ImportError:
        return None
    out = {}
    pc = sc.physical_constants
    for sci_key, (our_key, symbol) in SCIPY_MAP.items():
        if sci_key in pc:
            value, unit, uncert = pc[sci_key]
            out[our_key] = {
                "value": value,
                "unit": unit or "dimensionless",
                "exact": uncert == 0.0,
                "symbol": symbol,
            }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="rewrite data/constants.json from scipy")
    args = ap.parse_args()

    current = json.loads(DATA.read_text())
    scipy_vals = from_scipy()

    if scipy_vals is None:
        print("scipy not installed -> keeping hand-curated CODATA 2022 table in", DATA)
        print(f"  {len(current['constants'])} constants present. Install scipy to re-derive.")
        return 0

    if args.write:
        current["constants"].update(scipy_vals)
        current["_meta"]["note"] = "Regenerated from scipy.constants (CODATA). See LICENSES.md."
        DATA.write_text(json.dumps(current, indent=2) + "\n")
        print(f"Wrote {len(scipy_vals)} constants from scipy.constants -> {DATA}")
        return 0

    print("scipy available. Diff vs committed values (run with --write to apply):")
    for key, entry in scipy_vals.items():
        old = current["constants"].get(key, {}).get("value")
        if old != entry["value"]:
            print(f"  {key}: {old} -> {entry['value']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
