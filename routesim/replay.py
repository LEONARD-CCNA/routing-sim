"""Writes a page that plays a simulation back. It's one file, with the data in it."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from importlib.resources import files
from typing import Any

from routesim.scenario import Result, Scenario


def layout(s: Scenario) -> dict[str, tuple[float, float]]:
    """Finds a place for each router: neighbours pull each other close, and everyone pushes everyone else away."""
    names = s.routers
    spot = {
        n: [math.cos(2 * math.pi * i / len(names)), math.sin(2 * math.pi * i / len(names)) + i * 1e-3]
        for i, n in enumerate(names)
    }
    ideal = 1.6 / math.sqrt(len(names))
    for turn in range(400):
        push = {n: [0.0, 0.0] for n in names}
        for i, a in enumerate(names):
            for b in names[i + 1 :]:
                dx, dy = spot[a][0] - spot[b][0], spot[a][1] - spot[b][1]
                far = math.hypot(dx, dy) or 1e-6
                force = ideal * ideal / far
                for n, sign in ((a, 1), (b, -1)):
                    push[n][0] += sign * force * dx / far
                    push[n][1] += sign * force * dy / far
        for link in s.links:
            dx, dy = spot[link.a][0] - spot[link.b][0], spot[link.a][1] - spot[link.b][1]
            far = math.hypot(dx, dy) or 1e-6
            force = far * far / ideal
            for n, sign in ((link.a, -1), (link.b, 1)):
                push[n][0] += sign * force * dx / far
                push[n][1] += sign * force * dy / far
        most = 0.1 * (1 - turn / 400)
        for n in names:
            size = math.hypot(*push[n]) or 1e-6
            for k in (0, 1):
                spot[n][k] += push[n][k] / size * min(size, most)
    low = [min(p[k] for p in spot.values()) for k in (0, 1)]
    wide = [max(p[k] for p in spot.values()) - low[k] or 1 for k in (0, 1)]
    return {
        n: (0.08 + 0.84 * (p[0] - low[0]) / wide[0], 0.1 + 0.8 * (p[1] - low[1]) / wide[1]) for n, p in spot.items()
    }


def _story(r: Result) -> dict[str, Any]:
    number = {id(link): i for i, link in enumerate(r.network.links)}
    sent = [m for m in r.network.sent if m.kind != "receipt"][:40_000]
    ways = []
    for pair, probes in r.probes.items():
        spans: list[list[Any]] = []  # from when, by which way, and how it ended
        for p in sorted(probes, key=lambda p: p.sent):
            if not spans or spans[-1][1:] != [p.path, p.end]:
                spans.append([round(p.sent, 3), p.path, p.end])
        ways.append({"pair": pair, "spans": spans})
    return {
        "protocol": r.protocol,
        "messages": [[round(m.time, 4), number[id(m.link)], int(m.sender == m.link.b), m.kind] for m in sent],
        "changes": [[round(t, 4), n] for t, n in r.network.changes],
        "ways": ways,
    }


def page(results: list[Result]) -> str:
    s = results[0].scenario
    places: Mapping[str, tuple[float, float]] = {**layout(s), **s.places}
    data = {
        "title": s.title,
        "until": s.until,
        "routers": {n: places[n] for n in s.routers},
        "links": [[k.a, k.b, k.cost, k.delay] for k in s.links],
        "events": [[e.at, e.do, e.what, str(e)] for e in s.events],
        "stories": [_story(r) for r in results],
    }
    text = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")  # so that no name can end the script
    return (files("routesim") / "replay.html").read_text(encoding="utf-8").replace("/*data*/null", text)
