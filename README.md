<div align="center">

# otz-dbd-exporter

Export Otzdarva's Dead by Daylight builds, add-on tier list, and character info as clean Markdown or JSON.

**English** | [Русский](./README.ru.md)

[![Release](https://img.shields.io/github/v/release/IffyChan/otz-dbd-exporter)](https://github.com/IffyChan/otz-dbd-exporter/releases)
[![License](https://img.shields.io/github/license/IffyChan/otz-dbd-exporter)](./LICENSE)
![Platform](https://img.shields.io/badge/platform-Tampermonkey%20%7C%20Violentmonkey-2ea44f)
![Python](https://img.shields.io/badge/python-3.11+-blue)
[![Install Userscript](https://img.shields.io/badge/install-userscript-orange)](https://raw.githubusercontent.com/IffyChan/otz-dbd-exporter/main/otz-export.user.js)

</div>

Two tools sharing identical Markdown output:

- **Userscript** (`otz-export.user.js`): floating panel directly on all three sites.
- **Python CLI** (`otz_export.py`): offline cache with conditional HTTP checks (`ETag` / `Last-Modified`), schema health check, single-character packs, and bulk export.

## Preview

![Userscript panel on otzdarva-builds.com](./docs/preview.png)

```text
$ python otz_export.py check
[OK     ] builds      patch=patch 10.2.2b (2026-11-22), killers=46, survivors=3, builds=213 | builds:0s(http=304), profiles:0s(http=304), meta:0s(http=304)
[OK     ] addons      killers=45, addons=900 | addon-tierlist:0s(http=200)
[OK     ] characters  killers=45, survivors=55, perks=323 | character-info:0s(http=200)

ALL HEALTHY
```

## Data Sources

All requests are read-only public `GET` requests with no auth or keys:

| Source | Endpoint | Format |
| --- | --- | --- |
| `builds` | `https://otzdarva-builds.com/data/{builds,profiles,scrape}.json` | Static JSON (builds, alternatives, notes, perk texts, patch) |
| `addons` | `https://otz-addon-tierlist.pages.dev/` | Static HTML (`div.killerGroup`, `div.addon-back.<tier>`, `data-comment`) |
| `characters` | `https://otzdarva.com/dbd/character-info/__data.json` | SvelteKit devalue payload (stats, unlock priority, perk scores, Otz's take) |

## Install

### Userscript (Tampermonkey / Violentmonkey)

- 1-click install:
  `https://raw.githubusercontent.com/IffyChan/otz-dbd-exporter/main/otz-export.user.js`

Open any of the three supported sites and a compact panel appears in the bottom-right corner (`Alt+E` toggles collapse, `Alt+Shift+C` copies the selected entry).

- Filter by name or alias (`billy`, `nurse`, `animatronic`, `skull`)
- Switch between **Compact** and **Full + texts**
- Copy or download **Markdown** or **JSON**
- Export an entire source in one file (`otz-builds-all.md`, `otz-addons-all.md`, `otz-characters-all.md`)
- Copy the full perk index on `otzdarva-builds.com`

### Python CLI

Standard library only (Python 3.11+):

```powershell
# Check source availability, conditional cache (304), and schema health
python otz_export.py check
python otz_export.py check --offline --json

# Universal character pack (works for killers and survivors across all sources)
python otz_export.py pack animatronic -o animatronic.md
python otz_export.py pack The Judgment -o judgement.md
python otz_export.py pack dwight
python otz_export.py pack judgement --format json -o judgement.json

# Individual sources
python otz_export.py list --source builds
python otz_export.py list --source addons
python otz_export.py list --source characters --side survivors

python otz_export.py build trapper --style full --copy
python otz_export.py addons trapper --tier S,A --style full
python otz_export.py characters "skull merchant" --style full
python otz_export.py perks --query hex -o perks-hex.md
python otz_export.py search "anti-loop"

# Bulk export and bundles
python otz_export.py bundle --include all -o all.md
python otz_export.py export --out export --what all --json
```

Multi-word names do not require quotes (`pack skull merchant`). Name lookup runs in three steps: exact match -> substring -> fuzzy match (`difflib`, cutoff `0.82`), handling spelling differences between sites (for example, `The Judgment` vs `Judgement`).

On Windows, `otz.cmd` forwards arguments straight to `otz_export.py`.

## Caching and TLS

- Cache directory: `.cache/` next to `otz_export.py` (6-hour TTL).
- Sidecar metadata (`*.meta.json`) stores `ETag`, `Last-Modified`, `sha256`, and `fetched_at`. On `--refresh` or `check`, unchanged files return HTTP `304 Not Modified` without re-downloading.
- When offline, stale cache files are reused with a warning.
- If Python reports `CERTIFICATE_VERIFY_FAILED` on Windows (outdated bundled `certifi`), install `truststore`:
  `python -m pip install truststore`

## Notes on Exported Values

- **Build alternatives**: badges like `+2` on the site are just counts over `alts[]`. Every alternative is exported inline (`alt: ...`).
- **Perk score** in `character-info` (for example, `THWACK! (444)`): the site's internal ranking value (`1-999`, higher ranks higher).

## Verification

Python and JavaScript renderers are kept byte-identical across 15 parity cases plus jsdom UI smoke tests:

```powershell
ruff check .
npm install
npm test
```

## License

[MIT](./LICENSE)
