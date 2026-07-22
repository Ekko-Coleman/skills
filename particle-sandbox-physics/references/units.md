# Units — consistency, reduced units, and conversions

Unit errors are the **most common silent bug** in a physics engine: the sim runs,
produces plausible-looking numbers, and is quietly wrong. Treat unit consistency as a
first-class correctness concern. `scripts/unit_convert.py` provides the conversions
below and a reduced-unit <-> SI helper for Lennard-Jones systems.

## Rules

1. Pick one internal unit system and convert only at the boundaries (input parse, render).
2. Never mix `amu` with `kg`, `Å` with `m`, `fs` with `s` in the same expression.
3. In reduced units, remember what "1" means physically before comparing to experiment.

## Common conversions

| Quantity | Conversion |
|---|---|
| Length | 1 Å = 1e-10 m; 1 nm = 1e-9 m = 10 Å |
| Mass | 1 amu (u) = 1.660 539 068 92e-27 kg |
| Time | 1 fs = 1e-15 s; 1 ps = 1e-12 s |
| Energy | 1 eV = 1.602 176 634e-19 J; 1 kcal/mol = 4184 J/mol; 1 J/mol = R^-1 K in `k_B` terms |
| Energy (thermal) | `k_B*T`: at T = 300 K, `k_B*T` = 4.1419e-21 J = 0.025852 eV |
| Temperature | `T (K)` from energy `E`: `T = E / k_B` |
| Pressure | 1 bar = 1e5 Pa; 1 atm = 101 325 Pa |
| Force | 1 N = 1 kg*m/s^2; 1 eV/Å = 1.602 176 634e-9 N |

## Lennard-Jones reduced units

Set `sigma = eps = m = k_B = 1`. Conversions between reduced (`*`) and SI:

| Reduced | Definition | Argon value of the unit |
|---|---|---|
| length `r*` | `r / sigma` | sigma = 3.405 Å |
| energy `E*` | `E / eps` | eps = 119.8 k_B = 1.654e-21 J |
| temperature `T*` | `k_B*T / eps` | eps/k_B = 119.8 K |
| time `t*` | `t / tau`, `tau = sigma*sqrt(m/eps)` | tau ~= 2.16 ps |
| density `rho*` | `rho * sigma^3` | — |
| pressure `P*` | `P * sigma^3 / eps` | — |

**Argon anchors** (sanity checks): melting near `T* ~= 0.7` (T ~= 84 K), typical MD
timestep `dt* ~= 0.002` (~4 fs), triple point `T* ~= 0.68`.

## Natural units (particle-physics / subatomic mode)

Set `hbar = c = 1`. Masses, momenta, energies all in eV (or MeV/GeV). Restore SI factors
of `hbar` and `c` only at output. Length in `1/eV` (`hbar*c = 197.327 MeV*fm`), so
1 fm ~= (197.327 MeV)^-1.
