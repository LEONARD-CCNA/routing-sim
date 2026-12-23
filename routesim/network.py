"""The clock, the cables and the packets. What routers say to each other is in the protocol modules."""

from __future__ import annotations

import heapq
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(eq=False)
class Link:
    a: str
    b: str
    cost: int = 1
    delay: float = 0.002
    """Seconds from one end to the other."""
    loss: float = 0.0
    """How much of what's sent gets lost, from 0 to 1."""
    up: bool = True

    @property
    def name(self) -> str:
        return f"{self.a}-{self.b}"

    def other(self, router: str) -> str:
        return self.b if router == self.a else self.a


class Router(Protocol):
    """What the network needs from a router, whichever protocol it speaks."""

    routes: dict[str, tuple[str, ...]]
    """For each destination, the neighbours to send to. More than one means that they're equally good."""

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def receive(self, message: Any, link: Link) -> None: ...
    def link_changed(self, link: Link, up: bool) -> None: ...


@dataclass
class Sent:
    """A message between routers, for counting and for the replay."""

    time: float
    link: Link
    sender: str
    kind: str
    size: int


@dataclass
class Probe:
    """A test packet, and what became of it."""

    source: str
    target: str
    sent: float
    path: list[str] = field(default_factory=list)
    end: str = ""
    """"arrived", or why not: "no route", "lost", or "loop"."""
    took: float = 0


class Network:
    """
    Runs on made-up time. Nothing waits: the clock jumps from one thing that happens to the next, so an hour takes a
    moment. With the same seed everything happens the same way again.
    """

    def __init__(self, links: list[Link], seed: int = 1) -> None:
        self.now = 0.0
        self.random = random.Random(seed)
        self.links = links
        self.at: dict[str, list[Link]] = {}
        for link in links:
            for end in (link.a, link.b):
                self.at.setdefault(end, []).append(link)
        self.routers: dict[str, Router] = {}
        self.running: set[str] = set()
        self.sent: list[Sent] = []
        self.changes: list[tuple[float, str]] = []
        """Each time some router's table changed."""
        self._queue: list[tuple[float, int, Callable[[], None]]] = []
        self._count = 0

    # ---- Time

    def after(self, seconds: float, what: Callable[[], None]) -> None:
        self._count += 1  # so that two things at the same moment happen in the order they were planned
        heapq.heappush(self._queue, (self.now + seconds, self._count, what))

    def run(self, until: float) -> None:
        while self._queue and self._queue[0][0] <= until:
            self.now, _, what = heapq.heappop(self._queue)
            what()
        self.now = until

    # ---- Routers and cables

    def add(self, name: str, router: Router) -> None:
        self.routers[name] = router

    def start(self) -> None:
        for name in sorted(self.routers):
            # Nobody switches on a whole network in the same instant.
            self.after(self.random.uniform(0, 0.5), lambda name=name: self.start_router(name))  # type: ignore[misc]

    def link(self, a: str, b: str) -> Link:
        for link in self.at.get(a, []):
            if link.other(a) == b:
                return link
        raise KeyError(f"there's no link between {a} and {b}")

    def works(self, link: Link) -> bool:
        return link.up and link.a in self.running and link.b in self.running

    def set_link(self, link: Link, up: bool, silent: bool = False) -> None:
        """Cuts or mends a link. If it's `silent` the routers don't see the light go out, and have to find out by missing each other."""
        link.up = up
        if not silent:
            for end in (link.a, link.b):
                if end in self.running:
                    self.routers[end].link_changed(link, self.works(link))

    def stop_router(self, name: str) -> None:
        """Switches a router off. Its neighbours see their cables go dead."""
        self.running.discard(name)
        self.routers[name].stop()
        for link in self.at[name]:
            if link.up and link.other(name) in self.running:
                self.routers[link.other(name)].link_changed(link, False)

    def start_router(self, name: str) -> None:
        self.running.add(name)
        self.routers[name].start()
        for link in self.at[name]:
            if self.works(link):
                self.routers[link.other(name)].link_changed(link, True)

    def send(self, sender: str, link: Link, message: Any, kind: str, size: int) -> None:
        """Sends a message to the router at the other end. It's lost if the link is cut, now or while it's on its way."""
        if sender not in self.running:
            return
        self.sent.append(Sent(self.now, link, sender, kind, size))
        if not self.works(link) or (link.loss and self.random.random() < link.loss):
            return
        receiver = link.other(sender)

        def arrive() -> None:
            if self.works(link):
                self.routers[receiver].receive(message, link)

        self.after(link.delay, arrive)

    def changed(self, router: str) -> None:
        self.changes.append((self.now, router))

    # ---- Packets

    def probe(self, source: str, target: str, done: Callable[[Probe], None], flow: int = 0) -> None:
        """Sends a test packet. At each router it goes by the table of that moment, right or wrong."""
        p = Probe(source, target, self.now, [source])

        def finish(end: str) -> None:
            p.end, p.took = end, self.now - p.sent
            done(p)

        def step(here: str) -> None:
            if here not in self.running:
                return finish("lost")
            if here == target:
                return finish("arrived")
            if len(p.path) > 32:
                return finish("loop")
            hops = self.routers[here].routes.get(target, ())
            if not hops:
                return finish("no route")
            # Packets of one flow keep to one way, so that they stay in order. Different flows share the ways.
            link = self.link(here, hops[flow % len(hops)])
            there = link.other(here)
            if not self.works(link) or (link.loss and self.random.random() < link.loss):
                return finish("lost")
            p.path.append(there)
            self.after(link.delay, lambda: step(there) if self.works(link) else finish("lost"))

        step(source)

    def path(self, source: str, target: str) -> list[str] | None:
        """The way a packet would go right now, or None if it wouldn't arrive."""
        way = [source]
        while way[-1] != target:
            hops = self.routers[way[-1]].routes.get(target, ())
            if not hops or hops[0] in way or not self.works(self.link(way[-1], hops[0])) or target not in self.running:
                return None
            way.append(hops[0])
        return way
