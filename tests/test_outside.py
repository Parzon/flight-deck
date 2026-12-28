import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from flight_deck.outside import fetch_text, run_command
from flight_deck.reading import SourceError


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 503)
        self.end_headers()
        self.wfile.write("ठीक".encode())

    def log_message(self, *_):
        pass


@pytest.fixture
def address():
    server = HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_a_program_gives_its_exit_code_and_both_outputs():
    result = run_command([sys.executable, "-c", "import sys; print('out'); sys.exit('err')"], 10)
    assert (result.code, result.out, result.err) == (1, "out\n", "err\n")


def test_arguments_never_reach_a_shell():
    result = run_command([sys.executable, "-c", "import sys; print(sys.argv[1])", "$(id); `id`"], 10)
    assert result.out == "$(id); `id`\n"


def test_a_slow_program_is_stopped():
    with pytest.raises(SourceError, match=r"timed out after 0\.2 s"):
        run_command([sys.executable, "-c", "import time; time.sleep(30)"], 0.2)


def test_an_absent_program_is_named():
    with pytest.raises(SourceError, match="no-such-program cannot be started"):
        run_command(["no-such-program"], 1)


def test_a_page_is_returned_as_text(address):
    assert fetch_text(f"{address}/health", 5) == "ठीक"


def test_http_errors_and_refusals_give_a_reason(address):
    with pytest.raises(SourceError, match="/slots answered 503"):
        fetch_text(f"{address}/slots", 5)
    with pytest.raises(SourceError, match="does not answer"):
        fetch_text("http://127.0.0.1:9/health", 1)
