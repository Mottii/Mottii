#!/usr/bin/env python3
"""Regenerates rabbit-contributions.svg from live GitHub contribution data.
Uses the GitHub GraphQL API when CONTRIB_TOKEN is provided (to include private
contributions without changing public profile settings), and falls back cleanly
to the public contributions HTML endpoint. Stdlib only (no pip installs).
"""
import datetime
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from xml.sax.saxutils import escape as xml_escape

USERNAME = (
    os.environ.get("GH_USERNAME")
    or os.environ.get("GITHUB_REPOSITORY_OWNER")
    or "Mottii"
)
OUT_PATH = os.environ.get("OUT_PATH", "rabbit-contributions.svg")
CONTRIB_TOKEN = os.environ.get("CONTRIB_TOKEN", "").strip()

CELL = 11
GAP = 3
STEP = CELL + GAP
LEFT_PAD = 36
TOP_PAD = 40
BOTTOM_PAD = 26
RIGHT_PAD = 16
SECONDS_PER_STEP = 0.11
BOUNCE_H = 5.5

LEVEL_COLOR = {
    0: "#0d1f16",
    1: "#0f4d28",
    2: "#158a3d",
    3: "#22c955",
    4: "#39ff6e",
}
FLASH_BRIGHT = "#cfffd8"
FLASH_DIM = "#1c3f2a"

GRAPHQL_LEVEL = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            contributionLevel
          }
        }
      }
    }
  }
}
"""


def parse_contributions_graphql(payload):
    """Parse GitHub GraphQL contributionCalendar JSON payload."""
    if payload.get("errors"):
        messages = ", ".join(
            str(err.get("message", "GraphQL error")) for err in payload["errors"]
        )
        raise RuntimeError(f"GraphQL API returned errors: {messages}")

    user = (payload.get("data") or {}).get("user")
    if not user:
        raise RuntimeError("GraphQL response missing user object")

    calendar = (
        user.get("contributionsCollection", {}).get("contributionCalendar") or {}
    )
    weeks = calendar.get("weeks") or []

    date_level = {}
    date_count = {}
    for week in weeks:
        for day in week.get("contributionDays") or []:
            d_str = day.get("date")
            lvl_name = day.get("contributionLevel", "NONE")
            count = day.get("contributionCount", 0)
            if not d_str:
                continue
            d_obj = datetime.date.fromisoformat(d_str)
            date_level[d_obj] = GRAPHQL_LEVEL.get(lvl_name, 0)
            date_count[d_obj] = int(count)

    if not date_level:
        raise RuntimeError("No contribution days found in GraphQL response")

    total = calendar.get("totalContributions")
    total_contributions = int(total) if total is not None else sum(date_count.values())
    return date_level, date_count, total_contributions


def fetch_contributions_graphql(username, token):
    """Fetch contribution calendar via GitHub GraphQL API using a token."""
    body = json.dumps(
        {"query": GRAPHQL_QUERY, "variables": {"login": username}}
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=body,
        method="POST",
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Mottii-rabbit-graph",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return parse_contributions_graphql(payload)


def parse_contributions_html(html):
    """Parse GitHub public /users/<name>/contributions HTML fragment."""
    total_contributions = None
    for heading_match in re.finditer(r"<h2\b[^>]*>(.*?)</h2>", html, re.S | re.I):
        heading_text = re.sub(r"<[^>]+>", " ", heading_match.group(1))
        total_match = re.search(
            r"([\d,]+)\s+contributions?\s+in\s+the\s+last\s+year",
            heading_text,
            re.I,
        )
        if total_match:
            total_contributions = int(total_match.group(1).replace(",", ""))
            break

    tbody_match = re.search(r"<tbody\b[^>]*>(.*?)</tbody>", html, re.S | re.I)
    scope = tbody_match.group(1) if tbody_match else html

    date_level = {}
    for td_match in re.finditer(r"<td\b[^>]*>", scope, re.I):
        tag = td_match.group(0)
        date_match = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', tag)
        level_match = re.search(r'data-level="(\d+)"', tag)
        if date_match and level_match:
            d_obj = datetime.date.fromisoformat(date_match.group(1))
            lvl = max(0, min(4, int(level_match.group(1))))
            date_level[d_obj] = lvl

    if not date_level:
        raise RuntimeError("No contribution cells parsed from HTML")

    return date_level, {}, total_contributions


def fetch_contributions_html(username):
    """Fetch public contribution calendar HTML from github.com."""
    url = f"https://github.com/users/{username}/contributions"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8")
    return parse_contributions_html(html)


def fetch_contributions(username, token=""):
    """Fetch contributions using GraphQL token when available, else HTML scrape."""
    if token:
        try:
            return fetch_contributions_graphql(username, token)
        except Exception as exc:  # noqa: BLE001 - intentional fallback to public HTML
            print(
                f"Warning: GraphQL fetch failed ({type(exc).__name__}: {exc}); "
                "falling back to public contributions HTML.",
                file=sys.stderr,
            )
    return fetch_contributions_html(username)


def build_grid(date_level):
    """Arrange date->level mapping into a 7xN Sunday-through-Saturday grid."""
    mind, maxd = min(date_level), max(date_level)

    def row_of(d):
        return (d.weekday() + 1) % 7  # Sunday -> 0 ... Saturday -> 6

    start_sunday = mind - datetime.timedelta(days=row_of(mind))
    num_days = (maxd - start_sunday).days + 1
    num_weeks = (num_days + 6) // 7

    grid = [[None] * num_weeks for _ in range(7)]
    for d, lvl in date_level.items():
        offset = (d - start_sunday).days
        col = offset // 7
        row = offset % 7
        grid[row][col] = (d.isoformat(), lvl)
    return grid, num_weeks


def cell_xy(row, col):
    """Return center coordinates for grid cell (row, col)."""
    x = LEFT_PAD + col * STEP + CELL / 2
    y = TOP_PAD + row * STEP + CELL / 2
    return x, y


def _fmt_kt(value):
    """Format a normalized SMIL keyTime in [0, 1] compactly."""
    if value <= 0.0:
        return "0"
    if value >= 1.0:
        return "1"
    s = f"{value:.5f}".rstrip("0").rstrip(".")
    return s or "0"


def _pulse_keyframes(f, df_in, df_out, base_val, peak_val):
    """Build synchronized infinite-loop (values, keyTimes) for a cell pulse."""
    if f <= 0.0002:
        t1 = min(df_out, 0.999)
        times = [0.0, t1, 1.0]
        vals = [peak_val, base_val, base_val]
    elif f >= 0.9998:
        t0 = max(0.0001, 1.0 - df_in)
        times = [0.0, t0, 1.0]
        vals = [base_val, base_val, peak_val]
    elif f + df_out >= 0.999:
        t0 = max(0.0001, f - df_in)
        t1 = min(0.9999, f)
        times = [0.0, t0, t1, 1.0]
        vals = [base_val, base_val, peak_val, base_val]
    else:
        t0 = max(0.0001, f - df_in)
        t1 = f
        t2 = min(0.9999, f + df_out)
        times = [0.0, t0, t1, t2, 1.0]
        vals = [base_val, base_val, peak_val, base_val, base_val]

    # Round and preserve non-decreasing order in [0, 1]
    norm_times = []
    for i, t in enumerate(times):
        rt = 0.0 if i == 0 else (1.0 if i == len(times) - 1 else round(t, 5))
        if norm_times and rt < norm_times[-1]:
            rt = norm_times[-1]
        norm_times.append(rt)

    return ";".join(vals), ";".join(_fmt_kt(t) for t in norm_times)


def build_svg(grid, num_weeks, username, date_count=None, total_contributions=None):
    """Build Matrix-themed animated SVG contribution graph with hopping rabbit."""
    date_count = date_count or {}
    rows = 7
    grid_right = LEFT_PAD + num_weeks * STEP - GAP
    width = grid_right + RIGHT_PAD
    height = TOP_PAD + rows * STEP - GAP + BOTTOM_PAD

    path_cells = []
    active_days = 0
    for col in range(num_weeks):
        row_order = range(rows) if col % 2 == 0 else range(rows - 1, -1, -1)
        for row in row_order:
            cell = grid[row][col]
            if cell is None:
                continue
            d_iso, lvl = cell
            if lvl > 0:
                active_days += 1
            path_cells.append((row, col, d_iso, lvl))

    n = len(path_cells)
    total_dur = round(SECONDS_PER_STEP * max(n - 1, 1), 3)

    pts = [cell_xy(r, c) for (r, c, _, _) in path_cells]
    cum_dist = [0.0]
    for i in range(1, n):
        cum_dist.append(
            cum_dist[-1]
            + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
        )
    total_dist = cum_dist[-1] if cum_dist[-1] > 0 else 1.0

    safe_user = xml_escape(username)
    if total_contributions is not None:
        header_text = (
            f"{safe_user}@github:~$ contributions --year  "
            f"// {total_contributions:,} total"
        )
    else:
        header_text = (
            f"{safe_user}@github:~$ contributions --year  "
            "// hopping through the Matrix"
        )

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {width} {height}" width="100%" height="{height}" '
        f'role="img" aria-label="{safe_user} GitHub contribution graph with hopping white rabbit">',
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="6" '
        f'fill="#0D0208" stroke="#0f4d28" stroke-width="1"/>',
        f'<text x="14" y="18" font-family="monospace" font-size="11.5" '
        f'fill="#39ff6e" opacity="0.9">{header_text}</text>',
    ]

    # Month labels above grid columns (spaced >= 3 columns apart)
    last_month = None
    last_label_col = -1
    for col in range(num_weeks):
        first_cell = next((grid[r][col] for r in range(rows) if grid[r][col]), None)
        if first_cell is None:
            continue
        d_obj = datetime.date.fromisoformat(first_cell[0])
        ym = (d_obj.year, d_obj.month)
        if ym != last_month:
            should_label = (
                d_obj.day <= 10
                if last_label_col == -1
                else (col - last_label_col) >= 3
            )
            if should_label:
                lx = LEFT_PAD + col * STEP
                svg.append(
                    f'<text x="{lx}" y="33" font-family="monospace" font-size="9" '
                    f'fill="#39ff6e" opacity="0.65">{xml_escape(d_obj.strftime("%b"))}</text>'
                )
                last_label_col = col
            last_month = ym

    # Weekday labels along left edge
    for row, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ly = TOP_PAD + row * STEP + CELL - 2
        svg.append(
            f'<text x="12" y="{ly}" font-family="monospace" font-size="9" '
            f'fill="#39ff6e" opacity="0.55">{label}</text>'
        )

    # Contribution cells with nested infinite SMIL fill animations (no xlink:href)
    df_in = min(0.06 / total_dur, 0.002)
    sparkles = []
    for idx, (row, col, d_iso, lvl) in enumerate(path_cells):
        x = LEFT_PAD + col * STEP
        y = TOP_PAD + row * STEP
        base = LEVEL_COLOR[lvl]
        flash = FLASH_DIM if lvl == 0 else FLASH_BRIGHT
        dur_s = 0.3 if lvl == 0 else 0.55
        f = cum_dist[idx] / total_dist

        d_obj = datetime.date.fromisoformat(d_iso)
        if d_obj in date_count:
            cnt = date_count[d_obj]
            title_txt = f"{d_iso}: {cnt} contribution{'s' if cnt != 1 else ''}"
        else:
            title_txt = f"{d_iso}: level {lvl}"

        fill_vals, fill_kts = _pulse_keyframes(
            f, df_in, dur_s / total_dur, base, flash
        )
        svg.append(
            f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" rx="2" fill="{base}">'
            f"<title>{xml_escape(title_txt)}</title>"
            f'<animate attributeName="fill" values="{fill_vals}" '
            f'keyTimes="{fill_kts}" dur="{total_dur}s" repeatCount="indefinite"/>'
            f"</rect>"
        )

        if lvl > 0:
            cx, cy = cell_xy(row, col)
            op_vals, op_kts = _pulse_keyframes(
                f, df_in, 0.9 / total_dur, "0", "1"
            )
            sc_vals, sc_kts = _pulse_keyframes(
                f, df_in, 0.9 / total_dur, "0.2", "1.25"
            )
            sparkles.append(
                f'<g transform="translate({cx},{cy})" opacity="0">'
                f'<path d="M0,-6 L1.4,-1.4 L6,0 L1.4,1.4 L0,6 L-1.4,1.4 L-6,0 L-1.4,-1.4 Z" fill="#eaffef"/>'
                f'<animate attributeName="opacity" values="{op_vals}" '
                f'keyTimes="{op_kts}" dur="{total_dur}s" repeatCount="indefinite"/>'
                f'<animateTransform attributeName="transform" type="scale" '
                f'values="{sc_vals}" keyTimes="{sc_kts}" additive="sum" '
                f'dur="{total_dur}s" repeatCount="indefinite"/>'
                f"</g>"
            )

    svg.extend(sparkles)

    # Footer: active days on left, Less...More legend on right
    y_footer = height - 9
    day_word = "day" if active_days == 1 else "days"
    svg.append(
        f'<text x="{LEFT_PAD}" y="{y_footer}" font-family="monospace" font-size="9" '
        f'fill="#39ff6e" opacity="0.55">{active_days} active {day_word}</text>'
    )
    swatches_end = grid_right - 28
    less_x = swatches_end - 62
    svg.append(
        f'<text x="{less_x}" y="{y_footer}" font-family="monospace" font-size="9" '
        f'fill="#39ff6e" opacity="0.55" text-anchor="end">Less</text>'
    )
    for lvl in range(5):
        sx = swatches_end - (4 - lvl) * 12 - 9
        sy = y_footer - 8
        svg.append(
            f'<rect x="{sx}" y="{sy}" width="9" height="9" rx="2" fill="{LEVEL_COLOR[lvl]}"/>'
        )
    svg.append(
        f'<text x="{grid_right}" y="{y_footer}" font-family="monospace" font-size="9" '
        f'fill="#39ff6e" opacity="0.55" text-anchor="end">More</text>'
    )

    # Upright hopping white rabbit (outer <g> moves along path, inner <g> hops)
    if n >= 2:
        path_d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        svg.append(
            "<g>"
            f'<animateMotion path="{path_d}" dur="{total_dur}s" repeatCount="indefinite"/>'
            "<g>"
            '<animateTransform attributeName="transform" type="translate" '
            f'values="0,0; 0,-{BOUNCE_H}; 0,0" keyTimes="0;0.5;1" '
            f'dur="{SECONDS_PER_STEP:.3f}s" repeatCount="indefinite"/>'
            '<ellipse cx="-2.4" cy="-6.8" rx="1.4" ry="3.5" fill="#f7f7f7" stroke="#111" stroke-width="0.45" transform="rotate(-14 -2.4 -6.8)"/>'
            '<ellipse cx="-2.4" cy="-6.6" rx="0.65" ry="2.1" fill="#ff9db3" transform="rotate(-14 -2.4 -6.6)"/>'
            '<ellipse cx="1.8" cy="-6.9" rx="1.4" ry="3.5" fill="#f7f7f7" stroke="#111" stroke-width="0.45" transform="rotate(14 1.8 -6.9)"/>'
            '<ellipse cx="1.8" cy="-6.7" rx="0.65" ry="2.1" fill="#ff9db3" transform="rotate(14 1.8 -6.7)"/>'
            '<circle cx="-5.2" cy="1.6" r="1.7" fill="#ffffff" stroke="#111" stroke-width="0.4"/>'
            '<ellipse cx="0" cy="0" rx="5.0" ry="4.0" fill="#f7f7f7" stroke="#111" stroke-width="0.55"/>'
            '<circle cx="2.1" cy="-0.8" r="0.85" fill="#111"/>'
            '<circle cx="2.35" cy="-1.1" r="0.3" fill="#00FF41"/>'
            '<circle cx="4.3" cy="0.6" r="0.65" fill="#ff8fab"/>'
            '<ellipse cx="-1.5" cy="3.8" rx="1.4" ry="0.7" fill="#eaeaea" stroke="#111" stroke-width="0.35"/>'
            '<ellipse cx="2.0" cy="3.8" rx="1.5" ry="0.7" fill="#f7f7f7" stroke="#111" stroke-width="0.35"/>'
            "</g>"
            "</g>"
        )

    svg.append("</svg>")
    return "".join(svg)


def main():
    source = "graphql" if CONTRIB_TOKEN else "html"
    date_level, date_count, total_contributions = fetch_contributions(
        USERNAME, CONTRIB_TOKEN
    )
    grid, num_weeks = build_grid(date_level)
    svg = build_svg(grid, num_weeks, USERNAME, date_count, total_contributions)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write(svg)
    active = sum(1 for v in date_level.values() if v > 0)
    print(
        f"Wrote {OUT_PATH} ({len(svg)} bytes) for {USERNAME} "
        f"[mode={source}, days={len(date_level)}, active={active}, total={total_contributions}]"
    )


if __name__ == "__main__":
    main()
