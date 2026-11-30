#!/usr/bin/env python3
"""Disposable Render probe: a synthetic CMD, not Hermes or a backup service."""
import http.server
import os
import signal
import threading
from pathlib import Path

import diagnostics

marker = Path('/opt/data/synthetic-restore-complete')
if not marker.is_file():
    print('CMD_BEFORE_RESTORE: ERROR', flush=True)
    raise SystemExit(42)
instance = marker.read_text()
print(f'CMD_INSTANCE {instance} pid={os.getpid()}', flush=True)
print('CMD_AFTER_RESTORE: simulated restore completed before CMD', flush=True)


def on_stop(signum, _frame):
    print(f'CMD_SIGNAL {instance} signal={signum}', flush=True)
    raise SystemExit(0)


signal.signal(signal.SIGTERM, on_stop)
signal.signal(signal.SIGINT, on_stop)


def heartbeat():
    stop = threading.Event()
    diagnostics.report(instance)
    while not stop.wait(5):
        print(f'CMD_ALIVE {instance}', flush=True)
        diagnostics.report(instance)


threading.Thread(target=heartbeat, daemon=True).start()


class Handler(http.server.BaseHTTPRequestHandler):
    def respond(self, *, head=False):
        body = b'SYNTHETIC S6 TEST ONLY. No actual backup was tested.\n'
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_GET(self):
        self.respond()

    def do_HEAD(self):
        self.respond(head=True)


port = int(os.environ.get('HERMES_WEBUI_PORT', '10000'))
http.server.ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
