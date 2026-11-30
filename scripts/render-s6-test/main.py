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
    def do_GET(self):
        body = b'SYNTHETIC S6 TEST ONLY. No actual backup was tested.\n'
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


port = int(os.environ.get('HERMES_WEBUI_PORT', '10000'))
http.server.ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
