"""Reads what should happen from a file, lets it happen, and measures it."""

from __future__ import annotations

import tomllib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from routesim import distancevector, linkstate
from routesim.network import Link, Network, Probe, Router

ACTIONS = ("cut", "mend", "stop", "start")
PROTOCOLS = ("link-state", "distance-vector")


class BadScenario(Exception):
    """The file asks for something that can't be."""


@dataclass
class Event:
    at: float
    do: str
    what: str
    silent: bool = False

    def __str__(self) -> str:
        return f"{self.do} {self.what}" + (" without the routers noticing" if self.silent else "")


@dataclass
class Scenario:
    title: str
    links: list[Link]
    events: list[Event] = field(default_factory=list)
    watch: list[tuple[str, str]] = field(default_factory=list)
    until: float = 120
    seed: int = 1
    rate: float = 10
    """Test packets a second, for each pair in `watch`."""
    linkstate: linkstate.Settings = field(default_factory=linkstate.Settings)
    distancevector: distancevector.Settings = field(default_factory=distancevector.Settings)
    places: dict[str, tuple[float, float]] = field(default_factory=dict)

    @property
    def routers(self) -> list[str]:
        return sorted({end for link in self.links for end in (link.a, link.b)})


@dataclass
class Settled:
    """How the network took one event."""

    event: str
    at: float
    took: float
    """Until the last table had changed."""
    changes: int
    messages: int
    bytes: int


@dataclass
class Result:
    scenario: Scenario
    protocol: str
    network: Network
    settled: list[Settled]
    probes: dict[tuple[str, str], list[Probe]]


def load(path: str | Path) -> Scenario:
    try:
        with open(path, "rb") as f:
            return read(tomllib.load(f), Path(path).stem)
    except tomllib.TOMLDecodeError as e:
        raise BadScenario(f"{path} isn't proper TOML: {e}") from e


def _only(table: dict[str, Any], allowed: str, where: str) -> None:
    for key in table:
        if key not in allowed.split():
            raise BadScenario(
                f'{where} has "{key}" in it, which means nothing here. It can have {", ".join(allowed.split())}.'
            )


def _settings[T](kind: Callable[..., T], given: dict[str, Any], where: str) -> T:
    names = kind.__dataclass_fields__  # type: ignore[attr-defined]
    _only(given, " ".join(names), where)
    for key, value in given.items():
        if names[key].type == "float" and (not isinstance(value, int | float) or value <= 0):
            raise BadScenario(f"{key} in {where} has to be a number of seconds above 0")
    if given.get("horizon", "none") not in ("none", "split", "poison"):
        raise BadScenario('horizon has to be "none", "split" or "poison"')
    return kind(**given)


def read(data: dict[str, Any], title: str = "") -> Scenario:
    _only(data, "title until seed rate links events watch link-state distance-vector places", "the file")
    links: list[Link] = []
    seen = set()
    for i, raw in enumerate(data.get("links", []), 1):
        _only(raw, "between cost delay_ms loss", f"link {i}")
        ends = raw.get("between")
        if not (
            isinstance(ends, list)
            and len(ends) == 2
            and all(isinstance(e, str) and e for e in ends)
            and ends[0] != ends[1]
        ):
            raise BadScenario(f'link {i} needs two different routers, like between = ["A", "B"]')
        if frozenset(ends) in seen:
            raise BadScenario(f"there are two links between {ends[0]} and {ends[1]}")
        seen.add(frozenset(ends))
        cost, delay, loss = raw.get("cost", 1), raw.get("delay_ms", 2), raw.get("loss", 0)
        if not isinstance(cost, int) or not 1 <= cost <= 65535 or not 0 < delay <= 10_000 or not 0 <= loss < 1:
            raise BadScenario(
                f"link {i}: cost goes from 1 to 65535, delay_ms from above 0 to 10000, and loss from 0 to below 1"
            )
        links.append(Link(ends[0], ends[1], cost, delay / 1000, float(loss)))
    if not links:
        raise BadScenario("there are no links")
    routers = {end for link in links for end in (link.a, link.b)}
    events = []
    for i, raw in enumerate(data.get("events", []), 1):
        _only(raw, "at do what silent", f"event {i}")
        event = Event(float(raw.get("at", -1)), raw.get("do", ""), raw.get("what", ""), bool(raw.get("silent", False)))
        if event.do not in ACTIONS or event.at < 0:
            raise BadScenario(f'event {i} needs a time ("at", in seconds) and something to do: {", ".join(ACTIONS)}')
        if event.do in ("cut", "mend"):
            if not any(event.what in (link.name, f"{link.b}-{link.a}") for link in links):
                raise BadScenario(f'event {i}: there\'s no link "{event.what}"')
        elif event.what not in routers:
            raise BadScenario(f'event {i}: there\'s no router "{event.what}"')
        events.append(event)
    watch = []
    for pair in data.get("watch", []):
        if not (isinstance(pair, list) and len(pair) == 2 and set(pair) <= routers and pair[0] != pair[1]):
            raise BadScenario(f"watch has {pair}, which isn't two of the routers")
        watch.append((pair[0], pair[1]))
    until = float(data.get("until", max([e.at for e in events], default=0) + 60))
    if not 0 < until <= 1_000_000 or not 0 < data.get("rate", 10) <= 1000:
        raise BadScenario("until goes up to 1000000 seconds, and rate to 1000 a second")
    return Scenario(
        data.get("title", title),
        links,
        sorted(events, key=lambda e: e.at),
        watch,
        until,
        int(data.get("seed", 1)),
        float(data.get("rate", 10)),
        _settings(linkstate.Settings, data.get("link-state", {}), "[link-state]"),
        _settings(distancevector.Settings, data.get("distance-vector", {}), "[distance-vector]"),
        {name: (float(x), float(y)) for name, (x, y) in data.get("places", {}).items()},
    )


def build(s: Scenario, protocol: str) -> Network:
    net = Network([Link(k.a, k.b, k.cost, k.delay, k.loss) for k in s.links], s.seed)
    for name in s.routers:
        router: Router = (
            linkstate.LinkState(name, net, s.linkstate)
            if protocol == "link-state"
            else distancevector.DistanceVector(name, net, s.distancevector)
        )
        net.add(name, router)
    return net


def do(net: Network, event: Event) -> None:
    if event.do in ("cut", "mend"):
        link = next(k for k in net.links if event.what in (k.name, f"{k.b}-{k.a}"))
        net.set_link(link, event.do == "mend", event.silent)
    elif event.do == "stop" and event.what in net.running:
        net.stop_router(event.what)
    elif event.do == "start" and event.what not in net.running:
        net.start_router(event.what)


def run(s: Scenario, protocol: str) -> Result:
    if protocol not in PROTOCOLS:
        raise ValueError(f"protocol has to be one of {', '.join(PROTOCOLS)}")
    net = build(s, protocol)
    net.start()
    probes: dict[tuple[str, str], list[Probe]] = {pair: [] for pair in s.watch}
    for e in s.events:
        net.after(e.at, partial(do, net, e))
    for i, pair in enumerate(s.watch):
        send = partial(net.probe, pair[0], pair[1], probes[pair].append, i)
        for n in range(int(s.until * s.rate)):
            net.after((n + 0.5) / s.rate, send)  # the half, so as not to be in the same instant as the events
    net.run(s.until)
    return Result(s, protocol, net, measure(s, net), probes)


def measure(s: Scenario, net: Network) -> list[Settled]:
    times = [0.0, *dict.fromkeys(e.at for e in s.events)]
    out = []
    for at, end in zip(times, [*times[1:], s.until + 1], strict=True):
        names = [str(e) for e in s.events if e.at == at]
        changes = [t for t, _ in net.changes if at <= t < end]
        last = changes[-1] if changes else at
        # Up to when things had settled, but always a second, so that a change that costs nothing shows what it did cost.
        sent = [m for m in net.sent if at <= m.time <= max(last, min(at + 1, end)) and m.kind != "hello"]
        out.append(
            Settled(
                ", ".join(names) or "switch everything on",
                at,
                last - at,
                len(changes),
                len(sent),
                sum(m.size for m in sent),
            )
        )
    return out


def losses(probes: list[Probe]) -> list[tuple[float, float, Counter[str]]]:
    """The stretches of time in which test packets didn't arrive."""
    out: list[tuple[float, float, Counter[str]]] = []
    before = True
    for p in sorted(probes, key=lambda p: p.sent):
        if p.end != "arrived":
            if before:
                out.append((p.sent, p.sent, Counter()))
            start, _, why = out[-1]
            why[p.end] += 1
            out[-1] = (start, p.sent, why)
        before = p.end == "arrived"
    return out
