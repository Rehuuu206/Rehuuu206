"""Render dark_mode.svg and light_mode.svg for Rehan Mulla's GitHub profile card.

Preserves the canonical two-column terminal card layout (ASCII portrait on the
left, terminal developer dashboard on the right) with personal configuration
separated into profile_config.json.

Usage:
    python build.py            # fetch live stats (uses GITHUB_TOKEN / ACCESS_TOKEN if set)
    python build.py --offline  # render from cache/stats.json without API calls
    python build.py --sample   # render sample numbers into preview/
"""

from __future__ import annotations

import argparse
import calendar
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import requests

ROOT = Path(__file__).resolve().parent
CONFIG_FILE = ROOT / "profile_config.json"
CACHE_DIR = ROOT / "cache"
STATS_CACHE = CACHE_DIR / "stats.json"
REPO_CACHE = CACHE_DIR / "repos.json"
ASCII_FILE = ROOT / "ascii.txt"
README_FILE = ROOT / "README.md"

API_BASE = "https://api.github.com"

# ---------------------------------------------------------------------------
# Canvas & Typography Constants (matching canonical layout)
# ---------------------------------------------------------------------------
W, H = 1240, 960
DIVIDER_X = 596
ART_X, ART_Y = 24, 24
ART_MAX_W = 548
ART_MAX_H = H - ART_Y * 2
DEFAULT_ART_SIZE = 4.3
DEFAULT_ART_LEADING = 5.85

PANEL_X = 620
PANEL_W = 590
RIGHT_EDGE = PANEL_X + PANEL_W
PAD_TOP = 34

BODY = 19.5
ADVANCE = BODY * 0.55
ROW = 22.5

STYLE = """@font-face {{
  src: local('Consolas'), local('Consolas Bold'), local('DejaVu Sans Mono');
  font-family: 'MonoFallback';
  font-display: swap;
  size-adjust: 109%;
}}
text, tspan {{ white-space: pre; }}
a {{ text-decoration: none; }}
.section {{ letter-spacing: 2.6px; }}
@keyframes blink {{ 0%, 49% {{ opacity: 1; }} 50%, 100% {{ opacity: 0; }} }}
.cursor {{ animation: blink 1.1s steps(1, end) infinite; }}
@keyframes pulse {{ 0%, 100% {{ opacity: .35; }} 50% {{ opacity: 1; }} }}
.dot {{ animation: pulse 2.4s ease-in-out infinite; }}
"""

LANG_COLOURS = {
    "TypeScript": "#3178c6",
    "Python": "#3572A5",
    "JavaScript": "#f1e05a",
    "CSS": "#663399",
    "HTML": "#e34c26",
    "SCSS": "#c6538c",
    "PLpgSQL": "#336790",
    "Java": "#b07219",
    "Kotlin": "#A97BFF",
    "C": "#555555",
    "C++": "#f34b7d",
    "C#": "#178600",
    "Rust": "#dea584",
    "Go": "#00ADD8",
    "Swift": "#F05138",
    "Dart": "#00B4AB",
    "Shell": "#89e051",
    "Vue": "#41b883",
    "Svelte": "#ff3e00",
    "Jupyter Notebook": "#DA5B0B",
}

RAMP = " .:-=+*#%@"
FLIP = {c: RAMP[len(RAMP) - 1 - i] for i, c in enumerate(RAMP)}
INVALID_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# ---------------------------------------------------------------------------
# Helpers & Configuration
# ---------------------------------------------------------------------------
def sanitize(text: Any) -> str:
    return INVALID_XML_RE.sub("", str(text if text is not None else ""))


def esc(text: Any) -> str:
    return xml_escape(sanitize(text), {'"': "&quot;", "'": "&apos;"})


def truncate(text: str, max_chars: int) -> str:
    clean = " ".join(sanitize(text).split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 1)].rstrip() + "…"


def fmt(n: int | None) -> str:
    if n is None:
        return "n/a"
    return f"{n:,}"


def fmt_pct(pct: float) -> str:
    if 0 < pct < 1.0:
        return "<1%"
    return f"{pct:.0f}%"


def uptime_from_birthday(birthday_iso: str, today: date | None = None) -> str:
    """Compute exact age string (Xy Ym Zd) from ISO YYYY-MM-DD birthday."""
    birth = date.fromisoformat(birthday_iso)
    today = today or date.today()
    years = today.year - birth.year
    months = today.month - birth.month
    days = today.day - birth.day
    if days < 0:
        months -= 1
        prev_month = today.month - 1 or 12
        prev_year = today.year if today.month > 1 else today.year - 1
        days += calendar.monthrange(prev_year, prev_month)[1]
    if months < 0:
        years -= 1
        months += 12
    return f"{years}y {months}m {days}d"


def load_config(path: Path = CONFIG_FILE) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    required = ("identity", "about", "stack", "projects", "contact", "themes")
    missing = [key for key in required if key not in cfg]
    if missing:
        raise ValueError(f"Missing required config sections: {', '.join(missing)}")
    return cfg


# ---------------------------------------------------------------------------
# ASCII Portrait Rendering
# ---------------------------------------------------------------------------
def load_art(invert: bool = False) -> list[str]:
    if not ASCII_FILE.exists():
        return ["ascii.txt not found", "Place your ASCII portrait in ascii.txt"]
    raw = ASCII_FILE.read_text(encoding="utf-8", errors="replace")
    rows = [line.rstrip("\r\n") for line in raw.splitlines()]
    while rows and not rows[-1].strip():
        rows.pop()
    if not rows:
        return ["ascii.txt is empty"]
    if invert:
        rows = ["".join(FLIP.get(c, c) for c in row) for row in rows]
    return rows


def art_geometry(rows: list[str]) -> tuple[float, float]:
    """Fit ASCII portrait inside left pane without overflowing tile or divider."""
    max_cols = max((len(r) for r in rows), default=1)
    n_rows = max(len(rows), 1)
    char_advance_ratio = 0.605
    est_w = max_cols * DEFAULT_ART_SIZE * char_advance_ratio
    est_h = (n_rows - 1) * DEFAULT_ART_LEADING
    if est_w <= ART_MAX_W and est_h <= ART_MAX_H:
        return DEFAULT_ART_SIZE, DEFAULT_ART_LEADING
    font_size = min(DEFAULT_ART_SIZE, ART_MAX_W / max(max_cols * char_advance_ratio, 1.0))
    leading = ART_MAX_H / max(n_rows - 1, 1)
    leading = max(font_size * 1.25, min(leading, font_size * 1.65))
    return round(font_size, 2), round(leading, 2)


def art_block(rows: list[str], colour: str) -> str:
    font_size, leading = art_geometry(rows)
    spans = []
    y = float(ART_Y)
    for row in rows:
        if row:
            spans.append(f'<tspan x="{ART_X}" y="{round(y, 2)}">{esc(row)}</tspan>')
        y += leading
    return (
        f'<text font-size="{font_size}" fill="{esc(colour)}" xml:space="preserve">'
        + "".join(spans)
        + "</text>"
    )


# ---------------------------------------------------------------------------
# Panel Primitives (matching canonical layout)
# ---------------------------------------------------------------------------
def x_of(col: float) -> float:
    return round(PANEL_X + col * ADVANCE, 2)


def row_of(*segments: tuple[float, str, str]) -> str:
    return "".join(
        f'<tspan x="{x_of(col)}" fill="{esc(colour)}">{esc(text)}</tspan>'
        for col, text, colour in segments
        if text
    )


def leaders(col: float, count: int, t: dict[str, str]) -> str:
    if count <= 0:
        return ""
    return (
        f'<tspan x="{x_of(col + 1)}" fill="{esc(t["muted"])}" '
        f'textLength="{round(count * ADVANCE, 1)}" lengthAdjust="spacingAndGlyphs">'
        f'{"." * count}</tspan>'
    )


def kv(key: str, value: str, value_col: int, t: dict[str, str], key_col: int = 0) -> str:
    dots = max(2, value_col - key_col - len(key) - 2)
    return (
        row_of((key_col, key, t["key"]))
        + leaders(key_col + len(key), dots, t)
        + row_of((value_col, value, t["value"]))
    )


def section(label: str, t: dict[str, str]) -> str:
    clean_label = label.upper()
    cols = (PANEL_W / ADVANCE) - len(clean_label) - 4
    return (
        row_of((0, clean_label, t["muted"]))
        + f'<tspan x="{x_of(len(clean_label) + 2)}" fill="{esc(t["frame"])}" '
        f'textLength="{round(cols * ADVANCE, 1)}" lengthAdjust="spacingAndGlyphs">'
        f'{"─" * int(cols)}</tspan>'
    )


def indent(text: str, t: dict[str, str]) -> str:
    return row_of((1, text, t["value"]))


def bar(
    label: str, pct: float, colour: str, t: dict[str, str], baseline: float
) -> tuple[str, str]:
    label_row = row_of((1, truncate(label, 16), t["text"]), (21, fmt_pct(pct), t["text"]))
    track_x = x_of(25)
    track_w = 250
    fill_w = max(4.0, track_w * min(100.0, max(0.0, pct)) / 100.0)
    top = round(baseline - 8, 1)
    gfx = (
        f'<rect x="{track_x}" y="{top}" width="{track_w}" height="7" rx="3.5" fill="{esc(t["track"])}"/>'
        f'<rect x="{track_x}" y="{top}" width="{round(fill_w, 1)}" height="7" rx="3.5" fill="{esc(colour)}"/>'
    )
    return label_row, gfx


def badge(
    prefix: str, text: str, x: float, y: float, t: dict[str, str], href: str | None = None
) -> tuple[str, float]:
    width = (len(prefix) + len(text)) * 7.55 + 26
    inner = (
        f'<g transform="translate(0, {round(y, 1)})">'
        f'<rect x="{round(x, 1)}" y="0" width="{round(width, 1)}" height="27" rx="7" '
        f'fill="{esc(t["badge"])}" stroke="{esc(t["frame"])}"/>'
        f'<text x="{round(x + 13, 1)}" y="18.5" font-size="12" font-family="inherit">'
        f'<tspan fill="{esc(t["accent"])}">{esc(prefix)}</tspan>'
        f'<tspan fill="{esc(t["text"])}">{esc(text)}</tspan></text></g>'
    )
    if href:
        return f'<a href="{esc(href)}" target="_blank">{inner}</a>', width
    return inner, width


# ---------------------------------------------------------------------------
# Card Renderer & SVG Validation
# ---------------------------------------------------------------------------
def render(
    theme_name: str, stats: dict[str, Any], cfg: dict[str, Any], light_art: str = "tile"
) -> str:
    t = cfg["themes"][theme_name]
    identity = cfg["identity"]
    about = cfg["about"]
    contact = cfg["contact"]

    tile = ""
    art_colour = t["art"]
    invert = False
    if theme_name == "light":
        if light_art == "flip":
            invert = True
            art_colour = "#57606a"
        elif light_art == "ink":
            art_colour = "#3d444d"
        else:
            tile = (
                f'<rect x="22" y="22" width="{DIVIDER_X - 40}" height="{H - 44}" rx="12" '
                f'fill="{esc(t.get("art_tile", "#0d1117"))}" stroke="{esc(t["frame"])}" stroke-opacity=".9"/>'
            )
            art_colour = t.get("art_tile_text", "#8b949e")

    art = load_art(invert=invert)
    panel: list[str] = []
    graphics: list[str] = []
    y = float(PAD_TOP)

    def text_row(markup: str, height: float = ROW, dy: float = 0.0) -> None:
        nonlocal y
        y += dy
        panel.append(f'<text x="{PANEL_X}" y="{round(y, 2)}" font-size="{BODY}">{markup}</text>')
        y += height

    # Header -----------------------------------------------------------------
    y += 24
    panel.append(
        f'<text x="{PANEL_X}" y="{round(y, 2)}" font-size="14" fill="{esc(t["muted"])}">'
        f'{esc(identity["header_meta"])}</text>'
    )
    panel.append(
        f'<text x="{x_of(53)}" y="{round(y, 2)}" font-size="12" fill="{esc(t["muted"])}" '
        f'text-anchor="end">synced {esc(stats["updated"])}</text>'
    )
    y += 20
    panel.append(
        f'<circle cx="{round(PANEL_X + 4, 1)}" cy="{round(y - 4.6, 1)}" r="4" '
        f'fill="{esc(t["cursor"])}" class="dot"/>'
    )
    panel.append(
        f'<text x="{round(PANEL_X + 15, 1)}" y="{round(y, 2)}" font-size="13" fill="{esc(t["value"])}">'
        f'{esc(identity["status"])}</text>'
    )
    y += 14

    # SYSTEM -----------------------------------------------------------------
    text_row(section("system", t), height=20, dy=4)
    text_row(kv("OS", about["os"], 26, t))
    text_row(kv("Uptime", stats["age"], 26, t))
    text_row(kv("Host", about["host"], 26, t))
    text_row(kv("Kernel", about["kernel"], 26, t))
    ide_text = about["ide"]
    if len(ide_text) > 27 and ", " in ide_text:
        ide_main, _, ide_last = ide_text.rpartition(", ")
        text_row(kv("IDE", f"{ide_main},", 26, t))
        text_row(indent(ide_last, t))
    else:
        text_row(kv("IDE", ide_text, 26, t))

    # STACK ------------------------------------------------------------------
    text_row(section("stack", t), height=20, dy=12)
    for item in cfg["stack"]:
        text_row(row_of((0, item["label"], t["key"])))
        text_row(indent(truncate(item["value"], 48), t))

    # GITHUB -----------------------------------------------------------------
    text_row(section("github", t), height=20, dy=12)
    contrib_str = fmt(stats.get("contributions"))
    streak_str = f'{stats["streak"]}d' if stats.get("streak") is not None else "n/a"
    best_str = f'{stats["best"]}d' if stats.get("best") is not None else "n/a"
    text_row(
        kv("Repositories", fmt(stats.get("repos")), 19, t)
        + kv("Contributions", contrib_str, 43, t, key_col=26)
    )
    text_row(
        kv("Commits", fmt(stats.get("commits")), 19, t)
        + kv("Streak", streak_str, 43, t, key_col=26)
    )
    text_row(kv("Lines of code", fmt(stats.get("loc")), 19, t))
    loc_add = stats.get("loc_add")
    loc_del = stats.get("loc_del")
    added = f"+{fmt(loc_add)}" if loc_add is not None else "+n/a"
    removed = f"-{fmt(loc_del)}" if loc_del is not None else "-n/a"
    text_row(
        f'<tspan x="{x_of(1)}" fill="{esc(t["green"])}">{esc(added)}</tspan>'
        f'<tspan dx="12" fill="{esc(t["red"])}">{esc(removed)}</tspan>'
        + kv("best streak", best_str, 43, t, key_col=26),
        height=18,
    )

    # TOP LANGUAGES ----------------------------------------------------------
    text_row(section("top languages", t), height=20, dy=12)
    langs = stats.get("langs") or []
    for name, pct, colour in langs[:5]:
        label_row, gfx = bar(name, float(pct), colour, t, baseline=y)
        text_row(label_row, height=21)
        graphics.append(gfx)

    # BUILDING ---------------------------------------------------------------
    text_row(section("building", t), height=20, dy=12)
    projects = stats.get("selected_projects") or []
    for proj in projects[: cfg["projects"].get("max_display", 4)]:
        p_name = truncate(proj["name"], 17)
        p_blurb = truncate(proj["description"], 40)
        p_url = proj.get("url")
        dots = max(2, 22 - len(p_name) - 3)
        markup = (
            row_of((0, p_name, t["text"]))
            + leaders(len(p_name) + 1.0, dots, t)
            + f'<tspan x="{x_of(23)}" fill="{esc(t["muted"])}" font-size="13">{esc(p_blurb)}</tspan>'
        )
        if p_url:
            panel.append(
                f'<a href="{esc(p_url)}" target="_blank">'
                f'<text x="{PANEL_X}" y="{round(y, 2)}" font-size="{BODY}">{markup}</text></a>'
            )
            y += 22
        else:
            text_row(markup, height=22)

    # CONTACT ----------------------------------------------------------------
    text_row(section("contact", t), height=20, dy=12)
    y += 4
    email_href = f"mailto:{contact['email']}" if contact.get("email_confirmed") else None
    bx = float(PANEL_X)
    by = y
    for prefix, text, href in (
        ("gh:", contact["github"], contact["github_url"]),
        ("in:", contact["linkedin"], contact["linkedin_url"]),
        ("@", contact["email"], email_href),
    ):
        est_w = (len(prefix) + len(text)) * 7.55 + 26
        if bx > PANEL_X and bx + est_w > RIGHT_EDGE:
            bx = float(PANEL_X)
            by += 32
        markup, width = badge(prefix, text, bx, by, t, href=href)
        graphics.append(markup)
        bx += width + 8

    # Footer -----------------------------------------------------------------
    foot_y = H - 28
    panel.append(
        f'<text x="{PANEL_X}" y="{foot_y}" font-size="13" fill="{esc(t["muted"])}">'
        f'<tspan>{esc(identity["footer_prompt"])}</tspan>'
        f'<tspan dx="7" fill="{esc(t["cursor"])}" class="cursor">█</tspan></text>'
    )

    svg_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="MonoFallback, Consolas, \'DejaVu Sans Mono\', monospace">',
        f"<style>\n{STYLE.format()}</style>",
        f'<rect width="{W}" height="{H}" rx="18" fill="{esc(t["bg"])}"/>',
        f'<rect x="12" y="12" width="{W - 24}" height="{H - 24}" rx="14" fill="none" '
        f'stroke="{esc(t["frame"])}" stroke-opacity=".6"/>',
        tile,
        art_block(art, art_colour),
        f'<path d="M{DIVIDER_X} 40V{H - 40}" stroke="{esc(t["frame"])}" stroke-opacity=".55"/>',
        *panel,
        *graphics,
        "</svg>",
    ]
    svg_text = "\n".join(line for line in svg_lines if line) + "\n"
    validate_svg(svg_text)
    return svg_text


def validate_svg(svg_text: str) -> None:
    root = ET.fromstring(svg_text)
    if not root.tag.endswith("svg"):
        raise ValueError(f"Unexpected root tag: {root.tag}")
    for elem in root.iter():
        if elem.tag.endswith("text") and "y" in elem.attrib:
            y_val = float(elem.attrib["y"])
            if y_val < 0 or y_val > H:
                raise ValueError(f"SVG text element y={y_val} outside canvas 0..{H}")


# ---------------------------------------------------------------------------
# GitHub API Client
# ---------------------------------------------------------------------------
def get_token() -> str | None:
    return os.getenv("ACCESS_TOKEN") or os.getenv("GITHUB_TOKEN")


def api_headers(tok: str | None) -> dict[str, str]:
    hdrs = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Rehuuu206-Profile-Builder",
    }
    if tok:
        hdrs["Authorization"] = f"Bearer {tok}"
    return hdrs


def github_get(url: str, tok: str | None, params: dict | None = None) -> Any:
    resp = requests.get(url, headers=api_headers(tok), params=params, timeout=30)
    if resp.status_code in (403, 429):
        remaining = resp.headers.get("X-RateLimit-Remaining")
        reset_ts = resp.headers.get("X-RateLimit-Reset")
        if remaining == "0" or resp.status_code == 429:
            reset_note = ""
            if reset_ts and reset_ts.isdigit():
                reset_dt = datetime.fromtimestamp(int(reset_ts), tz=timezone.utc)
                reset_note = f" (resets at {reset_dt.strftime('%Y-%m-%d %H:%M:%SZ')})"
            raise RuntimeError(f"GitHub API rate limit exceeded{reset_note}")
    resp.raise_for_status()
    return resp.json()


def github_graphql(query: str, variables: dict[str, Any], tok: str) -> dict[str, Any]:
    resp = requests.post(
        f"{API_BASE}/graphql",
        json={"query": query, "variables": variables},
        headers=api_headers(tok),
        timeout=30,
    )
    if resp.status_code in (403, 429):
        raise RuntimeError(f"GitHub GraphQL rate limit/permission error (HTTP {resp.status_code})")
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        raise RuntimeError(str(payload["errors"])[:300])
    return payload["data"]


PROFILE_QUERY = """
query ($login: String!) {
  user(login: $login) {
    followers { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC) {
      totalCount
      nodes {
        name
        nameWithOwner
        description
        url
        isFork
        isArchived
        diskUsage
        pushedAt
        stargazerCount
        primaryLanguage { name }
        defaultBranchRef { target { ... on Commit { history { totalCount } } } }
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
  }
}
"""

CONTRIB_QUERY = """
query ($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""

HISTORY_QUERY = """
query ($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { target { ... on Commit {
      history(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        edges { node { additions deletions author { user { login } } } }
      }
    } } }
  }
}
"""


def streak_stats(days: list[tuple[str, int]]) -> tuple[int, int]:
    ordered = sorted(days)
    if ordered and ordered[-1][0] == date.today().isoformat() and not ordered[-1][1]:
        ordered = ordered[:-1]
    best = run = 0
    for _, count in ordered:
        run = run + 1 if count else 0
        best = max(best, run)
    current = 0
    for _, count in reversed(ordered):
        if not count:
            break
        current += 1
    return current, best


def top_languages(
    sizes: dict[str, int], colours: dict[str, str], take: int = 5
) -> list[list[Any]]:
    total = sum(sizes.values())
    if total <= 0:
        return []
    return [
        [name, round(size * 100.0 / total, 2), colours.get(name) or LANG_COLOURS.get(name, "#58a6ff")]
        for name, size in sorted(sizes.items(), key=lambda item: (-item[1], item[0]))[:take]
    ]


def contributions_public(login: str, tok: str | None) -> tuple[int | None, int | None, int | None]:
    if tok:
        try:
            calendar_data = github_graphql(CONTRIB_QUERY, {"login": login}, tok)["user"][
                "contributionsCollection"
            ]["contributionCalendar"]
            days = [
                (day["date"], day["contributionCount"])
                for week in calendar_data["weeks"]
                for day in week["contributionDays"]
            ]
            current, best = streak_stats(days)
            return int(calendar_data["totalContributions"]), current, best
        except Exception as exc:
            print(f"contributions via GraphQL unavailable ({exc}); scraping public calendar", file=sys.stderr)

    try:
        page = requests.get(
            f"https://github.com/users/{login}/contributions",
            headers={"User-Agent": "Rehuuu206-Profile-Builder"},
            timeout=25,
        )
        page.raise_for_status()
        html = page.text
        ids = dict(
            re.findall(
                r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*id="(contribution-day-component-[\d-]+)"',
                html,
            )
        )
        counts: dict[str, int] = {}
        for cid, text in re.findall(
            r'for="(contribution-day-component-[\d-]+)"[^>]*>([^<]*)</tool-tip>',
            html,
        ):
            match = re.match(r"^(\d+|No) contributions?", text.strip())
            counts[cid] = int(match.group(1)) if match and match.group(1).isdigit() else 0
        if ids:
            days = [(when, counts.get(cid, 0)) for when, cid in ids.items()]
            current, best = streak_stats(days)
            return sum(count for _, count in days), current, best
    except Exception as exc:
        print(f"public contributions unavailable ({exc})", file=sys.stderr)
    return None, None, None


def repo_lines_graphql(
    owner: str, name: str, login: str, tok: str, head: int, cache: dict[str, Any]
) -> dict[str, int]:
    key = f"{owner}/{name}"
    old = cache.get(key) or {}
    if head and old.get("head") == head and "commits" in old:
        return {
            "head": head,
            "commits": int(old["commits"]),
            "add": int(old.get("add", 0)),
            "del": int(old.get("del", 0)),
        }
    commits = add = dele = 0
    cursor = None
    while True:
        data = github_graphql(
            HISTORY_QUERY, {"owner": owner, "name": name, "cursor": cursor}, tok
        )
        branch = data["repository"]["defaultBranchRef"]
        if branch is None:
            break
        hist = branch["target"]["history"]
        for edge in hist["edges"]:
            node = edge["node"]
            user = (node.get("author") or {}).get("user") or {}
            if user.get("login", "").lower() == login.lower():
                commits += 1
                add += int(node["additions"])
                dele += int(node["deletions"])
        if not hist["pageInfo"]["hasNextPage"]:
            break
        cursor = hist["pageInfo"]["endCursor"]
    return {"head": head, "commits": commits, "add": add, "del": dele}


def repo_lines_rest(owner: str, name: str, login: str, tok: str | None) -> dict[str, int]:
    payload = None
    for attempt in range(3):
        resp = requests.get(
            f"{API_BASE}/repos/{owner}/{name}/stats/contributors",
            headers=api_headers(tok),
            timeout=30,
        )
        if resp.status_code == 200:
            payload = resp.json()
            break
        if resp.status_code != 202:
            raise RuntimeError(f"HTTP {resp.status_code}")
        time.sleep(2**attempt)
    if not isinstance(payload, list):
        raise RuntimeError("stats still computing")
    mine = [
        c for c in payload if ((c.get("author") or {}).get("login") or "").lower() == login.lower()
    ]
    return {
        "head": 0,
        "commits": sum(int(c["total"]) for c in mine),
        "add": sum(int(week["a"]) for c in mine for week in c["weeks"]),
        "del": sum(int(week["d"]) for c in mine for week in c["weeks"]),
    }


def fetch_repos_graphql(login: str, tok: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    user = github_graphql(PROFILE_QUERY, {"login": login}, tok)["user"]
    repos: list[dict[str, Any]] = []
    for node in user["repositories"]["nodes"]:
        lang_map = {
            edge["node"]["name"]: edge["size"] for edge in node["languages"]["edges"]
        }
        lang_colors = {
            edge["node"]["name"]: edge["node"]["color"]
            for edge in node["languages"]["edges"]
            if edge["node"]["color"]
        }
        branch = node["defaultBranchRef"]
        head = branch["target"]["history"]["totalCount"] if branch else 0
        repos.append(
            {
                "name": node["name"],
                "full_name": node["nameWithOwner"],
                "description": node["description"],
                "url": node["url"],
                "fork": bool(node["isFork"]),
                "archived": bool(node["isArchived"]),
                "size": int(node["diskUsage"] or 0),
                "pushed_at": node["pushedAt"],
                "stars": int(node["stargazerCount"] or 0),
                "language": (node.get("primaryLanguage") or {}).get("name"),
                "languages": lang_map,
                "language_colors": lang_colors,
                "head": int(head),
            }
        )
    user_meta = {
        "public_repos": int(user["repositories"]["totalCount"]),
        "followers": int(user["followers"]["totalCount"]),
        "source": "graphql",
    }
    return user_meta, repos


def fetch_repos_rest(
    login: str, tok: str | None, existing_cache: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    user_data = github_get(f"{API_BASE}/users/{login}", tok)
    raw_repos = github_get(
        f"{API_BASE}/users/{login}/repos",
        tok,
        params={"per_page": 100, "type": "owner", "sort": "pushed"},
    )
    repos: list[dict[str, Any]] = []
    for repo in raw_repos:
        full_name = repo["full_name"]
        cached_entry = existing_cache.get(full_name, {})
        lang_map: dict[str, int] = {}
        if not repo.get("fork"):
            try:
                lang_map = github_get(repo["languages_url"], tok)
            except Exception as exc:
                lang_map = cached_entry.get("languages") or {}
                print(f"  {full_name} languages: using cached fallback ({exc})", file=sys.stderr)
        repos.append(
            {
                "name": repo["name"],
                "full_name": full_name,
                "description": repo.get("description"),
                "url": repo["html_url"],
                "fork": bool(repo.get("fork")),
                "archived": bool(repo.get("archived")),
                "size": int(repo.get("size") or 0),
                "pushed_at": repo.get("pushed_at"),
                "stars": int(repo.get("stargazers_count") or 0),
                "language": repo.get("language"),
                "languages": lang_map,
                "language_colors": {},
                "head": int(cached_entry.get("head") or 0),
            }
        )
    user_meta = {
        "public_repos": int(user_data.get("public_repos", len(repos))),
        "followers": int(user_data.get("followers", 0)),
        "source": "rest",
    }
    return user_meta, repos


def select_projects(repos: list[dict[str, Any]], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    login = cfg["identity"]["username"].lower()
    proj_cfg = cfg["projects"]
    featured = [name.lower() for name in proj_cfg.get("featured", [])]
    excluded = {name.lower() for name in proj_cfg.get("exclude", [])}
    excluded.add(login)
    include_forks = bool(proj_cfg.get("include_forks", False))
    desc_overrides = {
        k.lower(): v for k, v in (proj_cfg.get("descriptions") or {}).items() if v
    }
    max_display = int(proj_cfg.get("max_display", 4))

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for repo in repos:
        key = repo["name"].lower()
        if key in seen or key in excluded:
            continue
        if repo.get("fork") and not include_forks:
            continue
        if repo.get("archived"):
            continue
        if int(repo.get("size") or 0) <= 0 and key not in featured:
            continue
        seen.add(key)

        raw_desc = (repo.get("description") or "").strip()
        if key in desc_overrides:
            desc = desc_overrides[key]
        elif raw_desc:
            desc = raw_desc
        elif repo.get("language"):
            desc = f"{repo['language']} project"
        else:
            desc = "Public repository"

        candidates.append(
            {
                "name": repo["name"],
                "description": desc,
                "url": repo.get("url") or f"https://github.com/{repo['full_name']}",
                "stars": int(repo.get("stars") or 0),
                "pushed_at": repo.get("pushed_at") or "",
                "size": int(repo.get("size") or 0),
                "has_desc": bool(raw_desc),
                "featured_idx": featured.index(key) if key in featured else len(featured),
            }
        )

    featured_items = [c for c in candidates if c["featured_idx"] < len(featured)]
    other_items = [c for c in candidates if c["featured_idx"] >= len(featured)]
    featured_items.sort(key=lambda item: item["featured_idx"])
    other_items.sort(
        key=lambda item: (
            item["stars"],
            1 if item["has_desc"] else 0,
            item["pushed_at"],
            item["size"],
        ),
        reverse=True,
    )
    ordered = (featured_items + other_items)[:max_display]
    return [
        {"name": item["name"], "description": item["description"], "url": item["url"]}
        for item in ordered
    ]


def collect_stats(cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    login = cfg["identity"]["username"]
    tok = get_token()
    existing_repo_cache = (
        json.loads(REPO_CACHE.read_text(encoding="utf-8")) if REPO_CACHE.exists() else {}
    )

    user_meta: dict[str, Any] | None = None
    repos: list[dict[str, Any]] = []
    if tok:
        try:
            user_meta, repos = fetch_repos_graphql(login, tok)
        except Exception as exc:
            print(f"GraphQL fetch failed ({exc}); falling back to REST", file=sys.stderr)

    if user_meta is None:
        user_meta, repos = fetch_repos_rest(login, tok, existing_repo_cache)

    non_fork_repos = [r for r in repos if not r.get("fork")]
    sizes: dict[str, int] = {}
    colours: dict[str, str] = {}
    commits_total = loc_add_total = loc_del_total = 0
    have_commit_stats = False

    now_date = date.today().isoformat()
    repo_cache_payload: dict[str, Any] = {}

    for repo in repos:
        full_name = repo["full_name"]
        owner, repo_name = full_name.split("/", 1)
        cached_entry = existing_repo_cache.get(full_name) or {}

        if not repo.get("fork"):
            for lang_name, size in (repo.get("languages") or {}).items():
                sizes[lang_name] = sizes.get(lang_name, 0) + int(size)
            for lang_name, colour in (repo.get("language_colors") or {}).items():
                colours[lang_name] = colour

            line_stats = None
            try:
                if user_meta["source"] == "graphql" and tok:
                    line_stats = repo_lines_graphql(
                        owner, repo_name, login, tok, repo.get("head", 0), existing_repo_cache
                    )
                else:
                    line_stats = repo_lines_rest(owner, repo_name, login, tok)
            except Exception as exc:
                if "commits" in cached_entry:
                    line_stats = {
                        "head": cached_entry.get("head", 0),
                        "commits": cached_entry["commits"],
                        "add": cached_entry.get("add", 0),
                        "del": cached_entry.get("del", 0),
                    }
                    print(f"  {full_name}: reusing cached commit stats ({exc})", file=sys.stderr)
                else:
                    print(f"  {full_name}: commit stats unavailable ({exc})", file=sys.stderr)

            if line_stats is not None:
                have_commit_stats = True
                commits_total += line_stats["commits"]
                loc_add_total += line_stats["add"]
                loc_del_total += line_stats["del"]
        else:
            line_stats = None

        entry = {
            "name": repo["name"],
            "description": repo["description"],
            "url": repo["url"],
            "fork": repo["fork"],
            "archived": repo["archived"],
            "size": repo["size"],
            "pushed_at": repo["pushed_at"],
            "stars": repo["stars"],
            "language": repo["language"],
            "languages": repo["languages"],
            "fetched_at": now_date,
        }
        if line_stats is not None:
            entry.update(line_stats)
        elif "commits" in cached_entry:
            entry["head"] = cached_entry.get("head", 0)
            entry["commits"] = cached_entry["commits"]
            entry["add"] = cached_entry.get("add", 0)
            entry["del"] = cached_entry.get("del", 0)
        repo_cache_payload[full_name] = entry

    stars_total = sum(int(r.get("stars") or 0) for r in non_fork_repos)
    contributions, streak, best = contributions_public(login, tok)
    selected_projects = select_projects(repos, cfg)

    stats = {
        "updated": now_date,
        "age": uptime_from_birthday(cfg["identity"]["birthday"]),
        "repos": user_meta["public_repos"],
        "stars": stars_total,
        "followers": user_meta["followers"],
        "contributions": contributions,
        "streak": streak,
        "best": best,
        "commits": commits_total if have_commit_stats else None,
        "loc_add": loc_add_total if have_commit_stats else None,
        "loc_del": loc_del_total if have_commit_stats else None,
        "loc": (loc_add_total - loc_del_total) if have_commit_stats else None,
        "langs": top_languages(sizes, colours),
        "selected_projects": selected_projects,
        "source": user_meta["source"],
    }
    return stats, repo_cache_payload


# ---------------------------------------------------------------------------
# Sample Data & Cache Loading
# ---------------------------------------------------------------------------
def build_sample_stats(cfg: dict[str, Any]) -> dict[str, Any]:
    username = cfg["identity"]["username"]
    return {
        "updated": date.today().isoformat(),
        "age": uptime_from_birthday(cfg["identity"]["birthday"]),
        "repos": 5,
        "stars": 1,
        "followers": 3,
        "contributions": 15,
        "streak": 1,
        "best": 1,
        "commits": 12,
        "loc_add": 4200,
        "loc_del": 310,
        "loc": 3890,
        "langs": [
            ["TypeScript", 93.94, "#3178c6"],
            ["Python", 4.28, "#3572A5"],
            ["CSS", 1.22, "#663399"],
            ["HTML", 0.38, "#e34c26"],
            ["JavaScript", 0.18, "#f1e05a"],
        ],
        "selected_projects": [
            {
                "name": "RevenueAI",
                "description": "Next.js + TypeScript web app",
                "url": f"https://github.com/{username}/RevenueAI",
            },
            {
                "name": "truckmanagement",
                "description": "React + TypeScript + Python app",
                "url": f"https://github.com/{username}/truckmanagement",
            },
            {
                "name": "OSTEO",
                "description": "Osteoarthritis",
                "url": f"https://github.com/{username}/OSTEO",
            },
            {
                "name": "portfolio07",
                "description": "React + TypeScript + Supabase",
                "url": f"https://github.com/{username}/portfolio07",
            },
        ],
        "source": "sample",
    }


def load_offline_stats(cfg: dict[str, Any]) -> dict[str, Any]:
    if not STATS_CACHE.exists():
        raise FileNotFoundError(
            f"Offline cache missing ({STATS_CACHE}). Run `python build.py` first or use `--sample`."
        )
    stats = json.loads(STATS_CACHE.read_text(encoding="utf-8"))
    stats["age"] = uptime_from_birthday(cfg["identity"]["birthday"])
    if REPO_CACHE.exists():
        repo_cache = json.loads(REPO_CACHE.read_text(encoding="utf-8"))
        cached_repos = [
            {"full_name": full_name, **data} for full_name, data in repo_cache.items()
        ]
        if cached_repos and not stats.get("selected_projects"):
            stats["selected_projects"] = select_projects(cached_repos, cfg)
    stats.setdefault("updated", date.today().isoformat())
    return stats


def stamp_readme(version: str) -> None:
    if not README_FILE.exists():
        return
    text = README_FILE.read_text(encoding="utf-8")
    stamped = re.sub(
        r"((?:dark|light)_mode\.svg)(?:\?v=[^\"\s]+)?",
        rf"\1?v={version}",
        text,
    )
    if stamped != text:
        README_FILE.write_text(stamped, encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate dark_mode.svg and light_mode.svg GitHub profile cards."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="use cache/stats.json only")
    mode.add_argument("--sample", action="store_true", help="fake numbers, write to preview/")
    parser.add_argument(
        "--light-art",
        default="tile",
        choices=["tile", "flip", "ink"],
        help="how the portrait is drawn on the light card",
    )
    args = parser.parse_args()

    try:
        cfg = load_config()
    except Exception as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    try:
        if args.sample:
            stats = build_sample_stats(cfg)
        elif args.offline:
            stats = load_offline_stats(cfg)
        else:
            try:
                stats, repo_cache = collect_stats(cfg)
                CACHE_DIR.mkdir(exist_ok=True)
                STATS_CACHE.write_text(
                    json.dumps(stats, indent=2) + "\n", encoding="utf-8"
                )
                REPO_CACHE.write_text(
                    json.dumps(repo_cache, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
            except Exception as exc:
                if STATS_CACHE.exists():
                    print(
                        f"Live GitHub fetch failed ({exc}); falling back to cached stats.",
                        file=sys.stderr,
                    )
                    stats = load_offline_stats(cfg)
                else:
                    raise
    except Exception as exc:
        print(f"Data collection failed: {exc}", file=sys.stderr)
        return 1

    out_dir = ROOT / "preview" if args.sample else ROOT
    out_dir.mkdir(exist_ok=True)
    for theme in ("dark", "light"):
        svg_output = render(theme, stats, cfg, args.light_art)
        (out_dir / f"{theme}_mode.svg").write_text(svg_output, encoding="utf-8")

    if not args.sample:
        stamp_readme(stats["updated"])

    print(
        f"rendered {out_dir} ({stats.get('repos', 0)} repos, "
        f"commits={stats.get('commits', 'n/a')}, source={stats.get('source', 'unknown')})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
