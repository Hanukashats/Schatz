"""One clean Hermes AIAgent per question; stdout is reserved for the parent protocol."""
import ctypes
import json
import os
from pathlib import Path
import sys


def restrict(port):
    # Linux x86_64, Landlock ABI >= 4. File confinement and no_new_privs come from setpriv.
    if os.getuid() == 0 or os.uname().machine != 'x86_64' or not sys.flags.isolated:
        raise RuntimeError('requires an isolated non-root Linux x86_64 worker')
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.syscall(444, 0, 0, 1) < 4:
        raise RuntimeError('Landlock network rules unavailable')
    pair = ctypes.c_uint64 * 2
    fd = libc.syscall(444, pair(0, 3), 16, 0)  # handle TCP bind and connect
    if fd < 0 or libc.syscall(445, fd, 2, pair(2, port), 0) or libc.syscall(446, fd, 0):
        raise RuntimeError('Landlock network policy failed')
    os.close(fd)

    def audit(event, args):
        if event in ('socket.connect', 'socket.sendto') and args[1] != ('127.0.0.1', port):
            raise PermissionError('non-lab socket')
        if event == 'socket.getaddrinfo' and args[0] != '127.0.0.1':
            raise PermissionError('non-lab hostname')
        if event in ('subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn'):
            raise PermissionError('no external tools')

    sys.addaudithook(audit)


def load_agent(src):
    src = src.resolve(strict=True)
    sys.path.insert(0, str(src))  # pinned source before any older site-packages
    import run_agent
    if (Path(run_agent.__file__).resolve(strict=True) != src/'run_agent.py' or
            run_agent.AIAgent.__module__ != 'run_agent'):
        raise RuntimeError('unverified Hermes import')
    return run_agent.AIAgent


def main():
    port = int(sys.argv[2])
    restrict(port)
    output = os.fdopen(os.dup(1), 'w')
    os.dup2(2, 1)
    AIAgent = load_agent(Path(sys.argv[1]))

    settings = json.loads(sys.stdin.readline())
    for line in sys.stdin:
        q = json.loads(line)
        agent = AIAgent(model=settings['model'], provider='custom', api_mode='chat_completions',
                        api_key=settings['nonce'], base_url=f'http://127.0.0.1:{port}/v1',
                        enabled_toolsets=[], skip_context_files=True, skip_memory=True,
                        skip_background_review=True, load_soul_identity=False,
                        quiet_mode=True, max_iterations=1, max_tokens=128, fallback_model={},
                        request_overrides={'temperature':0}, run_budget_seconds=55,
                        cwd=str(Path.cwd()))
        try:
            if agent.tools or agent.valid_tool_names:
                raise RuntimeError('unexpected tools')
            result = agent.run_conversation(q['prompt'], system_message=q['system'])
            keys = ('completed','failed','partial','interrupted','api_calls','model','final_response')
            record = {k:result.get(k) for k in keys}
        finally:
            agent.close()
        print(json.dumps(record), file=output, flush=True)


if __name__ == '__main__':
    main()
