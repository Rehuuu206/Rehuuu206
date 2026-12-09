"""Render dark_mode.svg and light_mode.svg for Rehan Mulla's GitHub profile card.

Preserves the two-column terminal showcase layout (ASCII portrait on the left,
live developer command-centre dashboard on the right) while separating personal
configuration (profile_config.json) from SVG rendering and GitHub API collection.

Usage:
    python build.py            # fetch live GitHub stats & render SVGs
    python build.py --offline  # render from cache/stats.json without API calls
    python build.py --sample   # render sample preview into preview/
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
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
# Canvas & Typography Constants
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

BODY = 17.5
ADVANCE = BODY * 0.605
ROW = 22.5

STYLE = """@font-face {{
  src: local('Consolas'), local('Consolas Bold'), local('DejaVu Sans Mono');
  font-family: 'MonoFallback';
  font-display: swap;
  size-adjust: 109%;
}}
text, tspan {{ white-space: pre; }}
a {{ text-decoration: none; }}
.section {{ letter-spacing: 2.0px; }}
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
    """Convert any value to XML-safe plain text."""
    return INVALID_XML_RE.sub("", str(text if text is not None else ""))


def esc(text: Any) -> str:
    """Escape text for safe insertion into XML/SVG elements and attributes."""
    return xml_escape(sanitize(text), {'"': "&quot;", "'": "&apos;"})


def truncate(text: str, max_chars: int) -> str:
    """Truncate text cleanly with an ellipsis so it never overflows the SVG panel."""
    clean = " ".join(sanitize(text).split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 1)].rstrip() + "…"


def fmt(n: int | None) -> str:
    """Format integer counts or return 'n/a' when unavailable."""
    if n is None:
        return "n/a"
    return f"{n:,}"


def fmt_pct(pct: float) -> str:
    """Format language percentage accurately without collapsing small values to 0%."""
    if pct < 0.1 and pct > 0:
        return "<0.1%"
    return f"{pct:.1f}%"


def load_config(path: Path = CONFIG_FILE) -> dict[str, Any]:
    """Load and validate profile_config.json."""
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    required = ("identity", "profile", "skills", "projects", "contact", "themes")
    missing = [key for key in required if key not in cfg]
    if missing:
        raise ValueError(f"Missing required config sections: {', '.join(missing)}")
    return cfg


# ---------------------------------------------------------------------------
# ASCII Portrait Rendering
# ---------------------------------------------------------------------------
def load_art(invert: bool = False) -> list[str]:
    """Load ascii.txt preserving indentation and spacing; return fallback if missing."""
    if not ASCII_FILE.exists():
        return [
            "ascii.txt not found",
            "Place your ASCII portrait in ascii.txt",
        ]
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
    """Fit ASCII portrait cleanly inside left pane (width and full height)."""
    max_cols = max((len(r) for r in rows), default=1)
    n_rows = max(len(rows), 1)
    char_advance_ratio = 0.605
    est_w = max_cols * DEFAULT_ART_SIZE * char_advance_ratio
    est_h = (n_rows - 1) * DEFAULT_ART_LEADING
    if est_w <= ART_MAX_W and est_h <= ART_MAX_H:
        return DEFAULT_ART_SIZE, DEFAULT_ART_LEADING
    font_size = min(DEFAULT_ART_SIZE, ART_MAX_W / max(max_cols * char_advance_ratio, 1.0))
    leading = ART_MAX_H / max(n_rows - 1, 1)
    # Keep portrait cell aspect natural (1.25x..1.65x of font_size) while filling height
    leading = max(font_size * 1.25, min(leading, font_size * 1.65))
    return round(font_size, 2), round(leading, 2)


def art_block(rows: list[str], colour: str) -> str:
    """Render the ASCII portrait rows as positioned <tspan> elements."""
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
# Terminal Panel Primitives
# ---------------------------------------------------------------------------
def x_of(col: float) -> float:
    return round(PANEL_X + col * ADVANCE, 2)


def row_of(*segments: tuple[float, str, str]) -> str:
    """Render multiple (column, text, colour) segments on one text baseline."""
    return "".join(
        f'<tspan x="{x_of(col)}" fill="{esc(colour)}">{esc(text)}</tspan>'
        for col, text, colour in segments
        if text
    )


def leaders(col: float, count: int, t: dict[str, str]) -> str:
    """Dot run pinned to exact column width so values align across monospace fonts."""
    if count <= 0:
        return ""
    return (
        f'<tspan x="{x_of(col + 1)}" fill="{esc(t["muted"])}" '
        f'textLength="{round(count * ADVANCE, 1)}" lengthAdjust="spacingAndGlyphs">'
        f'{"." * count}</tspan>'
    )


def kv(key: str, value: str, value_col: int, t: dict[str, str], key_col: int = 0) -> str:
    """Render a terminal key......value pair."""
    dots = max(2, value_col - key_col - len(key) - 2)
    return (
        row_of((key_col, key, t["key"]))
        + leaders(key_col + len(key), dots, t)
        + row_of((value_col, value, t["value"]))
    )


def section(label: str, t: dict[str, str]) -> str:
    """Render a section heading followed by a panel-width horizontal rule."""
    clean_label = label.upper()
    label_w = len(clean_label) * (ADVANCE + 2.0) + 10.0
    rule_x = round(PANEL_X + label_w, 1)
    rule_w = max(24.0, round(RIGHT_EDGE - rule_x, 1))
    rule_chars = max(4, int(rule_w / ADVANCE))
    return (
        f'<tspan x="{PANEL_X}" fill="{esc(t["muted"])}" class="section">'
        f"{esc(clean_label)}</tspan>"
        f'<tspan x="{rule_x}" fill="{esc(t["frame"])}" '
        f'textLength="{rule_w}" lengthAdjust="spacingAndGlyphs">'
        f'{"─" * rule_chars}</tspan>'
    )


def indent(text: str, t: dict[str, str], col: float = 1.0) -> str:
    return row_of((col, text, t["value"]))


def bar(
    label: str, pct: float, colour: str, t: dict[str, str], baseline: float
) -> tuple[str, str]:
    """Render a language name, percentage, and proportional progress bar."""
    display_label = truncate(label, 15)
    label_row = row_of(
        (1, display_label, t["text"]),
        (18.5, fmt_pct(pct), t["muted"]),
    )
    track_x = x_of(25.0)
    track_w = round(RIGHT_EDGE - track_x, 1)
    fill_w = max(4.0, track_w * min(100.0, max(0.0, pct)) / 100.0)
    top = round(baseline - 7.5, 1)
    gfx = (
        f'<rect x="{track_x}" y="{top}" width="{track_w}" height="6.5" rx="3.25" '
        f'fill="{esc(t["track"])}"/>'
        f'<rect x="{track_x}" y="{top}" width="{round(fill_w, 1)}" height="6.5" rx="3.25" '
        f'fill="{esc(colour)}"/>'
    )
    return label_row, gfx


def badge(
    prefix: str, text: str, x: float, y: float, t: dict[str, str], href: str | None = None
) -> tuple[str, float]:
    """Render a compact terminal pill badge with optional hyperlink."""
    char_w = 7.4
    width = round((len(prefix) + len(text)) * char_w + 24, 1)
    inner = (
        f'<g transform="translate(0, {round(y, 1)})">'
        f'<rect x="{round(x, 1)}" y="0" width="{width}" height="26" rx="6" '
        f'fill="{esc(t["badge"])}" stroke="{esc(t["frame"])}"/>'
        f'<text x="{round(x + 12, 1)}" y="17.5" font-size="11.5" font-family="inherit">'
        f'<tspan fill="{esc(t["accent"])}" font-weight="600">{esc(prefix)}</tspan>'
        f'<tspan fill="{esc(t["text"])}">{esc(text)}</tspan>'
        f"</text></g>"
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
    """Render a complete dark or light SVG profile card."""
    t = cfg["themes"][theme_name]
    identity = cfg["identity"]
    contact = cfg["contact"]

    tile = ""
    art_colour = t["art"]
    invert = False
    if theme_name == "light":
        if light_art == "flip":
            invert = True
            art_colour = t["art"]
        elif light_art == "ink":
            art_colour = t["art"]
        else:
            tile = (
                f'<rect x="20" y="20" width="{DIVIDER_X - 38}" height="{H - 40}" rx="12" '
                f'fill="{esc(t.get("art_tile", "#070b14"))}" stroke="{esc(t["frame"])}" stroke-opacity=".9"/>'
            )
            art_colour = t.get("art_tile_text", "#8fa8c8")

    art = load_art(invert=invert)
    panel: list[str] = []
    graphics: list[str] = []
    y = float(PAD_TOP)

    def text_row(
        markup: str, height: float = ROW, dy: float = 0.0, size: float = BODY
    ) -> None:
        nonlocal y
        y += dy
        panel.append(
            f'<text x="{PANEL_X}" y="{round(y, 2)}" font-size="{size}">{markup}</text>'
        )
        y += height

    # Header -----------------------------------------------------------------
    y += 18
    name_str = identity["name"]
    meta_str = f"  @{identity['username']} · {identity['location']}"
    panel.append(
        f'<text x="{PANEL_X}" y="{round(y, 2)}">'
        f'<tspan font-size="21" font-weight="700" fill="{esc(t["value"])}">{esc(name_str)}</tspan>'
        f'<tspan font-size="13" fill="{esc(t["muted"])}">{esc(meta_str)}</tspan>'
        f"</text>"
    )
    panel.append(
        f'<text x="{RIGHT_EDGE}" y="{round(y, 2)}" font-size="11.5" fill="{esc(t["muted"])}" '
        f'text-anchor="end">updated {esc(stats["updated"])}</text>'
    )
    y += 24
    panel.append(
        f'<text x="{PANEL_X}" y="{round(y, 2)}" font-size="13.5" font-weight="600" '
        f'fill="{esc(t["accent"])}">{esc(identity["headline"])}</text>'
    )
    y += 23
    panel.append(
        f'<circle cx="{round(PANEL_X + 4, 1)}" cy="{round(y - 4.2, 1)}" r="4" '
        f'fill="{esc(t["cursor"])}" class="dot"/>'
    )
    panel.append(
        f'<text x="{round(PANEL_X + 15, 1)}" y="{round(y, 2)}" font-size="12.5" '
        f'fill="{esc(t["text"])}">{esc(identity["status"])}</text>'
    )
    y += 26

    # Profile ----------------------------------------------------------------
    text_row(section("profile", t), height=23)
    for k, v in cfg["profile"].items():
        text_row(kv(k, truncate(v, 40), 12, t))

    # Tech Stack -------------------------------------------------------------
    text_row(section("tech stack", t), height=23, dy=13)
    for item in cfg["skills"]:
        text_row(row_of((0, item["label"], t["key"])), height=20, size=16.5)
        text_row(indent(truncate(item["value"], 52), t), height=22, size=16.0)

    # GitHub -----------------------------------------------------------------
    text_row(section("github", t), height=23, dy=13)
    text_row(
        kv("Public Repos", fmt(stats.get("repos")), 19, t)
        + kv("Stars", fmt(stats.get("stars")), 44, t, key_col=28)
    )
    text_row(
        kv("Followers", fmt(stats.get("followers")), 19, t)
        + kv("Following", fmt(stats.get("following")), 44, t, key_col=28)
    )
    contrib_val = (
        f'{fmt(stats["contributions"])} (1y)'
        if stats.get("contributions") is not None
        else "n/a"
    )
    latest_push = stats.get("latest_push") or "n/a"
    text_row(
        kv("Contributions", contrib_val, 19, t)
        + kv("Last Push", latest_push, 44, t, key_col=28)
    )
    recent_repo = stats.get("recent_repo") or "n/a"
    text_row(kv("Recent Repo", truncate(recent_repo, 36), 19, t))

    # Top Languages ----------------------------------------------------------
    text_row(section("top languages", t), height=23, dy=13)
    langs = stats.get("langs") or []
    if langs:
        for lang_name, pct, colour in langs[:5]:
            label_row, gfx = bar(lang_name, float(pct), colour, t, baseline=y)
            text_row(label_row, height=22.0, size=16.5)
            graphics.append(gfx)
    else:
        text_row(indent("No language data available yet", t), height=22, size=16.0)

    # Projects ---------------------------------------------------------------
    text_row(section("projects", t), height=23, dy=13)
    projects = stats.get("selected_projects") or []
    if projects:
        for proj in projects[: cfg["projects"].get("max_display", 4)]:
            p_name = truncate(proj["name"], 15)
            p_desc = truncate(proj["description"], 48)
            p_url = proj.get("url")
            dots = max(2, 20 - len(p_name) - 2)
            row_markup = (
                row_of((0, p_name, t["value"]))
                + leaders(len(p_name), dots, t)
                + f'<tspan x="{x_of(20)}" fill="{esc(t["muted"])}" font-size="13">'
                f"{esc(p_desc)}</tspan>"
            )
            if p_url:
                panel.append(
                    f'<a href="{esc(p_url)}" target="_blank">'
                    f'<text x="{PANEL_X}" y="{round(y, 2)}" font-size="{BODY}">{row_markup}</text>'
                    f"</a>"
                )
                y += 23.0
            else:
                text_row(row_markup, height=23.0)
    else:
        text_row(indent("No public repositories found", t), height=23.0, size=16.0)

    # Contact ----------------------------------------------------------------
    text_row(section("contact", t), height=22, dy=13)
    y += 4
    email_href = (
        f"mailto:{contact['email']}" if contact.get("email_confirmed") else None
    )
    badge_specs = [
        ("gh:", contact["github"], contact["github_url"]),
        ("in:", contact["linkedin"], contact["linkedin_url"]),
        ("@ ", contact["email"], email_href),
    ]
    bx = float(PANEL_X)
    by = y
    for prefix, label, href in badge_specs:
        est_w = (len(prefix) + len(label)) * 7.4 + 24
        if bx > PANEL_X and bx + est_w > RIGHT_EDGE:
            bx = float(PANEL_X)
            by += 32
        markup, width = badge(prefix, label, bx, by, t, href=href)
        graphics.append(markup)
        bx += width + 8

    # Footer -----------------------------------------------------------------
    foot_y = H - 28
    panel.append(
        f'<text x="{PANEL_X}" y="{foot_y}" font-size="12.5" fill="{esc(t["muted"])}">'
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
        f'stroke="{esc(t["frame"])}" stroke-opacity=".8"/>',
        tile,
        art_block(art, art_colour),
        f'<path d="M{DIVIDER_X} 40V{H - 40}" stroke="{esc(t["frame"])}" stroke-opacity=".75"/>',
        *panel,
        *graphics,
        "</svg>",
    ]
    svg_text = "\n".join(line for line in svg_lines if line) + "\n"
    validate_svg(svg_text)
    return svg_text


def validate_svg(svg_text: str) -> None:
    """Ensure generated SVG is well-formed XML and stays within canvas bounds."""
    root = ET.fromstring(svg_text)
    if not root.tag.endswith("svg"):
        raise ValueError(f"Unexpected root tag: {root.tag}")
    for elem in root.iter():
        if elem.tag.endswith("text") and "y" in elem.attrib:
            y_val = float(elem.attrib["y"])
            if y_val < 0 or y_val > H:
                raise ValueError(f"SVG text element y={y_val} outside canvas 0..{H}")


# ---------------------------------------------------------------------------
# GitHub API Client (Live Stats + Repository Discovery)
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
    """GET GitHub REST endpoint with clear rate-limit and HTTP error handling."""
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
    """POST GraphQL query to GitHub API."""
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
    following { totalCount }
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
      }
    }
  }
}
"""


def top_languages(
    sizes: dict[str, int], colours: dict[str, str], take: int = 5
) -> list[list[Any]]:
    total = sum(sizes.values())
    if total <= 0:
        return []
    return [
        [name, round(size * 100.0 / total, 2), colours.get(name) or LANG_COLOURS.get(name, "#3b82f6")]
        for name, size in sorted(sizes.items(), key=lambda item: (-item[1], item[0]))[:take]
    ]


def contributions_public(login: str, tok: str | None) -> int | None:
    """Fetch 1-year public contribution count via GraphQL (if allowed) or public calendar."""
    if tok:
        try:
            data = github_graphql(CONTRIB_QUERY, {"login": login}, tok)
            return int(
                data["user"]["contributionsCollection"]["contributionCalendar"][
                    "totalContributions"
                ]
            )
        except Exception as exc:
            print(f"contributions via GraphQL unavailable ({exc}); checking public page", file=sys.stderr)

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
            return sum(counts.get(cid, 0) for cid in ids.values())
        heading = re.search(r"([\d,]+)\s+contributions?\s+in the last year", html, re.I)
        if heading:
            return int(heading.group(1).replace(",", ""))
    except Exception as exc:
        print(f"public contributions unavailable ({exc})", file=sys.stderr)
    return None


def fetch_repos_graphql(login: str, tok: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fetch user profile counts and public repos via GraphQL."""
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
            }
        )
    user_meta = {
        "public_repos": int(user["repositories"]["totalCount"]),
        "followers": int(user["followers"]["totalCount"]),
        "following": int(user["following"]["totalCount"]),
        "source": "graphql",
    }
    return user_meta, repos


def fetch_repos_rest(
    login: str, tok: str | None, existing_cache: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fetch user profile counts and public repos via REST API with per-repo cache fallback."""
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
            }
        )
    user_meta = {
        "public_repos": int(user_data.get("public_repos", len(repos))),
        "followers": int(user_data.get("followers", 0)),
        "following": int(user_data.get("following", 0)),
        "source": "rest",
    }
    return user_meta, repos


def select_projects(repos: list[dict[str, Any]], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Select meaningful, non-duplicate public repositories with factual descriptions."""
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
        if raw_desc:
            desc = raw_desc
        elif key in desc_overrides:
            desc = desc_overrides[key]
        elif repo.get("language"):
            desc = f"{repo['language']} project"
        else:
            desc = "Public repository"

        if repo.get("stars", 0) > 0:
            desc = f"{desc} · {repo['stars']}★"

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
    """Collect real GitHub profile stats, languages, and projects."""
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
    for repo in non_fork_repos:
        for lang_name, size in (repo.get("languages") or {}).items():
            sizes[lang_name] = sizes.get(lang_name, 0) + int(size)
        for lang_name, colour in (repo.get("language_colors") or {}).items():
            colours[lang_name] = colour

    active_repos = [
        r
        for r in non_fork_repos
        if r["name"].lower() != login.lower() and int(r.get("size") or 0) > 0
    ]
    active_repos.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)
    if active_repos:
        latest = active_repos[0]
        latest_push = (latest.get("pushed_at") or "")[:10] or None
        recent_lang = f" ({latest['language']})" if latest.get("language") else ""
        recent_repo = f"{latest['name']}{recent_lang}"
    else:
        latest_push = None
        recent_repo = None

    stars_total = sum(int(r.get("stars") or 0) for r in non_fork_repos)
    contributions = contributions_public(login, tok)
    selected_projects = select_projects(repos, cfg)

    now_date = date.today().isoformat()
    stats = {
        "updated": now_date,
        "repos": user_meta["public_repos"],
        "stars": stars_total,
        "followers": user_meta["followers"],
        "following": user_meta["following"],
        "contributions": contributions,
        "latest_push": latest_push,
        "recent_repo": recent_repo,
        "langs": top_languages(sizes, colours),
        "selected_projects": selected_projects,
        "source": user_meta["source"],
    }

    repo_cache_payload = {
        r["full_name"]: {
            "name": r["name"],
            "description": r["description"],
            "url": r["url"],
            "fork": r["fork"],
            "archived": r["archived"],
            "size": r["size"],
            "pushed_at": r["pushed_at"],
            "stars": r["stars"],
            "language": r["language"],
            "languages": r["languages"],
            "fetched_at": now_date,
        }
        for r in repos
    }
    return stats, repo_cache_payload


# ---------------------------------------------------------------------------
# Sample Data & Cache Loading
# ---------------------------------------------------------------------------
def build_sample_stats(cfg: dict[str, Any]) -> dict[str, Any]:
    """Deterministic sample dataset for preview rendering without touching live cache."""
    username = cfg["identity"]["username"]
    return {
        "updated": date.today().isoformat(),
        "repos": 4,
        "stars": 1,
        "followers": 3,
        "following": 6,
        "contributions": 11,
        "latest_push": "2026-11-03",
        "recent_repo": "RevenueAI (TypeScript)",
        "langs": [
            ["TypeScript", 97.86, "#3178c6"],
            ["CSS", 1.27, "#663399"],
            ["HTML", 0.39, "#e34c26"],
            ["Python", 0.29, "#3572A5"],
            ["JavaScript", 0.18, "#f1e05a"],
        ],
        "selected_projects": [
            {
                "name": "RevenueAI",
                "description": "Next.js + TypeScript web project",
                "url": f"https://github.com/{username}/RevenueAI",
            },
            {
                "name": "OSTEO",
                "description": "Osteoarthritis",
                "url": f"https://github.com/{username}/OSTEO",
            },
            {
                "name": "truckmanagement",
                "description": "React + TypeScript + Python web app · 1★",
                "url": f"https://github.com/{username}/truckmanagement",
            },
            {
                "name": "portfolio07",
                "description": "React + TypeScript + Supabase site",
                "url": f"https://github.com/{username}/portfolio07",
            },
        ],
        "source": "sample",
    }


def load_offline_stats(cfg: dict[str, Any]) -> dict[str, Any]:
    """Load cached stats safely, rebuilding project selection from cache/repos.json if present."""
    if not STATS_CACHE.exists():
        raise FileNotFoundError(
            f"Offline cache missing ({STATS_CACHE}). Run `python build.py` first or use `--sample`."
        )
    stats = json.loads(STATS_CACHE.read_text(encoding="utf-8"))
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
    """Update SVG cache-busting query string in README.md."""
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
    mode.add_argument(
        "--offline",
        action="store_true",
        help="Render from cache/stats.json without making GitHub API requests",
    )
    mode.add_argument(
        "--sample",
        action="store_true",
        help="Render deterministic sample card into preview/ without modifying cache or README",
    )
    parser.add_argument(
        "--light-art",
        default="tile",
        choices=["tile", "flip", "ink"],
        help="How the ASCII portrait is rendered on the light card",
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
        f"Rendered {out_dir} ({stats.get('repos', 0)} public repos, "
        f"{stats.get('stars', 0)} stars, source={stats.get('source', 'unknown')})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
