"""Checks the routes against shortest paths worked out in a different way, on many random networks."""

from __future__ import annotations

import random

import pytest

from routesim.distancevector import INFINITY, DistanceVector
from routesim.linkstate import LinkState
from routesim.network import Link, Network
from routesim.scenario import read, run

FAR = 10**9


def random_links(rng: random.Random, routers: int, extra: int, costs: int, loss: float = 0) -> list[Link]:
    names = [f"R{i}" for i in range(routers)]
    pairs = {(names[rng.randrange(i)], names[i]) for i in range(1, routers)}
    pairs |= {tuple(sorted(rng.sample(names, 2))) for _ in range(extra)}  # type: ignore[misc]
    unique = {frozenset(p): p for p in pairs}
    return [Link(a, b, rng.randint(1, costs), rng.uniform(0.001, 0.05), loss) for a, b in sorted(unique.values())]


def build(kind: type, links: list[Link], seed: int = 1) -> Network:
    net = Network(links, seed)
    for name in net.at:
        net.add(name, kind(name, net))
    net.start()
    return net


def distances(net: Network, by_cost: bool) -> dict[str, dict[str, int]]:
    """Floyd and Warshall's way: every router as a stop between every other two. Slow, but nothing like what's tested."""
    names = sorted(net.running)
    d = {a: {b: 0 if a == b else FAR for b in names} for a in names}
    for k in net.links:
        if net.works(k):
            d[k.a][k.b] = d[k.b][k.a] = k.cost if by_cost else 1
    for via in names:
        for a in names:
            for b in names:
                d[a][b] = min(d[a][b], d[a][via] + d[via][b])
    return d


def check(net: Network, by_cost: bool) -> None:
    d = distances(net, by_cost)
    for a in net.running:
        router = net.routers[a]
        near = {b: c for b, c in d[a].items() if b != a and c < (FAR if by_cost else INFINITY)}
        assert router.costs == near, a  # type: ignore[attr-defined]
        assert set(router.routes) == set(near)
        for b, hops in router.routes.items():
            best = {
                k.other(a)
                for k in net.at[a]
                if net.works(k) and (k.cost if by_cost else 1) + d[k.other(a)][b] == d[a][b]
            }
            assert set(hops) == best if by_cost else set(hops) <= best and len(hops) == 1
            assert net.path(a, b)


def shake(net: Network, rng: random.Random, silent: bool = False) -> None:
    """Something breaks or gets mended."""
    if rng.random() < 0.6:
        link = rng.choice(net.links)
        net.set_link(link, not link.up, silent)
    else:
        name = rng.choice(sorted(net.routers))
        if name not in net.running:
            net.start_router(name)
        elif len(net.running) > 2:
            net.stop_router(name)


@pytest.mark.parametrize("seed", range(25))
def test_link_state_finds_the_shortest_ways_whatever_breaks(seed: int) -> None:
    rng = random.Random(seed)
    net = build(LinkState, random_links(rng, rng.randint(2, 14), rng.randint(0, 14), 6), seed)
    net.run(3)
    check(net, by_cost=True)
    for _ in range(12):
        shake(net, rng)
        net.run(net.now + 60)  # long enough for old greetings to run out too
        check(net, by_cost=True)


@pytest.mark.parametrize("seed", range(25))
def test_distance_vector_finds_the_shortest_ways_whatever_breaks(seed: int) -> None:
    rng = random.Random(1000 + seed)
    net = build(DistanceVector, random_links(rng, rng.randint(2, 14), rng.randint(0, 14), 1), seed)
    net.run(120)
    check(net, by_cost=False)
    for _ in range(8):
        shake(net, rng)
        net.run(net.now + 900)
        check(net, by_cost=False)


@pytest.mark.parametrize("seed", range(10))
def test_many_changes_at_once_and_a_bad_line(seed: int) -> None:
    rng = random.Random(2000 + seed)
    net = build(LinkState, random_links(rng, 10, 10, 6, loss=0.2), seed)
    for _ in range(15):
        shake(net, rng, silent=rng.random() < 0.5)
        net.run(net.now + rng.uniform(0, 3))
    for link in net.links:
        link.loss = 0  # on a line that loses greetings, neighbours come and go
    net.run(net.now + 200)
    check(net, by_cost=True)


def test_equal_ways_are_all_used() -> None:
    square = [Link("A", "B"), Link("B", "D"), Link("A", "C"), Link("C", "D")]
    net = build(LinkState, square)
    net.run(5)
    assert net.routers["A"].routes["D"] == ("B", "C")
    ways: list[str] = []
    for flow in range(2):
        net.probe("A", "D", lambda p: ways.append(p.path[1]), flow)
    net.run(6)
    assert ways == ["B", "C"]


def test_link_state_prefers_a_cheap_detour() -> None:
    links = [Link("A", "B", 10), Link("A", "C", 2), Link("C", "B", 3)]
    net = build(LinkState, links)
    net.run(5)
    assert net.path("A", "B") == ["A", "C", "B"]
    rip = build(DistanceVector, links)
    rip.run(5)
    assert rip.path("A", "B") == ["A", "B"]  # it counts steps and knows nothing of cost


def test_the_news_goes_round_once() -> None:
    """In a ring everyone gets it, and it doesn't go round for ever."""
    ring = [Link(f"R{i}", f"R{(i + 1) % 8}") for i in range(8)]
    net = build(LinkState, ring)
    net.run(30)
    before = len(net.sent)
    net.set_link(ring[0], False)
    net.run(31)
    updates = [m for m in net.sent[before:] if m.kind == "update"]
    assert 14 <= len(updates) <= 16  # two pieces of news, each over the seven links that are left
    check(net, by_cost=True)


def test_a_restarted_router_is_louder_than_its_own_old_news() -> None:
    net = build(LinkState, [Link("A", "B"), Link("B", "C"), Link("C", "A")])
    net.run(10)
    router = net.routers["A"]
    assert isinstance(router, LinkState)
    net.stop_router("A")
    router._number = 0  # it forgot everything
    net.run(12)
    net.start_router("A")
    net.run(20)
    check(net, by_cost=True)


TWO_HOPS = {
    "links": [{"between": ["A", "B"]}, {"between": ["B", "C"]}],
    "watch": [["A", "C"]],
    "until": 700,
    "events": [{"at": 100, "do": "cut", "what": "B-C"}],
}


def counted(horizon: str, seed: int) -> int:
    """The highest wrong number of steps that anyone believed after the cut."""
    s = read({**TWO_HOPS, "seed": seed, "distance-vector": {"horizon": horizon, "triggered": False}})
    r = run(s, "distance-vector")
    return sum(p.end == "loop" for p in r.probes["A", "C"])


def test_counting_to_infinity() -> None:
    assert max(counted("none", seed) for seed in range(12)) > 1000
    assert all(counted("split", seed) == 0 for seed in range(12))
    assert all(counted("poison", seed) == 0 for seed in range(12))


def test_too_far_for_distance_vectors() -> None:
    chain = [Link(f"R{i:02}", f"R{i + 1:02}") for i in range(20)]
    net = build(DistanceVector, chain)
    net.run(400)
    assert net.routers["R00"].routes.keys() == {f"R{i:02}" for i in range(1, 16)}
    net = build(LinkState, chain)
    net.run(400)
    assert len(net.routers["R00"].routes) == 20


def test_a_silent_cut_takes_as_long_as_the_timers_say() -> None:
    def gap(hello: float, dead: float) -> float:
        s = read(
            {
                "links": [{"between": p} for p in (["A", "B"], ["B", "C"], ["A", "D"], ["D", "E"], ["E", "C"])],
                "watch": [["A", "C"]],
                "until": 200,
                "events": [{"at": 100, "do": "cut", "what": "B-C", "silent": True}],
                "link-state": {"hello": hello, "dead": dead},
            }
        )
        lost = [p.sent for p in run(s, "link-state").probes["A", "C"] if p.end != "arrived" and p.sent > 100]
        return max(lost) - 100

    assert 29 < gap(10, 40) < 42
    assert 2.9 < gap(1, 4) < 5.5
