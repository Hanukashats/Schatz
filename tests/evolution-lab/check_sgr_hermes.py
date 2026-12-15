"""Opt-in Hermes integration check. Uses a temporary socket, never the LAB gateway."""
import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socketserver
import sys
import tempfile
import threading
from time import monotonic
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'lab'))
import sgr_adapter as adapter
import sgr_control as control
import sgr_lab as lab


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        size = int(self.headers.get('Content-Length', 0))
        if (self.path != '/v1/chat/completions' or 'Authorization' in self.headers or
                not 0 < size <= adapter.LIMIT):
            self.send_error(400)
            return
        req = self.server.expected[self.server.calls]
        expected = dict(model='lab-model', temperature=0, max_tokens=128, stream=False,
                        reasoning_effort='none', messages=[dict(role='system', content=req.system),
                                                          dict(role='user', content=req.prompt)])
        if json.loads(self.rfile.read(size), object_pairs_hook=lab.unique) != expected:
            self.send_error(400)
            return
        self.server.calls += 1
        choice = dict(message=dict(role='assistant', content=control.reply(req)), finish_reason='stop')
        raw = json.dumps(dict(model=expected['model'], choices=[choice])).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def socket_check(src, venv, stop, path):
    expected = []
    def record(req):
        expected.append(req)
        return control.reply(req)
    lab.cycle(record)
    started = monotonic()
    with socketserver.UnixStreamServer(str(path), Fixture) as server, patch.object(adapter, 'SOCKET', path):
        server.calls, server.expected = 0, expected
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Exercise the actual HTTP client without using the model-reporting CLI mode.
            with adapter.hermes(src, venv, True, stop.exists) as ask:
                report = lab.cycle(ask, cancelled=stop.exists)
        finally:
            server.shutdown()
            thread.join()
    report.update(adapter='hermes-socket-fixture', evidence='fixture_only', model=None, model_calls=0,
                  hermes_sha=adapter.PIN, hermes_turns=len(report['rows']), socket_requests=server.calls,
                  seconds=round(monotonic()-started, 3))
    report['control_matches'] = control.verify(report)
    if report['control_matches'] != server.calls:
        raise ValueError('socket turn count mismatch')
    return report


def stop_check(src, venv, out, stop):
    original = control.reply
    calls = 0
    def interrupt(req):
        nonlocal calls
        calls += 1
        if calls == 2:
            stop.touch(exist_ok=False)
        return original(req)
    with patch.object(control, 'reply', interrupt):
        try:
            adapter.run('hermes-control', out, stop, src, venv)
        except InterruptedError:
            if calls == 2 and not out.exists():
                return calls
            raise
    raise RuntimeError('STOP did not abort the running worker')


def check(src, venv, out):
    out.mkdir(mode=0o700)  # fresh evidence only
    stop = out/'STOP'
    with tempfile.TemporaryDirectory() as tmp, patch.object(tempfile, 'tempdir', tmp):
        direct = adapter.run('control', out/'control.json', stop)
        hermes = adapter.run('hermes-control', out/'hermes-control.json', stop, src, venv)
        wire = socket_check(src, venv, stop, Path(tmp)/'sgr-model.sock')
        if not direct['rows'] == hermes['rows'] == wire['rows']:
            raise ValueError('different grades')
        with (out/'socket-fixture.json').open('x') as file:
            json.dump(wire, file, sort_keys=True)
        if stop.exists():
            raise InterruptedError('cancelled')
        stopped = stop_check(src, venv, out/'aborted.json', Path(tmp)/'TEST-STOP')
        if any(Path(tmp).glob('hermes-sgr-*')) or stop.exists():
            raise RuntimeError('profile remained or cancelled')
    result = dict(evidence='fixture_only', model_calls=0, hermes_sha=adapter.PIN,
                  exam_sha256=hermes['exam_sha256'], matches_per_path=len(direct['rows']),
                  hermes_seconds=hermes['seconds'], socket_seconds=wire['seconds'],
                  socket_requests=wire['socket_requests'], stopped_after_requests=stopped,
                  aborted_report=False, remaining_profiles=0, auto_apply=False)
    with (out/'check.json').open('x') as file:
        json.dump(result, file, sort_keys=True, indent=2)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('src', 'venv', 'out'):
        parser.add_argument('--' + arg, required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.src, args.venv, args.out), sort_keys=True))
