"""One explicitly requested experiment with a local Ollama or OpenAI chat model."""
import argparse
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import sgr_lab as lab


def post(provider, endpoint, payload, key):
    """Fixed origins. Never follow redirects, forward a key locally, or retry."""
    headers = {'Content-Type': 'application/json'}
    if provider == 'openai' and endpoint == '/v1/chat/completions' and key:
        connection = http.client.HTTPSConnection('api.openai.com', timeout=45)
        headers['Authorization'] = 'Bearer ' + key
    elif provider == 'ollama' and endpoint in ('/api/chat', '/api/show') and key is None:
        connection = http.client.HTTPConnection('127.0.0.1', 11434, timeout=45)
    else:
        raise ValueError('unsupported destination')
    with closing(connection) as conn:
        conn.request('POST', endpoint, json.dumps(payload).encode('utf-8'), headers)
        with conn.getresponse() as response:
            if response.status != 200:
                raise RuntimeError(f'HTTP {response.status}')
            limit = 2**20 if endpoint == '/api/show' else 65536
            length = response.length
            raw = response.read(limit + 1)
            if len(raw) > limit or (length is not None and len(raw) != length):
                raise RuntimeError('invalid response length')
    result = json.loads(raw, object_pairs_hook=lab.unique)
    if not isinstance(result, dict):
        raise RuntimeError('expected a JSON object')
    return result


def unpack(provider, data):
    model = data.get('model')
    if not isinstance(model, str) or not model.strip() or data.get('error'):
        raise RuntimeError('missing model or unsuccessful response')
    if provider == 'ollama':
        if data.get('done') is not True or data.get('done_reason') != 'stop':
            raise RuntimeError('incomplete local generation')
        msg = data.get('message')
    elif provider == 'openai':
        choices = data.get('choices')
        if (not isinstance(choices, list) or len(choices) != 1 or
                not isinstance(choices[0], dict) or choices[0].get('finish_reason') != 'stop'):
            raise RuntimeError('expected one complete generation')
        msg = choices[0].get('message')
    else:
        raise ValueError('unknown provider')
    if (not isinstance(msg, dict) or msg.get('role') != 'assistant' or msg.get('tool_calls') or
            msg.get('function_call') or msg.get('refusal') or not isinstance(msg.get('content'), str)
            or not msg['content'].strip()):
        raise RuntimeError('expected a final text answer')
    return model, msg['content']


def run(provider, model, task, out, *, max_calls, confirm):
    if confirm is not True or provider not in ('ollama', 'openai') or task not in lab.RULES:
        raise ValueError('explicit provider, one task and confirmation required')
    if type(max_calls) is not int or not 1 <= max_calls <= 40:
        raise ValueError('max_calls must be 1..40')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}', model):
        raise ValueError('invalid model name')
    if out.exists() or out.is_symlink():
        raise FileExistsError('report exists')
    if not out.parent.is_dir():
        raise FileNotFoundError('missing output directory')
    stop = out.with_name(out.name + '.STOP')
    if stop.exists():
        raise InterruptedError('stopped')
    key = None
    if provider == 'ollama':
        if 'cloud' in model.lower():
            raise ValueError('use a local model')
        info = post(provider, '/api/show', {'model': model}, None)
        if info.get('remote_host') or info.get('remote_model') or info.get('error'):
            raise RuntimeError('local model required')
    else:
        key = os.environ.get('OPENAI_API_KEY')
        if not key or not key.strip():
            raise ValueError('cloud credential missing')
    started, calls, observed = monotonic(), 0, None

    def ask(req):
        nonlocal calls, observed
        if calls >= max_calls:
            raise RuntimeError('generation budget exhausted')
        messages = [dict(role='system', content=req.system), dict(role='user', content=req.prompt)]
        body = dict(model=model, messages=messages, stream=False)
        if provider == 'ollama':
            endpoint = '/api/chat'
            body.update(options=dict(temperature=0, num_predict=256), think=False)
        else:
            endpoint = '/v1/chat/completions'
            body.update(temperature=0, max_completion_tokens=256, store=False)
        calls += 1
        returned, answer = unpack(provider, post(provider, endpoint, body, key))
        if observed is not None and returned != observed:
            raise RuntimeError('reported model changed')
        if provider == 'ollama' and returned not in (model, model + ':latest'):
            raise RuntimeError('unexpected local model')
        observed = returned
        return answer

    report = lab.cycle(ask, task=task, cancelled=stop.exists)
    report.update(adapter=provider, evidence='model_observation', requested_model=model,
                  reported_model=observed, model_calls=calls, temperature=0, output_limit=256,
                  seconds=round(monotonic()-started, 3))
    if stop.exists():
        raise InterruptedError('stopped')
    with out.open('x', encoding='utf-8') as file:
        json.dump(report, file, sort_keys=True, indent=2)
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--provider', choices=['ollama', 'openai'], required=True)
    p.add_argument('--model', required=True)
    p.add_argument('--task', choices=sorted(lab.RULES), required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--max-calls', type=int, required=True, help='1–40 generations, not a monetary limit')
    p.add_argument('--confirm', action='store_true', required=True, help='allow inference, including billing if applicable')
    args = p.parse_args()
    os.umask(0o077)
    try:
        result = run(**vars(args))
    except (OSError, RuntimeError, ValueError, http.client.HTTPException, RecursionError, KeyboardInterrupt) as exc:
        reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        p.exit(2, f'STOP: {reason}. Check configuration and usage before any new run.\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'rows'}, indent=2))
