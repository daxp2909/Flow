import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import flow

EXAMPLE = str(Path(__file__).resolve().parent.parent / "examples" / "corridor.json")


def run_cli(*args, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with mock.patch("sys.stdin", io.StringIO(stdin)):
            code = flow.main(list(args))
    return code, out.getvalue(), err.getvalue()


class InteractiveTests(unittest.TestCase):
    def test_full_run_with_decimals(self):
        code, out, _ = run_cli(stdin="2\n100 200.5\n13.5 40\n300 300\n200 200\n\n90 90\n1s\n2N 1w\n")
        self.assertEqual(code, 0)
        self.assertIn("Adaptive signals", out)
        self.assertEqual(out.count("Accident: north road blocked"), 2)
        self.assertEqual(out.count("Accident: west road blocked"), 2)
        self.assertEqual(out.count("Emergency vehicle from the south"), 2)

    def test_retries_only_the_failed_question(self):
        code, out, _ = run_cli(stdin="1\n-100\nabc\n1 2\n100\n0\n40\n300\n\n\n\n\n\n")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("How many junctions?"), 1)
        self.assertEqual(out.count("Input error"), 4)

    def test_rejects_bad_places(self):
        for place in ("-1N", "0N", "2N", "1", "N", "1X"):
            code, out, _ = run_cli(stdin=f"1\n100\n40\n300\n\n\n\n\n{place}\n1N\n")
            self.assertEqual(code, 0)
            self.assertIn(f"{place!r} is not valid", out)

    def test_stops_when_input_ends(self):
        for stdin in ("", "2\n", "1\n100\n40\n300\n\n"):
            code, _, err = run_cli(stdin=stdin)
            self.assertEqual(code, 1)
            self.assertIn("input ended", err)


class ScenarioFileTests(unittest.TestCase):
    def test_json_output(self):
        code, out, _ = run_cli(EXAMPLE, "--json", "--seed", "3", "--duration", "300")
        self.assertEqual(code, 0)
        self.assertEqual(set(json.loads(out)), {"fixed", "adaptive"})

    def test_reports_bad_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"
            for text in ("{", "[]", '{"junctions": []}'):
                path.write_text(text, encoding="utf-8")
                code, _, err = run_cli(str(path))
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("Error: "))
            self.assertEqual(run_cli(str(Path(folder) / "missing.json"))[0], 2)

    def test_reports_bad_options(self):
        self.assertEqual(run_cli(EXAMPLE, "--cycle", "5")[0], 2)
        self.assertEqual(run_cli("--json")[0], 2)


if __name__ == "__main__":
    unittest.main()
