#!/usr/bin/env python3
"""Fetch the large, license-gated datasets on demand into data/ (tiered bundling).

The skill bundles only small, high-value data (periodic table, constants). Everything
large or license-sensitive is fetched here so the repo stays lean and provenance stays
explicit. Dry-run by default: prints exactly what it WOULD download, from where, and
under what license. Pass --download to actually fetch. Verifies HTTP status and reports
failures loudly (URLs drift over time — no silent success).

    python3 scripts/fetch_data.py                 # dry run: list sources + licenses
    python3 scripts/fetch_data.py --download pdg   # fetch the PDG SQLite (CC-BY-NC)
    python3 scripts/fetch_data.py --download ame   # fetch AME2020 + NUBASE2020 (CC-BY 3.0)
    python3 scripts/fetch_data.py --download cod --cod-ids 1000041,9008565

LICENSING (see LICENSES.md for the full manifest and attribution text):
  pdg  - PDG SQLite. CC-BY-NC 4.0. NON-COMMERCIAL ONLY. This skill assumes a
         non-commercial sandbox. If that changes, use Scikit-HEP `Particle` CSV instead.
  ame  - AME2020 / NUBASE2020. CC-BY 3.0. Cite Chinese Physics C 45 (2021) 030001-030003.
  cod  - Crystallography Open Database CIFs. CC0 (public domain). Fetch a subset by COD ID.
"""
from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

# URLs are the documented forms as of the source notes; verify against the live site if a
# fetch 404s (these providers reorganize periodically).
SOURCES = {
    "pdg": {
        "license": "CC-BY-NC 4.0 (non-commercial only)",
        "cite": "Particle Data Group, Review of Particle Physics (pdg.lbl.gov)",
        "files": {"pdg.sqlite": "https://pdg.lbl.gov/2024/api/pdg-2024-v0.0.1.sqlite"},
        "note": "Also available via the `pdg` PyPI package (ships the SQLite via Git LFS).",
    },
    "ame": {
        "license": "CC-BY 3.0",
        "cite": "Wang, Huang et al., Chinese Physics C 45 (2021) 030002 (AME2020) / 030001 (NUBASE2020)",
        "files": {
            "ame2020_mass.txt": "https://www-nds.iaea.org/amdc/ame2020/mass_1.mas20",
            "nubase2020.txt": "https://www-nds.iaea.org/amdc/ame2020/nubase_1.mas20",
        },
        "note": "Fixed-width ASCII. If a filename 404s, check https://www-nds.iaea.org/amdc/ for the current name.",
    },
    "cod": {
        "license": "CC0 (public domain dedication)",
        "cite": "Crystallography Open Database (crystallography.net/cod)",
        "files": {},  # populated from --cod-ids
        "note": "Per-entry CIF URL form: https://www.crystallography.net/cod/<COD-ID>.cif",
    },
}


def _download(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "particle-sandbox-physics/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 (documented https sources)
            data = resp.read()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        print(f"    OK  {dest.name}  ({len(data):,} bytes)")
        return True
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        print(f"    FAIL {dest.name}: {exc} -- verify the URL against the source site.", file=sys.stderr)
        return False


def dry_run() -> None:
    print("Tiered data fetch — DRY RUN (pass --download <key> to fetch). See LICENSES.md.\n")
    for key, s in SOURCES.items():
        print(f"[{key}] license: {s['license']}")
        print(f"     cite: {s['cite']}")
        for name, url in s["files"].items():
            print(f"     -> data/{name}  <=  {url}")
        if not s["files"]:
            print("     -> (provide COD IDs with --cod-ids)")
        print(f"     note: {s['note']}\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--download", choices=sorted(SOURCES), help="dataset key to actually download")
    ap.add_argument("--cod-ids", default="", help="comma-separated COD IDs (for --download cod)")
    args = ap.parse_args()

    if not args.download:
        dry_run()
        return 0

    key = args.download
    s = SOURCES[key]
    print(f"[{key}] {s['license']}  |  cite: {s['cite']}")

    files = dict(s["files"])
    if key == "cod":
        ids = [i.strip() for i in args.cod_ids.split(",") if i.strip()]
        if not ids:
            print("  --cod-ids is required for COD (e.g. --cod-ids 1000041,9008565).", file=sys.stderr)
            return 2
        files = {f"cod_subset/{i}.cif": f"https://www.crystallography.net/cod/{i}.cif" for i in ids}

    ok = all(_download(url, DATA / name) for name, url in files.items())
    if ok:
        print(f"  Done. Remember the attribution obligation for {key} (LICENSES.md).")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
