#!/usr/bin/env python3
"""Test-only reverse proxy for offsite-chunks-test.sh (OFFSITE-SLOW-LINK).

Forwards every request to the real WebDAV server at once, but holds the response to a PUT for DELAY seconds: the body is accepted
and stored, the answer comes late (the way a slow cloud drive behaves). Usage: offsite-slow-proxy.py <listen-port> <backend-port> <delay-s>
"""
import http.client
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN, BACKEND, DELAY = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        conn = http.client.HTTPConnection("127.0.0.1", BACKEND, timeout=120)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        conn.request(self.command, self.path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        if self.command == "PUT":
            time.sleep(DELAY)
        try:
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        except OSError:
            pass  # the client gave up before the late answer

    do_GET = do_PUT = do_PROPFIND = do_DELETE = do_MKCOL = do_HEAD = do_MOVE = do_COPY = do_OPTIONS = handle_any


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", LISTEN), Handler).serve_forever()
