# Interparticle Potentials — forms and canonical parameters

Governing forms plus the numeric parameters you actually need. Force is
`F(r) = -dV/dr` along the separation vector. `scripts/lj_force.py` implements the
Lennard-Jones case with cutoff shifting and reduced units.

## Lennard-Jones 12-6

```
V(r) = 4*eps * [ (sigma/r)^12 - (sigma/r)^6 ]
F(r) = 24*eps/r * [ 2*(sigma/r)^12 - (sigma/r)^6 ]   (magnitude, repulsive +)
```
- Minimum `V = -eps` at `r_min = 2^(1/6) * sigma ~= 1.122 sigma`.
- `V = 0` at `r = sigma`.
- The `r^-12` repulsion is a computational convenience; true short-range repulsion is
  exponential (Buckingham `A e^(-Br)`). The `-r^-6` tail is real (London dispersion,
  scales as polarizability^2).

**Canonical rare-gas parameters** (arXiv cond-mat/9805048, Table I):

| Gas | eps/k_B (K) | sigma (Å) | m (amu) | eps (eV) |
|---|---|---|---|---|
| Ne | 38.5 | 2.786 | 20.180 | 0.00332 |
| Ar | 119.8 | 3.405 | 39.948 | 0.01032 |
| Kr | 159.9 | 3.639 | 83.798 | 0.01378 |
| Xe | 220.9 | 3.962 | 131.293 | 0.01904 |

**Cutoff:** truncate at `r_c = 2.5 sigma` and **shift** so `V(r_c) = 0`
(`V_shifted(r) = V(r) - V(r_c)` for `r < r_c`, else 0). Without the shift you get a
force/energy discontinuity at the cutoff that injects energy. Use neighbor/cell lists
for O(N) scaling.

**Reduced (LJ) units:** set `sigma = eps = m = k_B = 1`. Then time unit
`tau = sigma*sqrt(m/eps)` (~2.1 ps for argon), typical MD step `dt ~ 0.002 tau ~ 4 fs`,
reduced temperature `T* = k_B*T/eps`, reduced density `rho* = rho*sigma^3`. See
references/units.md for the full conversion table.

**Pitfall:** overlapping initial positions → enormous `r^-12` repulsion → explosion.
Initialize on a lattice (FCC) and equilibrate before measuring.

## Coulomb (electrostatic)

```
F(r) = k_e * q1*q2 / r^2 ,   k_e = 1/(4*pi*eps_0) ~= 8.9876e9 N*m^2/C^2
V(r) = k_e * q1*q2 / r
```
Long-range; naive O(N^2). For periodic systems use Ewald / PME, not a plain cutoff.

## Gravitational

```
F(r) = G * m1*m2 / r^2 ,   G = 6.67430e-11 m^3/(kg*s^2)
V(r) = -G * m1*m2 / r
```
Softening (`r^2 + eps^2`) avoids singular forces at close approach in N-body sims.

## Morse (covalent bonds near dissociation)

```
V(r) = D_e * [ 1 - e^(-a*(r - r_e)) ]^2
```
`D_e` = well depth, `r_e` = equilibrium bond length, `a` = width. Better than LJ when
bonds can break.

## Van der Waals gas equation of state (bulk thermodynamics)

`(P + a*n^2/V^2)(V - n*b) = n*R*T`. Per-gas constants (`a` in L^2*bar/mol^2, `b` in L/mol):

| Gas | a | b |
|---|---|---|
| He | 0.0346 | 0.0238 |
| H2 | 0.2453 | 0.0265 |
| N2 | 1.370 | 0.0387 |
| O2 | 1.382 | 0.0319 |
| CO2 | 3.640 | 0.0427 |
| H2O | 5.536 | 0.0305 |
| CH4 | 2.303 | 0.0431 |
| Ar | 1.355 | 0.0320 |
