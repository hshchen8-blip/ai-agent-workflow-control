"""Serve the showcase page on loopback, using only the standard library."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from textwrap import dedent
from threading import Thread
from urllib.parse import urlsplit
import webbrowser


HERE = Path(__file__).resolve().parent
RUNNER = HERE.parent / "skills/produce-episode/scripts/run_episode.py"


def gate_code():
    """Return the loop that lapses approvals, straight from the runner."""
    lines = RUNNER.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if "for gate, g in" in line)
    end = next(i for i in range(start, len(lines)) if lines[i].strip() == "return notes")
    return dedent("\n".join(lines[start:end])).encode()


class Handler(BaseHTTPRequestHandler):
    static = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/app.js": ("app.js", "text/javascript; charset=utf-8"),
        "/styles.css": ("styles.css", "text/css; charset=utf-8"),
        "/assets/cover.jpg": ("assets/cover.jpg", "image/jpeg"),
        "/api/episode": ("data/episode.json", "application/json; charset=utf-8"),
    }

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        if path == "/api/gate-code":
            body, content_type = gate_code(), "text/plain; charset=utf-8"
        elif path in self.static:
            name, content_type = self.static[path]
            body = (HERE / name).read_bytes()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; "
                         "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(body)


def make_server(port):
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=14766)
    parser.add_argument("--open", action="store_true", help="Open the page in the default browser.")
    args = parser.parse_args()
    with make_server(args.port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if args.open:
            Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
