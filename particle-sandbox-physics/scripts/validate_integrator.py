#!/usr/bin/env python3
"""Integrator drift test on a 2D Kepler orbit (references/test_cases.md, cases 1 & 6).

Integrates a circular orbit with several methods and reports max |dE/E0| over the run.
Demonstrates the core lesson: symplectic methods (semi-implicit Euler, velocity Verlet)
keep bounded energy error; forward Euler grows; RK4 drifts slowly. Pure standard library.

    python3 scripts/validate_integrator.py                 # default: 50 orbits
    python3 scripts/validate_integrator.py --orbits 500     # longer run exaggerates drift
    python3 scripts/validate_integrator.py --self-test      # assert the ordering holds
"""
from __future__ import annotations

import argparse
import math

# Units: G*M = 1, circular orbit radius r0 = 1 -> v = 1, period T = 2*pi.
GM = 1.0


def accel(x: float, y: float) -> tuple[float, float]:
    r2 = x * x + y * y
    r = math.sqrt(r2)
    a = -GM / r2
    return a * x / r, a * y / r


def energy(x, y, vx, vy):
    r = math.hypot(x, y)
    return 0.5 * (vx * vx + vy * vy) - GM / r


def init():
    return 1.0, 0.0, 0.0, 1.0  # x, y, vx, vy  (circular)


def forward_euler(dt, steps):
    x, y, vx, vy = init()
    e0 = energy(x, y, vx, vy)
    max_dev = 0.0
    for _ in range(steps):
        ax, ay = accel(x, y)
        x, y = x + vx * dt, y + vy * dt          # position uses OLD velocity (non-symplectic)
        vx, vy = vx + ax * dt, vy + ay * dt
        max_dev = max(max_dev, abs((energy(x, y, vx, vy) - e0) / e0))
    return max_dev


def symplectic_euler(dt, steps):
    x, y, vx, vy = init()
    e0 = energy(x, y, vx, vy)
    max_dev = 0.0
    for _ in range(steps):
        ax, ay = accel(x, y)
        vx, vy = vx + ax * dt, vy + ay * dt      # velocity FIRST
        x, y = x + vx * dt, y + vy * dt          # then position with NEW velocity
        max_dev = max(max_dev, abs((energy(x, y, vx, vy) - e0) / e0))
    return max_dev


def velocity_verlet(dt, steps):
    x, y, vx, vy = init()
    e0 = energy(x, y, vx, vy)
    ax, ay = accel(x, y)
    max_dev = 0.0
    for _ in range(steps):
        x += vx * dt + 0.5 * ax * dt * dt
        y += vy * dt + 0.5 * ay * dt * dt
        ax2, ay2 = accel(x, y)
        vx += 0.5 * (ax + ax2) * dt
        vy += 0.5 * (ay + ay2) * dt
        ax, ay = ax2, ay2
        max_dev = max(max_dev, abs((energy(x, y, vx, vy) - e0) / e0))
    return max_dev


def rk4(dt, steps):
    x, y, vx, vy = init()
    e0 = energy(x, y, vx, vy)
    max_dev = 0.0

    def deriv(s):
        px, py, pvx, pvy = s
        ax, ay = accel(px, py)
        return (pvx, pvy, ax, ay)

    s = (x, y, vx, vy)
    for _ in range(steps):
        k1 = deriv(s)
        k2 = deriv(tuple(si + 0.5 * dt * ki for si, ki in zip(s, k1)))
        k3 = deriv(tuple(si + 0.5 * dt * ki for si, ki in zip(s, k2)))
        k4 = deriv(tuple(si + dt * ki for si, ki in zip(s, k3)))
        s = tuple(si + dt / 6.0 * (a + 2 * b + 2 * c + d)
                  for si, a, b, c, d in zip(s, k1, k2, k3, k4))
        max_dev = max(max_dev, abs((energy(*s) - e0) / e0))
    return max_dev


METHODS = {
    "forward_euler": forward_euler,
    "symplectic_euler": symplectic_euler,
    "velocity_verlet": velocity_verlet,
    "rk4": rk4,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--orbits", type=int, default=50)
    ap.add_argument("--steps-per-orbit", type=int, default=1000)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    period = 2 * math.pi
    dt = period / args.steps_per_orbit
    steps = args.orbits * args.steps_per_orbit

    print(f"Kepler circular orbit, GM=1, r0=1, T=2*pi. {args.orbits} orbits, dt={dt:.5g}.")
    print(f"{'method':>18}   max |(E-E0)/E0|")
    devs = {}
    for name, fn in METHODS.items():
        devs[name] = fn(dt, steps)
        print(f"{name:>18}   {devs[name]:.3e}")

    print("\nForward Euler grows (unstable); symplectic methods stay bounded. RK4 is accurate")
    print("short-term but drifts secularly — its error grows with run length while Verlet's does not.")
    if args.self_test:
        # Robust invariants (independent of run length):
        #  1. forward Euler is orders of magnitude worse than symplectic (unstable growth).
        #  2. velocity Verlet stays bounded.
        #  3. RK4 drift GROWS with run length; velocity Verlet drift does NOT (the real lesson).
        long_steps = steps * 8
        rk4_long, verlet_long = rk4(dt, long_steps), velocity_verlet(dt, long_steps)
        euler_unstable = devs["forward_euler"] > 100 * devs["velocity_verlet"]
        verlet_bounded = devs["velocity_verlet"] < 1e-3
        rk4_drifts = rk4_long > 4 * devs["rk4"]
        verlet_flat = verlet_long < 4 * devs["velocity_verlet"]
        ok = euler_unstable and verlet_bounded and rk4_drifts and verlet_flat
        print(f"\nSelf-test (8x-longer run): rk4 drift {devs['rk4']:.2e} -> {rk4_long:.2e} (grows), "
              f"verlet {devs['velocity_verlet']:.2e} -> {verlet_long:.2e} (flat)")
        print("SELF-TEST", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
