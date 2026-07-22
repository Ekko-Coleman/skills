# Validation Test Cases — canonical checks with reference values

Anthropic's guidance: verification skills deliver the biggest quality improvement, and
deterministic scripts stop the model from mis-stating numbers. Wire these into the sim's
test suite. `scripts/check_conservation.py` and `scripts/validate_integrator.py` implement
the mechanics cases directly.

## 1. Two-body Kepler orbit
- **Setup:** one heavy central mass, one orbiting body, gravity only.
- **Must hold:** total energy `E = KE + PE` and angular momentum `L` conserved. Period
  `T = 2*pi*sqrt(a^3/(G*M))` (semi-major axis `a`).
- **Integrator signature:** forward Euler spirals outward (E grows); RK4 drifts slowly
  over thousands of orbits; velocity Verlet/leapfrog keep **bounded** energy error for
  millions of periods. This is the definitive integrator test — run `validate_integrator.py`.

## 2. 1D elastic collision
- **Setup:** two particles, head-on, coefficient of restitution `e = 1`.
- **Must hold:** momentum and kinetic energy conserved to machine precision. Equal masses
  exchange velocities exactly.

## 3. Inelastic collision
- **Setup:** two particles, `0 <= e < 1`.
- **Must hold:** momentum conserved exactly; KE decreases by
  `0.5*mu*(1-e^2)*v_rel^2` (reduced mass `mu = m1*m2/(m1+m2)`). `e = 0` → bodies move
  together at the center-of-mass velocity.

## 4. Lennard-Jones argon melting
- **Setup:** FCC argon lattice, LJ potential, NVT thermostat, `eps/k_B ~= 119.8 K`,
  `sigma = 3.405 Å`.
- **Reference:** melts near **T ~= 84 K** (experimental T_m = 83.806 K), reduced
  `T* ~= 0.7`. Validates the LJ parameters and thermostat together.

## 5. Ideal gas law
- **Setup:** dilute gas, weak interactions.
- **Must hold:** `P*V/(n*T)` → `R = 8.314462618 J/(mol*K)`. Deviations at high density
  indicate the Van der Waals regime, not a bug.

## 6. Long-run energy conservation
- **Setup:** any conservative system, run for many steps.
- **Measure:** `(E - E0)/E0` vs step count. Symplectic → bounded oscillation; Euler/RK4 →
  secular growth. This diagnoses integrator drift independent of the specific forces.

## Common pitfalls (encode as warnings)
- **Energy drift:** use a symplectic integrator; RK4/Euler drift over long runs.
- **Timestep instability:** `dt` too large vs the fastest force → blow-up. Rule of thumb
  `dt <~ 0.01–0.05` of the shortest oscillation period (~1–2 fs atomic, ~0.002 tau reduced).
- **Unit errors:** the most common silent bug — run `unit_convert.py`, keep one internal
  unit system (references/units.md).
- **Unshifted LJ cutoff:** discontinuity at `r_c` injects energy — shift `V` to zero at
  the cutoff; use neighbor/cell lists.
- **Overlapping initial conditions:** huge `r^-12` repulsion → explosion. Start on an FCC
  lattice and equilibrate.
