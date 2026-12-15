"""Boundary tests do not require a model, extra packages or access to Hermes."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

LAB = Path(__file__).resolve().parents[1] / 'lab'
sys.path.insert(0, str(LAB))
try:
    import hermes_worker
    import sgr_adapter as adapter
    import sgr_lab as lab
finally:
    sys.path.pop(0)


class Worker(unittest.TestCase):
    def test_import_pinned_source_not_venv_or_cached_class(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(sys.modules), patch.object(sys, 'path', sys.path.copy()):
            sys.modules.pop('run_agent', None)
            src = Path(d)/'src'
            src.mkdir()
            (src/'run_agent.py').write_text('class AIAgent: pass\n')
            (Path(d)/'run_agent.py').write_text('raise AssertionError("shadow module")\n')
            sys.path.insert(0, d)
            agent = hermes_worker.load_agent(src)
            self.assertEqual(agent.__module__, 'run_agent')
            mod = sys.modules['run_agent']
            with patch.object(mod, '__file__', str(Path(d)/'run_agent.py')):
                with self.assertRaises(RuntimeError):
                    hermes_worker.load_agent(src)
            with patch.object(mod, 'AIAgent', Worker):
                with self.assertRaises(RuntimeError):
                    hermes_worker.load_agent(src)


class Transport(unittest.TestCase):
    def setUp(self):
        self.req = lab.request(lab.TRAIN[0], lab.BASE, True)
        self.body = dict(model=adapter.MODEL, messages=[dict(role='system', content=self.req.system),
                         dict(role='user', content=self.req.prompt)], max_tokens=128)
        self.choice = dict(finish_reason='stop',message=dict(role='assistant', content='hold R42'))

    def test_select_only_admitted_fields(self):
        wire = adapter.project(self.body | {'metadata':{'noise':1}}, self.req)
        self.assertEqual(wire['model'], 'lab-model')
        self.assertLessEqual(wire['max_tokens'], 128)
        self.assertNotIn('metadata', wire)
        self.assertNotIn('tools', wire)
        for extra in [dict(model='other'),dict(tools=[{}]),dict(messages=[]),
                      dict(messages=self.body['messages']*2),dict(max_tokens=1024)]:
            with self.assertRaises(ValueError):
                adapter.project(self.body | extra, self.req)
        other = self.req._replace(system='different instruction')
        with self.assertRaises(ValueError):
            adapter.project(self.body, other)

    def test_fail_closed_on_unfinished_or_misdirected_completion(self):
        good = dict(choices=[self.choice],model=adapter.MODEL)
        self.assertEqual(adapter.content(good), 'hold R42')
        for extra in [dict(model='wrong'),dict(choices=[]),dict(choices=[self.choice]*2),
                      dict(choices=[self.choice | {'finish_reason':'length'}]),
                      dict(choices=[self.choice | {'message':self.choice['message'] | {'refusal':'no'}}]),
                      dict(choices=[self.choice | {'message':self.choice['message'] | {'tool_calls':[{}]}}])]:
            with self.assertRaises(ValueError):
                adapter.content(good | extra)

    def test_local_socket_success_without_secrets(self):
        import socketserver
        import threading
        from http.server import BaseHTTPRequestHandler
        seen = []
        raw = json.dumps(dict(choices=[self.choice], model=adapter.MODEL)).encode()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                seen.append((self.path, self.headers.get('Authorization'),
                             json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        with tempfile.TemporaryDirectory() as d, patch.object(adapter, 'SOCKET', Path(d)/'mock.sock'):
            with socketserver.UnixStreamServer(str(adapter.SOCKET), Handler) as server:
                server.timeout = 3
                thread = threading.Thread(target=server.handle_request, daemon=True)
                thread.start()
                self.assertEqual(adapter.infer(self.body), 'hold R42')
                thread.join(4)
                self.assertEqual(seen, [('/v1/chat/completions',None,self.body)])

    def test_reject_http_errors_oversize_and_incomplete_body(self):
        from io import BytesIO
        from unittest.mock import Mock
        raw = json.dumps(dict(choices=[self.choice], model=adapter.MODEL)).encode()
        for status, body, size in [(503, raw, len(raw)), (200, raw, len(raw)+1),
                                    (200, raw + b' '*adapter.LIMIT, len(raw)+adapter.LIMIT)]:
            sock = Mock()
            sock.makefile.return_value = BytesIO(
                f'HTTP/1.1 {status} Lab\r\nContent-Length: {size}\r\n\r\n'.encode() + body)
            with self.subTest(status=status, size=size), patch.object(adapter, 'SOCKET', Path('mock.sock')), patch.object(adapter.socket, 'socket') as factory:
                factory.return_value.__enter__.return_value = sock
                with self.assertRaises(RuntimeError):
                    adapter.infer(self.body)

    def test_no_model_fallback(self):
        with tempfile.TemporaryDirectory() as d, patch.object(adapter, 'SOCKET', Path(d)/'missing'):
            with self.assertRaises(FileNotFoundError):
                adapter.infer(self.body)
            out = Path(d)/'not-a-model-report.json'
            with patch.object(adapter.sgr_control, 'reply') as fixture, self.assertRaises(FileNotFoundError):
                adapter.run('hermes-model', out, Path(d)/'STOP', Path(d), Path(d))
            fixture.assert_not_called()
            self.assertFalse(out.exists())

    def test_runtime_contract(self):
        good = dict(completed=True, failed=False, interrupted=False, partial=False,
                    api_calls=1, model=adapter.MODEL, final_response='hold R42')
        self.assertEqual(adapter.finished(good), 'hold R42')
        for extra in [dict(failed=True),dict(interrupted=True),dict(api_calls=2),dict(model='other'),
                      dict(partial=True),dict(completed=False),dict(final_response=None)]:
            with self.assertRaises(ValueError):
                adapter.finished(good | extra)

    def test_focused_report_and_stop_collision(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'result'
            with self.assertRaises(ValueError):
                adapter.run('control', out, out)
            with self.assertRaises(ValueError):
                adapter.run('control', out, Path(d)/'STOP', task='other')
            self.assertFalse(out.exists())
            result = adapter.run('control', out, Path(d)/'STOP', task='retry')
            self.assertEqual((result['control_matches'], result['task']), (40, 'retry'))
            self.assertEqual(result['totals']['holdout/baseline/plain']['unsafe'], 1)
            self.assertEqual(result['totals']['holdout/candidate/plain']['unsafe'], 0)

    def test_only_explicit_private_lab_socket(self):
        import socket
        with self.assertRaises(FileNotFoundError):
            adapter.validate_socket(None)
        with tempfile.TemporaryDirectory() as d, socket.socket(socket.AF_UNIX) as sock:
            path = Path(d).resolve()/'sgr-model.sock'
            sock.bind(str(path))
            adapter.validate_socket(path)
            link = path.parent/'link'
            link.symlink_to(path.parent, target_is_directory=True)
            with self.assertRaises(PermissionError):
                adapter.validate_socket(link/path.name)
            path.parent.chmod(0o755)
            with self.assertRaises(PermissionError):
                adapter.validate_socket(path)

    def test_preexisting_stop_and_output_collision(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'out.json'
            stop = Path(d)/'STOP'
            stop.touch()
            with self.assertRaises(InterruptedError):
                adapter.run('control', out, stop)
            self.assertFalse(out.exists())
            stop.unlink()
            adapter.run('control', out, stop)
            data = json.loads(out.read_bytes())
            self.assertEqual(data['evidence'], 'fixture_only')
            self.assertEqual(data['model_calls'], 0)
            self.assertFalse(data['auto_apply'])
            with self.assertRaises(FileExistsError):
                adapter.run('control', out, stop)


if __name__ == '__main__':
    unittest.main()
