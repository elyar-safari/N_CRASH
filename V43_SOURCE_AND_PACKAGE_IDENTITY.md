# N_CRASH V4.3 source and package identity

## 2026-12-16 · VERIFIED

Source checked at `eb1f678b73adede9a07fac1b353327ae7690f585` on `main`. The runtime source declares SQLite schema **15**. The currently running standalone is the older package. Its active capture database was observed at schema **13** with a read-only connection. The separate engineering candidate already exists and matches the requested runtime source. The two executable files, their distribution directories, and their settings were left in place. [Storage version](n_crash/storage.py) · [Packaged acceptance](V43_WINDOWS_PACKAGED_ACCEPTANCE_REPORT.md)

| Identity | Installed standalone | Separate engineering candidate |
| --- | --- | --- |
| Executable | `crash_V4_Standalone.exe` | `N_CRASH_RESEARCH_STUDIO_V4.exe` |
| Executable SHA-256 | `cb91b40f11607a35a97e3813680b29069ccffc6a86d0b8a2413d3613c2f0c1d4` | `9121e79124c2225b9afa1da6e9da3b5f5231b08da7099648e3450ec02e65179e` |
| Source manifest fingerprint | `74ee3ff738df53de64adc7c2d1f8ddc0afbb8664e31b2f8e19642d0d27fc30fc` | `5e20b975a55ac0487e5c51ecddb164d4d7e4a1ef56a1c0ce4874df85f2ff6b04` |
| Build manifest fingerprint | `46c54743fc8bc14d037525fb51e44d83cf853e509de345cb105d04ec8e9881e5` | `0dd0390f335f02b6b42414c8e2cd5198dda688c80d48e96d91bd76d116715c12` |
| Embedded manifest file SHA-256 | `d7ff8e0063c368f2ee7df602c49c0b37ceafbdc76361fc74167c2b68bc308e11` | `3b28754510ce3d9f87a58c7f6a4d4b7d68d8d135df85c472cf26030827368700` |
| Manifest revision | Base `c36348a29eec28a4b67e4cddf2f52bc64c866e65` with an empty exact revision | `93a0caea888eb247b818d54471ef5af1cc2e3dee` plus then-local runtime changes |
| Build timestamp from PE header, UTC | 2026-12-16 06:30:57 | 2026-12-16 08:45:58 |
| Executable write timestamp, UTC | 2026-12-16 06:30:58.422903 | 2026-12-16 08:46:00.324617 |
| Embedded Python | 3.11.18 | 3.11.0 |
| SQLite evidence | Running capture schema 13 | Migrated test copy schema 15 |
| Chrome manifest version on disk | 1.5.0 | 1.5.0 |
| Extension bytes compared with audited source | 8 of 12 tracked files matched | 12 of 12 tracked files matched |
| Application manifest entries compared with audited source | 202 of 235 matched | 239 of 239 matched |

The build manifest records the checkout revision at packaging time. The candidate was built before the runtime changes were committed. The current verification rehashed all 239 manifest paths against `eb1f678b73adede9a07fac1b353327ae7690f585` and reproduced both manifest fingerprints. The original executable receipt also checked 233 bundled Python modules against fresh compilation. Both packages matched every runtime file listed by their respective manifests. Four installed extension files differ despite the same version number. The identity of the extension loaded in Chrome requires separate confirmation through its management screen.

The desktop dependency constraint file SHA-256 is `2abdca4f8c7da8f4aa6169eeed280468a32e21feabf6e23cfb73d50c942cf6ca`, the value recorded by both packages. The companion npm lock SHA-256 is `496c81a37954b94560748cf46476455a9d25f45d6d34969560643c3dc91f165a`. The lock hashes identify the inputs. The recorded Python versions and runtime hashes identify the package environments. [Desktop lock](requirements-studio-lock.txt) · [Companion lock](mobile/package-lock.json) · [Packaging recipe](N_CRASH_STUDIO_V3.spec)

## Candidate launch

Use the separate, previously verified distribution with an isolated data directory. The initial launch creates a fresh schema 15 database. To inspect existing records, place an authorized SQLite backup copy into the isolated directory before launch. Keep the original standalone pointed at its existing database.

```powershell
$candidate = Join-Path ([Environment]::GetFolderPath('Desktop')) 'N_CRASH_V43_Acceptance_20261216'
$env:N_CRASH_DATA_DIR = Join-Path $candidate 'launch-test-data'
& (Join-Path $candidate 'dist\N_CRASH_RESEARCH_STUDIO_V4\N_CRASH_RESEARCH_STUDIO_V4.exe')
```

Candidate identity and fixture acceptance are VERIFIED. A production switch and regular-profile live capture through that candidate are BLOCKED pending an isolated live test window. The new read-only identity receipt is `source-package-identity.json`. [Live procedure](V43_LIVE_CAPTURE_ACCEPTANCE.md)
