# routing-sim

Shows how routers find their way, and what happens when a cable is cut. You draw a network in a small text file, say what should go wrong and when, and it plays that out with two kinds of routing: link-state, the way OSPF does it, and distance-vector, the way RIP does it. Test packets run the whole time, so you see exactly how many are lost before the routers have found another way.

```
$ routesim examples/campus.toml

Two campuses, with a ring between them

     at                        link-state  messages  distance-vector  messages
    0 s  switch everything on      650 ms       330            1.1 s        81
   60 s  cut Core-Town             212 ms        40           22.3 s        36
  100 s  stop Core                 211 ms        24           20.3 s        33

Library to Town
  link-state: 8 of 1500 test packets lost
  distance-vector: 15 of 1500 test packets lost
...
```

The times are how long it took until the last router had changed its table. `--replay` writes a page that plays it all back in a browser:

![A cable is cut and the packets go the other way round](docs/replay.png)

## Try it

It needs Python 3.12 or newer and nothing else.

```bash
pip install .
routesim examples/campus.toml                       # both kinds side by side
routesim examples/campus.toml -p link-state -t      # one of them, with every router's table
routesim examples/campus.toml --replay replay.html  # then open replay.html
```

## A network in a file

```toml
title = "Three offices"
watch = [["Nairobi", "Kisumu"]]        # send test packets from one to the other
links = [
  { between = ["Nairobi", "Nakuru"], cost = 10, delay_ms = 3 },
  { between = ["Nakuru", "Kisumu"], cost = 10, delay_ms = 4 },
  { between = ["Nairobi", "Kisumu"], cost = 50, delay_ms = 6, loss = 0.01 },
]

[[events]]
at = 60
do = "cut"                             # or mend, or stop and start for a router
what = "Nakuru-Kisumu"
silent = true                          # the routers don't see it happen

[link-state]
hello = 1                              # greet every second
dead = 4                               # four seconds of silence and a neighbour is gone
```

Places on the picture are worked out, or you give them under `[places]`. Mistakes in the file are explained, misspelt words included.

## Things to see

**Counting to infinity.** `examples/count-to-infinity.toml` is the classic trouble with distance vectors. B loses its cable to C, but A still tells B that it knows a way, which was B's own. They each add one to what the other says, all the way up to 16, which means "can't be reached". It takes 228 seconds, and 1,895 test packets go round in circles meanwhile. Set `horizon = "poison"`, so that a router never offers a neighbour its own route back, and none do.

**Why the timers matter.** In `examples/silent-cut.toml` a link breaks behind a switch, so both routers still see light on their port. With OSPF's usual timers, 10 and 40 seconds, it takes them 31 seconds to notice and 308 packets are lost. With 1 and 4 it takes 3 seconds.

**What fast answers cost.** Link-state routing tells everyone everything, so it needs more messages than distance vectors, and gets over a cut in a fifth of a second.

## How it works

- **The clock** jumps from one thing that happens to the next, so six minutes take a fraction of a second. All chance comes from one seed: the same file gives the same result every time.
- **Link-state** (`linkstate.py`): routers greet each other, and each tells what it's connected to. That news is numbered, flooded to everyone, confirmed, and sent again if it got lost. With the whole map in hand every router works out the shortest ways with Dijkstra's method. When several ways are equally good, it uses them all, and each flow of packets keeps to one. A link counts only if both ends name it. That's how a dead router disappears, though it can't say goodbye.
- **Distance-vector** (`distancevector.py`): routers tell their neighbours how many steps they are from everywhere, every 30 seconds and shortly after a change. Split horizon, poisoned routes, and early updates can be switched off to see what they're for.
- **Packets** go by whatever each router's table says at that moment, right or wrong. That's why loops happen here as they do in real life.

## What it leaves out

It isn't a copy of OSPF or RIP. There are no areas, no designated routers, no addresses and prefixes, no authentication, and messages are Python objects whose sizes are estimates. A new neighbour gets the whole map at once, where OSPF first compares lists. Links have a delay and may lose packets but never fill up. It's for learning and for comparing, not for planning a real network.

## Tests

```bash
pip install . pytest
pytest
```

The routes are compared with shortest paths worked out by another method (Floyd and Warshall's), on 50 random networks in which links and routers fail and come back hundreds of times, and on ten more that also lose a fifth of all messages. Other tests check that news goes round a ring once and stops, that a router that restarts isn't confused by its own old news, and that counting to infinity happens without split horizon and never with it.

## Licence

MIT
