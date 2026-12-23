"""Command line for the traffic simulation.

Run `python flow.py` to be asked for each value, or
`python flow.py examples/corridor.json` to run a saved scenario.
"""

import argparse
import json
import sys

from simulation import ADAPTIVE, FIXED, MAX_VOLUME, ROADS, Junction, Road, Scenario, compare

MODE_LABELS = {FIXED: "Fixed timers", ADAPTIVE: "Adaptive signals"}


def ask(prompt, parse):
    """Ask one question until the answer is valid."""
    while True:
        print(prompt)
        try:
            return parse(input().strip())
        except ValueError as error:
            print(f"Input error: {error} Please try again.")


def parse_count(text):
    try:
        count = int(text)
    except ValueError:
        raise ValueError(f"{text!r} is not a whole number.") from None
    if count <= 0:
        raise ValueError("The number of junctions must be positive.")
    return count


def parse_values(text, count, check):
    """Parse `count` numbers, passing each to `check`, which raises if it is invalid."""
    values = []
    for item in text.split():
        try:
            values.append(float(item))
        except ValueError:
            raise ValueError(f"{item!r} is not a number.") from None
    if len(values) != count:
        raise ValueError(f"Expected {count} values, but got {len(values)}.")
    for value in values:
        check(value)
    return values


def parse_places(text, count):
    """Parse places such as `1N 2W`: a junction number and the road's first letter."""
    letters = {road[0].upper(): road for road in ROADS}
    places = set()
    for item in text.upper().split():
        number, letter = item[:-1], item[-1]
        if letter not in letters or not number.isdecimal() or not 1 <= int(number) <= count:
            raise ValueError(
                f"{item!r} is not valid. Use a junction number from 1 to {count}"
                " and W, N, E or S, such as 1N."
            )
        places.add((int(number) - 1, letters[letter]))
    return places


def ask_scenario():
    count = ask("How many junctions? Each has four signals.", parse_count)

    def ask_values(prompt, check):
        return ask(
            f"{prompt} for {count} junction(s), separated by spaces:",
            lambda text: parse_values(text, count, check),
        )

    distances = ask_values(
        "Distance to each junction in metres", lambda value: Junction(value, 1)
    )
    speeds = ask_values("Vehicle speed in km/h", lambda value: Junction(1, value))
    volumes = [
        ask(
            f"Traffic from the {road} at each junction in vehicles per hour"
            f" (0-{MAX_VOLUME}), or press Enter for none:",
            lambda text: parse_values(text, count, Road) if text else [0] * count,
        )
        for road in ROADS
    ]

    def ask_places(what):
        return ask(
            f"Roads with {what}, such as 1N for junction 1 north, or press Enter for none:",
            lambda text: parse_places(text, count),
        )

    emergencies = ask_places("an emergency vehicle")
    accidents = ask_places("an accident")

    return {
        "junctions": [
            {
                "distance_m": distances[i],
                "speed_kmh": speeds[i],
                **{
                    road: {
                        "volume": road_volumes[i],
                        "emergency": (i, road) in emergencies,
                        "accident": (i, road) in accidents,
                    }
                    for road, road_volumes in zip(ROADS, volumes)
                },
            }
            for i in range(count)
        ]
    }


def load_scenario(path):
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except OSError as error:
        raise ValueError(f"Cannot read {path}: {error.strerror}.") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError(f"{path} is not valid JSON: {error}.") from None


def summary(results):
    """The results as plain data, without the per-second detail."""
    return {
        mode: {
            "rating": round(result.rating, 2),
            "average_delay_s": round(result.average_delay_s, 1),
            "served": result.served,
            "junctions": [
                {
                    "score": round(junction.score, 2),
                    "average_delay_s": round(junction.average_delay_s, 1),
                    "arrived": junction.arrived,
                    "served": junction.served,
                    "demand_ratio": round(junction.demand_ratio, 2),
                    "alerts": junction.alerts,
                    "roads": {
                        name: {
                            "average_delay_s": round(road.average_delay_s, 1),
                            "arrived": road.arrived,
                            "served": road.served,
                            "max_queue": road.max_queue,
                            "green_s": round(road.green_s, 1),
                            "emergency_delay_s": road.emergency_delay_s,
                        }
                        for name, road in junction.roads.items()
                    },
                }
                for junction in result.junctions
            ],
        }
        for mode, result in results.items()
    }


def format_report(scenario, results):
    count = len(scenario.junctions)
    lines = [
        f"Simulated {scenario.duration_s} s of traffic through {count} junction(s),"
        " each with four signals."
    ]
    for mode, result in results.items():
        lines += [
            "",
            MODE_LABELS[mode],
            f"  Rating (0-10): {result.rating:.2f}",
            f"  Average delay: {result.average_delay_s:.1f} s per vehicle at each junction",
        ]
        for number, junction in enumerate(result.junctions, start=1):
            lines += [
                "",
                f"  Junction {number}: score {junction.score:.2f},"
                f" average delay {junction.average_delay_s:.1f} s",
                "    Signal  Green/cycle    Delay  Served/arrived  Longest queue",
            ]
            for name, road in junction.roads.items():
                served = f"{road.served}/{road.arrived}"
                lines.append(
                    f"    {name.capitalize():<6}  {road.green_s:>9.1f} s"
                    f"  {road.average_delay_s:>5.1f} s  {served:>14}  {road.max_queue:>13}"
                )
            lines += [f"    {alert}" for alert in junction.alerts]
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Compare fixed-time and adaptive signals at four-way junctions along a road."
    )
    parser.add_argument("scenario", nargs="?", help="JSON scenario file (asks for input if omitted)")
    parser.add_argument("--duration", type=int, metavar="S", help="seconds to simulate")
    parser.add_argument("--cycle", type=int, metavar="S", help="signal cycle length in seconds")
    parser.add_argument("--seed", type=int, help="random seed for vehicle arrivals")
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.json and not args.scenario:
        print("Error: --json needs a scenario file.", file=sys.stderr)
        return 2
    try:
        data = load_scenario(args.scenario) if args.scenario else ask_scenario()
        overrides = {"duration_s": args.duration, "cycle_s": args.cycle, "seed": args.seed}
        if isinstance(data, dict):
            data.update({key: value for key, value in overrides.items() if value is not None})
        scenario = Scenario.from_dict(data)
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except EOFError:
        print("Error: the input ended before every question was answered.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130

    results = compare(scenario)
    if args.json:
        print(json.dumps(summary(results), indent=2))
    else:
        print(format_report(scenario, results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
