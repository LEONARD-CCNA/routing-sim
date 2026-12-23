"""
Distance-vector routing, the way RIP does it.

A router knows only what its neighbours tell it: "I can get to X in 3 steps". It adds one and passes it on. That's simple,
and it's why bad news travels badly: two routers can each believe that the other one still knows a way.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from routesim.network import Link, Network

INFINITY = 16
"""This many steps means "can't be reached". It has to be small, because after a break routers may count all the way up to it."""


@dataclass(frozen=True)
class Table:
    steps: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Ask:
    """What a router that has just started says: tell me everything."""


@dataclass
class Settings:
    update: float = 30
    timeout: float = 180
    """A route that nobody has confirmed for this long is dead."""
    forget: float = 120
    horizon: Literal["none", "split", "poison"] = "poison"
    """
    Whether to tell a neighbour about routes that go through itself. "none" tells it, "split" leaves them out, and
    "poison" says that they can't be reached, which breaks a loop between two routers at once.
    """
    triggered: bool = True
    """Pass changes on within a second or so, and not only at the next update."""


@dataclass
class Route:
    steps: int
    by: str
    heard: float
    dead_since: float = -1


class DistanceVector:
    def __init__(self, name: str, network: Network, settings: Settings | None = None) -> None:
        self.name, self.net = name, network
        self.set = settings or Settings()
        self.routes: dict[str, tuple[str, ...]] = {}
        self.table: dict[str, Route] = {}
        self._shown: dict[str, int] = {}
        self._changed: set[str] = set()
        self._life = 0
        self._planned = False

    @property
    def costs(self) -> dict[str, int]:
        return {to: r.steps for to, r in self.table.items() if r.steps < INFINITY and to != self.name}

    # ---- Life

    def start(self) -> None:
        self._life += 1
        self.table = {self.name: Route(0, self.name, self.net.now)}
        life = self._life

        def update() -> None:
            if self._life == life:
                for link in self.net.at[self.name]:
                    self._tell(link)
                self._changed.clear()
                self.net.after(self.net.random.uniform(0.85, 1.15) * self.set.update, update)

        def check() -> None:
            if self._life == life:
                self._expire()
                self.net.after(1, check)

        self.net.after(0, update)
        self.net.after(1, check)
        for link in self.net.at[self.name]:
            self.net.send(self.name, link, Ask(), "question", 32)

    def stop(self) -> None:
        self._life += 1
        self.table, self.routes, self._shown, self._planned = {}, {}, {}, False
        self._changed.clear()

    def link_changed(self, link: Link, up: bool) -> None:
        other = link.other(self.name)
        if up:
            self.net.send(self.name, link, Ask(), "question", 32)
        else:
            self._lose([to for to, r in self.table.items() if r.by == other and to != self.name])

    # ---- Messages

    def receive(self, message: object, link: Link) -> None:
        sender = link.other(self.name)
        if isinstance(message, Ask):
            self._tell(link)
        elif isinstance(message, Table):
            lost = []
            for to, steps in message.steps:
                steps = min(steps + 1, INFINITY)
                known = self.table.get(to)
                if known is None:
                    if steps < INFINITY:
                        self._set(to, Route(steps, sender, self.net.now))
                elif known.by == sender:
                    # Whoever gave us a route is believed whatever it says next, better or worse.
                    if steps >= INFINITY:
                        if known.steps < INFINITY:
                            lost.append(to)
                    elif steps != known.steps:
                        self._set(to, Route(steps, sender, self.net.now))
                    else:
                        known.heard = self.net.now
                elif steps < known.steps or (
                    steps == known.steps < INFINITY and self.net.now - known.heard > self.set.timeout / 2
                ):
                    self._set(to, Route(steps, sender, self.net.now))
            self._lose(lost)
            self._show()

    def _tell(self, link: Link, only: set[str] | None = None) -> None:
        other = link.other(self.name)
        steps = []
        for to, r in sorted(self.table.items()):
            if only is not None and to not in only:
                continue
            if r.by == other and self.set.horizon != "none":
                if self.set.horizon == "poison":
                    steps.append((to, INFINITY))
            else:
                steps.append((to, r.steps))
        if steps:
            self.net.send(self.name, link, Table(tuple(steps)), "table", 32 + 20 * len(steps))

    # ---- Routes

    def _set(self, to: str, route: Route) -> None:
        self.table[to] = route
        self._changed.add(to)
        self._trigger()

    def _lose(self, destinations: list[str]) -> None:
        for to in destinations:
            r = self.table[to]
            if r.steps < INFINITY:
                self._set(to, Route(INFINITY, r.by, r.heard, self.net.now))
        self._show()

    def _expire(self) -> None:
        now = self.net.now
        self._lose(
            [
                to
                for to, r in self.table.items()
                if to != self.name and r.steps < INFINITY and now - r.heard > self.set.timeout
            ]
        )
        for to in [to for to, r in self.table.items() if r.steps >= INFINITY and now - r.dead_since > self.set.forget]:
            del self.table[to]

    def _trigger(self) -> None:
        if not self.set.triggered or self._planned:
            return
        self._planned = True
        life = self._life

        def tell() -> None:
            if self._life == life:
                self._planned = False
                for link in self.net.at[self.name]:
                    self._tell(link, self._changed)
                self._changed.clear()

        # Wait a moment, so that one change doesn't set off a storm of messages.
        self.net.after(self.net.random.uniform(0.2, 1.0), tell)

    def _show(self) -> None:
        routes: dict[str, tuple[str, ...]] = {
            to: (r.by,) for to, r in self.table.items() if r.steps < INFINITY and to != self.name
        }
        costs = self.costs
        if (routes, costs) != (self.routes, self._shown):
            self.routes, self._shown = routes, costs
            self.net.changed(self.name)
