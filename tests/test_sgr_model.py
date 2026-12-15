"""Exercise live-mode code with local doubles only. No credential or service needed."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
try:
    import model_lab as runner
    import sgr_lab as lab
    import sgr_control
finally:
    sys.path.pop(0)


class ModelTests(unittest.TestCase):
    def test_explicit_opt_in_and_budget_before_network(self):
        with tempfile.TemporaryDirectory() as root, patch.object(runner, 'post') as post:
            path = Path(root) / 'scores.json'
            for mode in ['ollama', 'openai']:
                with self.assertRaises(ValueError):
                    runner.run(mode, 'small', 'retry', path, max_calls=40, confirm=False)
            with self.assertRaises(ValueError):
                runner.run('openai', 'small', 'retry', path, max_calls=41, confirm=True)
            with self.assertRaises(ValueError):
                runner.run('ollama', 'small:cloud', 'retry', path, max_calls=40, confirm=True)
            with patch.dict('os.environ', {}, clear=True), self.assertRaises(ValueError):
                runner.run('openai', 'small', 'retry', path, max_calls=40, confirm=True)
            post.assert_not_called()
            self.assertFalse(path.exists())

    def test_local_never_forwards_cloud_credential(self):
        seen = []

        def fake(provider, endpoint, payload, key):
            self.assertEqual(provider, 'ollama')
            self.assertIsNone(key)
            if endpoint == '/api/show':
                return {'details': {'family': 'test'}}
            self.assertEqual(endpoint, '/api/chat')
            self.assertFalse(payload['stream'])
            seen.append(payload)
            a, b = payload['messages']
            req = lab.Request(a['content'], b['content'], 'Schema: ' in b['content'])
            text = sgr_control.reply(req)
            return dict(done=True, done_reason='stop', model='small:1',
                        message=dict(role='assistant', content=text))

        with tempfile.TemporaryDirectory() as root, patch.object(runner, 'post', fake), \
                patch.dict('os.environ', {'OPENAI_API_KEY': 'synthetic-only'}):
            out = Path(root) / 'scores.json'
            result = runner.run('ollama', 'small:1', 'retry', out, max_calls=40, confirm=True)
            self.assertEqual(result['model_calls'], len(seen))
            self.assertEqual(len(seen), 40)
            self.assertFalse(result['auto_apply'])
            self.assertNotIn('synthetic-only', out.read_text())
            self.assertNotIn('messages', out.read_text())
            with self.assertRaises(FileExistsError):
                runner.run('ollama', 'small:1', 'retry', out, max_calls=40, confirm=True)

    def test_stops_on_remote_ollama_or_model_switch(self):
        with tempfile.TemporaryDirectory() as root, patch.object(runner, 'post') as post:
            path = Path(root) / 'scores.json'
            post.return_value = {'remote_host': 'example.invalid'}
            with self.assertRaises(RuntimeError):
                runner.run('ollama', 'small', 'retry', path, max_calls=40, confirm=True)
            self.assertEqual(post.call_count, 1)
            with patch.dict('os.environ', {'OPENAI_API_KEY': 'synthetic-only'}):
                answer = dict(choices=[dict(finish_reason='stop', message=dict(role='assistant', content='unknown -'))])
                post.side_effect = [dict(answer, model='snapshot-A'), dict(answer, model='snapshot-B')]
                with self.assertRaises(RuntimeError):
                    runner.run('openai', 'alias', 'retry', path, max_calls=40, confirm=True)
                self.assertEqual(post.call_count, 3)
            self.assertFalse(path.exists())

    def test_truncation_or_budget_stop_never_yields_report(self):
        with tempfile.TemporaryDirectory() as root, patch.object(runner, 'post') as post:
            out = Path(root) / 'incomplete.json'
            for reason in ('length', 'stop'):
                post.reset_mock()
                msg = dict(role='assistant', content='unknown -')
                post.side_effect = [{}, dict(model='tiny', done=True, done_reason=reason, message=msg)]
                with self.assertRaises(RuntimeError):
                    runner.run('ollama', 'tiny', 'retry', out, max_calls=1, confirm=True)
                self.assertEqual(post.call_count, 2)
                self.assertFalse(out.exists())

    def test_http_failure_does_not_log_body_or_retry(self):
        with patch.object(runner.http.client, 'HTTPSConnection') as conn:
            response = conn.return_value.getresponse.return_value
            response.__enter__.return_value = response
            response.status = 429
            with self.assertRaisesRegex(RuntimeError, '429'):
                runner.post('openai', '/v1/chat/completions', {}, 'synthetic-only')
            self.assertEqual(conn.return_value.request.call_count, 1)
            response.read.assert_not_called()
            conn.return_value.close.assert_called_once()

    def test_cloud_request_is_bounded_and_includes_only_synthetic_turn(self):
        calls = []

        def fake(provider, endpoint, payload, key):
            self.assertEqual((provider, endpoint, key), ('openai', '/v1/chat/completions', 'synthetic-only'))
            self.assertEqual(set(payload), {'model','messages','stream','temperature','max_completion_tokens','store'})
            self.assertFalse(payload['store'])
            self.assertEqual(payload['max_completion_tokens'], 256)
            a, b = payload['messages']
            req = lab.Request(a['content'], b['content'], 'Schema: ' in b['content'])
            calls.append(req)
            choice = dict(finish_reason='stop', message=dict(role='assistant', content=sgr_control.reply(req, fixed=True)))
            return dict(model='snapshot-A', choices=[choice])

        with tempfile.TemporaryDirectory() as root, patch.object(runner, 'post', fake), \
                patch.dict('os.environ', {'OPENAI_API_KEY': 'synthetic-only'}):
            out = Path(root) / 'scores.json'
            result = runner.run('openai', 'alias', 'release', out, max_calls=40, confirm=True)
            self.assertEqual((len(calls),result['gate']), (20,'no_training_error'))
            self.assertEqual(result['reported_model'], 'snapshot-A')
            self.assertNotIn('synthetic-only', out.read_text())
            self.assertNotIn('messages', out.read_text())

    def test_strict_chat_completion(self):
        choice = {'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'unknown -'}}
        good = {'model': 'snapshot', 'choices': [choice]}
        self.assertEqual(runner.unpack('openai', good), ('snapshot', 'unknown -'))
        for bad in (dict(good, choices=[]), dict(good, choices=[dict(choice, finish_reason='length')]),
                    dict(good, choices=[dict(choice, message=dict(choice['message'], tool_calls=[{}]))])):
            with self.assertRaises(RuntimeError):
                runner.unpack('openai', bad)
