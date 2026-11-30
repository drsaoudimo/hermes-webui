import importlib.util
import subprocess
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / 'scripts/render-s6-test/diagnostics.py'
spec = importlib.util.spec_from_file_location('probe_diagnostics', PATH)
diag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diag)


def test_proc_status_only_includes_allowlisted_fields(monkeypatch):
    monkeypatch.setattr(Path, 'read_text', lambda _self: 'Name:\tpython\nUid:\t123\nSecret:\tprivate\nCapEff:\t00\n')
    result = diag.proc_status(42)
    assert 'Name: python' in result and 'Uid: 123' in result and 'CapEff: 00' in result
    assert 'private' not in result


def test_service_status_is_bounded_and_ignores_stderr(monkeypatch):
    def run(args, **kwargs):
        assert args == ['/command/s6-svstat', '/run/s6-rc/servicedirs/render-test-web']
        assert kwargs['timeout'] == 2 and kwargs['capture_output'] is True
        return subprocess.CompletedProcess(args, 0, 'up (pid 17)\n', 'secret')

    monkeypatch.setattr(subprocess, 'run', run)
    assert diag.sv_status() == 'rc=0 status=up (pid 17)'


def test_missing_service_status_does_not_echo_exception(monkeypatch):
    def fail(*_args, **_kwargs):
        raise OSError('secret')

    monkeypatch.setattr(subprocess, 'run', fail)
    assert diag.sv_status() == 'unavailable=OSError'
