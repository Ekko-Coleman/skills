# Physics Domains — governing equations

Reference for the equations behind each sandbox mode. Assumes graduate familiarity;
no "what is momentum" filler. Constants referenced here live in `data/constants.json`.

## Table of contents
1. Classical mechanics & collisions
2. Molecular dynamics
3. Thermodynamics & phase transitions
4. Fluid dynamics (Navier–Stokes, SPH)
5. Electromagnetism
6. Particle physics (subatomic mode)

---

## 1. Classical mechanics & collisions

- Newton: `F = m*a`; momentum `p = m*v`, conserved for isolated systems (`sum m*v = const`).
- Kinetic energy `KE = 0.5*m*v^2`.
- **Elastic 1D collision:** `v1' = ((m1-m2)*v1 + 2*m2*v2)/(m1+m2)`, symmetric for `v2'`.
  Equal masses exchange velocities.
- **Coefficient of restitution** `e`: `v_rel' = -e * v_rel` (e=1 elastic, e=0 perfectly
  inelastic). Momentum always conserved; KE drops by `0.5*mu*(1-e^2)*v_rel^2` with reduced
  mass `mu = m1*m2/(m1+m2)`.
- **Rigid body:** angular momentum `L = I*omega`, torque `tau = I*alpha`. Inertia (about
  center): solid sphere `2/5*m*r^2`, solid cylinder `1/2*m*r^2`, thin rod (center)
  `1/12*m*L^2`, solid box `1/12*m*(a^2+b^2)`.

## 2. Molecular dynamics

- Integrate Newton's equations for N particles under a potential (see references/potentials.md).
- **Integrator:** symplectic (velocity Verlet). See references/integrators.md.
- **Timestep:** ~1–2 fs atomic; ~0.002 tau reduced. Must resolve the fastest vibration.
- **Thermostats (NVT):** Berendsen (fast equilibration, wrong ensemble), Nosé–Hoover
  (correct canonical), Langevin (stochastic). **Barostats (NPT):** Berendsen,
  Parrinello–Rahman. Ensembles: NVE (microcanonical), NVT, NPT.
- **Scaling:** neighbor lists / cell lists for O(N); periodic boundary conditions with
  the minimum-image convention.
- Instantaneous temperature from equipartition: `(3/2)*N*k_B*T = <KE>` →
  `T = 2*<KE>/(3*N*k_B)`.

## 3. Thermodynamics & phase transitions

- Ideal gas: `P*V = n*R*T` (`R = 8.314 J/(mol*K)`).
- Van der Waals gas: `(P + a*n^2/V^2)(V - n*b) = n*R*T`; per-gas `a,b` in references/potentials.md.
- First law: `dU = dQ - dW` (`dW = P*dV`).
- Sensible heat `Q = m*c*dT`; latent heat `Q = m*L` (fusion/vaporization).
- Clausius–Clapeyron: `dP/dT = L / (T*dV)`.

## 4. Fluid dynamics

- **Incompressible Navier–Stokes:** `rho*(du/dt + (u·grad)u) = -grad p + mu*lap(u) + rho*g`,
  with `div u = 0`.
- **SPH** (Smoothed Particle Hydrodynamics): interpolate a field as
  `A(r) = sum_j m_j * (A_j/rho_j) * W(r - r_j, h)` over neighbors within smoothing length `h`.
  Canonical real-time reference: **Müller, Charypar & Gross (2003)**, building on
  Monaghan (1992), Gingold & Monaghan / Lucy (1977). Encode:
  - density `rho_i = sum_j m_j * W(r_ij, h)`
  - pressure via equation of state `p = k*(rho - rho_0)`; pressure force uses `grad W`
  - viscosity force uses `lap W`; add a surface-tension term
  - integrate with a symplectic (Verlet) stepper to avoid energy blow-up
- Kernels: poly6 (density), spiky (pressure gradient), viscosity Laplacian (Müller kernels).

## 5. Electromagnetism

- **Maxwell (differential):** `div E = rho/eps_0`, `div B = 0`,
  `curl E = -dB/dt`, `curl B = mu_0*(J + eps_0*dE/dt)`.
- **Lorentz force:** `F = q*(E + v×B)`.
- Coulomb & the constants `eps_0`, `mu_0`, `c = 1/sqrt(eps_0*mu_0)` in references/potentials.md
  and data/constants.json.

## 6. Particle physics (subatomic mode)

- **Standard Model:** 6 quarks (u,d,c,s,t,b), 6 leptons (e,mu,tau + neutrinos), gauge
  bosons (photon, W±, Z, 8 gluons), Higgs.
- **Four forces, approximate low-energy coupling strengths:**
  - strong `alpha_s ~ 1` (~0.12 at 100 GeV)
  - electromagnetic `alpha ~ 1/137 ~ 7.3e-3`
  - weak `alpha_w ~ 1e-6` (quoted `~1e-6` vs `~1e-16` depending on normalization — flag this)
  - gravitational `alpha_g ~ 1e-38` to `1e-41`
  - couplings "run" with energy scale
- Pull particle masses, widths/lifetimes, decay modes, and PDG Monte Carlo IDs from the
  **PDG SQLite** (fetch via `scripts/fetch_data.py`; CC-BY-NC, non-commercial only —
  see LICENSES.md). Work in natural units (`hbar = c = 1`, see references/units.md).
