"""
Link-state routing, the way OSPF does it.

Every router tells everyone about its own links and nothing else. The news is flooded: each router passes it on to its
neighbours, once. So all of them end up with the same map, and each works out the shortest ways on it for itself.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

from routesim.network import Link, Network


@dataclass(frozen=True)
class Advert:
    """What one router says about itself: its neighbours and what it costs to reach them."""

    router: str
    number: int
    """Goes up each time, so that old news can be told from new."""
    links: tuple[tuple[str, int], ...]

    @property
    def size(self) -> int:
        return 24 + 12 * len(self.links)


@dataclass(frozen=True)
class Hello:
    seen: frozenset[str]
    """Whom I hear on this link. Finding yourself in it means that it works both ways."""


@dataclass(frozen=True)
class Update:
    adverts: tuple[Advert, ...]


@dataclass(frozen=True)
class Received:
    adverts: tuple[tuple[str, int], ...]


@dataclass
class Settings:
    hello: float = 10
    dead: float = 40
    """Silence this long means that a neighbour is gone."""
    resend: float = 5
    refresh: float = 1800
    calculate: float = 0.2
    """How long to wait before working out routes, because news seldom comes alone."""


@dataclass
class Neighbour:
    link: Link
    heard: float
    both_ways: bool = False
    owed: dict[str, Advert] = field(default_factory=dict)
    """Sent, but not confirmed yet."""


class LinkState:
    def __init__(self, name: str, network: Network, settings: Settings | None = None) -> None:
        self.name, self.net = name, network
        self.set = settings or Settings()
        self.routes: dict[str, tuple[str, ...]] = {}
        self.costs: dict[str, int] = {}
        self.map: dict[str, Advert] = {}
        self.neighbours: dict[str, Neighbour] = {}
        self._number = 0
        self._life = 0
        self._planned = False

    # ---- Life

    def start(self) -> None:
        self._life += 1
        self._planned = False
        self._advertise()
        self._every(self.set.hello, self._greet, now=True)
        self._every(1.0, self._check)
        self._every(self.set.resend, self._resend)
        self._every(self.set.refresh, self._advertise)

    def stop(self) -> None:
        self._life += 1  # whatever was planned for the old life won't happen
        self.map, self.neighbours, self.routes, self.costs = {}, {}, {}, {}
        self._planned = False

    def _every(self, seconds: float, what, now: bool = False) -> None:  # type: ignore[no-untyped-def]
        life = self._life

        def again() -> None:
            if self._life == life:
                what()
                # A little earlier or later each time, or all routers would end up speaking at once.
                self.net.after(seconds * self.net.random.uniform(0.95, 1.05), again)

        self.net.after(0 if now else seconds * self.net.random.uniform(0.5, 1), again)

    # ---- Neighbours

    def _greet(self) -> None:
        for link in self.net.at[self.name]:
            self._hello(link)

    def _hello(self, link: Link) -> None:
        other = link.other(self.name)
        seen = frozenset([other] if other in self.neighbours else [])
        self.net.send(self.name, link, Hello(seen), "hello", 44 + 4 * len(seen))

    def _check(self) -> None:
        for name, n in list(self.neighbours.items()):
            if self.net.now - n.heard > self.set.dead:
                self._drop(name)

    def _drop(self, name: str) -> None:
        n = self.neighbours.pop(name, None)
        if n and n.both_ways:
            self._advertise()

    def link_changed(self, link: Link, up: bool) -> None:
        if up:
            self._hello(link)
        else:
            self._drop(link.other(self.name))

    # ---- Messages

    def receive(self, message: object, link: Link) -> None:
        sender = link.other(self.name)
        if isinstance(message, Hello):
            self._heard(sender, link, self.name in message.seen)
        elif sender in self.neighbours:
            n = self.neighbours[sender]
            if isinstance(message, Update):
                self._learn(message, n)
            elif isinstance(message, Received):
                for router, number in message.adverts:
                    if router in n.owed and n.owed[router].number <= number:
                        del n.owed[router]

    def _heard(self, sender: str, link: Link, hears_us: bool) -> None:
        n = self.neighbours.get(sender)
        if n is None:
            n = self.neighbours[sender] = Neighbour(link, self.net.now)
            self._hello(link)  # answer at once, rather than in ten seconds
        n.heard = self.net.now
        if hears_us and not n.both_ways:
            n.both_ways = True
            self._send(n, list(self.map.values()))  # a new neighbour gets the whole map
            self._advertise()
        elif not hears_us and n.both_ways:  # it has started afresh and forgotten us
            n.both_ways = False
            self._advertise()
            self._hello(link)

    def _learn(self, update: Update, sender: Neighbour) -> None:
        news = []
        for a in update.adverts:
            known = self.map.get(a.router)
            if a.router == self.name:
                if a.number >= self._number and a != known:
                    # News about ourselves that we never sent: from before we were restarted. Speak up louder.
                    self._number = a.number
                    self._advertise()
            elif known is None or a.number > known.number:
                self.map[a.router] = a
                news.append(a)
            elif a.number < known.number:
                self._send(sender, [known])  # they're behind
        self.net.send(
            self.name,
            sender.link,
            Received(tuple((a.router, a.number) for a in update.adverts)),
            "receipt",
            24 + 20 * len(update.adverts),
        )
        if news:
            self._flood(news, sender)
            self._plan()

    def _advertise(self) -> None:
        self._number += 1
        links = tuple(sorted((name, n.link.cost) for name, n in self.neighbours.items() if n.both_ways))
        self.map[self.name] = Advert(self.name, self._number, links)
        self._flood([self.map[self.name]])
        self._plan()

    def _flood(self, adverts: list[Advert], sender: Neighbour | None = None) -> None:
        for n in self.neighbours.values():
            if n is not sender and n.both_ways:
                self._send(n, adverts)

    def _send(self, n: Neighbour, adverts: list[Advert]) -> None:
        for a in adverts:
            n.owed[a.router] = a
        if adverts:
            self.net.send(self.name, n.link, Update(tuple(adverts)), "update", 28 + sum(a.size for a in adverts))

    def _resend(self) -> None:
        for n in self.neighbours.values():
            if n.owed:
                self._send(n, list(n.owed.values()))

    # ---- Routes

    def _plan(self) -> None:
        if self._planned:
            return
        self._planned = True
        life = self._life

        def work() -> None:
            if self._life == life:
                self._planned = False
                self._calculate()

        self.net.after(self.set.calculate, work)

    def _calculate(self) -> None:
        """Dijkstra's shortest paths, keeping every first hop that's equally good."""
        costs = {self.name: 0}
        hops: dict[str, set[str]] = {self.name: set()}
        done: set[str] = set()
        queue = [(0, self.name)]
        while queue:
            cost, here = heapq.heappop(queue)
            if here in done:
                continue
            done.add(here)
            for there, price in self.map[here].links:
                back = self.map.get(there)
                # Both ends have to agree. A router that died can't take back what it said, but its neighbours no longer name it.
                if back is None or all(name != here for name, _ in back.links):
                    continue
                total = cost + price
                first = hops[here] or {there}
                if total < costs.get(there, total + 1):
                    costs[there], hops[there] = total, set(first)
                    heapq.heappush(queue, (total, there))
                elif total == costs[there]:
                    hops[there] |= first
        del hops[self.name], costs[self.name]
        routes = {there: tuple(sorted(first)) for there, first in hops.items()}
        if (routes, costs) != (self.routes, self.costs):
            self.routes, self.costs = routes, costs
            self.net.changed(self.name)
