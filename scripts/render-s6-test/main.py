#!/usr/bin/env python3
"""Disposable Render probe: a synthetic CMD, not Hermes or a backup service."""
import http.server
import os
from pathlib import Path

if not Path('/opt/data/synthetic-restore-complete').is_file():
    print('CMD_BEFORE_RESTORE: ERROR', flush=True)
    raise SystemExit(42)
print('CMD_AFTER_RESTORE: simulated restore completed before CMD', flush=True)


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
