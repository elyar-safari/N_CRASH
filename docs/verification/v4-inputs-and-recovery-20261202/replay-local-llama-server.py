from hashlib import file_digest
import json
from os import getpid
from pathlib import Path
import socket
import subprocess
import sys
from time import perf_counter, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from n_crash.ai_assistant import Endpoint, ask, discover_models


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


directory = Path(sys.argv[1]).resolve()
runtime = directory / 'llama/llama-server.exe'
model = directory / 'stories15M-q4_0.gguf'
runtime_source = 'https://github.com/ggml-org/llama.cpp/releases/tag/b12939'
model_source = json.loads((directory / 'tiny-model-provenance.json').read_bytes())
assert digest(model) == model_source['model_sha256']
assert (directory / 'llama-b12939-bin-win-cpu-x64.zip').stat().st_size == 25586205
with socket.socket() as reservation:
    reservation.bind(('127.0.0.1', 0))
    port = reservation.getsockname()[1]
local = f'http://127.0.0.1:{port}'
alias = 'ncrash-protocol-fixture'


def call(route, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    return urlopen(Request(local + route, data=data, headers={'Content-Type': 'application/json'}), timeout=20)


payload = {'model': alias, 'messages': [{'role': 'user', 'content': 'Once upon a time, a small cat'}],
           'max_tokens': 25, 'temperature': 0, 'seed': 177}
started = perf_counter()
with (directory / f'llama-server-{getpid()}.log').open('xb') as log:
    server = subprocess.Popen([str(runtime), '--model', str(model), '--alias', alias, '--host', '127.0.0.1',
                               '--port', str(port), '--ctx-size', '128', '--parallel', '1', '--threads', '2',
                               '--n-gpu-layers', '0', '--chat-template', 'chatml', '--no-context-shift'],
                              stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        while True:
            try:
                with call('/health') as response:
                    assert json.load(response)['status'] == 'ok'
                break
            except (OSError, URLError):
                if server.poll() is not None or perf_counter() - started > 27:
                    raise RuntimeError('The disposable llama.cpp server did not start. See its local log.')
                sleep(.25)
        with call('/props') as response:
            props = json.load(response)
        ctx = props['default_generation_settings']['n_ctx']
        assert ctx == 128
        endpoint = Endpoint(provider='llama.cpp', url=local + '/v1', model=alias, timeout=20,
                            context_chars=1000, output_tokens=32, enabled=True)
        discovered = discover_models(endpoint, key='')
        assert alias in discovered
        ordinary = ask(endpoint, '', key='', test=True)
        streamed = ask(endpoint, '', key='', test=True, stream=True)
        assert ordinary.strip() and streamed.strip()
        with call('/v1/chat/completions', {**payload, 'stream': True}) as response:
            assert response.headers.get_content_type() == 'text/event-stream'
            events = [line[6:].strip() for line in response if line.startswith(b'data: ')]
        assert events[-1] == b'[DONE]'
        packets = [json.loads(line) for line in events[:-1]]
        pieces = [row['delta'].get('content') for packet in packets for row in packet['choices'] if row['delta'].get('content')]
        terminal = [row['finish_reason'] for packet in packets for row in packet['choices'] if row['finish_reason']]
        assert len(pieces) > 1 and len(terminal) == 1
        text = ''.join(pieces)
        stop = text.strip()[:min(8, len(text.strip()))]
        assert stop
        with call('/v1/chat/completions', {**payload, 'stop': [stop]}) as response:
            stopped = json.load(response)['choices'][0]
        assert stopped['finish_reason'] == 'stop' and stop not in stopped['message']['content']
        try:
            ask(endpoint, 'fixture ' * 200, key='')
        except ValueError as error:
            assert str(error) == 'Select less local evidence or increase the context limit.'
        else:
            raise AssertionError('The local project context cap was ignored.')
        try:
            with call('/v1/chat/completions', {**payload, 'messages': [{'role': 'user', 'content': ' fixture' * 350}]}) as response:
                raise AssertionError(f'Provider accepted an oversized prompt at status {response.status}.')
        except HTTPError as error:
            assert error.code == 400
            rejection = json.load(error)
        assert ('context' in str(rejection).casefold() or 'tokens' in str(rejection).casefold())
        receipt = {'scope': 'Protocol interoperability with real loopback llama.cpp and a published tiny test model. Synthetic text only.',
                   'runtime': 'b12939', 'source': runtime_source, 'runtime_executable_sha256': digest(runtime),
                   'runtime_archive_sha256': digest(directory / 'llama-b12939-bin-win-cpu-x64.zip'),
                   **model_source, 'provider_context_tokens': ctx, 'desktop_context_characters': endpoint.context_chars,
                   'model_discovered': alias in discovered, 'project_json_response_length': len(ordinary),
                   'project_stream_response_length': len(streamed), 'stream_content_events': len(pieces),
                   'stream_finish_reason': terminal[0], 'stream_done_marker': True,
                   'requested_stop_confirmed': True, 'desktop_oversize_rejected': True, 'provider_oversize_http': 400}
    finally:
        server.terminate()
        server.wait(timeout=15)

receipt['temporary_server_stopped'] = server.poll() is not None
(directory / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(json.dumps(receipt))
