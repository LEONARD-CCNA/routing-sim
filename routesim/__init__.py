"""Simulates how routers find their way, and what happens when something breaks."""

from routesim.network import Link, Network
from routesim.scenario import Result, Scenario, load, run

__all__ = ["Link", "Network", "Result", "Scenario", "load", "run"]
