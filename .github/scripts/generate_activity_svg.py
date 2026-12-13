#!/usr/bin/env python3
"""Generate a custom Matrix/Terminal HUD SVG card for GitHub Activity (Stats, Streak, Languages)."""

from __future__ import annotations

import html
import json
import math
import os
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

GRAPHQL_URL = "https://api.github.com/graphql"

DEFAULT_LANG_COLORS: dict[str, str] = {
    "Python": "#3572A5",
    "TypeScript": "#3178c6",
    "JavaScript": "#f1e05a",
    "Jupyter Notebook": "#DA5B0B",
    "C++": "#f34b7d",
    "C": "#555555",
    "Java": "#b07219",
    "Go": "#00ADD8",
    "Rust": "#dea584",
    "HTML": "#e34c26",
    "CSS": "#663399",
    "Shell": "#89e051",
    "Dockerfile": "#384d54",
    "SQL": "#e38c00",
}


@dataclass
class StreakInfo:
    length: int
    start: date | None
    end: date | None


@dataclass
class LanguageStat:
    name: str
    color: str
    size: int
    percent: float


@dataclass
class GitHubStats:
    username: str
    display_name: str
    created_date: date
    total_commits: int
    total_prs: int
    total_stars: int
    total_issues: int
    total_reviews: int
    followers: int
    contributed_to: int
    total_contributions: int
    current_streak: StreakInfo
    longest_streak: StreakInfo
    rank_level: str
    rank_progress: float  # 0.0 .. 1.0 (higher = better)
    top_languages: list[LanguageStat]


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def get_token() -> str:
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        return token
    # Convenience fallback for local runs when GitHub CLI is logged in.
    try:
        res = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        cli_token = res.stdout.strip()
        if cli_token:
            return cli_token
    except (FileNotFoundError, subprocess.SubprocessError, TimeoutError):
        pass
    raise RuntimeError(
        "Missing GITHUB_TOKEN environment variable (and `gh auth token` is unavailable)."
    )


def graphql_query(query: str, variables: dict[str, Any], token: str) -> dict[str, Any]:
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "HnhanBk415-Activity-Card-Generator",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {err_body[:300]}") from exc

    if payload.get("errors"):
        raise RuntimeError(f"GitHub GraphQL error: {payload['errors']}")
    return payload["data"]


def calculate_rank(
    commits: int,
    prs: int,
    issues: int,
    reviews: int,
    stars: int,
    followers: int,
) -> tuple[str, float]:
    """Match github-readme-stats all-commits percentile ranking formula."""
    exp_cdf = lambda x: 1.0 - math.pow(2.0, -x)
    log_cdf = lambda x: x / (1.0 + x)

    total_weight = 2 + 3 + 1 + 1 + 4 + 1
    weighted = (
        2.0 * exp_cdf(commits / 1000.0)
        + 3.0 * exp_cdf(prs / 50.0)
        + 1.0 * exp_cdf(issues / 25.0)
        + 1.0 * exp_cdf(reviews / 2.0)
        + 4.0 * log_cdf(stars / 50.0)
        + 1.0 * log_cdf(followers / 10.0)
    )
    rank = 1.0 - (weighted / total_weight)
    percentile = rank * 100.0

    thresholds = [
        (1.0, "S"),
        (12.5, "A+"),
        (25.0, "A"),
        (37.5, "A-"),
        (50.0, "B+"),
        (62.5, "B"),
        (75.0, "B-"),
        (87.5, "C+"),
        (100.0, "C"),
    ]
    level = "C"
    for cutoff, grade in thresholds:
        if percentile <= cutoff:
            level = grade
            break

    progress = max(0.08, min(0.98, 1.0 - rank))
    return level, progress


def compute_streaks(daily_counts: dict[date, int], today: date) -> tuple[StreakInfo, StreakInfo]:
    if not daily_counts:
        empty = StreakInfo(0, None, None)
        return empty, empty

    sorted_days = sorted(d for d in daily_counts if d <= today)
    if not sorted_days:
        empty = StreakInfo(0, None, None)
        return empty, empty

    # Longest streak across full calendar history
    longest = StreakInfo(0, None, None)
    run_len = 0
    run_start: date | None = None
    prev_day: date | None = None

    for day in sorted_days:
        count = daily_counts.get(day, 0)
        if count > 0:
            if prev_day is not None and day == prev_day + timedelta(days=1) and run_len > 0:
                run_len += 1
            else:
                run_len = 1
                run_start = day
            if run_len >= longest.length:
                longest = StreakInfo(run_len, run_start, day)
        else:
            run_len = 0
            run_start = None
        prev_day = day

    # Current streak: starts today if today > 0, else yesterday if yesterday > 0
    anchor: date | None = None
    if daily_counts.get(today, 0) > 0:
        anchor = today
    elif daily_counts.get(today - timedelta(days=1), 0) > 0:
        anchor = today - timedelta(days=1)

    if anchor is None:
        current = StreakInfo(0, None, None)
    else:
        curr_end = anchor
        curr_start = anchor
        curr_len = 1
        cursor = anchor - timedelta(days=1)
        while daily_counts.get(cursor, 0) > 0:
            curr_start = cursor
            curr_len += 1
            cursor -= timedelta(days=1)
        current = StreakInfo(curr_len, curr_start, curr_end)

    return current, longest


def format_date_range(start: date | None, end: date | None, today: date) -> str:
    if not start or not end:
        return "No active streak"
    if start == end:
        return start.strftime("%b %d, %Y") if start.year != today.year else start.strftime("%b %d")
    if start.year == end.year == today.year:
        return f"{start.strftime('%b %d')} – {end.strftime('%b %d')}"
    if start.year == end.year:
        return f"{start.strftime('%b %d')} – {end.strftime('%b %d, %Y')}"
    return f"{start.strftime('%b %d, %Y')} – {end.strftime('%b %d, %Y')}"


def format_number(n: int) -> str:
    return f"{n:,}"


def fetch_github_stats(
    username: str,
    token: str,
    tz_offset_hours: int,
    hide_langs: set[str],
    top_langs_count: int,
) -> GitHubStats:
    overview_query = """
    query($username: String!) {
      user(login: $username) {
        name
        createdAt
        followers { totalCount }
        pullRequests(first: 1) { totalCount }
        issues(first: 1) { totalCount }
        repositoriesContributedTo(
          first: 1
          contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]
        ) {
          totalCount
        }
        repositories(
          first: 100
          ownerAffiliations: OWNER
          isFork: false
          privacy: PUBLIC
          orderBy: { field: UPDATED_AT, direction: DESC }
        ) {
          nodes {
            name
            stargazerCount
            languages(first: 10, orderBy: { field: SIZE, direction: DESC }) {
              edges {
                size
                node { name color }
              }
            }
          }
        }
        contributionsCollection {
          contributionYears
        }
      }
    }
    """
    data = graphql_query(overview_query, {"username": username}, token)
    user = data.get("user")
    if not user:
        raise RuntimeError(f"GitHub user '{username}' not found.")

    years: list[int] = sorted(user["contributionsCollection"].get("contributionYears") or [])
    today = datetime.now(timezone(timedelta(hours=tz_offset_hours))).date()
    if not years:
        years = [today.year]

    # Query every contribution year in a single aliased GraphQL call
    year_blocks = []
    for y in years:
        year_blocks.append(
            f'''
            y{y}: contributionsCollection(from: "{y}-01-01T00:00:00Z", to: "{y}-12-31T23:59:59Z") {{
              totalCommitContributions
              restrictedContributionsCount
              totalPullRequestReviewContributions
              contributionCalendar {{
                totalContributions
                weeks {{
                  contributionDays {{
                    date
                    contributionCount
                  }}
                }}
              }}
            }}
            '''
        )

    years_query = f"""
    query($username: String!) {{
      user(login: $username) {{
        {"".join(year_blocks)}
      }}
    }}
    """
    years_data = graphql_query(years_query, {"username": username}, token)["user"]

    total_commits = 0
    total_reviews = 0
    total_contributions = 0
    daily_counts: dict[date, int] = {}

    for y in years:
        block = years_data.get(f"y{y}") or {}
        total_commits += int(block.get("totalCommitContributions") or 0)
        total_commits += int(block.get("restrictedContributionsCount") or 0)
        total_reviews += int(block.get("totalPullRequestReviewContributions") or 0)
        cal = block.get("contributionCalendar") or {}
        total_contributions += int(cal.get("totalContributions") or 0)
        for week in cal.get("weeks") or []:
            for day_item in week.get("contributionDays") or []:
                d = date.fromisoformat(day_item["date"])
                c = int(day_item.get("contributionCount") or 0)
                daily_counts[d] = max(daily_counts.get(d, 0), c)

    current_streak, longest_streak = compute_streaks(daily_counts, today)

    # Stars & top languages across owned non-fork public repositories
    repos = (user.get("repositories") or {}).get("nodes") or []
    total_stars = sum(int(r.get("stargazerCount") or 0) for r in repos if r)

    lang_sizes: dict[str, int] = {}
    lang_colors: dict[str, str] = {}
    for repo in repos:
        if not repo:
            continue
        edges = ((repo.get("languages") or {}).get("edges")) or []
        for edge in edges:
            node = edge.get("node") or {}
            name = node.get("name") or ""
            size = int(edge.get("size") or 0)
            if not name or size <= 0 or name.lower() in hide_langs:
                continue
            lang_sizes[name] = lang_sizes.get(name, 0) + size
            if node.get("color"):
                lang_colors[name] = node["color"]

    total_lang_bytes = sum(lang_sizes.values())
    sorted_langs = sorted(lang_sizes.items(), key=lambda kv: kv[1], reverse=True)[:top_langs_count]
    top_languages = [
        LanguageStat(
            name=name,
            color=lang_colors.get(name) or DEFAULT_LANG_COLORS.get(name, "#8b949e"),
            size=size,
            percent=(size * 100.0 / total_lang_bytes) if total_lang_bytes else 0.0,
        )
        for name, size in sorted_langs
    ]

    total_prs = int((user.get("pullRequests") or {}).get("totalCount") or 0)
    total_issues = int((user.get("issues") or {}).get("totalCount") or 0)
    contributed_to = int((user.get("repositoriesContributedTo") or {}).get("totalCount") or 0)
    followers = int((user.get("followers") or {}).get("totalCount") or 0)

    rank_level, rank_progress = calculate_rank(
        commits=total_commits,
        prs=total_prs,
        issues=total_issues,
        reviews=total_reviews,
        stars=total_stars,
        followers=followers,
    )

    created_raw = user.get("createdAt") or f"{today.year}-01-01T00:00:00Z"
    created_dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00")).date()

    return GitHubStats(
        username=username,
        display_name=(user.get("name") or username).strip(),
        created_date=created_dt,
        total_commits=total_commits,
        total_prs=total_prs,
        total_stars=total_stars,
        total_issues=total_issues,
        total_reviews=total_reviews,
        followers=followers,
        contributed_to=contributed_to,
        total_contributions=total_contributions,
        current_streak=current_streak,
        longest_streak=longest_streak,
        rank_level=rank_level,
        rank_progress=rank_progress,
        top_languages=top_languages,
    )


def render_svg(stats: GitHubStats, tz_offset_hours: int) -> str:
    today = datetime.now(timezone(timedelta(hours=tz_offset_hours))).date()
    since_label = f"{stats.created_date.strftime('%b %d, %Y')} – Present"
    curr_range = format_date_range(stats.current_streak.start, stats.current_streak.end, today)
    long_range = format_date_range(stats.longest_streak.start, stats.longest_streak.end, today)

    # Rank circle geometry (r=42)
    rank_r = 42.0
    rank_circ = 2.0 * math.pi * rank_r
    rank_offset = rank_circ * (1.0 - stats.rank_progress)

    # Current streak circle geometry (r=35)
    streak_r = 35.0
    streak_circ = 2.0 * math.pi * streak_r
    streak_ratio = 0.0
    if stats.current_streak.length > 0:
        denom = max(stats.longest_streak.length, 7)
        streak_ratio = max(0.18, min(1.0, stats.current_streak.length / denom))
    streak_offset = streak_circ * (1.0 - streak_ratio)

    # Metric rows in Left Panel
    metrics = [
        (
            "Total Commits",
            format_number(stats.total_commits),
            '<circle cx="44" cy="{cy}" r="3.2" fill="none" stroke="#8b949e" stroke-width="1.4" />'
            '<line x1="38" y1="{cy}" x2="40.8" y2="{cy}" stroke="#8b949e" stroke-width="1.4" />'
            '<line x1="47.2" y1="{cy}" x2="50" y2="{cy}" stroke="#8b949e" stroke-width="1.4" />',
        ),
        (
            "Total PRs",
            format_number(stats.total_prs),
            '<circle cx="41" cy="{cy_top}" r="2" fill="none" stroke="#8b949e" stroke-width="1.3" />'
            '<circle cx="41" cy="{cy_bot}" r="2" fill="none" stroke="#8b949e" stroke-width="1.3" />'
            '<circle cx="48" cy="{cy_bot}" r="2" fill="none" stroke="#8b949e" stroke-width="1.3" />'
            '<line x1="41" y1="{cy_mid1}" x2="41" y2="{cy_mid2}" stroke="#8b949e" stroke-width="1.3" />'
            '<path d="M 48 {cy_mid2} L 48 {cy_top} L 45 {cy_top}" fill="none" stroke="#8b949e" stroke-width="1.3" />',
        ),
        (
            "Total Stars",
            format_number(stats.total_stars),
            '<polygon points="44,{s0} 45.7,{s1} 49.4,{s2} 46.7,{s3} 47.4,{s4} 44,{s5} 40.6,{s4} 41.3,{s3} 38.6,{s2} 42.3,{s1}" '
            'fill="none" stroke="#8b949e" stroke-width="1.25" stroke-linejoin="round" />',
        ),
        (
            "Total Issues",
            format_number(stats.total_issues),
            '<circle cx="44" cy="{cy}" r="5.2" fill="none" stroke="#8b949e" stroke-width="1.3" />'
            '<circle cx="44" cy="{cy}" r="1.4" fill="#8b949e" />',
        ),
        (
            "Contributed To",
            format_number(stats.contributed_to),
            '<rect x="39" y="{r_top}" width="10" height="10.5" rx="1.5" fill="none" stroke="#8b949e" stroke-width="1.3" />'
            '<line x1="42" y1="{r_top}" x2="42" y2="{r_bot}" stroke="#8b949e" stroke-width="1.1" />',
        ),
    ]

    metric_rows_svg: list[str] = []
    start_y = 104
    row_step = 26
    for idx, (label, val, icon_tpl) in enumerate(metrics):
        y = start_y + idx * row_step
        cy = y - 4
        icon = icon_tpl.format(
            cy=cy,
            cy_top=cy - 3.6,
            cy_bot=cy + 3.6,
            cy_mid1=cy - 1.6,
            cy_mid2=cy + 1.6,
            s0=cy - 5.2,
            s1=cy - 1.8,
            s2=cy - 1.4,
            s3=cy + 1.2,
            s4=cy + 4.8,
            s5=cy + 3.0,
            r_top=cy - 5.2,
            r_bot=cy + 5.3,
        )
        metric_rows_svg.append(
            f"    {icon}\n"
            f'    <text x="60" y="{y}" class="sans" font-size="13" font-weight="500" fill="#c9d1d9">{esc(label)}</text>\n'
            f'    <line x1="176" y1="{y - 4}" x2="256" y2="{y - 4}" stroke="#30363d" stroke-width="1" stroke-dasharray="2 4" opacity="0.65" />\n'
            f'    <text x="318" y="{y}" text-anchor="end" class="mono" font-size="13.5" font-weight="700" fill="#ffffff">{esc(val)}</text>'
        )

    # Segmented language bar & 3x2 legend
    bar_x = 38.0
    bar_y = 280.0
    bar_w = 924.0
    bar_h = 8.0
    gap = 2.0

    bar_segments_svg: list[str] = []
    legend_items_svg: list[str] = []

    langs = stats.top_languages
    if langs:
        top_sum = sum(l.size for l in langs) or 1
        usable_w = bar_w - gap * max(0, len(langs) - 1)
        cursor_x = bar_x
        for i, lang in enumerate(langs):
            raw_w = usable_w * (lang.size / top_sum)
            seg_w = max(4.0, raw_w)
            if i == len(langs) - 1:
                seg_w = max(4.0, (bar_x + bar_w) - cursor_x)
            bar_segments_svg.append(
                f'      <rect x="{cursor_x:.2f}" y="{bar_y:.1f}" width="{seg_w:.2f}" height="{bar_h:.1f}" fill="{esc(lang.color)}" />'
            )
            cursor_x += seg_w + gap

        col_xs = [38, 360, 682]
        row_ys = [316, 344]
        for i, lang in enumerate(langs[:6]):
            col = i % 3
            row = i // 3
            lx = col_xs[col]
            ly = row_ys[row]
            pct_str = f"{lang.percent:.2f}%"
            legend_items_svg.append(
                f'    <circle cx="{lx + 5}" cy="{ly - 4}" r="4.2" fill="{esc(lang.color)}" />\n'
                f'    <text x="{lx + 18}" y="{ly}" class="sans" font-size="13" font-weight="600" fill="#c9d1d9">{esc(lang.name)}</text>\n'
                f'    <text x="{lx + 280}" y="{ly}" text-anchor="end" class="mono" font-size="12" font-weight="500" fill="#8b949e">{esc(pct_str)}</text>'
            )
    else:
        bar_segments_svg.append(
            f'      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" fill="#30363d" />'
        )
        legend_items_svg.append(
            '    <text x="500" y="326" text-anchor="middle" class="mono" font-size="12" fill="#8b949e">No public repository language data yet.</text>'
        )

    username_upper = esc(stats.username.upper())
    sync_label = f"SYNC // @{stats.username.upper()}"
    # Estimate monospace width at font-size=10.5, letter-spacing=2 (~8.4px/char) + 14px gap
    sync_dot_cx = max(620, round(962 - len(sync_label) * 8.4 - 14))

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 384" width="100%" height="384" role="img" aria-label="{esc(stats.display_name)} GitHub Activity">
  <defs>
    <style>
      .sans {{
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
        user-select: none;
      }}
      .mono {{
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        user-select: none;
      }}
      @keyframes pulse {{
        0%, 100% {{ opacity: 0.25; }}
        50% {{ opacity: 0.95; }}
      }}
      @keyframes scan {{
        0% {{ transform: translateX(-160px); opacity: 0; }}
        15% {{ opacity: 0.55; }}
        85% {{ opacity: 0.55; }}
        100% {{ transform: translateX(1000px); opacity: 0; }}
      }}
      .dot-pulse {{ animation: pulse 2.4s ease-in-out infinite; }}
      .scan-beam {{ animation: scan 6.2s linear infinite; }}
    </style>

    <linearGradient id="h-rule" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#30363d" stop-opacity="0" />
      <stop offset="0.1" stop-color="#30363d" stop-opacity="0.75" />
      <stop offset="0.5" stop-color="#8b949e" stop-opacity="0.45" />
      <stop offset="0.9" stop-color="#30363d" stop-opacity="0.75" />
      <stop offset="1" stop-color="#30363d" stop-opacity="0" />
    </linearGradient>

    <linearGradient id="v-rule" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#30363d" stop-opacity="0" />
      <stop offset="0.2" stop-color="#8b949e" stop-opacity="0.32" />
      <stop offset="0.8" stop-color="#8b949e" stop-opacity="0.32" />
      <stop offset="1" stop-color="#30363d" stop-opacity="0" />
    </linearGradient>

    <linearGradient id="beam-grad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#ffffff" stop-opacity="0" />
      <stop offset="0.5" stop-color="#ffffff" stop-opacity="0.7" />
      <stop offset="1" stop-color="#ffffff" stop-opacity="0" />
    </linearGradient>

    <clipPath id="top-beam-clip">
      <rect x="20" y="10" width="960" height="4" />
    </clipPath>

    <clipPath id="lang-bar-clip">
      <rect x="38" y="280" width="924" height="8" rx="4" />
    </clipPath>

    <mask id="streak-ring-mask">
      <rect x="690" y="80" width="120" height="120" fill="#ffffff" />
      <circle cx="748" cy="101" r="9.5" fill="#000000" />
    </mask>
  </defs>

  <!-- Architectural HUD hairlines & corner brackets (matching education-card.svg) -->
  <line x1="16" y1="12" x2="984" y2="12" stroke="url(#h-rule)" stroke-width="1" />
  <line x1="16" y1="372" x2="984" y2="372" stroke="url(#h-rule)" stroke-width="1" />

  <g clip-path="url(#top-beam-clip)">
    <rect class="scan-beam" x="0" y="11.5" width="150" height="1.5" fill="url(#beam-grad)" />
  </g>

  <g stroke="#8b949e" stroke-width="1.2" fill="none" opacity="0.55">
    <path d="M 16 24 L 16 12 L 28 12" />
    <path d="M 972 12 L 984 12 L 984 24" />
    <path d="M 16 360 L 16 372 L 28 372" />
    <path d="M 972 372 L 984 372 L 984 360" />
  </g>

  <!-- Subtle background matrix glyphs -->
  <g class="mono" fill="#ffffff" font-size="11" opacity="0.045">
    <text x="454" y="88">01</text>
    <text x="514" y="216">10</text>
    <text x="932" y="104">GH</text>
    <text x="896" y="218">415</text>
  </g>

  <!-- Top Telemetry Header -->
  <text x="38" y="38" class="mono" font-size="11" font-weight="600" fill="#8b949e" letter-spacing="2.8">&gt; TELEMETRY // GITHUB ACTIVITY</text>
  <circle class="dot-pulse" cx="{sync_dot_cx}" cy="34" r="3" fill="#ffffff" />
  <text x="962" y="38" text-anchor="end" class="mono" font-size="10.5" font-weight="600" fill="#8b949e" letter-spacing="2">SYNC // @{username_upper}</text>
  <line x1="28" y1="52" x2="972" y2="52" stroke="url(#h-rule)" stroke-width="1" />

  <!-- ==================== UPPER LEFT: GITHUB STATS ==================== -->
  <text x="38" y="76" class="mono" font-size="10.5" font-weight="600" fill="#8b949e" letter-spacing="2.2">OVERVIEW</text>

  <g>
{chr(10).join(metric_rows_svg)}
  </g>

  <!-- Rank Ring -->
  <g>
    <circle cx="408" cy="148" r="{rank_r:.0f}" fill="none" stroke="#30363d" stroke-width="5" />
    <circle cx="408" cy="148" r="{rank_r:.0f}" fill="none" stroke="#ffffff" stroke-width="5"
            stroke-linecap="round"
            stroke-dasharray="{rank_circ:.2f}"
            stroke-dashoffset="{rank_offset:.2f}"
            transform="rotate(-90 408 148)" />
    <text x="408" y="153" text-anchor="middle" class="sans" font-size="25" font-weight="800" fill="#ffffff">{esc(stats.rank_level)}</text>
    <text x="408" y="170" text-anchor="middle" class="mono" font-size="9" font-weight="600" fill="#8b949e" letter-spacing="2">RANK</text>
  </g>

  <!-- Center Vertical Divider -->
  <line x1="500" y1="68" x2="500" y2="224" stroke="url(#v-rule)" stroke-width="1" />

  <!-- ==================== UPPER RIGHT: STREAK & CONTRIBUTIONS ==================== -->
  <text x="530" y="76" class="mono" font-size="10.5" font-weight="600" fill="#8b949e" letter-spacing="2.2">STREAK &amp; CONTRIBUTIONS</text>

  <!-- Col 1: Total Contributions -->
  <g>
    <text x="602" y="146" text-anchor="middle" class="sans" font-size="30" font-weight="800" fill="#ffffff">{esc(format_number(stats.total_contributions))}</text>
    <text x="602" y="194" text-anchor="middle" class="mono" font-size="10" font-weight="600" fill="#c9d1d9" letter-spacing="1.6">CONTRIBUTIONS</text>
    <text x="602" y="212" text-anchor="middle" class="sans" font-size="11" fill="#8b949e">{esc(since_label)}</text>
  </g>

  <line x1="676" y1="98" x2="676" y2="214" stroke="url(#v-rule)" stroke-width="1" />

  <!-- Col 2: Current Streak Ring -->
  <g>
    <g mask="url(#streak-ring-mask)">
      <circle cx="748" cy="136" r="{streak_r:.0f}" fill="none" stroke="#30363d" stroke-width="4" />
      <circle cx="748" cy="136" r="{streak_r:.0f}" fill="none" stroke="#ffffff" stroke-width="4"
              stroke-linecap="round"
              stroke-dasharray="{streak_circ:.2f}"
              stroke-dashoffset="{streak_offset:.2f}"
              transform="rotate(-90 748 136)" />
    </g>
    <!-- Minimal white flame emblem at top of ring -->
    <path class="dot-pulse" d="M 748 93.5 C 748 93.5 752.6 97.6 752.6 101.2 C 752.6 103.9 750.5 106 748 106 C 745.5 106 743.4 103.9 743.4 101.2 C 743.4 99.6 744.2 98.1 745.2 96.9 C 745.2 98.3 746.1 99.1 746.9 99.1 C 746.3 97.1 747 94.9 748 93.5 Z" fill="#ffffff" />
    <text x="748" y="146" text-anchor="middle" class="sans" font-size="28" font-weight="800" fill="#ffffff">{esc(format_number(stats.current_streak.length))}</text>
    <text x="748" y="194" text-anchor="middle" class="mono" font-size="10" font-weight="700" fill="#ffffff" letter-spacing="1.6">CURRENT STREAK</text>
    <text x="748" y="212" text-anchor="middle" class="sans" font-size="11" fill="#8b949e">{esc(curr_range)}</text>
  </g>

  <line x1="820" y1="98" x2="820" y2="214" stroke="url(#v-rule)" stroke-width="1" />

  <!-- Col 3: Longest Streak -->
  <g>
    <text x="892" y="146" text-anchor="middle" class="sans" font-size="30" font-weight="800" fill="#ffffff">{esc(format_number(stats.longest_streak.length))}</text>
    <text x="892" y="194" text-anchor="middle" class="mono" font-size="10" font-weight="600" fill="#c9d1d9" letter-spacing="1.6">LONGEST STREAK</text>
    <text x="892" y="212" text-anchor="middle" class="sans" font-size="11" fill="#8b949e">{esc(long_range)}</text>
  </g>

  <!-- ==================== LOWER ROW: MOST USED LANGUAGES ==================== -->
  <line x1="28" y1="238" x2="972" y2="238" stroke="url(#h-rule)" stroke-width="1" />

  <text x="38" y="264" class="mono" font-size="10.5" font-weight="600" fill="#8b949e" letter-spacing="2.2">&gt; MOST USED LANGUAGES</text>
  <text x="962" y="264" text-anchor="end" class="mono" font-size="10" font-weight="500" fill="#8b949e" letter-spacing="1.8" opacity="0.7">TOP {len(langs)} // PUBLIC REPOS</text>

  <g clip-path="url(#lang-bar-clip)">
    <rect x="38" y="280" width="924" height="8" fill="#161b22" />
{chr(10).join(bar_segments_svg)}
  </g>

  <g>
{chr(10).join(legend_items_svg)}
  </g>
</svg>
'''


def main() -> int:
    username = os.getenv("GITHUB_USERNAME", "HnhanBk415").strip() or "HnhanBk415"
    output_path = Path(os.getenv("OUTPUT_PATH", "assets/github-activity.svg"))
    tz_offset = int(os.getenv("TIMEZONE_OFFSET", "7"))
    top_langs_count = max(1, min(6, int(os.getenv("TOP_LANGS_COUNT", "6"))))
    hide_raw = os.getenv("HIDE_LANGS", "")
    hide_langs = {item.strip().lower() for item in hide_raw.split(",") if item.strip()}

    token = get_token()
    stats = fetch_github_stats(
        username=username,
        token=token,
        tz_offset_hours=tz_offset,
        hide_langs=hide_langs,
        top_langs_count=top_langs_count,
    )
    svg = render_svg(stats, tz_offset_hours=tz_offset)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists() and output_path.read_text(encoding="utf-8") == svg:
        print(f"{output_path} is already up to date for {username}.")
        return 0

    output_path.write_text(svg, encoding="utf-8", newline="\n")
    print(
        f"Updated {output_path} for {username}: "
        f"commits={stats.total_commits}, prs={stats.total_prs}, stars={stats.total_stars}, "
        f"contributions={stats.total_contributions}, streak={stats.current_streak.length}/{stats.longest_streak.length}, "
        f"rank={stats.rank_level}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Error generating GitHub activity SVG: {exc}", file=sys.stderr)
        raise SystemExit(1)
