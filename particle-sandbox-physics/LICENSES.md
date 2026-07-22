# Data Provenance & Licensing Manifest

This skill bundles and fetches scientific data under a range of licenses. Audit this
manifest before redistributing the skill or shipping the sandbox. **This skill assumes a
non-commercial sandbox** (it bundles PDG data, CC-BY-NC). If the project becomes
commercial, re-audit every entry marked "non-commercial" and follow the swap-outs noted.

This file is not legal advice. The "values are facts" reasoning below is a common,
practical posture (US law treats raw facts as uncopyrightable); confirm with counsel for
a commercial release.

## Bundled now (committed in this repo)

| Dataset | File | License | Obligation |
|---|---|---|---|
| Bowserinator Periodic-Table-JSON | `data/periodic_table.json` | **CC-BY-SA 3.0** | Attribute + **share-alike** propagates to derivatives. |
| CODATA 2022 constant values | `data/constants.json` | Facts (freely usable) | Cite CODATA 2022; re-packaged, not from a NIST SRD compilation. |

**Bowserinator attribution:** "Periodic-Table-JSON by Bowserinator, licensed CC-BY-SA 3.0.
Source: https://github.com/Bowserinator/Periodic-Table-JSON". Any file derived from it must
also be CC-BY-SA. IUPAC/CIAAW 2021 standard atomic-weight *values* are facts; cite CIAAW.

**CODATA attribution:** "CODATA 2022 recommended values (Mohr, Newell, Taylor & Tiesinga)."
The values are facts and are freely reproduced (scipy, R `constants`, etc.). We bundle a
curated re-packaging and prefer `scipy.constants` in `gen_constants.py` — we do **not**
embed any NIST Standard Reference Data compilation.

## Fetched on demand (`scripts/fetch_data.py`, not committed)

| Dataset | Key | License | Obligation |
|---|---|---|---|
| PDG Review of Particle Physics (SQLite) | `pdg` | **CC-BY-NC 4.0** | **Non-commercial only.** Attribute PDG. |
| AME2020 / NUBASE2020 nuclide tables | `ame` | **CC-BY 3.0** | Cite Chinese Physics C 45 (2021) 030001-030003. |
| Crystallography Open Database (CIF subset) | `cod` | **CC0** | None required; attribution appreciated. |

**Commercial swap-outs:** replace PDG (`pdg`) with the Scikit-HEP `Particle` package's
cleaned CSV data, and exclude the ~15k GNoME-derived structures if pulling Materials
Project (those are CC-BY-NC; the rest of MP is CC-BY 4.0).

## Do NOT bundle — copyrighted

NIST **Standard Reference Data** is a statutory exception to the public-domain status of
US-government works: it is copyrighted under the Standard Reference Data Act
(15 U.S.C. §290e). Do **not** embed or redistribute any of it:

- Chemistry WebBook (SRD 69), Atomic Spectra Database (SRD 78), JANAF tables, REFPROP (SRD 23),
  and NIST thermophysical fluid data.

Point users to these as authoritative lookup sources, and use individual values for one-off
validation (fair use of isolated facts) — but never ship the databases.
