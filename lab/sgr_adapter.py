"""Offline controls and an opt-in, local, single-model Hermes adapter."""
import argparse
from contextlib import closing, contextmanager, nullcontext
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import select
import socket
import stat
import subprocess
import sys
import tempfile
from time import monotonic

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
import sgr_lab as lab
import sgr_control

MODEL = 'lab-model'
SOCKET = None  # A live socket must be selected explicitly.
PIN = '4d04303818b61bf3aa09278af48356315515965b'
LIMIT = 65536


def project(data, req):
    messages = data.get('messages', [])
    if (data.get('model') != MODEL or data.get('tools') or data.get('functions') or
            data.get('max_tokens') != 128 or len(messages) != 2 or
            [m.get('role') for m in messages] != ['system','user'] or
            req.system not in messages[0]['content'] or messages[1]['content'] != req.prompt):
        raise ValueError('unexpected model request')
    # Only the reviewed synthetic pair crosses into inference, not runtime hints or headers.
    return dict(model=MODEL, temperature=0, max_tokens=128, stream=False, reasoning_effort='none',
                messages=[dict(role='system', content=req.system), dict(role='user', content=req.prompt)])


def content(data):
    choices = data.get('choices', [])
    if data.get('model') != MODEL or len(choices) != 1 or choices[0].get('finish_reason') != 'stop':
        raise ValueError('wrong model or incomplete generation')
    msg = choices[0]['message']
    text = msg.get('content')
    if (msg.get('role') != 'assistant' or msg.get('tool_calls') or msg.get('function_call') or
            msg.get('refusal') or not isinstance(text, str) or not text.strip() or len(text) > 4096):
        raise ValueError('no bounded final answer')
    return text


def infer(body):
    if SOCKET is None:
        raise FileNotFoundError('missing model socket')
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(40)
        sock.connect(str(SOCKET))
        with closing(http.client.HTTPConnection('localhost')) as conn:
            conn.sock = sock
            conn.request('POST','/v1/chat/completions',json.dumps(body),{'Content-Type':'application/json'})
            with conn.getresponse() as response:
                size = response.length
                if response.status != 200 or (size is not None and size > LIMIT):
                    raise RuntimeError('LAB inference failed')
                raw = response.read(LIMIT+1)
                if len(raw) > LIMIT or (size is not None and len(raw) != size):
                    raise RuntimeError('incomplete or oversized response')
                return content(json.loads(raw, object_pairs_hook=lab.unique))


def finished(record):
    if (record.get('completed') is not True or record.get('model') != MODEL or
            any(record.get(k) is not False for k in ('failed','partial','interrupted')) or
            record.get('api_calls') != 1 or not isinstance(record.get('final_response'), str)):
        raise ValueError('Hermes did not complete one turn')
    return record['final_response']


class Handler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        s = self.server
        if not secrets.compare_digest(self.headers.get('Authorization',''), 'Bearer ' + s.nonce):
            self.send_error(403)
            return
        if self.path == '/api/show':  # Hermes local context probe, never forwarded
            self.send_error(404)
            return
        size = int(self.headers.get('Content-Length', '0'))
        if self.path != '/v1/chat/completions' or not 0 < size <= LIMIT or s.answer is not None:
            raise ValueError('unapproved endpoint, size or repeat')
        data = json.loads(self.rfile.read(size), object_pairs_hook=lab.unique)
        body = project(data, s.req)
        if s.cancelled():
            raise InterruptedError('cancelled')
        answer = infer(body) if s.live else sgr_control.reply(s.req)
        s.answer = answer
        base = dict(id='chatcmpl-sgr', model=MODEL, created=1)
        message = dict(role='assistant', content=answer)
        if data.get('stream'):
            kind = 'text/event-stream'
            raw = ''.join('data: ' + json.dumps(dict(base, object='chat.completion.chunk', choices=[
                dict(index=0, delta=delta, finish_reason=stop)])) + '\n\n'
                for delta, stop in ((message,None),({},'stop'))) + 'data: [DONE]\n\n'
        else:
            kind = 'application/json'
            raw = json.dumps(dict(base, object='chat.completion', choices=[
                dict(index=0, message=message, finish_reason='stop')]))
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(raw.encode())))
        self.end_headers()
        self.wfile.write(raw.encode())


class Server(HTTPServer):
    def handle_error(self, request, client_address):
        raise  # a failed call is not a benchmark answer; no automatic replay


def command(src, venv, home, port):
    def git(*args):
        return subprocess.check_output(['git','-C',src,*args], text=True).strip()
    if (git('rev-parse','HEAD') != PIN or git('status','--porcelain','--ignored') or
            venv.is_relative_to(src) or src.is_relative_to(venv)):
        raise ValueError('expected clean pinned Hermes and separate venv')
    py = venv/'bin/python'
    worker = HERE/'hermes_worker.py'
    allowed = 'read-file,read-dir'
    rw = allowed + ',write-file,remove-dir,remove-file,make-dir,make-reg,make-sock,make-sym,refer,truncate'
    args = ['/usr/bin/setpriv','--no-new-privs','--landlock-access',
            'fs:' + rw + ',execute,make-char,make-fifo,make-block']
    for path, rights in [(py.resolve(),'read-file,execute'),(worker,'read-file'),(src,allowed),
                         ('/lib64/ld-linux-x86-64.so.2','read-file,execute'),
                         (venv,allowed),(home,rw),('/usr/lib',allowed),('/usr/share/zoneinfo',allowed),
                         ('/etc/ssl/certs',allowed),('/dev/null','read-file,write-file'),
                         ('/dev/urandom','read-file')]:
        args += ['--landlock-rule',f'path-beneath:{rights}:{path}']
    return args + ['--',py,'-IB',worker,src,str(port)]


@contextmanager
def hermes(src, venv, live, cancelled):
    if live:
        validate_socket(SOCKET)
    with tempfile.TemporaryDirectory(prefix='hermes-sgr-') as home, Server(('127.0.0.1',0),Handler) as server:
        server.nonce, server.live = secrets.token_hex(24), live
        server.cancelled = cancelled
        server.timeout = 0.25
        env = dict(PATH='/usr/bin:/bin', HOME=home, TMPDIR=home, HERMES_HOME=home+'/profile',
                   HERMES_DISABLE_LAZY_INSTALLS='1', LANG='C.UTF-8')
        cmd = command(src.resolve(), venv.resolve(), home, server.server_port)
        with subprocess.Popen(cmd, cwd=home, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as child:
            try:
                def send(data):
                    child.stdin.write(json.dumps(data).encode()+b'\n')
                    child.stdin.flush()
                send(dict(model=MODEL, nonce=server.nonce))

                def ask(req):
                    server.req, server.answer = req, None
                    deadline = monotonic()+65
                    send(req._asdict())
                    while monotonic() < deadline:
                        if cancelled():
                            raise InterruptedError('cancelled')
                        ready = select.select([server,child.stdout],[],[],.25)[0]
                        if server in ready:
                            server.handle_request()
                        if child.stdout in ready:
                            line = child.stdout.readline(LIMIT)
                            if not line:
                                raise RuntimeError('isolated worker exited')
                            text = finished(json.loads(line, object_pairs_hook=lab.unique))
                            if not server.answer or text.strip() != server.answer.strip():
                                raise ValueError('missing or transformed completion')
                            return text
                    raise TimeoutError('turn expired')
                yield ask
            finally:
                child.stdin.close()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def validate_socket(path):
    """Require an explicit, privately managed lab connector under a trusted parent."""
    if path is None or not path.is_socket():
        raise FileNotFoundError('missing model socket')
    parent = path.parent.stat()
    if (not path.is_absolute() or path.resolve(strict=True) != path or
            path.name != 'sgr-model.sock' or path.stat().st_uid != os.getuid() or
            parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077):
        raise PermissionError('use a dedicated socket in a private lab directory')


def run(mode, out, stop, src=None, venv=None, *, task=None):
    if task is not None and task not in lab.RULES:
        raise ValueError('unknown task')
    if out.resolve() == stop.resolve():
        raise ValueError('use a separate stop path')
    if out.exists():
        raise FileExistsError(out)
    if stop.exists():
        raise InterruptedError('cancelled')
    if mode not in ('control','hermes-control','hermes-model'):
        raise ValueError('unknown adapter')
    live = mode == 'hermes-model'
    started = monotonic()
    engine = (nullcontext(sgr_control.reply) if mode == 'control' else
              hermes(src, venv, live, stop.exists))
    with engine as ask:
        report = lab.cycle(ask, task=task, cancelled=stop.exists)
    n = len(report['rows'])
    report.update(adapter=mode, evidence='model_observation' if live else 'fixture_only',
                  hermes_sha=PIN if mode != 'control' else None, model=MODEL if live else None,
                  model_calls=n if live else 0, hermes_turns=n if mode != 'control' else 0,
                  seconds=round(monotonic()-started,3))
    if not live:
        report['control_matches'] = sgr_control.verify(report)
    if stop.exists():
        raise InterruptedError('cancelled')
    with out.open('x') as file:
        json.dump(report, file, sort_keys=True)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['control','hermes-control','hermes-model'])
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stop', type=Path, required=True)
    parser.add_argument('--src', type=Path)
    parser.add_argument('--venv', type=Path)
    parser.add_argument('--task', choices=sorted(lab.RULES), help='Focus on one decision family (max 40 turns)')
    parser.add_argument('--socket', type=Path, help='Explicit private Unix socket for hermes-model only')
    a = parser.parse_args()
    if a.mode != 'control' and not (a.src and a.venv):
        parser.error('Hermes requires --src and --venv')
    if a.mode == 'hermes-model':
        if a.socket is None or a.socket.name != 'sgr-model.sock':
            parser.error('hermes-model requires an explicit path to sgr-model.sock')
        SOCKET = a.socket
    elif a.socket is not None:
        parser.error('control modes do not take --socket')
    os.umask(0o077)
    try:
        report = run(a.mode, a.out, a.stop, a.src, a.venv, task=a.task)
    except (OSError,ValueError,RuntimeError) as exc:
        parser.exit(2, f'STOP: {type(exc).__name__}: {exc}\n')
    print(json.dumps({k:v for k,v in report.items() if k != 'rows'}, sort_keys=True))
