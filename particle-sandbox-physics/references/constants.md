# Fundamental Constants — CODATA 2022

The machine-readable source of truth is `data/constants.json`. Load it in code rather
than retyping numbers (mis-typed constants are a classic silent bug). Regenerate with
`scripts/gen_constants.py`. Values are CODATA 2022 (Mohr, Newell, Taylor & Tiesinga).

**Licensing:** the constant *values* are facts and are freely usable. `data/constants.json`
is a hand-curated re-packaging; `gen_constants.py` prefers `scipy.constants` when
installed. We do **not** embed any NIST SRD compilation. See LICENSES.md.

## Quick table (SI)

| Symbol | Constant | Value | Unit | Exact? |
|---|---|---|---|---|
| c | speed of light | 299 792 458 | m/s | yes |
| h | Planck | 6.626 070 15e-34 | J*s | yes |
| hbar | reduced Planck | 1.054 571 817e-34 | J*s | no |
| e | elementary charge | 1.602 176 634e-19 | C | yes |
| k_B | Boltzmann | 1.380 649e-23 | J/K | yes |
| N_A | Avogadro | 6.022 140 76e23 | 1/mol | yes |
| R | molar gas constant | 8.314 462 618 | J/(mol*K) | yes |
| m_e | electron mass | 9.109 383 7139e-31 | kg | no |
| m_p | proton mass | 1.672 621 925 95e-27 | kg | no |
| m_n | neutron mass | 1.674 927 500 56e-27 | kg | no |
| u | atomic mass unit | 1.660 539 068 92e-27 | kg | no |
| eps_0 | vacuum permittivity | 8.854 187 8188e-12 | F/m | no |
| mu_0 | vacuum permeability | 1.256 637 061 27e-6 | N/A^2 | no |
| k_e | Coulomb constant | 8.987 551 7862e9 | N*m^2/C^2 | no |
| G | gravitational constant | 6.674 30e-11 | m^3/(kg*s^2) | no |
| alpha | fine-structure | 7.297 352 5643e-3 | — | no |
| 1/alpha | inverse fine-structure | 137.035 999 177 | — | no |
| a_0 | Bohr radius | 5.291 772 105 44e-11 | m | no |
| R_inf | Rydberg | 10 973 731.568 157 | 1/m | no |
| sigma | Stefan-Boltzmann | 5.670 374 419e-8 | W/(m^2*K^4) | no |
| g_0 | standard gravity | 9.806 65 | m/s^2 | yes |
| eV | electron volt | 1.602 176 634e-19 | J | yes |
| E_h | Hartree energy | 4.359 744 722 2060e-18 | J | no |

## Notes

- `c`, `h`, `e`, `k_B`, `N_A` are exact by the 2019 SI redefinition. `c = 1/sqrt(eps_0*mu_0)`.
- Since the 2019 redefinition, `eps_0` and `mu_0` carry a tiny experimental uncertainty
  (they are no longer exact). Use the tabulated values, don't assume `mu_0 = 4*pi*1e-7`.
- Atomic weights of the *elements* (not these physical constants) live in
  `data/periodic_table.json`; standard atomic weights follow IUPAC/CIAAW 2021 values.
