"""Generates docs/how-it-works.svg: Port sends each stage of a line to Claude Code on
your machine, and the result flows back.

Everything moves on one loop of T seconds. The SVG animations (SMIL, which GitHub plays
inside a README image) are computed here from that timeline instead of timed by hand.

    python docs/make_animation.py
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "how-it-works.svg"
T = 14.0  # seconds in one loop
RESET = T - 0.6

PURPLE, ORANGE, GREEN, AMBER = "#8b7dff", "#e0875a", "#34d399", "#fbbf24"


@dataclass(frozen=True)
class Stage:
    title: str
    color: str
    start: float  # Port sends the try
    end: float  # the session reports
    done: float  # the stage is done; later than end when a person approves


STAGES = (
    Stage("Triage", "#22d3ee", 0.8, 2.6, 2.6),
    Stage("Plan", "#a78bfa", 3.0, 4.6, 5.4),
    Stage("Build", "#34d399", 5.8, 8.8, 8.8),
    Stage("Review", "#f59e0b", 9.2, 10.6, 11.2),
)
SHIPPED = 11.6

PORT = (330, 222)  # center of the Port node
MAC = (870, 222)  # center of the laptop screen
OUT_ARC = "M398 200 C 520 96, 680 96, 754 196"
BACK_ARC = "M754 248 C 680 352, 520 352, 398 244"
TRACK_Y = 430
TRACK_X = (420, 520, 620, 720, 820)  # four stages, then shipped


# ---------------------------------------------------------------- animation helpers


def _keys(points: list[tuple[float, str]]) -> tuple[str, str]:
    cleaned: list[tuple[float, str]] = []
    for t, v in sorted(points, key=lambda p: p[0]):
        t = min(max(t, 0.0), T)
        if cleaned and t <= cleaned[-1][0]:
            t = cleaned[-1][0] + 0.001
        cleaned.append((min(t, T), v))
    if cleaned[0][0] > 0:
        cleaned.insert(0, (0.0, cleaned[0][1]))
    if cleaned[-1][0] < T:
        cleaned.append((T, cleaned[-1][1]))
    return ";".join(f"{t / T:.4f}" for t, _ in cleaned), ";".join(v for _, v in cleaned)


def anim(attribute: str, points: list[tuple[float, str]], kind: str = "animate",
         extra: str = "") -> str:
    key_times, values = _keys(points)
    return (
        f'<{kind} attributeName="{attribute}" dur="{T}s" repeatCount="indefinite" '
        f'calcMode="linear" keyTimes="{key_times}" values="{values}" {extra}/>'
    )


def show(t0: float, t1: float, fade: float = 0.25, peak: str = "1") -> str:
    return anim("opacity", [(t0, "0"), (t0 + fade, peak), (t1 - fade, peak), (t1, "0")])


def pulse_at(times: list[float], length: float = 0.9, peak: str = "1") -> str:
    points = []
    for t in times:
        points += [(t, "0"), (t + 0.15, peak), (t + length, "0")]
    return anim("opacity", points)


def traveler(path: str, t0: float, t1: float, color: str) -> str:
    """A comet that travels along path from t0 to t1."""
    key_times, _ = _keys([(t0, "0"), (t1, "1")])
    times = [float(k) * T for k in key_times.split(";")]
    key_points = ";".join("0" if t <= t0 + 1e-3 else "1" for t in times)
    motion = (
        f'<animateMotion dur="{T}s" repeatCount="indefinite" calcMode="linear" '
        f'path="{path}" keyTimes="{key_times}" keyPoints="{key_points}"/>'
    )
    return f"""
  <g opacity="0">{show(t0, t1, 0.08)}
    <circle r="16" fill="{color}" opacity="0.28" filter="url(#blur)">{motion}</circle>
    <circle r="5" fill="#ffffff">{motion}</circle>
  </g>"""


# ---------------------------------------------------------------- logos


def port_logo(cx: float, cy: float, size: float) -> str:
    """Port's mark, from its PNG. The filter turns its black on white into white on clear."""
    data = base64.b64encode((HERE / "assets/port.png").read_bytes()).decode()
    x, y = cx - size / 2, cy - size / 2
    return (
        f'<image x="{x}" y="{y}" width="{size}" height="{size}" filter="url(#ink)" '
        f'href="data:image/png;base64,{data}"/>'
    )


def claude_logo(cx: float, cy: float, size: float) -> str:
    """Claude's spark, from its SVG."""
    source = (HERE / "assets/claude.svg").read_text()
    path = re.search(r'<path d="([^"]+)"', source)
    assert path, "assets/claude.svg has no path"
    scale = size / 248
    return (
        f'<path d="{path.group(1)}" fill="#D97757" '
        f'transform="translate({cx - size / 2} {cy - size / 2}) scale({scale:.4f})"/>'
    )


# ---------------------------------------------------------------- scene


def scene() -> str:
    parts: list[str] = []
    add = parts.append
    px, py = PORT
    mx, my = MAC

    add("""
  <rect width="1200" height="520" rx="28" fill="#0a0c16"/>
  <rect width="1200" height="520" rx="28" fill="url(#glowPort)"/>
  <rect width="1200" height="520" rx="28" fill="url(#glowMac)"/>""")

    # ---- the two arcs between them, and Ocean's constant polling along the way back
    add(f"""
  <path d="{OUT_ARC}" fill="none" stroke="#262b4d" stroke-width="1.5" stroke-dasharray="2 7" stroke-linecap="round"/>
  <path d="{BACK_ARC}" fill="none" stroke="#3a2a2a" stroke-width="1.5" stroke-dasharray="2 7" stroke-linecap="round"/>
  <circle r="2.5" fill="{ORANGE}" opacity="0.5">
    <animateMotion dur="2.2s" repeatCount="indefinite" path="{BACK_ARC}"/>
    <animate attributeName="opacity" values="0;0.6;0.6;0" keyTimes="0;0.15;0.8;1" dur="2.2s" repeatCount="indefinite"/>
  </circle>""")

    # ---- Port
    dispatches = [s.start for s in STAGES]
    add(f"""
  <circle cx="{px}" cy="{py}" r="96" fill="{PURPLE}" opacity="0" filter="url(#blurBig)">{pulse_at(dispatches, 1.0, "0.45")}</circle>
  <circle cx="{px}" cy="{py}" r="96" fill="{GREEN}" opacity="0" filter="url(#blurBig)">{show(SHIPPED, RESET, 0.4, "0.35")}</circle>
  <circle cx="{px}" cy="{py}" r="66" fill="#11132a" stroke="{PURPLE}" stroke-opacity="0.55" stroke-width="1.5"/>
  <circle cx="{px}" cy="{py}" r="66" fill="none" stroke="{PURPLE}" stroke-width="1.5" opacity="0">
    {pulse_at(dispatches, 1.1)}
    {anim("r", [p for t in dispatches for p in ((t, "66"), (t + 1.1, "104"))])}
  </circle>
  {port_logo(px, py, 62)}
  <text x="{px}" y="{py + 100}" text-anchor="middle" fill="#8e95b8" font-size="14" font-weight="600" letter-spacing="0.5">Port</text>""")

    # ---- laptop with Claude
    sessions = [(s.start + 0.7, s.end - 0.5) for s in STAGES]
    spin: list[tuple[float, str]] = [(0.0, f"0 {mx} {my - 12}")]
    angle = 0
    for a, b in sessions:
        spin.append((a, f"{angle} {mx} {my - 12}"))
        angle += 360
        spin.append((b, f"{angle} {mx} {my - 12}"))
    spin.append((T, f"{angle} {mx} {my - 12}"))
    working = "".join(
        f'<rect x="{mx - 130}" y="{my - 95}" width="260" height="190" rx="24" fill="{ORANGE}" opacity="0" filter="url(#blurBig)">{show(a, b, 0.3, "0.35")}</rect>'
        for a, b in sessions
    )
    bars = []
    for index, width in enumerate((120, 84, 104)):
        points: list[tuple[float, str]] = []
        for a, b in sessions:
            points += [(a + index * 0.2, "0"), (b - 0.1, str(width)), (b + 0.15, "0")]
        bars.append(
            f'<rect x="{mx - 60}" y="{my + 34 + index * 11}" height="4" rx="2" width="0" fill="{ORANGE}" fill-opacity="{0.75 - index * 0.18}">{anim("width", points)}</rect>'
        )
    add(f"""
  {working}
  <rect x="{mx - 112}" y="{my - 78}" width="224" height="152" rx="16" fill="#120f19" stroke="{ORANGE}" stroke-opacity="0.55" stroke-width="1.5"/>
  <path d="M{mx - 140} {my + 74} H{mx + 140} l-16 14 H{mx - 124} z" fill="#181421" stroke="{ORANGE}" stroke-opacity="0.35"/>
  <g>
    {claude_logo(mx, my - 12, 64)}
    {anim("transform", spin, "animateTransform", 'type="rotate"')}
  </g>
  {"".join(bars)}
  <text x="{mx}" y="{my + 122}" text-anchor="middle" fill="#8e95b8" font-size="14" font-weight="600" letter-spacing="0.5">Claude Code · your machine</text>""")

    # ---- one comet out and one back for every stage
    for stage in STAGES:
        add(traveler(OUT_ARC, stage.start, stage.start + 0.7, PURPLE))
        add(traveler(BACK_ARC, stage.end - 0.5, stage.end, stage.color))

    # ---- the line: four stages, then shipped
    first, last = TRACK_X[0], TRACK_X[-1]
    progress = [(0.0, "0"), (STAGES[0].start, "0")]
    for index, stage in enumerate(STAGES):
        progress.append((stage.done, str(TRACK_X[index + 1] - first if index < 3 else TRACK_X[3] - first)))
    progress += [(SHIPPED, str(last - first)), (RESET, str(last - first)), (T, "0")]
    add(f"""
  <rect x="{first}" y="{TRACK_Y - 1}" width="{last - first}" height="2" rx="1" fill="#22264a"/>
  <rect x="{first}" y="{TRACK_Y - 1}" height="2" rx="1" width="0" fill="url(#progress)">{anim("width", progress)}</rect>""")
    for index, stage in enumerate(STAGES):
        x = TRACK_X[index]
        waits = stage.done > stage.end
        add(f"""
  <circle cx="{x}" cy="{TRACK_Y}" r="7" fill="#0a0c16" stroke="#353b66" stroke-width="1.5"/>
  <circle cx="{x}" cy="{TRACK_Y}" r="7" fill="none" stroke="{stage.color}" stroke-width="2" opacity="0">
    {show(stage.start, stage.end + 0.01, 0.1)}
    <animate attributeName="r" values="7;15" dur="1s" repeatCount="indefinite"/>
    <animate attributeName="stroke-opacity" values="1;0" dur="1s" repeatCount="indefinite"/>
  </circle>
  {f'<circle cx="{x}" cy="{TRACK_Y}" r="7" fill="{AMBER}" opacity="0">{show(stage.end, stage.done, 0.1)}<animate attributeName="r" values="6;8;6" dur="0.7s" repeatCount="indefinite"/></circle>' if waits else ""}
  <circle cx="{x}" cy="{TRACK_Y}" r="7" fill="{stage.color}" opacity="0">{show(stage.done, RESET, 0.12)}</circle>
  <text x="{x}" y="{TRACK_Y + 30}" text-anchor="middle" fill="#5d6488" font-size="11.5" font-weight="600" letter-spacing="0.4">{stage.title}</text>""")

    add(f"""
  <circle cx="{last}" cy="{TRACK_Y}" r="11" fill="#0a0c16" stroke="#353b66" stroke-width="1.5"/>
  <g opacity="0">{show(SHIPPED, RESET, 0.2)}
    <circle cx="{last}" cy="{TRACK_Y}" r="11" fill="{GREEN}"/>
    <path d="M{last - 5} {TRACK_Y} l3.5 3.5 l6.5 -7" fill="none" stroke="#0a0c16" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="{last}" cy="{TRACK_Y}" r="11" fill="none" stroke="{GREEN}" stroke-width="2">
      {anim("r", [(SHIPPED, "11"), (SHIPPED + 1.2, "24")])}
      {anim("stroke-opacity", [(SHIPPED, "0.9"), (SHIPPED + 1.2, "0")])}
    </circle>
  </g>
  <text x="{last}" y="{TRACK_Y + 30}" text-anchor="middle" fill="#5d6488" font-size="11.5" font-weight="600" letter-spacing="0.4">Shipped</text>""")
    return "\n".join(parts)


DEFS = f"""
    <radialGradient id="glowPort" cx="0.27" cy="0.42" r="0.45"><stop offset="0" stop-color="{PURPLE}" stop-opacity="0.16"/><stop offset="1" stop-color="{PURPLE}" stop-opacity="0"/></radialGradient>
    <radialGradient id="glowMac" cx="0.73" cy="0.42" r="0.45"><stop offset="0" stop-color="{ORANGE}" stop-opacity="0.13"/><stop offset="1" stop-color="{ORANGE}" stop-opacity="0"/></radialGradient>
    <linearGradient id="progress" gradientUnits="userSpaceOnUse" x1="420" y1="0" x2="820" y2="0"><stop offset="0" stop-color="#22d3ee"/><stop offset="0.4" stop-color="#a78bfa"/><stop offset="0.7" stop-color="#34d399"/><stop offset="1" stop-color="#f59e0b"/></linearGradient>
    <filter id="blur" x="-100%" y="-100%" width="300%" height="300%"><feGaussianBlur stdDeviation="5"/></filter>
    <filter id="blurBig" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="22"/></filter>
    <filter id="ink" color-interpolation-filters="sRGB"><feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  -1 0 0 0 1"/></filter>"""


def main() -> None:
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 520" width="1200" height="520" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif">
  <title>Port sends each stage of a factory line to Claude Code on your machine: Triage, Plan, Build and Review run as Claude sessions, report back, and the work item ships</title>
  <defs>{DEFS}
  </defs>
{scene()}
</svg>
"""
    OUT.write_text(svg)
    print(f"Wrote {OUT.relative_to(HERE.parent)} ({len(svg) // 1024} KB, {T:.0f}s loop)")


if __name__ == "__main__":
    main()
