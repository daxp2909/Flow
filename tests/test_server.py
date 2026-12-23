import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

import server

JUNCTION = {"distance_m": 300, "speed_kmh": 40, "west": {"volume": 300}}


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        patcher = mock.patch.object(server.Handler, "log_message")
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.addClassCleanup(cls.server.server_close)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        return response.status, response.read()

    def simulate(self, scenario):
        status, body = self.request("POST", "/api/simulate", json.dumps(scenario))
        return status, json.loads(body)

    def test_serves_the_page(self):
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Flow", body)

    def test_example_can_be_simulated(self):
        status, body = self.request("GET", "/api/example")
        self.assertEqual(status, 200)
        status, data = self.simulate(json.loads(body))
        self.assertEqual(status, 200)
        junction = data["modes"]["adaptive"]["junctions"][0]
        self.assertEqual(len(junction["phases"]), data["duration_s"])
        self.assertEqual(set(junction["roads"]), {"west", "north", "east", "south"})
        for road in junction["roads"].values():
            self.assertEqual(len(road["vehicles"]), road["arrived"])

    def test_does_not_serve_other_files(self):
        for path in ("/server.py", "/../server.py", "/web/index.html"):
            self.assertEqual(self.request("GET", path)[0], 404)

    def test_rejects_bad_requests(self):
        self.assertEqual(self.request("POST", "/api/simulate", "{")[0], 400)
        self.assertEqual(self.request("POST", "/api/simulate", b"\xff\xfe\x00")[0], 400)
        self.assertEqual(self.request("POST", "/other", "{}")[0], 404)
        for scenario in (
            {"junctions": [{**JUNCTION, "speed_kmh": -5}]},
            {"junctions": [JUNCTION] * 5},
            {"junctions": [JUNCTION], "duration_s": 3600},
        ):
            status, data = self.simulate(scenario)
            self.assertEqual(status, 400)
            self.assertIn("error", data)

    def test_rejects_large_requests(self):
        headers = {"Content-Length": str(server.MAX_BODY_BYTES + 1)}
        self.assertEqual(self.request("POST", "/api/simulate", headers=headers)[0], 413)


if __name__ == "__main__":
    unittest.main()
