"""Checks the showcase server without a browser."""
from http.client import HTTPConnection
import json
from threading import Thread

import pytest

import server as showcase


@pytest.fixture
def port():
    with showcase.make_server(0) as instance:
        Thread(target=instance.serve_forever, daemon=True).start()
        yield instance.server_port
        instance.shutdown()


def get(port, path, headers=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", path, headers=headers or {})
    response = connection.getresponse()
    return response.status, response.read()


def test_every_page_resource_is_served(port):
    for path in showcase.Handler.static:
        status, body = get(port, path)
        assert status == 200 and body, path
    assert json.loads(get(port, "/api/episode")[1])["gates"] == 11


def test_code_sample_comes_from_the_runner(port):
    status, body = get(port, "/api/gate-code")
    assert status == 200 and body.startswith(b"for gate, g in") and b"STALE" in body


def test_foreign_host_is_refused(port):
    assert get(port, "/", {"Host": "example.com"})[0] == 403


def test_other_files_are_not_served(port):
    for path in ("/server.py", "/data/episode.json", "/../README.md"):
        assert get(port, path)[0] == 404, path
