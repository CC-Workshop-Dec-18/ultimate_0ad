import io
import tempfile
import unittest
from pathlib import Path

from runner.sandbox import InProcessSandbox, read_msg, write_msg
from runner.worker import main as worker_main


class ProtocolTests(unittest.TestCase):
    def test_length_prefixed_roundtrip(self) -> None:
        buf = io.BytesIO()
        write_msg(buf, {"op": "act", "view": {"t": 1}})
        buf.seek(0)
        msg = read_msg(buf)
        self.assertEqual(msg["op"], "act")
        self.assertEqual(msg["view"]["t"], 1)

    def test_inprocess_timeout(self) -> None:
        def hang(view):
            import time

            time.sleep(1)
            return []

        box = InProcessSandbox(hang, sha="hang")
        result = box.act({"t": 0}, budget_ms=20)
        self.assertTrue(result.timed_out)
        self.assertTrue(result.failed)

    def test_inprocess_crash(self) -> None:
        def boom(view):
            raise RuntimeError("nope")

        box = InProcessSandbox(boom, sha="boom")
        result = box.act({"t": 0}, budget_ms=150)
        self.assertTrue(result.crashed)
        self.assertIn("RuntimeError", result.error or "")

    def test_subprocess_sandbox(self) -> None:
        from runner.config import TeamConfig
        from runner.sandbox import open_sandbox

        with tempfile.TemporaryDirectory() as tmp:
            general = Path(tmp) / "general.py"
            general.write_text("def act(view):\n    return []\n", encoding="utf-8")
            team = TeamConfig("x", "X", "rome", 1, faction_dir=str(general.parent))
            box = open_sandbox(team, sha="abc", prefer_subprocess=True)
            try:
                result = box.act({"units": [], "t": 0}, budget_ms=800)
                self.assertFalse(result.failed, result.error)
                self.assertEqual(result.orders, [])
                self.assertEqual(box.kind, "subprocess")
            finally:
                box.shutdown()

    def test_worker_act(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            general = Path(tmp) / "general.py"
            general.write_text(
                "def act(view):\n"
                "    ids = [u['id'] for u in view.get('units') or []]\n"
                "    if not ids:\n"
                "        return []\n"
                "    return [{'type': 'stop', 'entities': ids[:1]}]\n",
                encoding="utf-8",
            )
            stdin = io.BytesIO()
            write_msg(
                stdin,
                {
                    "op": "act",
                    "view": {"units": [{"id": 7}], "t": 0},
                },
            )
            write_msg(stdin, {"op": "shutdown"})
            stdin.seek(0)
            stdout = io.BytesIO()

            class _Std:
                buffer = stdin

            class _Out:
                buffer = stdout

            import runner.worker as worker

            old_in, old_out = worker.sys.stdin, worker.sys.stdout
            worker.sys.stdin, worker.sys.stdout = _Std(), _Out()  # type: ignore[assignment]
            try:
                rc = worker_main([str(general)])
            finally:
                worker.sys.stdin, worker.sys.stdout = old_in, old_out
            self.assertEqual(rc, 0)
            stdout.seek(0)
            reply = read_msg(stdout)
            self.assertEqual(reply["orders"][0]["type"], "stop")
            self.assertIsNone(reply["error"])


if __name__ == "__main__":
    unittest.main()
