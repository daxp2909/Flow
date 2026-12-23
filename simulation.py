"""Second-by-second simulation of four-way junctions along a main road.

Each junction has four roads (west, north, east and south) and one signal for
each. Only one signal is green at a time. Vehicles queue at the stop line and
leave at a fixed rate while their light is green. Vehicles on the main road
then drive on to the next junction, eastwards or westwards.

Units: metres, km/h, vehicles per hour, seconds.
"""

import heapq
import math
import random
from collections import deque
from dataclasses import dataclass, field, fields
from typing import Dict, List, Optional

# Roads are named after the side the traffic comes from. Greens rotate in this order.
ROADS = ("west", "north", "east", "south")

# Road and signal behaviour
HEADWAY_S = 2.0  # One vehicle crosses the stop line every 2 s of green
CLEARANCE_S = 4  # Amber plus all-red time between two greens
MIN_GREEN_S = 8  # Shortest green a road can get
PRIORITY_LEAD_S = 20  # Start clearing the road this long before an emergency vehicle

# Scoring: 10 at or below GOOD_DELAY_S, falling in a straight line to 1 at BAD_DELAY_S.
# 10 s and 80 s are the limits of the best and worst Highway Capacity Manual grades.
GOOD_DELAY_S = 10
BAD_DELAY_S = 80
MAX_SCORE = 10
MIN_SCORE = 1
BLOCKED_SCORE = 0
LOW_SCORE = 5

# Input limits
MAX_VOLUME = 10_000
MIN_CYCLE_S = len(ROADS) * (MIN_GREEN_S + CLEARANCE_S)
MAX_CYCLE_S = 300
MIN_DURATION_S = 60
MAX_DURATION_S = 7200

# How much the latest cycle's vehicle count changes the running estimate
FEEDBACK_WEIGHT = 0.3

FIXED = "fixed"
ADAPTIVE = "adaptive"
MODES = (FIXED, ADAPTIVE)


def _check_number(name, value, minimum, maximum=math.inf, exclusive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number.")
    try:
        finite = math.isfinite(value)
    except OverflowError:  # An integer too large for a float
        finite = False
    if not finite:
        raise ValueError(f"{name} must be a finite number.")
    if value < minimum or (exclusive and value == minimum):
        raise ValueError(f"{name} must be {'more than' if exclusive else 'at least'} {minimum}.")
    if value > maximum:
        raise ValueError(f"{name} must be at most {maximum}.")


def _check_whole_number(name, value, minimum, maximum=math.inf):
    _check_number(name, value, minimum, maximum)
    if not isinstance(value, int):
        raise ValueError(f"{name} must be a whole number.")


@dataclass(frozen=True)
class Road:
    """Traffic on one of a junction's four roads."""

    volume: float = 0
    accident: bool = False
    emergency: bool = False

    def __post_init__(self):
        _check_number("volume", self.volume, 0, MAX_VOLUME)
        for name in ("accident", "emergency"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be true or false.")


@dataclass(frozen=True)
class Junction:
    """A four-way junction, and the stretch of main road leading to it from the west."""

    distance_m: float
    speed_kmh: float
    west: Road = Road()
    north: Road = Road()
    east: Road = Road()
    south: Road = Road()

    def __post_init__(self):
        _check_number("distance_m", self.distance_m, 0, exclusive=True)
        _check_number("speed_kmh", self.speed_kmh, 0, exclusive=True)

    @property
    def roads(self):
        return {name: getattr(self, name) for name in ROADS}

    @property
    def travel_time_s(self):
        """Seconds to drive the stretch, rounded to the simulation step."""
        seconds = self.distance_m / self.speed_kmh * 3.6
        # Anything beyond the longest run behaves the same, so cap it.
        return max(1, round(min(seconds, MAX_DURATION_S)))


@dataclass(frozen=True)
class Scenario:
    junctions: List[Junction]
    duration_s: int = 900
    cycle_s: int = 90
    seed: int = 1

    def __post_init__(self):
        if not self.junctions:
            raise ValueError("At least one junction is required.")
        _check_whole_number("duration_s", self.duration_s, MIN_DURATION_S, MAX_DURATION_S)
        _check_whole_number("cycle_s", self.cycle_s, MIN_CYCLE_S, MAX_CYCLE_S)
        _check_whole_number("seed", self.seed, 0)

    @classmethod
    def from_dict(cls, data):
        """Build a scenario from parsed JSON, raising ValueError if it is invalid."""
        _check_keys("Scenario", data, cls, required=["junctions"])
        if not isinstance(data["junctions"], list):
            raise ValueError("junctions must be a list.")
        junctions = []
        for number, item in enumerate(data["junctions"], start=1):
            label = f"Junction {number}"
            try:
                _check_keys("Junction", item, Junction, required=["distance_m", "speed_kmh"])
                values = dict(item)
                for name in ROADS:
                    if name in item:
                        label = f"Junction {number}, {name} road"
                        _check_keys("Road", item[name], Road, required=["volume"])
                        values[name] = Road(**item[name])
                label = f"Junction {number}"
                junctions.append(Junction(**values))
            except ValueError as error:
                raise ValueError(f"{label}: {error}") from None
        return cls(**{**data, "junctions": junctions})


def _check_keys(label, data, cls, required):
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be a JSON object.")
    allowed = [item.name for item in fields(cls)]
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise ValueError(f"Unknown field {unknown[0]!r}. Allowed fields: {', '.join(allowed)}.")
    for name in required:
        if name not in data:
            raise ValueError(f"Missing field {name!r}.")


def split_green(demands, cycle_s):
    """Share one cycle's green time between roads in proportion to demand.

    Takes and returns a dict keyed by road. Roads without demand are skipped, so
    they get 0. Every other road gets at least MIN_GREEN_S, and the greens plus
    one clearance each fill the cycle exactly.
    """
    waiting = {road: demand for road, demand in demands.items() if demand > 0}
    if not waiting:
        waiting = {road: 1 for road in demands}
    available = cycle_s - CLEARANCE_S * len(waiting)
    greens = {road: 0 for road in demands}

    # Give quiet roads the minimum, then share what is left between the others.
    while True:
        total = sum(waiting.values())
        quiet = [r for r, demand in waiting.items() if available * demand / total < MIN_GREEN_S]
        if not quiet:
            break
        for road in quiet:
            greens[road] = MIN_GREEN_S
            available -= MIN_GREEN_S
            del waiting[road]

    # Round to whole seconds without losing any: each road takes its share of the rest.
    for road, demand in waiting.items():
        greens[road] = round(available * demand / total)
        available -= greens[road]
        total -= demand
    return greens


def demand_ratio(junction, cycle_s):
    """Demand as a fraction of what the junction can serve (above 1 is overloaded)."""
    volumes = [road.volume for road in junction.roads.values() if road.volume]
    green_needed = sum(volumes) * HEADWAY_S / 3600 * cycle_s
    return green_needed / (cycle_s - CLEARANCE_S * len(volumes))


def score_delay(delay_s):
    """Convert average delay per vehicle to a score from 10 (good) to 1 (bad)."""
    badness = (delay_s - GOOD_DELAY_S) / (BAD_DELAY_S - GOOD_DELAY_S)
    return MAX_SCORE - (MAX_SCORE - MIN_SCORE) * max(0.0, min(1.0, badness))


class SignalOptimizer:
    """Chooses the green time of a junction's four signals, once per cycle.

    It starts from the expected volumes, then corrects itself using the
    vehicles it counts and the queues that are left over.
    """

    def __init__(self, junction, cycle_s):
        self.cycle_s = cycle_s
        self.blocked = {name for name, road in junction.roads.items() if road.accident}
        self.estimates = {
            name: road.volume * cycle_s / 3600 for name, road in junction.roads.items()
        }

    def observe(self, counts):
        """Feed back how many vehicles arrived on each road during the last cycle."""
        for road, count in counts.items():
            self.estimates[road] += FEEDBACK_WEIGHT * (count - self.estimates[road])

    def plan(self, leftovers=None):
        """Return each road's green time for the next cycle.

        The leftovers are vehicles that a green was too short to clear. Queues
        that build up during a normal red must not be counted here.
        """
        leftovers = leftovers or {}
        # Green time is wasted on a road that is blocked by an accident.
        demands = {
            road: 0 if road in self.blocked else estimate + leftovers.get(road, 0)
            for road, estimate in self.estimates.items()
        }
        return split_green(demands, self.cycle_s)


@dataclass
class Vehicle:
    enter: int  # Starts driving towards the junction
    arrive: int  # Would reach the stop line if nothing were in the way
    depart: Optional[int] = None  # Crosses the stop line
    emergency: bool = False


class _Approach:
    """The vehicles on one road leading into a junction."""

    def __init__(self, blocked):
        self.blocked = blocked
        self.upcoming = []  # Heap of (arrival time, tie-breaker, vehicle)
        self.queue = deque()
        self.arrived = []
        self.max_queue = 0
        self.credit = 0.0
        self.counted = 0  # Arrivals already reported to the optimizer
        self.leftover = 0  # Queue still waiting when the last green ended
        self._counter = 0

    def add(self, vehicle):
        heapq.heappush(self.upcoming, (vehicle.arrive, self._counter, vehicle))
        self._counter += 1

    def receive(self, now):
        while self.upcoming and self.upcoming[0][0] <= now:
            vehicle = heapq.heappop(self.upcoming)[2]
            self.queue.append(vehicle)
            self.arrived.append(vehicle)

    def discharge(self, now, green):
        """Release at most one vehicle, respecting the headway."""
        released = None
        moving = green and not self.blocked
        self.credit = min(1.0, self.credit + 1 / HEADWAY_S) if moving else 0.0
        if self.credit >= 1 and self.queue:
            released = self.queue.popleft()
            released.depart = now
            self.credit -= 1
        self.max_queue = max(self.max_queue, len(self.queue))
        return released


class _Controller:
    """The four lights and queues of one junction while a simulation runs."""

    def __init__(self, junction, cycle_s, adaptive, offset_s, first_road):
        self.junction = junction
        self.cycle_s = cycle_s
        self.adaptive = adaptive
        self.offset_s = offset_s
        start = ROADS.index(first_road)
        self.order = ROADS[start:] + ROADS[:start]
        self.approaches = {
            name: _Approach(blocked=road.accident) for name, road in junction.roads.items()
        }
        self.emergencies = []  # (arrival time, road, vehicle)
        self.optimizer = SignalOptimizer(junction, cycle_s)
        equal = {road: 1 for road in ROADS}
        self.greens = self.optimizer.plan() if adaptive else split_green(equal, cycle_s)
        self.green_road = self._scheduled_road(0)
        self.green_since = 0
        self.clearing_until = None
        self.phases = []

    def _scheduled_road(self, now):
        position = (now - self.offset_s) % self.cycle_s
        for road in self.order:
            if self.greens[road]:
                position -= self.greens[road] + CLEARANCE_S
                if position < 0:
                    return road
        raise AssertionError("Greens must fill the cycle.")

    def _priority_road(self, now):
        """The road of the first emergency vehicle that needs a green, if any."""
        if self.adaptive:
            for arrive, road, vehicle in self.emergencies:
                if (
                    vehicle.depart is None
                    and not self.approaches[road].blocked
                    and now >= arrive - PRIORITY_LEAD_S
                ):
                    return road
        return None

    def _update_plan(self, now):
        counts = {}
        for road, approach in self.approaches.items():
            counts[road] = len(approach.arrived) - approach.counted
            approach.counted = len(approach.arrived)
        if now >= self.cycle_s:  # Skip the partial first cycle caused by the offset
            self.optimizer.observe(counts)
        self.greens = self.optimizer.plan({r: a.leftover for r, a in self.approaches.items()})

    def _update_lights(self, now):
        if self.adaptive and now and (now - self.offset_s) % self.cycle_s == 0:
            self._update_plan(now)

        priority = self._priority_road(now)
        wanted = priority or self._scheduled_road(now)
        if self.clearing_until is not None:
            if now < self.clearing_until:
                return
            self.clearing_until = None
            self.green_road = wanted
            self.green_since = now

        long_enough = now - self.green_since >= MIN_GREEN_S
        if wanted != self.green_road and (priority or long_enough):
            self.clearing_until = now + CLEARANCE_S
            approach = self.approaches[self.green_road]
            approach.leftover = len(approach.queue)

    def step(self, now):
        """Advance one second and return the vehicles that left, as {road: vehicle}."""
        for approach in self.approaches.values():
            approach.receive(now)
        self._update_lights(now)
        clearing = self.clearing_until is not None
        letter = self.green_road[0]
        self.phases.append(letter if clearing else letter.upper())
        released = {}
        for road, approach in self.approaches.items():
            vehicle = approach.discharge(now, not clearing and road == self.green_road)
            if vehicle:
                released[road] = vehicle
        return released


@dataclass
class RoadResult:
    average_delay_s: float
    arrived: int
    served: int
    max_queue: int
    green_s: float  # Average green per cycle
    emergency_delay_s: Optional[int]  # None if there was none, or it never got through
    vehicles: List[Vehicle] = field(repr=False)


@dataclass
class JunctionResult:
    score: float
    average_delay_s: float
    arrived: int
    served: int
    demand_ratio: float
    alerts: List[str]
    roads: Dict[str, RoadResult]
    # One letter per second: W/N/E/S is that road's green, w/n/e/s its amber and all-red
    phases: str = field(repr=False)


@dataclass
class SimulationResult:
    mode: str
    rating: float
    average_delay_s: float
    served: int
    junctions: List[JunctionResult]


class TrafficSimulation:
    """Runs a scenario with either fixed-time or adaptive signals.

    Both modes see the same traffic for a given seed. Every call to simulate()
    starts from scratch.
    """

    def __init__(self, scenario, mode=ADAPTIVE):
        if mode not in MODES:
            raise ValueError(f"mode must be one of: {', '.join(MODES)}.")
        self.scenario = scenario
        self.mode = mode

    def simulate(self):
        controllers = self._build_controllers()
        turning = [
            {road: self._random(i, road, "turning") for road in ROADS}
            for i in range(len(controllers))
        ]
        for now in range(self.scenario.duration_s):
            for i, controller in enumerate(controllers):
                for road, vehicle in controller.step(now).items():
                    following = self._next_junction(i, road)
                    if vehicle.emergency or following is None:
                        continue
                    # If the next junction is quieter, some vehicles turn off before it.
                    volume = controller.junction.roads[road].volume
                    next_volume = controllers[following].junction.roads[road].volume
                    if turning[i][road].random() * volume < next_volume:
                        arrive = now + self._travel_time(following, road)
                        controllers[following].approaches[road].add(Vehicle(now, arrive))

        results = [self._summarise(controller) for controller in controllers]
        vehicles = [v for j in results for r in j.roads.values() for v in r.vehicles]
        return SimulationResult(
            mode=self.mode,
            rating=sum(j.score for j in results) / len(results),
            average_delay_s=self._average_delay(vehicles),
            served=sum(j.served for j in results),
            junctions=results,
        )

    def _random(self, index, road, purpose):
        # Separate random streams keep the traffic identical in both modes.
        return random.Random(f"{self.scenario.seed}-{index}-{road}-{purpose}")

    def _next_junction(self, index, road):
        """Where main road traffic goes next: eastwards from the west, or the reverse."""
        following = {"west": index + 1, "east": index - 1}.get(road, -1)
        return following if 0 <= following < len(self.scenario.junctions) else None

    def _previous_junction(self, index, road):
        previous = {"west": index - 1, "east": index + 1}.get(road, -1)
        return previous if 0 <= previous < len(self.scenario.junctions) else None

    def _travel_time(self, index, road):
        """Seconds to reach a junction's stop line along one of its roads."""
        junctions = self.scenario.junctions
        # Traffic from the east uses the stretch that belongs to the next junction.
        if road == "east" and index + 1 < len(junctions):
            return junctions[index + 1].travel_time_s
        return junctions[index].travel_time_s

    def _build_controllers(self):
        scenario = self.scenario
        junctions = scenario.junctions
        adaptive = self.mode == ADAPTIVE

        # Green wave: along the busier main road direction, each junction's cycle starts
        # as traffic from the last one gets there. Fixed timers all start together.
        first_road = "west"
        offsets = [0] * len(junctions)
        if adaptive:
            eastbound = sum(junction.west.volume for junction in junctions)
            westbound = sum(junction.east.volume for junction in junctions)
            order = list(range(len(junctions)))
            if westbound > eastbound:
                first_road = "east"
                order.reverse()
            for previous, i in zip(order, order[1:]):
                travel = self._travel_time(i, first_road)
                offsets[i] = (offsets[previous] + travel) % scenario.cycle_s

        controllers = []
        for i, junction in enumerate(junctions):
            controller = _Controller(junction, scenario.cycle_s, adaptive, offsets[i], first_road)
            for road in ROADS:
                self._add_traffic(controller, i, road)
            controller.emergencies.sort(key=lambda item: item[0])
            controllers.append(controller)
        return controllers

    def _add_traffic(self, controller, index, road):
        """Schedule the vehicles that do not come from a neighbouring junction."""
        end = self.scenario.duration_s
        details = controller.junction.roads[road]
        approach = controller.approaches[road]
        travel = self._travel_time(index, road)
        rng = self._random(index, road, "arrivals")

        # The road already carries traffic at the start. Once vehicles arrive from the
        # previous junction, only the extra volume joins from elsewhere.
        previous = self._previous_junction(index, road)
        if previous is None:
            times = _arrival_times(rng, details.volume, 0, end)
        else:
            previous_volume = self.scenario.junctions[previous].roads[road].volume
            extra_volume = max(0, details.volume - previous_volume)
            loaded_until = min(travel, end)
            times = _arrival_times(rng, details.volume, 0, loaded_until)
            times += _arrival_times(rng, extra_volume, loaded_until, end)
        for time in times:
            approach.add(Vehicle(time - travel, time))

        if details.emergency:
            time = self._random(index, road, "emergency").randrange(end // 4, end * 3 // 4)
            vehicle = Vehicle(time - travel, time, emergency=True)
            approach.add(vehicle)
            controller.emergencies.append((time, road, vehicle))

    def _average_delay(self, vehicles):
        """Mean wait, counting vehicles still queueing when the run ends."""
        if not vehicles:
            return 0.0
        end = self.scenario.duration_s
        waits = ((end if v.depart is None else v.depart) - v.arrive for v in vehicles)
        return sum(waits) / len(vehicles)

    def _summarise(self, controller):
        junction = controller.junction
        phases = "".join(controller.phases)
        cycles = self.scenario.duration_s / self.scenario.cycle_s

        roads = {}
        alerts = []
        for name, approach in controller.approaches.items():
            emergency_delay = None
            if approach.blocked:
                alerts.append(
                    f"Accident: {name} road blocked, {len(approach.queue)} vehicles stuck"
                )
            for vehicle in (v for _, road, v in controller.emergencies if road == name):
                if vehicle.depart is None:
                    alerts.append(f"Emergency vehicle from the {name} did not get through")
                else:
                    emergency_delay = vehicle.depart - vehicle.arrive
                    alerts.append(
                        f"Emergency vehicle from the {name} got through"
                        f" after waiting {emergency_delay} s"
                    )
            roads[name] = RoadResult(
                average_delay_s=self._average_delay(approach.arrived),
                arrived=len(approach.arrived),
                served=len(approach.arrived) - len(approach.queue),
                max_queue=approach.max_queue,
                green_s=phases.count(name[0].upper()) / cycles,
                emergency_delay_s=emergency_delay,
                vehicles=approach.arrived,
            )

        delay = self._average_delay([v for road in roads.values() for v in road.vehicles])
        blocked = any(road.accident for road in junction.roads.values())
        score = BLOCKED_SCORE if blocked else score_delay(delay)
        ratio = demand_ratio(junction, self.scenario.cycle_s)
        if ratio > 1:
            alerts.append(f"Over capacity: demand is {ratio:.0%} of what the junction can serve")
        if not blocked and score < LOW_SCORE:
            alerts.append(f"Long delays: {delay:.0f} s per vehicle on average")

        return JunctionResult(
            score=score,
            average_delay_s=delay,
            arrived=sum(road.arrived for road in roads.values()),
            served=sum(road.served for road in roads.values()),
            demand_ratio=ratio,
            alerts=alerts,
            roads=roads,
            phases=phases,
        )


def _arrival_times(rng, volume, start, end):
    """Random (Poisson) arrivals at `volume` vehicles per hour, in whole seconds."""
    times = []
    if volume > 0:
        time = start + rng.expovariate(volume / 3600)
        while time < end:
            times.append(int(time))
            time += rng.expovariate(volume / 3600)
    return times


def compare(scenario):
    """Run the same traffic through fixed and adaptive signals."""
    return {mode: TrafficSimulation(scenario, mode).simulate() for mode in MODES}
