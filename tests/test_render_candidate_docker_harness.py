import subprocess

import pytest

from scripts import test_render_candidate_docker as harness


def fake_commands(monkeypatch, code, logs):
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if args[1] == 'run':
            return subprocess.CompletedProcess(args, 0, 'container id\n')
        if args[1] == 'wait':
            return subprocess.CompletedProcess(args, 0, str(code) + '\n')
        if args[1] == 'logs':
            return subprocess.CompletedProcess(args, 0, logs)
        return subprocess.CompletedProcess(args, 0, '')

    monkeypatch.setattr(harness, 'command', command)
    return calls


@pytest.mark.parametrize(('mode', 'code', 'logs'), [
    ('fail-before', 1, 'FAKE_GUARD_START\n'),
    ('success', 0, 'FAKE_GUARD_START\nFAKE_GUARD_READY\nCMD_AFTER_RESTORE\n'),
    ('fail-after', 1, 'FAKE_GUARD_START\nFAKE_GUARD_READY\nCMD_AFTER_RESTORE\n'),
])
def test_harness_accepts_expected_result_and_cleans_up(monkeypatch, mode, code, logs):
    calls = fake_commands(monkeypatch, code, logs)
    harness.run_case('test-image', mode)
    run = calls[0]
    assert '--network' in run and run[run.index('--network') + 1] == 'none'
    assert any('synthetic-not-a-key' in value for value in run)
    assert calls[-1][1:4] == ['rm', '-f', '-v']


@pytest.mark.parametrize(('mode', 'code', 'logs'), [
    ('fail-before', 0, 'FAKE_GUARD_START\nCMD_AFTER_RESTORE'),
    ('success', 0, 'FAKE_GUARD_START\nCMD_BEFORE_RESTORE'),
    ('fail-after', 0, 'FAKE_GUARD_START\nFAKE_GUARD_READY\nCMD_AFTER_RESTORE'),
    ('success', 0, 'CMD_AFTER_RESTORE'),
])
def test_harness_rejects_incorrect_order_or_exit_and_cleans_up(monkeypatch, mode, code, logs):
    calls = fake_commands(monkeypatch, code, logs)
    with pytest.raises(RuntimeError):
        harness.run_case('test-image', mode)
    assert calls[-1][1:4] == ['rm', '-f', '-v']
