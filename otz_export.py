#!/usr/bin/env python3
"""Export Otzdarva's Dead by Daylight data into LLM-ready Markdown.

Three public sources, no auth, read-only GET:

    otzdarva-builds.com/data/{builds,profiles,scrape}.json
        killer/survivor builds: perks + alternatives + notes + perk texts
    otz-addon-tierlist.pages.dev
        add-on tier list: S/A/B/C/D, Otz's comment and in-game text per add-on
    otzdarva.com/dbd/character-info/__data.json
        character info: difficulty, speed, terror radius, stealth, Otz's take

Examples:
    python otz_export.py list
    python otz_export.py build trapper --copy
    python otz_export.py bundle --include builds,addons,characters -o dbd.md
    python otz_export.py addons trapper --style full
    python otz_export.py characters --side survivors
    python otz_export.py export --out export --what all
    python otz_export.py perks --side killers --query hex
    python otz_export.py search "anti-loop"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar
from urllib.parse import unquote

__version__ = "2.1.0"

BASE = "https://otzdarva-builds.com"
ENDPOINTS = {
    "builds": "/data/builds.json",
    "profiles": "/data/profiles.json",
    "meta": "/data/scrape.json",
}
TIER_URL = "https://otz-addon-tierlist.pages.dev/"
CHARINFO_URL = "https://otzdarva.com/dbd/character-info/__data.json"
# strongest -> detrimental, left to right on the tier list page
TIER_SCALE = [
    ("strongest", "S"),
    ("good", "A"),
    ("decent", "B"),
    ("almost-no-effect", "C"),
    ("detrimental", "D"),
]
CACHE_DIR = Path(__file__).resolve().parent / ".cache"
CACHE_TTL = 6 * 3600
SIDES = ("killers", "survivors")


# --------------------------------------------------------------------------- net

def _install_trust_store() -> None:
    """Use the OS certificate store: certifi bundles shipped with some Python
    builds reject this site's chain as expired, while the Windows store (and
    therefore curl) accepts it."""
    try:
        import truststore  # type: ignore

        truststore.inject_into_ssl()
    except (ImportError, OSError, RuntimeError):
        return


def _fetch(
    url: str,
    etag: str | None = None,
    last_modified: str | None = None,
) -> tuple[int, bytes | None, dict[str, str]]:
    _install_trust_store()
    headers = {
        "User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) otz-dbd-exporter/{__version__}",
        "Accept": "application/json,*/*",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            if resp.status != 200:
                raise RuntimeError(f"{url} -> HTTP {resp.status}")
            resp_headers = {
                "etag": resp.headers.get("ETag") or "",
                "last_modified": resp.headers.get("Last-Modified") or "",
            }
            return 200, resp.read(), resp_headers
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return 304, None, {
                "etag": exc.headers.get("ETag") or (etag or ""),
                "last_modified": exc.headers.get("Last-Modified") or (last_modified or ""),
            }
        raise


def _cache_path(name: str, suffix: str = ".json") -> Path:
    return CACHE_DIR / f"{name}{suffix}"


def _meta_path(name: str) -> Path:
    return CACHE_DIR / f"{name}.meta.json"


def _read_meta(name: str) -> dict:
    path = _meta_path(name)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_meta(name: str, meta: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _meta_path(name).write_text(json.dumps(meta, indent=2), encoding="utf-8")


def cached(name: str, url: str, refresh: bool = False, ttl: int = CACHE_TTL, suffix: str = ".json") -> bytes:
    """Download once per TTL with conditional ETag/Last-Modified requests; fall back to stale cache offline."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = _cache_path(name, suffix)
    fresh = target.exists() and (time.time() - target.stat().st_mtime) < ttl
    if refresh or not fresh:
        prev_meta = _read_meta(name) if target.exists() else {}
        try:
            status, payload, headers = _fetch(
                url,
                etag=prev_meta.get("etag") or None,
                last_modified=prev_meta.get("last_modified") or None,
            )
            now_iso = datetime.now(tz=UTC).isoformat()
            if status == 304 and target.exists():
                os.utime(target, None)
                prev_meta.update(
                    {
                        "url": url,
                        "etag": headers.get("etag") or prev_meta.get("etag", ""),
                        "last_modified": headers.get("last_modified") or prev_meta.get("last_modified", ""),
                        "fetched_at": now_iso,
                        "last_status": 304,
                    }
                )
                _write_meta(name, prev_meta)
            elif payload is not None:
                target.write_bytes(payload)
                _write_meta(
                    name,
                    {
                        "url": url,
                        "etag": headers.get("etag", ""),
                        "last_modified": headers.get("last_modified", ""),
                        "fetched_at": now_iso,
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "bytes": len(payload),
                        "last_status": 200,
                    },
                )
        except (urllib.error.URLError, RuntimeError) as exc:
            if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
                exc = RuntimeError(
                    f"TLS verification failed ({exc}). Install the OS trust store bridge: "
                    "python -m pip install truststore"
                )
            if not target.exists():
                raise SystemExit(f"cannot download {url}: {exc}") from exc
            print(f"[warn] {name}: offline, using stale cache ({exc})", file=sys.stderr)
    return target.read_bytes()


def load_data(refresh: bool = False, ttl: int = CACHE_TTL) -> dict:
    """Fetch (or reuse cached) builds/profiles/scrape JSON."""
    data: dict = {}
    for name, path in ENDPOINTS.items():
        raw = cached(name, BASE + path, refresh, ttl)
        try:
            data[name] = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{BASE + path}: invalid JSON ({exc})") from exc
    return data


# ------------------------------------------------------------------- html -> md

class _HtmlToMarkdown(HTMLParser):
    """Minimal DBD-wiki HTML -> Markdown (bold, italics, bullet lists, paragraphs)."""

    BOLD: ClassVar[frozenset[str]] = frozenset({"b", "strong"})
    ITALIC: ClassVar[frozenset[str]] = frozenset({"i", "em"})
    BLOCK_END: ClassVar[frozenset[str]] = frozenset(
        {"p", "div", "ul", "ol", "li", "h1", "h2", "h3", "table", "tr"}
    )
    SKIP: ClassVar[frozenset[str]] = frozenset({"script", "style"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0
        self._open_markers: list[str] = []
        self._muted = {"*": 0, "**": 0}

    def _push(self, marker: str) -> None:
        """Emit an emphasis marker; nested emphasis is flattened to avoid `***`."""
        if self._open_markers:
            self._muted[marker] += 1
        else:
            self.out.append(marker)
            self._open_markers.append(marker)

    def _pop(self, marker: str) -> None:
        if self._muted[marker] > 0:
            self._muted[marker] -= 1
            return
        self.out.append(marker)
        if self._open_markers and self._open_markers[-1] == marker:
            self._open_markers.pop()

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag in {"br", "p", "div"}:
            self.out.append("\n")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in {"ul", "ol", "tr"}:
            self.out.append("\n")
        elif tag in self.BOLD:
            self._push("**")
        elif tag in self.ITALIC:
            self._push("*")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK_END:
            self.out.append("\n")
        elif tag in self.BOLD:
            self._pop("**")
        elif tag in self.ITALIC:
            self._pop("*")


    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.out.append(data)

    def markdown(self) -> str:
        text = "".join(self.out).replace("\xa0", " ")
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"\*\*(\s*)\*\*", r"\1", text)
        return text.strip()


def html_to_md(html: str) -> str:
    if not html:
        return ""
    parser = _HtmlToMarkdown()
    parser.feed(html)
    parser.close()
    return parser.markdown()


# ---------------------------------------------------------------------- helpers

def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "item"


def patch_label(data: dict) -> str:
    other = (data["meta"].get("other") or {}) if isinstance(data["meta"], dict) else {}
    patch = other.get("patchNumber") or "unknown"
    stamp = other.get("scrapeRequestUNIX")
    when = ""
    if isinstance(stamp, (int, float)) and stamp > 0:
        when = datetime.fromtimestamp(stamp, tz=UTC).strftime("%Y-%m-%d")
    return f"patch {patch}" + (f" ({when})" if when else "")


def find_character(data: dict, query: str, side: str | None = None) -> tuple[str, dict]:
    """Resolve a character by name / alias / slug: exact, substring, then typo-tolerant."""
    q = query.strip().lower()
    sides = [side] if side else list(SIDES)
    candidates: list[tuple[str, dict, int]] = []
    for s in sides:
        for char in data["profiles"].get(s, []):
            names = [char.get("name", ""), *list(char.get("aliases") or [])]
            for alias in names:
                a = alias.lower()
                if a == q:
                    return s, char
                if q and q in a:
                    candidates.append((s, char, len(a) - len(q)))
    if candidates:
        candidates.sort(key=lambda item: item[2])
        side_name, char, _ = candidates[0]
        return side_name, char

    scored = [
        (max(SequenceMatcher(None, _norm_name(query), _norm_name(n)).ratio() for n in names), s, char)
        for s in sides
        for char in data["profiles"].get(s, [])
        for names in [[char.get("name", ""), *list(char.get("aliases") or [])]]
    ]
    scored.sort(key=lambda item: item[0], reverse=True)
    if scored and scored[0][0] >= 0.82:
        return scored[0][1], scored[0][2]

    known = ", ".join(c["name"] for s in sides for c in data["profiles"].get(s, []))
    raise SystemExit(f"no character matches {query!r}. Known: {known}")


def match_build(char: dict, query: str | None) -> list[dict]:
    builds = char.get("builds") or []
    if not query:
        return builds
    q = query.strip().lower()
    exact = [b for b in builds if b.get("name", "").lower() == q]
    if exact:
        return exact
    partial = [b for b in builds if q in b.get("name", "").lower()]
    if not partial:
        names = ", ".join(b.get("name", "?") for b in builds)
        raise SystemExit(f"no build matches {query!r} for {char.get('name')}. Builds: {names}")
    return partial


def perk_line(perk: dict) -> str:
    owner = (perk.get("obtainment") or "").strip()
    line = f"- **{perk['name']}**" + (f" ({owner})" if owner else "")
    alts = [a.get("name", "") for a in perk.get("alts") or [] if a.get("name")]
    if alts:
        line += " · alt: " + ", ".join(alts)
    return line


def perk_details(perk: dict, level: int) -> list[str]:
    owner = (perk.get("obtainment") or "").strip()
    head = "#" * min(level, 6)
    body = html_to_md(perk.get("description", ""))
    lines = [f"{head} {perk['name']}" + (f" — {owner}" if owner else "")]
    if body:
        lines += ["", body]
    for alt in perk.get("alts") or []:
        alt_body = html_to_md(alt.get("description", ""))
        alt_owner = (alt.get("obtainment") or "").strip()
        lines += ["", f"*alt:* **{alt.get('name', '?')}**" + (f" ({alt_owner})" if alt_owner else "")]
        if alt_body:
            lines += ["", alt_body]
    return lines


# --------------------------------------------------------------------- renderers

def render_character(
    char: dict,
    side: str,
    style: str = "compact",
    level: int = 1,
    notes: bool = True,
    data: dict | None = None,
) -> str:
    head = "#" * min(level, 6)
    side_label = "Killer" if side == "killers" else "Survivor"
    aliases = [a for a in (char.get("aliases") or []) if a != char.get("name")]
    builds = char.get("builds") or []

    meta = [f"Source: {BASE}/{side}", f"Side: {side_label}"]
    if data:
        meta.append(patch_label(data))
    meta.append(f"Exported: {datetime.now().strftime('%Y-%m-%d')}")
    if aliases:
        meta.append("Also known as: " + ", ".join(aliases))
    meta.append(f"Builds: {len(builds)}")

    lines = [f"{head} {char.get('name', '?')} — Otzdarva {side_label.lower()} builds", ""]
    lines += [" · ".join(meta), ""]

    for index, build in enumerate(builds, start=1):
        lines += [f"{'#' * min(level + 1, 6)} {index}. {build.get('name', 'unnamed build')}", ""]
        perks = build.get("perks") or []
        lines += [perk_line(p) for p in perks]
        if notes and build.get("notes"):
            lines += ["", "**Notes**"]
            lines += [f"- {n}" for n in build["notes"]]
        if style == "full":
            for perk in perks:
                lines += ["", *perk_details(perk, level + 2)]
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_bundle(data: dict, side: str | None = None, style: str = "compact") -> str:
    sides = [side] if side else list(SIDES)
    title = "Otzdarva Builds — Dead by Daylight"
    if side:
        title += " — " + ("killers" if side == "killers" else "survivors")
    total = sum(len(c.get("builds") or []) for s in sides for c in data["profiles"].get(s, []))
    chars = sum(len(data["profiles"].get(s, [])) for s in sides)
    lines = [
        f"# {title}",
        "",
        f"Source: {BASE} · {patch_label(data)} · exported {datetime.now().strftime('%Y-%m-%d')}",
        f"Scope: {chars} archetypes/characters, {total} builds, style={style}",
        "",
        "Format: each build lists its 4 perks with the character that unlocks the perk in",
        "parentheses, then alternative perks and Otzdarva's notes.",
        "",
    ]
    for s in sides:
        for char in data["profiles"].get(s, []):
            lines.append(render_character(char, s, style=style, level=2, data=data))
    return "\n".join(lines).strip() + "\n"


def render_perk_index(data: dict, side: str | None = None) -> str:
    sides = [side] if side else list(SIDES)
    lines = [
        "# DBD perk index (Otzdarva Builds mirror)",
        "",
        f"{patch_label(data)} · exported {datetime.now().strftime('%Y-%m-%d')}",
        "",
    ]
    for s in sides:
        perks = data["meta"].get(s, {}).get("perks") or []
        lines += [f"## {s.capitalize()} perks ({len(perks)})", ""]
        for perk in sorted(perks, key=lambda p: p.get("name", "").lower()):
            owner = (perk.get("obtainment") or "").strip()
            lines += [f"### {perk.get('name', '?')}" + (f" — {owner}" if owner else ""), ""]
            body = html_to_md(perk.get("description", ""))
            if body:
                lines += [body, ""]
    return "\n".join(lines).strip() + "\n"


# ------------------------------------------------------- source: add-on tier list

class _AddonTierParser(HTMLParser):
    """Reads div.killerGroup > div.addon-back.<tier> blocks of the tier list page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.killers: list[dict] = []
        self._killer: dict | None = None
        self._addon: dict | None = None
        self._addon_depth: int | None = None
        self._group_depth: int | None = None
        self._depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "div":
            self._depth += 1
        a = {key: (value or "") for key, value in attrs}
        classes = a.get("class", "").split()
        if tag == "div" and "killerGroup" in classes:
            self._killer = {"name": "", "addons": []}
            self.killers.append(self._killer)
            self._group_depth = self._depth
        elif tag == "img" and self._killer is not None and self._addon is None:
            if "/killers/" in a.get("src", ""):
                self._killer["name"] = a.get("alt", "").strip()
        elif tag == "div" and "addon-back" in classes:
            tier = next((c for c in classes if c != "addon-back"), "")
            self._addon = {"name": "", "tier": tier, "comment": "", "description": ""}
            self._addon_depth = self._depth
        elif tag == "div" and self._addon is not None:
            if "addon-desc" in classes and a.get("data-comment"):
                self._addon["description"] = unquote(a["data-comment"])
            elif "addon" in classes and a.get("data-comment"):
                self._addon["comment"] = a["data-comment"]
        elif tag == "img" and self._addon is not None and not self._addon["name"]:
            if "/addons/" in a.get("src", ""):
                self._addon["name"] = a.get("alt", "").strip()

    def handle_endtag(self, tag: str) -> None:
        if tag != "div":
            return
        if self._addon is not None and self._addon_depth is not None and self._depth <= self._addon_depth:
            if self._addon["name"] and self._killer is not None:
                self._killer["addons"].append(self._addon)
            self._addon = None
            self._addon_depth = None
        elif self._addon is None and self._group_depth is not None and self._depth <= self._group_depth:
            self._killer = None
            self._group_depth = None
        self._depth -= 1


def _split_names(raw: str) -> tuple[str, list[str]]:
    """The tier list packs a killer's aliases into one alt: "Springtrap,Animatronic"."""
    parts = [part.strip() for part in (raw or "").split(",") if part.strip()]
    return (parts[0] if parts else ""), parts[1:]


def load_addons(refresh: bool = False) -> dict:
    html = cached("addon-tierlist", TIER_URL, refresh, suffix=".html").decode("utf-8", "replace")
    parser = _AddonTierParser()
    parser.feed(html)
    killers = []
    for entry in parser.killers:
        name, aliases = _split_names(entry["name"])
        if name and entry["addons"]:
            killers.append({"name": name, "aliases": aliases, "addons": entry["addons"]})
    if not killers:
        raise SystemExit(f"{TIER_URL}: no add-on cards found (page layout changed?)")
    return {"killers": killers, "total": sum(len(k["addons"]) for k in killers)}


def _norm_name(value: str) -> str:
    return re.sub(r"^the\s+", "", (value or "").strip().lower())


def name_matches(query: str, candidates: list[str], cutoff: float = 0.82) -> bool:
    """Exact, then substring, then close-enough: sources disagree on spelling
    (builds say "The Judgment", the tier list says "Judgement")."""
    wanted = _norm_name(query)
    if not wanted:
        return False
    for name in candidates:
        if _norm_name(name) == wanted or wanted in _norm_name(name):
            return True
    return any(
        SequenceMatcher(None, wanted, _norm_name(name)).ratio() >= cutoff for name in candidates
    )


def join_name(value: str | list[str] | None) -> str | None:
    """argparse nargs="+": let `build The Judgment` work without quotes."""
    if value is None:
        return None
    if isinstance(value, list):
        return " ".join(value).strip() or None
    return value.strip() or None


def tier_letter(slug: str) -> str:
    return dict(TIER_SCALE).get(slug, slug.upper() if slug else "?")


def _killer_names(entry: dict) -> list[str]:
    return [entry["name"], *(entry.get("aliases") or [])]


def render_addons(
    data: dict,
    style: str = "compact",
    killer: str | None = None,
    tiers: list[str] | None = None,
    level: int = 1,
) -> str:
    killers = data["killers"]
    if killer:
        killers = [k for k in killers if name_matches(killer, _killer_names(k))]
        if not killers:
            known = ", ".join(k["name"] for k in data["killers"])
            raise SystemExit(f"no add-on list for {killer!r}. Known: {known}")

    tier_slugs: set[str] | None = None
    if tiers:
        requested = {t.strip().lower() for t in tiers}
        tier_slugs = {
            slug for slug, letter in TIER_SCALE if slug in requested or letter.lower() in requested
        }
        if not tier_slugs:
            raise SystemExit(
                "unknown tier; use S/A/B/C/D or " + ", ".join(slug for slug, _ in TIER_SCALE)
            )

    head = "#" * min(level, 6)
    title = (
        f"{killers[0]['name']} — Otz add-on tier list"
        if len(killers) == 1
        else "Otz's Killer Add-on Tier List (all killers)"
    )
    count = sum(len(k["addons"]) for k in killers)
    scope = (
        f"{count} add-ons"
        if len(killers) == 1
        else f"{len(killers)} killers, {count} add-ons"
    )
    lines = [
        f"{head} {title}",
        "",
        f"Source: {TIER_URL} · Exported: {datetime.now().strftime('%Y-%m-%d')} · {scope}",
        "",
        "Scale: S = strongest, A = good, B = decent, C = almost no effect, D = detrimental.",
        "Within a tier, add-ons are ordered best to worst (left to right on the site).",
        "",
    ]

    for entry in killers:
        addons = entry["addons"]
        lines += [f"{'#' * min(level + 1, 6)} {entry['name']} ({len(addons)} add-ons)", ""]
        for slug, letter in TIER_SCALE:
            if tier_slugs is not None and slug not in tier_slugs:
                continue
            group = [a for a in addons if a["tier"] == slug]
            if not group:
                continue
            lines += [
                f"{'#' * min(level + 2, 6)} {letter} — {slug.replace('-', ' ')} ({len(group)})",
                "",
            ]
            for index, addon in enumerate(group, start=1):
                if style == "full":
                    lines += [f"{'#' * min(level + 3, 6)} {index}. {addon['name']}", ""]
                    comment = html_to_md(addon["comment"])
                    # the comment is prefixed with the add-on's own name in bold
                    comment = re.sub(
                        r"^\*\*\s*" + re.escape(addon["name"]) + r"\s*\*\*\s*:\s*",
                        "",
                        comment,
                        flags=re.IGNORECASE,
                    ).strip()
                    if comment:
                        lines += [f"Otz: {comment}", ""]
                    description = html_to_md(addon["description"])
                    if description:
                        lines += [description, ""]
                else:
                    lines.append(f"- **{addon['name']}**")
            if style == "compact":
                lines.append("")
    return "\n".join(lines).strip() + "\n"


# ------------------------------------------------------ source: character info

def _resolve_devalue(array: list, index: int, memo: dict) -> object:
    """SvelteKit ships devalue: every value is an element, references are indices."""
    if index in memo:
        return memo[index]
    value = array[index]
    if isinstance(value, dict):
        out: dict = {}
        memo[index] = out
        for key, ref in value.items():
            out[key] = _resolve_devalue(array, ref, memo) if isinstance(ref, int) else ref
        return out
    if isinstance(value, list):
        items: list = []
        memo[index] = items
        for ref in value:
            items.append(_resolve_devalue(array, ref, memo) if isinstance(ref, int) else ref)
        return items
    memo[index] = value
    return value


def portable_text(blocks: list | None) -> str:
    """Sanity portable-text blocks -> plain Markdown."""
    if not blocks:
        return ""
    out: list[str] = []
    for block in blocks:
        if not isinstance(block, dict) or block.get("_type") != "block":
            continue
        marks = {m.get("_key"): m for m in block.get("markDefs") or []}
        parts: list[str] = []
        for child in block.get("children") or []:
            text = child.get("text", "")
            child_marks = child.get("marks") or []
            if text.strip() != "---":
                for mark in child_marks:
                    if mark == "strong":
                        text = f"**{text}**"
                    elif mark == "em":
                        text = f"*{text}*"
                    elif mark in marks and marks[mark].get("href"):
                        text = f"[{text}]({marks[mark]['href']})"
            parts.append(text)
        line = "".join(parts).strip()
        if line and line != "---":
            out.append(line)
    return "\n\n".join(out)


def load_characters(refresh: bool = False) -> dict:
    raw = cached("character-info", CHARINFO_URL, refresh)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{CHARINFO_URL}: invalid JSON ({exc})") from exc

    root = None
    for node in payload.get("nodes") or []:
        if isinstance(node, dict) and node.get("type") == "data" and node.get("data"):
            root = _resolve_devalue(node["data"], 0, {})
            break
    if not isinstance(root, dict):
        raise SystemExit(f"{CHARINFO_URL}: unexpected payload shape")

    perks = {perk["_id"]: perk for perk in root.get("perks") or [] if perk.get("_id")}
    characters = root.get("characters") or {}
    data: dict = {"section": root.get("section") or {}, "perks": list(perks.values())}
    for side in SIDES:
        records = []
        for record in characters.get(side) or []:
            entry = dict(record)
            owned = []
            for ref in record.get("perks") or []:
                perk = perks.get(ref.get("_ref")) if isinstance(ref, dict) else None
                if perk:
                    owned.append(perk)
            entry["perkData"] = owned
            records.append(entry)
        records.sort(key=lambda c: c.get("inGameOrder") or 0)
        data[side] = records
    if not data["killers"] and not data["survivors"]:
        raise SystemExit(f"{CHARINFO_URL}: no characters in payload")
    return data


def _character_facts(entry: dict) -> list[str]:
    facts: list[str] = []
    if entry.get("difficulty"):
        facts.append(f"Difficulty: {entry['difficulty']}")
    if entry.get("speed"):
        facts.append(f"Speed: {entry['speed']}")
    if entry.get("terrorRadius"):
        facts.append(f"Terror radius: {entry['terrorRadius']}")
    if entry.get("stealth"):
        facts.append(f"Stealth rating: {entry['stealth']}")
    if entry.get("loudnessHealthy") or entry.get("loudnessInjured"):
        healthy = entry.get("loudnessHealthy") or "?"
        injured = entry.get("loudnessInjured") or "?"
        facts.append(f"Loudness: {healthy} (healthy) / {injured} (injured)")
    if entry.get("unlockPriority") is not None:
        facts.append(f"Unlock priority: {entry['unlockPriority']}")
    available = entry.get("availableIn") or ""
    if available or entry.get("cost"):
        facts.append("Available in: " + " · ".join(p for p in (available, entry.get("cost")) if p))
    if entry.get("licensed") is not None:
        facts.append(f"Licensed: {'yes' if entry['licensed'] else 'no'}")
    return facts


def render_characters(
    data: dict, style: str = "compact", side: str | None = None, level: int = 1, name: str | None = None
) -> str:
    sides = [side] if side else list(SIDES)
    entries: list[tuple[str, dict]] = [(s, c) for s in sides for c in data.get(s) or []]
    if name:
        entries = [(s, c) for s, c in entries if name_matches(name, [c.get("name", "")])]
        if not entries:
            known = ", ".join(c.get("name", "?") for s in sides for c in data.get(s) or [])
            raise SystemExit(f"no character matches {name!r}. Known: {known}")

    head = "#" * min(level, 6)
    title = (
        f"{entries[0][1]['name']} — Otz character info"
        if name and entries
        else "Otz's Dead by Daylight character info"
    )
    lines = [
        f"{head} {title}",
        "",
        (
            f"Source: https://otzdarva.com/dbd/character-info · "
            f"Exported: {datetime.now().strftime('%Y-%m-%d')} · "
            f"{len(entries)} character{'s' if len(entries) != 1 else ''}"
        ),
        "",
        "Perk score = the site's ranking value (1–999); higher numbers rank higher in",  # noqa: RUF001
        "Otz's perk ordering.",
        "",
    ]
    intro = portable_text((data.get("section") or {}).get("description"))
    if intro and not name:
        lines += ["> " + intro.replace("\n\n", "\n> "), ""]

    for side_name, entry in entries:
        label = "Killer" if side_name == "killers" else "Survivor"
        lines += [f"{'#' * min(level + 1, 6)} {entry.get('name', '?')} ({label})", ""]
        facts = _character_facts(entry)
        lines += [f"- {fact}" for fact in facts]
        perks = entry.get("perkData") or []
        if perks and style == "compact":
            listed = ", ".join(f"{p['name']} ({p.get('value')})" for p in perks)
            lines.append(f"- Perks: {listed}")
        elif perks:
            lines += ["", "**Perks**"]
            lines += [f"- {p['name']} — score {p.get('value')}" for p in perks]
        lines.append("")
        take = portable_text(entry.get("otzdarvaComment"))
        if take:
            lines += ["**Otz's take**", "", take, ""]
        if style == "full":
            links = [
                f"- Guide: {entry['mostRecentGuideUrl']}" if entry.get("mostRecentGuideUrl") else "",
                f"- Add-on breakdown: {entry['addOnBreakdownUrl']}" if entry.get("addOnBreakdownUrl") else "",
            ]
            links = [line for line in links if line]
            if links:
                lines += [*links, ""]
    return "\n".join(lines).strip() + "\n"


# -------------------------------------------------------------------- clipboard

def copy_to_clipboard(text: str) -> bool:
    payload = text.encode("utf-8")
    try:
        import pyperclip  # type: ignore

        pyperclip.copy(text)
        return True
    except (ImportError, OSError, RuntimeError):
        pass
    try:
        if sys.platform == "win32":
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    (
                        "[Console]::InputEncoding=[Text.Encoding]::UTF8;"
                        "Set-Clipboard -Value ([Console]::In.ReadToEnd())"
                    ),
                ],
                input=payload,
                check=True,
                timeout=20,
            )
            return True
        if sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=payload, check=True, timeout=20)
            return True
        subprocess.run(
            ["xclip", "-selection", "clipboard"], input=payload, check=True, timeout=20
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def emit(text: str, args: argparse.Namespace) -> None:
    out_file = getattr(args, "output", None)
    if out_file:
        path = Path(out_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"written {len(text):,} chars -> {path}")
        return
    if getattr(args, "copy", False):
        if copy_to_clipboard(text):
            print(f"copied {len(text):,} chars to clipboard")
            return
        print("[warn] clipboard unavailable, printing instead", file=sys.stderr)
    sys.stdout.write(text)


def emit_json(payload: object, args: argparse.Namespace) -> None:
    emit(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", args)


# --------------------------------------------------------------- source registry

@dataclass(frozen=True)
class SourceSpec:
    name: str
    label: str
    urls: tuple[tuple[str, str, str], ...]
    load: Callable[[bool], dict]
    summarize: Callable[[dict], dict]


def _summarize_builds(data: dict) -> dict:
    profiles = data.get("profiles") or {}
    killers = profiles.get("killers") or []
    survivors = profiles.get("survivors") or []
    total_builds = sum(len(c.get("builds") or []) for c in killers + survivors)
    if len(killers) < 10 or len(survivors) < 1:
        raise ValueError(f"unexpected builds schema: {len(killers)} killers, {len(survivors)} survivors")
    return {
        "patch": patch_label(data),
        "killers": len(killers),
        "survivors": len(survivors),
        "builds": total_builds,
    }


def _summarize_addons(data: dict) -> dict:
    killers = data.get("killers") or []
    total = int(data.get("total") or 0)
    if len(killers) < 10 or total < 100:
        raise ValueError(f"unexpected add-ons schema: {len(killers)} killers, {total} add-ons")
    return {"killers": len(killers), "addons": total}


def _summarize_characters(data: dict) -> dict:
    killers = data.get("killers") or []
    survivors = data.get("survivors") or []
    perks = data.get("perks") or []
    if len(killers) < 10 or len(survivors) < 10 or len(perks) < 100:
        raise ValueError(
            f"unexpected character-info schema: {len(killers)} killers, "
            f"{len(survivors)} survivors, {len(perks)} perks"
        )
    return {"killers": len(killers), "survivors": len(survivors), "perks": len(perks)}


SOURCES: dict[str, SourceSpec] = {
    "builds": SourceSpec(
        name="builds",
        label="otzdarva-builds.com",
        urls=tuple((name, BASE + path, ".json") for name, path in ENDPOINTS.items()),
        load=load_data,
        summarize=_summarize_builds,
    ),
    "addons": SourceSpec(
        name="addons",
        label="otz-addon-tierlist.pages.dev",
        urls=(("addon-tierlist", TIER_URL, ".html"),),
        load=load_addons,
        summarize=_summarize_addons,
    ),
    "characters": SourceSpec(
        name="characters",
        label="otzdarva.com/dbd/character-info",
        urls=(("character-info", CHARINFO_URL, ".json"),),
        load=load_characters,
        summarize=_summarize_characters,
    ),
}


# ------------------------------------------------------------------------ commands

def cmd_list(data: dict, args) -> None:
    source = getattr(args, "source", "builds")
    if source == "addons":
        cmd_addons_list(data, args)
        return
    if source == "characters":
        cmd_characters_list(data, args)
        return
    sides = [args.side] if args.side else list(SIDES)
    if args.json:
        payload = {
            s: [{"name": c["name"], "builds": [b["name"] for b in c.get("builds") or []]} for c in data["profiles"].get(s, [])]
            for s in sides
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    print(f"Otzdarva Builds · {patch_label(data)}\n")
    for s in sides:
        chars = data["profiles"].get(s, [])
        total = sum(len(c.get("builds") or []) for c in chars)
        print(f"{s.upper()} — {len(chars)} entries, {total} builds")
        for char in chars:
            aliases = [a for a in (char.get("aliases") or []) if a != char.get("name")]
            suffix = f"  [{', '.join(aliases)}]" if aliases else ""
            print(f"  {char['name']:<28} {len(char.get('builds') or []):>2} builds{suffix}")
        print()


def cmd_build(data: dict, args) -> None:
    side, char = find_character(data, join_name(args.character), args.side)
    builds = match_build(char, args.build)
    if args.build:
        char = {**char, "builds": builds}
    if getattr(args, "format", "md") == "json":
        emit_json({"side": side, **char}, args)
        return
    text = render_character(char, side, style=args.style, data=data, notes=not args.no_notes)
    emit(text, args)


def cmd_bundle(data: dict, args) -> None:
    names = parse_list(args.include)
    parts = []
    for name in names:
        if name == "builds":
            parts.append(render_bundle(data["builds"], args.side, args.style))
        elif name == "addons":
            parts.append(render_addons(data["addons"], style=args.style))
        elif name == "characters":
            parts.append(render_characters(data["characters"], style=args.style, side=args.side))
    emit("\n".join(parts).strip() + "\n", args)


def _match_pack_targets(data: dict, query: str, side: str | None) -> tuple[str | None, list[str], tuple[str, dict] | None, list[dict], list[tuple[str, dict]]]:
    """Resolve a character across all loaded sources without requiring presence in builds."""
    seed_names = [query]
    build_hit: tuple[str, dict] | None = None
    canonical: str | None = None

    if "builds" in data:
        builds_data = data["builds"]
        sides = [side] if side else list(SIDES)
        try:
            b_side, b_char = find_character(builds_data, query, side)
            build_hit = (b_side, b_char)
            canonical = b_char["name"]
            seed_names = [b_char["name"], *(b_char.get("aliases") or [])]
        except SystemExit:
            # Try exact/fuzzy match in other sources before failing.
            _ = sides

    char_hits: list[tuple[str, dict]] = []
    if "characters" in data:
        info = data["characters"]
        sides = [side] if side else list(SIDES)
        char_hits = [
            (s, c)
            for s in sides
            for c in info.get(s) or []
            if any(name_matches(n, [c.get("name", "")]) for n in seed_names)
        ]
        if char_hits and canonical is None:
            canonical = char_hits[0][1]["name"]
            seed_names = [canonical, *seed_names]

    addon_hits: list[dict] = []
    if "addons" in data:
        addon_hits = [
            k
            for k in data["addons"]["killers"]
            if any(name_matches(n, _killer_names(k)) for n in seed_names)
        ]
        if addon_hits and canonical is None:
            canonical = addon_hits[0]["name"]

    return canonical, seed_names, build_hit, addon_hits, char_hits


def cmd_pack(data: dict, args) -> None:
    query = join_name(args.name) or ""
    canonical, _, build_hit, addon_hits, char_hits = _match_pack_targets(data, query, args.side)
    if not build_hit and not addon_hits and not char_hits:
        known: list[str] = []
        if "builds" in data:
            known.extend(c["name"] for s in SIDES for c in data["builds"]["profiles"].get(s, []))
        if "characters" in data:
            known.extend(c["name"] for s in SIDES for c in data["characters"].get(s, []))
        if "addons" in data:
            known.extend(k["name"] for k in data["addons"]["killers"])
        unique = list(dict.fromkeys(known))
        raise SystemExit(f"no character matches {query!r} in any selected source. Known sample: {', '.join(unique[:15])}")

    display_name = canonical or query
    if getattr(args, "format", "md") == "json":
        payload = {
            "query": query,
            "name": display_name,
            "builds": {"side": build_hit[0], **build_hit[1]} if build_hit else None,
            "addons": addon_hits[0] if len(addon_hits) == 1 else (addon_hits or None),
            "character": {"side": char_hits[0][0], **char_hits[0][1]} if len(char_hits) == 1 else (
                [{"side": s, **c} for s, c in char_hits] or None
            ),
        }
        emit_json(payload, args)
        return

    meta_parts = [f"Exported: {datetime.now().strftime('%Y-%m-%d')}"]
    if "builds" in data:
        meta_parts.append(patch_label(data["builds"]))
    meta_parts.append(f"style: {args.style}")

    parts = [
        f"# {display_name} — full Otz pack",
        "",
        (
            "Everything the exporter covers for one character: builds with perk texts, "
            "the add-on tier list with Otz's comments, and character info with perk scores."
        ),
        "",
        (
            f"Sources: https://otzdarva-builds.com/killers · {TIER_URL} · "
            "https://otzdarva.com/dbd/character-info"
        ),
        " · ".join(meta_parts),
        "",
    ]

    if build_hit:
        parts.append(render_character(build_hit[1], build_hit[0], style=args.style, data=data["builds"]))
    elif "builds" in data:
        print(f"[note] no builds entry for {display_name}", file=sys.stderr)

    if addon_hits:
        parts.append(render_addons({"killers": addon_hits}, style=args.style))
    elif "addons" in data:
        print(f"[note] no add-on tier list for {display_name}", file=sys.stderr)

    if char_hits:
        info = data["characters"]
        keep = {c["name"] for _, c in char_hits}
        filtered = {
            **info,
            **{s: [c for c in info.get(s) or [] if c.get("name") in keep] for s in SIDES},
        }
        parts.append(render_characters(filtered, style=args.style, name=char_hits[0][1]["name"]))
    elif "characters" in data:
        print(f"[note] no character-info entry for {display_name}", file=sys.stderr)

    emit("\n".join(part.strip() for part in parts if part is not None) + "\n", args)


def cmd_export(data: dict, args) -> None:
    names = parse_list(args.what)
    out = Path(args.out or "export")
    out.mkdir(parents=True, exist_ok=True)
    sides = [args.side] if args.side else list(SIDES)
    index_lines = [
        "# Otzdarva — export index",
        "",
        f"exported {datetime.now().strftime('%Y-%m-%d')} · style={args.style}",
        "",
    ]
    written = 0

    if "builds" in names:
        builds = data["builds"]
        index_lines += [f"## Builds — {patch_label(builds)}", ""]
        for s in sides:
            (out / s).mkdir(exist_ok=True)
            index_lines += [f"### {s.capitalize()}", ""]
            for char in builds["profiles"].get(s, []):
                text = render_character(char, s, style=args.style, data=builds)
                path = out / s / f"{slugify(char['name'])}.md"
                path.write_text(text, encoding="utf-8")
                written += 1
                index_lines.append(
                    f"- [{char['name']}]({s}/{path.name}) — {len(char.get('builds') or [])} builds"
                )
            index_lines.append("")

    if "addons" in names:
        addons = data["addons"]
        (out / "addons").mkdir(exist_ok=True)
        index_lines += [f"## Add-ons — {addons['total']} across {len(addons['killers'])} killers", ""]
        for entry in addons["killers"]:
            text = render_addons(addons, style=args.style, killer=entry["name"])
            path = out / "addons" / f"{slugify(entry['name'])}.md"
            path.write_text(text, encoding="utf-8")
            written += 1
            best = sum(1 for a in entry["addons"] if a["tier"] in ("strongest", "good"))
            index_lines.append(
                f"- [{entry['name']}](addons/{path.name}) — {len(entry['addons'])} add-ons, {best} S/A"
            )
        index_lines.append("")

    if "characters" in names:
        characters = data["characters"]
        (out / "characters").mkdir(exist_ok=True)
        index_lines += ["## Characters", ""]
        for s in sides:
            for entry in characters.get(s) or []:
                text = render_characters(characters, style=args.style, name=entry["name"])
                path = out / "characters" / f"{s[:-1]}-{slugify(entry['name'])}.md"
                path.write_text(text, encoding="utf-8")
                written += 1
                index_lines.append(
                    f"- [{entry['name']}](characters/{path.name}) — "
                    f"{len(entry.get('perkData') or [])} perks"
                )
            index_lines.append("")

    (out / "index.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    if args.json:
        for name, payload in data.items():
            (out / f"{name}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
            )
    print(f"wrote {written} files + index.md to {out.resolve()}")


def cmd_addons(data: dict, args) -> None:
    killer = join_name(args.killer)
    tiers = args.tier.split(",") if args.tier else None
    if getattr(args, "format", "md") == "json":
        killers = data["killers"]
        if killer:
            killers = [k for k in killers if name_matches(killer, _killer_names(k))]
            if not killers:
                raise SystemExit(f"no add-on list for {killer!r}")
        if tiers:
            req = {t.strip().lower() for t in tiers}
            slugs = {slug for slug, letter in TIER_SCALE if slug in req or letter.lower() in req}
            killers = [
                {**k, "addons": [a for a in k["addons"] if a["tier"] in slugs]}
                for k in killers
            ]
        emit_json({"killers": killers, "total": sum(len(k["addons"]) for k in killers)}, args)
        return
    emit(render_addons(data, style=args.style, killer=killer, tiers=tiers), args)


def cmd_addons_list(data: dict, args) -> None:
    if getattr(args, "json", False):
        emit_json(
            [{"name": k["name"], "aliases": k.get("aliases") or [], "addons": len(k["addons"])} for k in data["killers"]],
            args,
        )
        return
    print(f"Otz add-on tier list · {data['total']} add-ons · {len(data['killers'])} killers\n")
    for entry in data["killers"]:
        counts = [tier_letter(slug) for slug in dict(TIER_SCALE) if any(a['tier'] == slug for a in entry['addons'])]
        print(f"  {entry['name']:<24} {len(entry['addons']):>2} add-ons  tiers: {' '.join(counts)}")


def cmd_characters(data: dict, args) -> None:
    name = join_name(args.name)
    if getattr(args, "format", "md") == "json":
        sides = [args.side] if args.side else list(SIDES)
        entries = [
            {"side": s, **c}
            for s in sides
            for c in data.get(s) or []
            if not name or name_matches(name, [c.get("name", "")])
        ]
        if name and not entries:
            raise SystemExit(f"no character matches {name!r}")
        emit_json(entries[0] if (name and len(entries) == 1) else entries, args)
        return
    emit(render_characters(data, style=args.style, side=args.side, name=name), args)


def cmd_characters_list(data: dict, args) -> None:
    if getattr(args, "json", False):
        sides = [args.side] if args.side else list(SIDES)
        emit_json(
            {s: [{"name": c.get("name"), "difficulty": c.get("difficulty"), "perks": [p["name"] for p in c.get("perkData") or []]} for c in data.get(s) or []] for s in sides},
            args,
        )
        return
    for s in [args.side] if args.side else list(SIDES):
        entries = data.get(s) or []
        print(f"{s.upper()} — {len(entries)} characters")
        for entry in entries:
            facts = [entry.get("difficulty"), entry.get("stealth")]
            facts = [f for f in facts if f]
            perks = ", ".join(p["name"] for p in entry.get("perkData") or [])
            print(f"  {entry.get('name','?'):<26} {' · '.join(facts):<36} {perks}")
        print()


def _format_age(path: Path) -> str:
    if not path.exists():
        return "missing"
    seconds = max(0, int(time.time() - path.stat().st_mtime))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def cmd_check(_data: dict, args) -> None:
    """Check source availability, cache freshness (ETag/Last-Modified), and schema health."""
    names = parse_list(args.sources, default="all")
    report: list[dict] = []
    failed = 0

    for name in names:
        spec = SOURCES[name]
        prev_hashes = {cname: _read_meta(cname).get("sha256", "") for cname, _, _ in spec.urls}
        prev_exists = {cname: _cache_path(cname, suffix).exists() for cname, _, suffix in spec.urls}
        entry: dict = {"source": name, "label": spec.label, "status": "OK", "changed": False, "files": {}}

        try:
            if args.offline:
                missing = [cname for cname, exists in prev_exists.items() if not exists]
                if missing:
                    raise FileNotFoundError(f"cache missing for {', '.join(missing)}")
                loaded = spec.load(False)
                entry["status"] = "CACHED"
            else:
                loaded = spec.load(True)
                new_hashes = {cname: _read_meta(cname).get("sha256", "") for cname, _, _ in spec.urls}
                changed = any(new_hashes[cname] != prev_hashes[cname] for cname in new_hashes)
                entry["changed"] = changed
                entry["status"] = "UPDATED" if changed else "OK"

            entry["summary"] = spec.summarize(loaded)
            for cname, _, suffix in spec.urls:
                meta = _read_meta(cname)
                entry["files"][cname] = {
                    "age": _format_age(_cache_path(cname, suffix)),
                    "last_status": meta.get("last_status"),
                    "bytes": meta.get("bytes"),
                    "etag": bool(meta.get("etag")),
                    "last_modified": meta.get("last_modified") or "",
                }
        except (SystemExit, OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            failed += 1
            entry["status"] = "ERROR"
            entry["error"] = str(exc)

        report.append(entry)

    if args.json:
        print(json.dumps({"ok": failed == 0, "sources": report}, indent=2, ensure_ascii=False))
    else:
        for item in report:
            if item["status"] == "ERROR":
                print(f"[ERROR]   {item['source']:<11} {item['label']} -> {item['error']}")
                continue
            summary = ", ".join(f"{k}={v}" for k, v in item["summary"].items())
            ages = ", ".join(
                f"{fname}:{meta['age']}(http={meta['last_status'] or 'cached'})"
                for fname, meta in item["files"].items()
            )
            print(f"[{item['status']:<7}] {item['source']:<11} {summary} | {ages}")
        print(f"\n{'ALL HEALTHY' if failed == 0 else f'{failed} source(s) failed'}")

    if failed:
        raise SystemExit(1)


def cmd_perks(data: dict, args) -> None:
    if args.query:
        q = args.query.lower()
        sides = [args.side] if args.side else list(SIDES)
        hits = []
        for s in sides:
            for perk in data["meta"].get(s, {}).get("perks") or []:
                blob = f"{perk.get('name','')} {perk.get('obtainment','')} {html_to_md(perk.get('description',''))}".lower()
                if q in blob:
                    hits.append((s, perk))
        lines = [f"# Perk search: {args.query!r}", ""]
        for _s, perk in sorted(hits, key=lambda h: h[1].get("name", "").lower()):
            owner = (perk.get("obtainment") or "").strip()
            lines += [f"### {perk.get('name','?')}" + (f" — {owner}" if owner else ""), ""]
            lines += [html_to_md(perk.get("description", "")), ""]
        emit("\n".join(lines).strip() + "\n", args)
        print(f"{len(hits)} perks matched", file=sys.stderr)
        return
    emit(render_perk_index(data, args.side), args)


def cmd_search(data: dict, args) -> None:
    q = join_name(args.query).lower()
    hits: list[str] = []
    for s in SIDES:
        for char in data["profiles"].get(s, []):
            for build in char.get("builds") or []:
                haystack = " ".join(
                    [build.get("name", "")]
                    + [p.get("name", "") for p in build.get("perks") or []]
                    + [a.get("name", "") for p in build.get("perks") or [] for a in p.get("alts") or []]
                    + list(build.get("notes") or [])
                ).lower()
                if q in haystack:
                    perks = ", ".join(p.get("name", "?") for p in build.get("perks") or [])
                    hits.append(f"[{s[:-1]}] {char['name']} — {build.get('name')}: {perks}")
    for line in hits[: args.limit] or ["no matches"]:
        print(line)
    if len(hits) > args.limit:
        print(f"... {len(hits) - args.limit} more (raise --limit)")


# --------------------------------------------------------------------------- cli

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="otz_export",
        description="Export Otzdarva's DBD builds, add-on tier list and character info as Markdown or JSON.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--refresh", action="store_true", help="ignore the 6h cache and re-download")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_output(sp):
        sp.add_argument("-o", "--output", help="write to this file instead of stdout")
        sp.add_argument("--copy", action="store_true", help="copy result to clipboard")

    def add_format(sp):
        sp.add_argument("--format", choices=("md", "json"), default="md", help="output format (default: md)")

    p = sub.add_parser("check", aliases=["status"], help="check source health, cache freshness, and schema")
    p.add_argument("--sources", default="all", help="builds, addons, characters or all (comma separated)")
    p.add_argument("--offline", action="store_true", help="validate local cache only without network")
    p.add_argument("--json", action="store_true", help="output machine-readable JSON report")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("list", help="list entries from a source (builds, addons, characters)")
    p.add_argument("--source", choices=tuple(SOURCES), default="builds")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("build", help="export one character (or one build) as Markdown or JSON")
    p.add_argument("character", nargs="+", help="killer/survivor name or alias, e.g. trapper, nurse, billy")
    p.add_argument("--build", help="only this build (name or substring)")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--style", choices=("compact", "full"), default="compact",
                   help="compact = names/notes, full = perk descriptions too")
    p.add_argument("--no-notes", action="store_true")
    add_format(p)
    add_output(p)
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("bundle", help="single Markdown file with selected sources")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--style", choices=("compact", "full"), default="compact")
    p.add_argument("--include", default="builds",
                   help="builds, addons, characters or all (comma separated)")
    add_output(p)
    p.set_defaults(func=cmd_bundle)

    p = sub.add_parser("export", help="one Markdown file per entry + index.md")
    p.add_argument("--out", default="export")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--style", choices=("compact", "full"), default="compact")
    p.add_argument("--what", default="builds",
                   help="builds, addons, characters or all (comma separated)")
    p.add_argument("--json", action="store_true", help="also dump the raw sources as JSON")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("pack", help="one file: builds + add-ons + character info for any character")
    p.add_argument("name", nargs="+", help="e.g. animatronic, dwight, skull merchant")
    p.add_argument("--sources", default="all", help="builds, addons, characters or all (comma separated)")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--style", choices=("compact", "full"), default="full")
    add_format(p)
    add_output(p)
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("addons", help="Otz's add-on tier list (S/A/B/C/D + comments)")
    p.add_argument("killer", nargs="*", help="only this killer, e.g. trapper")
    p.add_argument("--tier", help="filter tiers: S,A or strongest,good")
    p.add_argument("--style", choices=("compact", "full"), default="compact",
                   help="full = Otz's comment + in-game description per add-on")
    add_format(p)
    add_output(p)
    p.set_defaults(func=cmd_addons, source="addons")

    p = sub.add_parser("addons-list", help="killers covered by the add-on tier list")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_addons_list, source="addons")

    p = sub.add_parser("characters", help="character info: stats, Otz's take, perk scores")
    p.add_argument("name", nargs="*", help="only this character, e.g. nurse")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--style", choices=("compact", "full"), default="compact")
    add_format(p)
    add_output(p)
    p.set_defaults(func=cmd_characters, source="characters")

    p = sub.add_parser("characters-list", help="characters with difficulty and their perks")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_characters_list, source="characters")

    p = sub.add_parser("perks", help="full perk index (descriptions) or perk search")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--query", help="filter perks by name/owner/description")
    add_output(p)
    p.set_defaults(func=cmd_perks)

    p = sub.add_parser("search", help="grep build names, perks, alternatives and notes")
    p.add_argument("query", nargs="+")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(func=cmd_search)
    return parser


def parse_list(value: str | None, default: str = "builds") -> list[str]:
    if not value:
        return [default]
    items = [item.strip().lower() for item in value.split(",") if item.strip()]
    if "all" in items:
        return list(SOURCES)
    unknown = [item for item in items if item not in SOURCES]
    if unknown:
        raise SystemExit(f"unknown source(s) {unknown}; use {', '.join(SOURCES)} or all")
    return items


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in ("check", "status"):
        args.func({}, args)
        return 0

    explicit = getattr(args, "what", None) or getattr(args, "include", None) or (
        args.sources if args.command == "pack" else None
    )
    names = parse_list(explicit) if explicit else [getattr(args, "source", "builds")]

    multi = args.command in ("bundle", "export", "pack")
    if len(names) == 1 and not multi:
        data = SOURCES[names[0]].load(args.refresh)
    else:
        data = {name: SOURCES[name].load(args.refresh) for name in names}
    args.func(data, args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        # `... | Select-Object -First 2` closes the pipe early; exit quietly.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        raise SystemExit(0) from None
