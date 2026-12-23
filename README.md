# Flow

Flow simulates four-way junctions along a road. Each junction has four signals, one for each side, and only one is green at a time. It compares two ways of running them:

- **Fixed timers** split green time equally, whatever the traffic.
- **Adaptive signals** share green time by demand, correct themselves each cycle, and give way to emergency vehicles.

Both see exactly the same vehicles, so any difference comes from the signals.

## Run it

You need Python 3.9 or newer. There is nothing to install.

**In a browser**, with an animated road you can edit:

```sh
python server.py
```

Then open <http://127.0.0.1:8000>.

**In a terminal**, answering questions or using a saved scenario:

```sh
python flow.py
python flow.py examples/corridor.json
python flow.py examples/corridor.json --seed 7 --cycle 120 --json
```

**Tests:**

```sh
python -m unittest
```

## Inputs

[`examples/corridor.json`](examples/corridor.json) is a complete scenario. Each junction has:

| Field | Unit | Meaning |
| --- | --- | --- |
| `distance_m` | metres | Distance from the previous junction to the west, or from the start of the road |
| `speed_kmh` | km/h | Driving speed on that stretch |
| `west`, `north`, `east`, `south` | | Traffic coming from that side. Leave one out if it has no traffic |

Each of the four roads has:

| Field | Unit | Meaning |
| --- | --- | --- |
| `volume` | vehicles per hour | Traffic arriving at the signal, 0 to 10,000 |
| `accident` | true/false | Blocks that road for the whole run (default false) |
| `emergency` | true/false | Sends one emergency vehicle along that road (default false) |

The scenario can also set `duration_s` (default 900), `cycle_s` (default 90, at least 48) and `seed` (default 1, which changes when vehicles arrive). Junctions are numbered from 1, starting in the west.

## How it works

The simulation moves forward one second at a time.

- Vehicles arrive at random around the given volume and queue at the stop line. While the light is green, one leaves every 2 seconds.
- The green light goes round in order: west, north, east, south. Because only one side moves at a time, its vehicles never conflict with another side.
- Every light change includes 4 seconds of amber and all-red. A green lasts at least 8 seconds, unless an emergency vehicle needs another road.
- The main road runs west to east, in both directions. Its vehicles reach the next junction after `distance_m / speed_kmh`. If the next junction has more traffic, extra vehicles join. If it has less, some turn off.

The adaptive signals add three things:

1. **Demand-based green time.** Each cycle's green is shared between the four signals using the expected volumes, the vehicles counted in recent cycles and any queue the last green failed to clear. A road that is empty or blocked by an accident is skipped.
2. **A green wave.** Along the busier main road direction, each junction's cycle starts later than the one before by the travel time between them.
3. **Emergency priority.** The signals start changing 20 seconds before the vehicle reaches the stop line, and its road stays green until it is through.

### Scores

A junction's score comes from the average delay per vehicle on all four roads. It is 10 at 10 seconds or less and falls evenly to 1 at 80 seconds or more. A junction with an accident scores 0. The overall rating is the average across junctions.

Vehicles still queueing at the end count towards the delay, so an overloaded junction scores worse in a longer run.

### Limits

This is a teaching model, not a tool for timing real signals.

- Each road has one lane in each direction. Turning vehicles are not drawn or timed separately.
- Only main road traffic drives on to the next junction. Cross street traffic leaves the map.
- Queues do not block the previous junction, however long they get.
- Adaptive signals are not always better. When a single junction has equal traffic on all four roads, equal timers are already right and adapting gains little or nothing. When a junction is overloaded, no timing can clear the queue.
- Adaptive signals favour busy roads, so quiet side roads can wait longer than they would with fixed timers.

## Built and planned

The [slides](slidesgo_intelligent_traffic_management_revolutionizing_flow_with.pptx) and [system diagram](System.jpg) describe the full idea. This is what exists today:

| Feature | Status |
| --- | --- |
| Traffic simulation (`TrafficSimulation`) | Built |
| Signal timing that responds to counted traffic (`SignalOptimizer`) | Built, using simulated counts |
| Emergency vehicle priority | Built |
| Accident handling | Built |
| Cameras, sensors, GPS or satellite data | Planned |
| Machine learning predictions | Planned; timing uses a formula today |

## Files

| Path | Purpose |
| --- | --- |
| `simulation.py` | The traffic model and signal logic |
| `flow.py` | Command line |
| `server.py`, `web/index.html` | Browser view |
| `tests/` | Tests |

## Licence

[MIT](LICENSE)
