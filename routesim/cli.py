"""The command line."""

from __future__ import annotations

import argparse
import sys

from routesim.replay import page
from routesim.scenario import PROTOCOLS, BadScenario, Result, load, losses, run


def seconds(t: float) -> str:
    return f"{1000 * t:.0f} ms" if t < 1 else f"{t:.1f} s"


def table(rows: list[tuple[str, ...]], right: tuple[int, ...] = ()) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join(
        "  "
        + "  ".join(
            c.rjust(w) if i in right else c.ljust(w) for i, (c, w) in enumerate(zip(r, widths, strict=True))
        ).rstrip()
        for r in rows
    )


def report(r: Result, tables: bool) -> str:
    out = [f"{r.scenario.title} ({r.protocol})", ""]
    rows: list[tuple[str, ...]] = [("at", "", "settled after", "tables changed", "messages", "bytes")]
    rows += [
        (
            f"{x.at:g} s",
            x.event,
            seconds(x.took) if x.changes else "nothing to do",
            str(x.changes),
            str(x.messages),
            f"{x.bytes:,}",
        )
        for x in r.settled
    ]
    out.append(table(rows, (0, 2, 3, 4, 5)))
    for (a, b), probes in r.probes.items():
        good = [p for p in probes if p.end == "arrived"]
        way = r.network.path(a, b)
        out += [
            "",
            f"{a} to {b}: {len(good)} of {len(probes)} test packets arrived"
            + (f", now by {' '.join(way)}" if way else ", and now there's no way"),
        ]
        gaps = losses(probes)
        for start, end, why in gaps[:8]:
            out.append(
                f"  {sum(why.values())} lost from {start:.2f} s to {end:.2f} s: {', '.join(f'{n} {w}' for w, n in why.most_common())}"
            )
        if len(gaps) > 8:
            out.append(f"  and {len(gaps) - 8} more gaps")
    if tables:
        for name in r.scenario.routers:
            router = r.network.routers[name]
            rows = [(to, " or ".join(hops), str(router.costs[to])) for to, hops in sorted(router.routes.items())]  # type: ignore[attr-defined]
            out += [
                "",
                f"{name}" + (" is off" if name not in r.network.running else ""),
                table([("to", "by", "cost"), *rows], (2,)) if rows else "  knows no way to anywhere",
            ]
    return "\n".join(out)


def compare(results: list[Result]) -> str:
    out = [results[0].scenario.title, ""]
    rows = [("at", "", *(x for r in results for x in (r.protocol, "messages")))]
    for xs in zip(*(r.settled for r in results), strict=True):
        rows.append(
            (
                f"{xs[0].at:g} s",
                xs[0].event,
                *(v for x in xs for v in (seconds(x.took) if x.changes else "nothing to do", str(x.messages))),
            )
        )
    out.append(table(rows, (0, 2, 3, 4, 5)))
    for pair in results[0].probes:
        out += ["", f"{pair[0]} to {pair[1]}"]
        for r in results:
            lost = [p for p in r.probes[pair] if p.end != "arrived"]
            loops = sum(p.end == "loop" for p in lost)
            out.append(
                f"  {r.protocol}: {len(lost)} of {len(r.probes[pair])} test packets lost"
                + (f", {loops} of them going round in circles" if loops else "")
            )
    out += ["", "Everything said in the whole time, greetings too"]
    out += [
        f"  {r.protocol}: {len(r.network.sent):,} messages, {sum(m.size for m in r.network.sent):,} bytes"
        for r in results
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="routesim", description="Simulates how routers find their way, and what happens when something breaks."
    )
    parser.add_argument("file", help="a scenario, like examples/campus.toml")
    parser.add_argument(
        "-p", "--protocol", choices=PROTOCOLS, help="only this one, in more detail; without it, both are compared"
    )
    parser.add_argument("-t", "--tables", action="store_true", help="also show every router's table at the end")
    parser.add_argument("--replay", metavar="FILE", help="write a web page that plays it back")
    a = parser.parse_args(argv)
    try:
        scenario = load(a.file)
    except (OSError, BadScenario) as e:
        print(f"{e}", file=sys.stderr)
        return 1
    results = [run(scenario, p) for p in ([a.protocol] if a.protocol else PROTOCOLS)]
    if a.protocol or a.tables:
        print("\n\n".join(report(r, a.tables) for r in results))
    else:
        print(compare(results))
    if a.replay:
        with open(a.replay, "w", encoding="utf-8") as f:
            f.write(page(results))
        print(f"\nOpen {a.replay} in a browser to watch it.")
    return 0
