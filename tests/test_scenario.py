from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from routesim.cli import main
from routesim.replay import layout, page
from routesim.scenario import PROTOCOLS, BadScenario, load, losses, read, run

EXAMPLES = Path(__file__).parent.parent / "examples"
LINKS = [{"between": ["A", "B"]}, {"between": ["B", "C"], "cost": 5}]


def test_the_same_seed_gives_the_same_story() -> None:
    s = load(EXAMPLES / "campus.toml")
    for p in PROTOCOLS:
        one, two = run(s, p), run(s, p)
        assert one.settled == two.settled
        assert [(m.time, m.sender, m.kind) for m in one.network.sent] == [
            (m.time, m.sender, m.kind) for m in two.network.sent
        ]


def test_what_a_cut_costs() -> None:
    s = load(EXAMPLES / "campus.toml")
    r = run(s, "link-state")
    start, cut, _ = r.settled
    assert start.event == "switch everything on" and cut.event == "cut Core-Town"
    assert 0.2 <= cut.took < 0.4  # the wait before working out routes, and a few milliseconds of travel
    after_cut = [g for g in losses(r.probes["Library", "Town"]) if 60 <= g[0] < 100]
    assert len(after_cut) == 1 and after_cut[0][1] < 60.5
    assert r.network.path("Library", "Town") == ["Library", "Labs", "Annex", "Town"]
    assert r.network.path("Hostel", "Internet") is None


@pytest.mark.parametrize(
    ("data", "says"),
    [
        ({}, "no links"),
        ({"links": [{"between": ["A"]}]}, "two different routers"),
        ({"links": [{"between": ["A", "A"]}]}, "two different routers"),
        ({"links": [*LINKS, {"between": ["B", "A"]}]}, "two links between"),
        ({"links": [{"between": ["A", "B"], "cost": 0}]}, "cost goes from 1"),
        ({"links": [{"between": ["A", "B"], "cots": 3}]}, '"cots"'),
        ({"links": LINKS, "events": [{"at": 1, "do": "explode", "what": "A"}]}, "cut, mend, stop, start"),
        ({"links": LINKS, "events": [{"at": 1, "do": "cut", "what": "A-C"}]}, 'no link "A-C"'),
        ({"links": LINKS, "events": [{"at": 1, "do": "stop", "what": "Z"}]}, 'no router "Z"'),
        ({"links": LINKS, "watch": [["A", "Z"]]}, "two of the routers"),
        ({"links": LINKS, "link-state": {"hello": -1}}, "above 0"),
        ({"links": LINKS, "distance-vector": {"horizon": "maybe"}}, '"poison"'),
        ({"links": LINKS, "until": 0}, "until"),
    ],
)
def test_mistakes_are_explained(data: dict, says: str) -> None:  # type: ignore[type-arg]
    with pytest.raises(BadScenario, match=re.escape(says)):
        read(data)


def test_command_line(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    replay = tmp_path / "replay.html"
    assert main([str(EXAMPLES / "campus.toml"), "--replay", str(replay)]) == 0
    out = capsys.readouterr().out
    assert "cut Core-Town" in out and "distance-vector" in out
    text = replay.read_text()
    data = json.loads(re.search(r"const D = (.*);\n", text)[1])  # type: ignore[index]
    assert [s["protocol"] for s in data["stories"]] == list(PROTOCOLS)
    assert len(data["links"]) == 9

    assert main([str(EXAMPLES / "campus.toml"), "-p", "link-state", "-t"]) == 0
    out = capsys.readouterr().out
    assert "Core is off" in out and "test packets arrived" in out

    (tmp_path / "bad.toml").write_text("links = [")
    assert main([str(tmp_path / "bad.toml")]) == 1
    assert main([str(tmp_path / "none.toml")]) == 1
    assert "proper TOML" in capsys.readouterr().err


def test_a_name_cant_break_out_of_the_page() -> None:
    s = read({"links": [{"between": ["</script><b>", "B"]}], "until": 5})
    text = page([run(s, "link-state")])
    assert text.count("</script>") == 1


def test_routers_are_drawn_apart() -> None:
    spots = list(layout(load(EXAMPLES / "silent-cut.toml")).values())
    assert all(0 <= v <= 1 for spot in spots for v in spot)
    assert min(abs(a[0] - b[0]) + abs(a[1] - b[1]) for i, a in enumerate(spots) for b in spots[:i]) > 0.15
