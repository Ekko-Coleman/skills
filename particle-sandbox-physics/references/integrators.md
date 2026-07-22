# Numerical Integrators — the core simulation decision

This is the highest-leverage correctness choice in a real-time particle sandbox.
The wrong integrator makes a stable orbit spiral into the sun or a crystal boil off
into vacuum, no matter how correct the forces are. **Default to a symplectic
integrator.** Use `scripts/validate_integrator.py` to see the drift for yourself.

## Decision rule (copy this)

1. Conservative forces (gravity, LJ, Coulomb, springs) + long run → **velocity Verlet** (default).
2. Cheapest acceptable option / very large N → **semi-implicit (symplectic) Euler**.
3. Constraint-heavy real-time game physics (cloth, ragdoll, stacking) → **Position-Based Dynamics (PBD)**.
4. Short, smooth, non-conservative (drag, control forces), accuracy over stability → **RK4**, with a drift warning.
5. High-accuracy long N-body (astronomy) → **4th-order symplectic (Forest–Ruth / Yoshida)**.

Never use forward (explicit) Euler for conservative dynamics.

## The methods

| Method | Order | Symplectic | Force evals/step | Energy behavior | Use for |
|---|---|---|---|---|---|
| Forward (explicit) Euler | 1 | No | 1 | **Grows** (unstable) | Nothing conservative. Avoid. |
| Semi-implicit (symplectic) Euler | 1 | Yes | 1 | Bounded oscillation | Cheap default, huge N |
| Velocity Verlet | 2 | Yes | 1 | Bounded, time-reversible | **MD, N-body — the standard** |
| Leapfrog | 2 | Yes | 1 | Bounded | N-body (velocities half-step offset) |
| RK4 | 4 | No | 4 | Slow secular drift | Short/non-conservative smooth systems |
| Forest–Ruth / Yoshida | 4 | Yes | ~3–7 sub | Bounded | Long-run high-accuracy N-body |
| PBD (Müller et al.) | — | (constraint) | — | Stable, dissipative | Real-time games w/ constraints |

## Why symplectic wins (the Kepler intuition)

For a bound orbit, forward Euler **spirals outward** (energy grows without bound);
RK4 is accurate short-term but shows **slow secular energy drift** over thousands of
orbits; Verlet/leapfrog produce **bounded, oscillatory** energy error and stay stable
for millions of periods. Symplectic methods preserve phase-space volume and are
time-reversible, so the energy error oscillates around the true value instead of
accumulating. Accuracy per step is not the point for a sandbox — **long-term
stability** is.

## Velocity Verlet (reference form)

```
# one step, timestep dt, acceleration a = F(x)/m
x  += v*dt + 0.5*a*dt*dt      # update position with current accel
a_new = force(x) / m          # single new force evaluation
v  += 0.5*(a + a_new)*dt      # update velocity with averaged accel
a  = a_new
```
Positions and velocities are synchronized (unlike plain leapfrog). One force eval per step.

## Semi-implicit (symplectic) Euler

```
v += a*dt        # update velocity FIRST (uses old position's force)
x += v*dt        # then advance position with the NEW velocity
```
The ordering (velocity before position) is what makes it symplectic. Explicit Euler
does position first with the old velocity and leaks energy.

## Timestep stability (see also references/units.md)

- Resolve the fastest motion: `dt <~ 0.01–0.05 x (shortest oscillation period)`.
- Atomic MD: `dt ~ 1–2 fs`. LJ reduced units: `dt ~ 0.002 tau` (~4 fs for argon).
- Too large `dt` relative to the stiffest force → blow-up. If energy explodes, halve `dt` first.
