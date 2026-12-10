#!/usr/bin/env python3
"""Check a scalar identity LHS == RHS: SymPy simplification, then a randomized numerical test.

Usage: check_identity.py "LHS" "RHS" [--domain x=lo,hi ...] [--positive a,b] [--seed 0]
                         [--trials 200] [--tol 1e-9] [--digits 30]
Symbols without --domain range over (-3, 3) (positive symbols over (1e-3, 3)). The numerical
test evaluates at --digits significant digits at the domain edges (endpoints, points next to
them, 0 and +-1 when inside) and at seeded random points, and reports the worst relative
difference and any counterexample.

Exit codes: 0 symbolically verified and no numerical disagreement; 2 simplification
inconclusive but every point agrees within --tol (numerically tested: evidence, not proof);
1 counterexample found. Re-runs itself under ~/.local/share/rigorous-math/venv when SymPy is
missing from the calling Python.
"""
import argparse
import os
import random
import sys

try:
    import sympy as sp
except ImportError:
    venv = os.path.join(os.environ.get("RIGOROUS_MATH_HOME", os.path.expanduser("~/.local/share/rigorous-math")),
                        "venv", "bin", "python")
    if os.path.exists(venv) and not os.environ.get("RIGOROUS_MATH_REEXEC"):
        os.environ["RIGOROUS_MATH_REEXEC"] = "1"
        os.execv(venv, [venv, *sys.argv])
    sys.exit("SymPy missing: run scripts/setup_verification.sh")


def edge_values(lo, hi):
    pts = {lo, hi, lo + (hi - lo) * 1e-6, hi - (hi - lo) * 1e-6}
    pts |= {v for v in (0.0, 1.0, -1.0) if lo <= v <= hi}
    return sorted(pts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lhs")
    ap.add_argument("rhs")
    ap.add_argument("--domain", action="append", default=[], help="x=lo,hi (repeatable)")
    ap.add_argument("--positive", default="", help="comma-separated symbols assumed positive")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--trials", type=int, default=200)
    ap.add_argument("--tol", type=float, default=1e-9)
    ap.add_argument("--digits", type=int, default=30)
    a = ap.parse_args()

    pos = {s: sp.Symbol(s, positive=True) for s in a.positive.split(",") if s}
    lhs, rhs = sp.sympify(a.lhs, locals=pos), sp.sympify(a.rhs, locals=pos)
    syms = sorted(lhs.free_symbols | rhs.free_symbols, key=str)
    dom = {}
    for d in a.domain:
        name, rng = d.split("=")
        lo, hi = (float(v) for v in rng.split(","))
        dom[name] = (lo, hi)
    for s in syms:
        dom.setdefault(str(s), (1e-3, 3.0) if s.is_positive else (-3.0, 3.0))

    diff = sp.simplify(lhs - rhs)
    symbolic = diff == 0
    print(f"symbolic: simplify(LHS - RHS) = {diff} -> {'VERIFIED' if symbolic else 'INCONCLUSIVE'}")

    rnd = random.Random(a.seed)
    points = []
    if syms:
        ev = {s: edge_values(*dom[str(s)]) for s in syms}
        for i in range(max(len(v) for v in ev.values())):
            points.append({s: ev[s][i % len(ev[s])] for s in syms})
    points += [{s: rnd.uniform(*dom[str(s)]) for s in syms} for _ in range(a.trials)]
    worst, done, bad, skipped = 0.0, 0, [], 0
    for p in points:
        try:
            sub = {s: sp.Float(v, a.digits) for s, v in p.items()}
            l, r = complex(lhs.evalf(a.digits, subs=sub)), complex(rhs.evalf(a.digits, subs=sub))
        except (TypeError, ValueError, ZeroDivisionError):
            skipped += 1
            continue
        if any(z != z or abs(z) == float("inf") for z in (l, r)):
            skipped += 1
            continue
        rel = abs(l - r) / max(1.0, abs(r))
        worst = max(worst, rel)
        done += 1
        if rel > a.tol:
            bad.append((p, l, r, rel))
    print("domain: " + ", ".join(f"{s} in [{dom[str(s)][0]:g}, {dom[str(s)][1]:g}]" for s in syms))
    print(f"numeric: seed {a.seed}, {done} points incl. edges ({skipped} undefined, skipped), "
          f"{a.digits} digits, tol {a.tol:g}, max relative difference {worst:.2e}")
    for p, l, r, rel in bad[:5]:
        print(f"COUNTEREXAMPLE at {{{', '.join(f'{k}: {v:.6g}' for k, v in p.items())}}}: "
              f"LHS = {l:.10g}, RHS = {r:.10g}, rel diff {rel:.2e}")
    if bad:
        print("verdict: REFUTED (numerical counterexample; check it is not a branch-cut or domain issue)")
        sys.exit(1)
    if symbolic:
        print("verdict: SYMBOLICALLY VERIFIED (symbols complex unless declared --positive)")
        sys.exit(0)
    print("verdict: NUMERICALLY TESTED - no counterexample found; evidence, not proof")
    sys.exit(2)


if __name__ == "__main__":
    main()
