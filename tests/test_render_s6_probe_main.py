import runpy
from pathlib import Path

import pytest

MAIN = Path(__file__).resolve().parents[1] / 'scripts/render-s6-test/main.py'


def test_probe_reports_same_instance_and_shutdown_signal(monkeypatch, capsys):
    handlers = {}
    monkeypatch.syspath_prepend(str(MAIN.parent))
    monkeypatch.setattr(Path, 'is_file', lambda _self: True)
    monkeypatch.setattr(Path, 'read_text', lambda _self: 'synthetic-instance')
    monkeypatch.setattr('signal.signal', lambda signum, fn: handlers.update({signum: fn}))

    class FakeThread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            pass

    class FakeServer:
        def __init__(self, address, _handler):
            assert address == ('0.0.0.0', 10000)

        def serve_forever(self):
            pass

    monkeypatch.setattr('threading.Thread', FakeThread)
    monkeypatch.setattr('http.server.ThreadingHTTPServer', FakeServer)
    monkeypatch.delenv('HERMES_WEBUI_PORT', raising=False)
    runpy.run_path(str(MAIN), run_name='__main__')
    with pytest.raises(SystemExit) as exc:
        handlers[15](15, None)
    assert exc.value.code == 0
    output = capsys.readouterr().out
    assert 'CMD_INSTANCE synthetic-instance' in output
    assert 'CMD_AFTER_RESTORE' in output
    assert 'CMD_SIGNAL synthetic-instance signal=15' in output
