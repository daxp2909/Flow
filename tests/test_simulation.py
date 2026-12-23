import json
import re
import unittest
from pathlib import Path

from simulation import (
    CLEARANCE_S,
    HEADWAY_S,
    MIN_GREEN_S,
    MODES,
    ROADS,
    Junction,
    Road,
    Scenario,
    SignalOptimizer,
    TrafficSimulation,
    compare,
    demand_ratio,
    score_delay,
    split_green,
)

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "corridor.json"


def junction(west=250, north=250, east=250, south=250, distance_m=300, speed_kmh=40):
    """A junction whose roads are given as volumes or as Road objects."""
    roads = [road if isinstance(road, Road) else Road(road) for road in (west, north, east, south)]
    return Junction(distance_m, speed_kmh, *roads)


def run_one(mode="adaptive", seed=1, **roads):
    scenario = Scenario([junction(**roads)], seed=seed)
    return TrafficSimulation(scenario, mode).simulate().junctions[0]


class ScoringTests(unittest.TestCase):
    def test_congested_junction_scores_badly(self):
        # The original model gave every signal without an incident a perfect 10.
        result = run_one(west=900, north=900, east=900, south=900)
        self.assertLess(result.score, 5)
        self.assertTrue(any("Over capacity" in alert for alert in result.alerts))
        self.assertTrue(any("Long delays" in alert for alert in result.alerts))

    def test_quiet_junction_beats_a_busy_one(self):
        quiet = run_one(west=80, north=80, east=80, south=80)
        busy = run_one(west=380, north=380, east=380, south=380)
        self.assertGreater(quiet.score, busy.score)
        self.assertEqual(quiet.alerts, [])

    def test_score_boundaries(self):
        self.assertEqual(score_delay(0), 10)
        self.assertEqual(score_delay(10), 10)
        self.assertEqual(score_delay(45), 5.5)
        self.assertEqual(score_delay(80), 1)
        self.assertEqual(score_delay(1000), 1)

    def test_no_traffic(self):
        for mode in MODES:
            result = run_one(mode, west=0, north=0, east=0, south=0)
            self.assertEqual((result.arrived, result.average_delay_s, result.score), (0, 0, 10))


class GreenTimeTests(unittest.TestCase):
    def test_greens_and_clearances_fill_the_cycle(self):
        cases = [(0, 0, 0, 0), (1, 1, 1, 1), (10_000, 1, 1, 1), (5, 0, 3, 0.01), (7, 0, 0, 0)]
        for cycle in (48, 90, 121, 300):
            for case in cases:
                with self.subTest(cycle=cycle, case=case):
                    greens = split_green(dict(zip(ROADS, case)), cycle)
                    used = [green for green in greens.values() if green]
                    self.assertEqual(sum(used) + CLEARANCE_S * len(used), cycle)
                    self.assertGreaterEqual(min(used), MIN_GREEN_S)
                    if any(case):
                        self.assertEqual([g > 0 for g in greens.values()], [d > 0 for d in case])

    def test_busier_road_gets_more_green(self):
        greens = split_green({"west": 30, "north": 10, "east": 20, "south": 10}, 120)
        self.assertGreater(greens["west"], greens["east"])
        self.assertGreater(greens["east"], greens["north"])

    def test_fixed_timers_share_green_equally(self):
        result = run_one("fixed", west=600, north=50, east=50, south=50)
        greens = [road.green_s for road in result.roads.values()]
        self.assertLessEqual(max(greens) - min(greens), 1)

    def test_demand_ratio(self):
        # 74 s of green per 90 s cycle at one vehicle per 2 s serves 1480 vehicles an hour.
        self.assertAlmostEqual(demand_ratio(junction(500, 500, 300, 180), 90), 1)

    def test_optimizer_learns_from_counts_and_leftover_queues(self):
        optimizer = SignalOptimizer(junction(), 90)
        before = optimizer.plan()["north"]
        self.assertGreater(optimizer.plan({"north": 10})["north"], before)
        optimizer.observe({"west": 6, "north": 20, "east": 6, "south": 6})
        self.assertGreater(optimizer.plan()["north"], before)

    def test_adaptive_skips_blocked_and_empty_roads(self):
        result = run_one(west=Road(300, accident=True), south=0)
        self.assertEqual(result.roads["west"].green_s, 0)
        self.assertEqual(result.roads["south"].green_s, 0)


class SignalSafetyTests(unittest.TestCase):
    def test_lights_and_vehicles_follow_the_rules(self):
        for seed in range(20):
            scenario = Scenario(
                [
                    junction(Road(500, emergency=True), 200, Road(300, emergency=True), 100),
                    junction(300, 0, 500, Road(300, emergency=True), distance_m=450),
                    junction(Road(400, True, True), 200, 200, Road(200, emergency=True)),
                ],
                seed=seed,
                cycle_s=48 + 5 * seed,
            )
            for result in compare(scenario).values():
                for item in result.junctions:
                    self.check(item, scenario.duration_s)

    def check(self, result, duration):
        self.assertEqual(len(result.phases), duration)
        # Only one road can be green, and a full clearance always follows it.
        runs = [match.group() for match in re.finditer(r"(.)\1*", result.phases)]
        for run, following in zip(runs, runs[1:]):
            if run[0].isupper():
                self.assertEqual(following[0], run[0].lower())
            else:
                self.assertTrue(following[0].isupper())
                self.assertEqual(len(run), CLEARANCE_S)
        for name, road in result.roads.items():
            departures = [v.depart for v in road.vehicles if v.depart is not None]
            self.assertTrue(all(result.phases[t] == name[0].upper() for t in departures))
            self.assertTrue(all(b - a >= HEADWAY_S for a, b in zip(departures, departures[1:])))
            self.assertTrue(all(v.depart is None or v.depart >= v.arrive for v in road.vehicles))

    def test_every_road_gets_through(self):
        for mode in MODES:
            for road in run_one(mode).roads.values():
                self.assertGreater(road.served, 0)


class IncidentTests(unittest.TestCase):
    def test_accident_blocks_only_its_own_road(self):
        for mode in MODES:
            for blocked in ROADS:
                result = run_one(mode, **{blocked: Road(250, accident=True)})
                self.assertEqual(result.score, 0)
                self.assertTrue(result.alerts[0].startswith(f"Accident: {blocked} road"))
                for name, road in result.roads.items():
                    self.assertEqual(road.served == 0, name == blocked)

    def test_adaptive_signals_prioritise_emergency_vehicles(self):
        for name in ROADS:
            waits = {mode: 0 for mode in MODES}
            for seed in range(20):
                for mode in MODES:
                    result = run_one(mode, seed, **{name: Road(200, emergency=True)})
                    waits[mode] += result.roads[name].emergency_delay_s
            self.assertLess(waits["adaptive"], waits["fixed"] / 4)

    def test_accident_and_emergency_are_both_reported(self):
        result = run_one(north=Road(250, accident=True, emergency=True))
        self.assertIsNone(result.roads["north"].emergency_delay_s)
        self.assertTrue(result.alerts[0].startswith("Accident: north road"))
        self.assertIn("Emergency vehicle from the north did not get through", result.alerts)


class CorridorTests(unittest.TestCase):
    def test_vehicles_drive_on_in_both_directions(self):
        # The second junction's 500 m at 36 km/h takes 50 s, whichever way you drive it.
        scenario = Scenario([junction(), junction(distance_m=500, speed_kmh=36)])
        first, second = TrafficSimulation(scenario).simulate().junctions
        for road, origin, destination in (("west", first, second), ("east", second, first)):
            arrivals = [v.arrive for v in destination.roads[road].vehicles if v.enter >= 0]
            departures = [v.depart for v in origin.roads[road].vehicles if v.depart is not None]
            expected = [t + 50 for t in departures if t + 50 < scenario.duration_s]
            self.assertEqual(arrivals, expected)

    def test_accident_starves_the_next_junction(self):
        def arrived(accident):
            scenario = Scenario([junction(west=Road(300, accident=accident)), junction(west=300)])
            return TrafficSimulation(scenario).simulate().junctions[1].roads["west"].arrived

        self.assertLess(arrived(True), arrived(False) / 2)

    def test_adaptive_beats_fixed_on_the_example(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        for seed in range(10):
            results = compare(Scenario.from_dict({**data, "seed": seed}))
            self.assertLess(results["adaptive"].average_delay_s, results["fixed"].average_delay_s)

    def test_repeat_runs_match(self):
        simulation = TrafficSimulation(Scenario([junction(east=Road(300, emergency=True))]))
        self.assertEqual(simulation.simulate(), simulation.simulate())

    def test_seed_changes_traffic(self):
        self.assertNotEqual(run_one(seed=1), run_one(seed=2))


class ValidationTests(unittest.TestCase):
    def test_rejects_bad_junctions_and_roads(self):
        for values in ((0, 40), (-100, 40), (300, 0), (300, -5), (float("inf"), 40), (10**400, 40)):
            with self.subTest(values), self.assertRaises(ValueError):
                Junction(*values)
        for values in ((-1,), (10_001,), (float("nan"),), ("600",), (True,), (1, "no"), (1, False, 1)):
            with self.subTest(values), self.assertRaises(ValueError):
                Road(*values)

    def test_rejects_bad_scenarios(self):
        good = {"distance_m": 300, "speed_kmh": 40}
        bad = [
            None,
            [],
            {},
            {"junctions": []},
            {"junctions": good},
            {"junctions": [None]},
            {"junctions": [{"distance_m": 300}]},
            {"junctions": [{**good, "wset": {"volume": 1}}]},
            {"junctions": [{**good, "west": 300}]},
            {"junctions": [{**good, "west": {}}]},
            {"junctions": [good], "cycle_s": 47},
            {"junctions": [good], "duration_s": 60.5},
            {"junctions": [good], "duration_s": 10**9},
            {"junctions": [good], "seed": -1},
        ]
        for data in bad:
            with self.subTest(data), self.assertRaises(ValueError):
                Scenario.from_dict(data)

    def test_error_names_the_place(self):
        good = {"distance_m": 300, "speed_kmh": 40}
        with self.assertRaisesRegex(ValueError, "Junction 2: speed_kmh"):
            Scenario.from_dict({"junctions": [good, {**good, "speed_kmh": -5}]})
        with self.assertRaisesRegex(ValueError, "Junction 1, east road: volume"):
            Scenario.from_dict({"junctions": [{**good, "east": {"volume": -5}}]})

    def test_rejects_unknown_mode(self):
        with self.assertRaises(ValueError):
            TrafficSimulation(Scenario([junction()]), "magic")


if __name__ == "__main__":
    unittest.main()
