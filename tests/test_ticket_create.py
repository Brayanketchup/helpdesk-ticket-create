"""Offline tests against the demo helpdesk. Run from the repo folder: python -m unittest discover tests"""
import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import demo_server  # noqa: E402
import ticket_create as tc  # noqa: E402

NOTE = "The export button returns an error for reports over 10,000 rows.\nSteps: open Reports, click Export."


class Dropping(demo_server.Helpdesk):
    """Takes the ticket, then hangs up without answering."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.connection.close()


class LosesFiles(demo_server.Helpdesk):
    def do_POST(self):
        super().do_POST()
        list(self.server.tickets.values())[-1]["attachments"].clear()


class Redirects(demo_server.Helpdesk):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(302)
        self.send_header("Location", "/tickets/lists")
        self.end_headers()


class Cli(unittest.TestCase):
    def start(self, handler=demo_server.Helpdesk):
        self.server = demo_server.make_server(handler=handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.config = self.dir / "config.json"
        self.config.write_text(json.dumps({"base_url": f"http://127.0.0.1:{self.server.server_port}",
                                           "user_id": "7", "user_name": "Sam Lee"}), encoding="utf-8")

    def run_cli(self, *extra, title="Export fails on large reports", note=NOTE, dept="IT"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tc.main(["--config", str(self.config), "--title", title, "--note", note, "--dept", dept, "--type", "1", *extra])
        return code, out.getvalue()

    def file(self, name, size=100):
        f = self.dir / name
        f.write_bytes(b"x" * size)
        return str(f)

    def test_preview_creates_nothing(self):
        self.start()
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("Preview only", out)
        self.assertEqual(self.server.tickets, {})

    def test_create_and_read_back(self):
        self.start()
        code, out = self.run_cli("--create", "--attach", self.file("a.png"), "--attach", self.file("informe año.pdf"))
        self.assertEqual(code, 0, out)
        ticket = self.server.tickets["SUP-1001"]
        self.assertEqual(ticket["body"], NOTE)
        self.assertEqual([f["name"] for f in ticket["attachments"]], ["a.png", "informe año.pdf"])
        self.assertNotIn("record_id", ticket)
        self.assertIn("2 of 2 files", out)

    def test_same_title_twice_needs_again(self):
        self.start()
        self.assertEqual(self.run_cli("--create")[0], 0)
        code, out = self.run_cli("--create")
        self.assertEqual(code, 2)
        self.assertIn("SUP-1001 was created with this title", out)
        self.assertEqual(self.run_cli("--create", "--again")[0], 0)
        self.assertEqual(len(self.server.tickets), 2)

    def test_problems_are_listed_together(self):
        self.start()
        code, out = self.run_cli("--create", "--attach", self.file("run.exe"), "--attach", self.file("big.png", 6 * 1024 * 1024),
                                 "--attach", "missing.png", title="Short", note="tiny", dept="XX")
        self.assertEqual(code, 2)
        for text in ("title is 5", "note is 4", "department 'XX'", "run.exe: type", "big.png: 6.0 MB", "attachment not found"):
            self.assertIn(text, out)
        self.assertEqual(self.server.tickets, {})

    def test_no_answer_after_sending_is_not_called_a_failure(self):
        self.start(Dropping)
        code, out = self.run_cli("--create")
        self.assertEqual(code, 4)
        self.assertIn("may exist", out)

    def test_lost_attachment_is_reported(self):
        self.start(LosesFiles)
        code, out = self.run_cli("--create", "--attach", self.file("a.png"))
        self.assertEqual(code, 3)
        self.assertIn("0 of 1 files", out)

    def test_redirected_create_is_a_failure(self):
        self.start(Redirects)
        code, out = self.run_cli("--create")
        self.assertEqual(code, 1)
        self.assertIn("HTTP 302", out)

    def test_unknown_setting_is_refused(self):
        self.start()
        self.config.write_text('{"base_ulr": "x"}', encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "unknown setting 'base_ulr'"):
            self.run_cli()


class Pieces(unittest.TestCase):
    def test_a_file_name_cannot_add_headers(self):
        body, _ = tc.multipart([], [("f", 'a"\r\nX-Evil: 1.png', b"d", "image/png")])
        self.assertIn(b'filename="a%22%0D%0AX-Evil: 1.png"', body)

    def test_same_text_ignores_line_endings_only(self):
        self.assertTrue(tc.same_text("a\r\nb\n", "a\nb"))
        self.assertFalse(tc.same_text("a b", "a\nb"))

    def test_old_tickets_do_not_block(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log"
            log.write_text("2026-01-01T10:00:00\tSUP-1\tA title here\t0 files\n", encoding="utf-8")
            self.assertEqual(tc.recent_same_title(log, "a TITLE here", datetime(2026, 1, 1, 20)), "SUP-1")
            self.assertIsNone(tc.recent_same_title(log, "A title here", datetime(2026, 1, 3)))


if __name__ == "__main__":
    unittest.main()
