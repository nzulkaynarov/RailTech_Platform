#!/usr/bin/env python3
"""Test-only reverse proxy for offsite-chunks-test.sh (OFFSITE-SLOW-LINK).

Forwards every request to the real WebDAV server at once, but holds the response to a PUT for DELAY seconds: the body is accepted
and stored, the answer comes late (the way a slow cloud drive behaves). Usage: offsite-slow-proxy.py <listen-port> <backend-port> <delay-s>
[<cut-over-bytes> [<cuts>]]. With <cut-over-bytes> (OFFSITE-ADAPTIVE-CHUNK) the mode changes: a PUT whose body is larger is read, held for <delay-s>
and dropped without an answer and without storing anything (the Disk cutting a long PUT: "Put ...: EOF"); smaller PUTs pass at once. <cuts> limits how many PUTs are dropped (default: all); later ones pass.
"""
import http.client
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN, BACKEND, DELAY = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
CUT_OVER = int(sys.argv[4]) if len(sys.argv) > 4 else None
CUTS_LEFT = int(sys.argv[5]) if len(sys.argv) > 5 else None
DROP_DELETE = os.environ.get("PROXY_DROP_DELETE") == "1"  # DELETE gets no answer and reaches no backend (a failed cleanup)
LIST_FAIL_AFTER_DELETE = os.environ.get("PROXY_LIST_FAIL_AFTER_DELETE") == "1"  # directory listings answer 500 once a DELETE has been seen
SEEN_DELETE = [False]
_lock = threading.Lock()


def take_cut():
    global CUTS_LEFT
    with _lock:
        if CUTS_LEFT is None:
            return True
        if CUTS_LEFT > 0:
            CUTS_LEFT -= 1
            return True
        return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def handle_any(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if self.command == "DELETE":
            SEEN_DELETE[0] = True
        if LIST_FAIL_AFTER_DELETE and self.command == "PROPFIND" and SEEN_DELETE[0]:
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if DROP_DELETE and self.command == "DELETE":
            self.close_connection = True
            self.connection.close()
            return
        if CUT_OVER is not None and self.command == "PUT" and length > CUT_OVER and take_cut():
            time.sleep(DELAY)
            self.close_connection = True
            self.connection.close()
            return
        conn = http.client.HTTPConnection("127.0.0.1", BACKEND, timeout=120)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        conn.request(self.command, self.path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        if self.command == "PUT" and CUT_OVER is None:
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
