"""Serves the browser view of the simulation, using only the standard library."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from flow import summary
from simulation import Scenario, compare

ROOT = Path(__file__).resolve().parent
PAGES = {
    "/": (ROOT / "web" / "index.html", "text/html; charset=utf-8"),
    "/api/example": (ROOT / "examples" / "corridor.json", "application/json"),
}

# Limits that keep one request from tying up the server
MAX_BODY_BYTES = 64 * 1024
MAX_JUNCTIONS = 4
MAX_DURATION_S = 1800


def simulate_for_browser(data):
    """Run a scenario and return the results with the detail needed to animate them."""
    scenario = Scenario.from_dict(data)
    if len(scenario.junctions) > MAX_JUNCTIONS:
        raise ValueError(f"The browser view supports up to {MAX_JUNCTIONS} junctions.")
    if scenario.duration_s > MAX_DURATION_S:
        raise ValueError(f"The browser view supports up to {MAX_DURATION_S} seconds.")

    results = compare(scenario)
    modes = summary(results)
    for mode, result in results.items():
        for output, junction in zip(modes[mode]["junctions"], result.junctions):
            output["phases"] = junction.phases
            for name, road in junction.roads.items():
                output["roads"][name]["vehicles"] = [
                    [v.enter, v.arrive, v.depart, int(v.emergency)] for v in road.vehicles
                ]
    return {"duration_s": scenario.duration_s, "modes": modes}


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def do_GET(self):
        page = PAGES.get(self.path.split("?")[0])
        if page is None:
            self._send_json(404, {"error": "Not found."})
            return
        path, content_type = page
        self._send(200, content_type, path.read_bytes())

    def do_POST(self):
        if self.path != "/api/simulate":
            self._send_json(404, {"error": "Not found."})
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY_BYTES:
            self.close_connection = True
            self._send_json(413, {"error": "The request is too large or has no length."})
            return
        try:
            data = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            self._send_json(400, {"error": "The request is not valid JSON."})
            return
        try:
            response = simulate_for_browser(data)
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        self._send_json(200, response)

    def _send_json(self, status, data):
        self._send(status, "application/json", json.dumps(data, separators=(",", ":")).encode())

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description="Open the traffic simulation in a browser.")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Open http://{args.host}:{server.server_port} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
