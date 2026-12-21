"""A stop must reach the active model connection, even during a network wait."""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from skill_agent.client import AnthropicClient, APIError, RequestCancelled
from skill_agent.config import Config
from skill_agent.skills import SkillRegistry
from webapp import server


@pytest.fixture
def model_server(monkeypatch):
    for name in ('http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    opened = threading.Event()
    disconnected = threading.Event()
    prompts = []

    class Model(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            prompt = request['messages'][-1]['content']
            prompts.append(prompt)
            if prompt == '继续':
                reply = json.dumps({'content': [{'type': 'text', 'text': '下一轮正常'}],
                                    'stop_reason': 'end_turn'}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)
                return
            if prompt == '流式':
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Connection', 'close')
                self.end_headers()
                for event in (
                    {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
                    {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': '已收到正文'}},
                ):
                    self.wfile.write(f'data: {json.dumps(event, ensure_ascii=False)}\n\n'.encode())
                self.wfile.flush()
            opened.set()
            self.connection.settimeout(4)
            try:
                if self.connection.recv(1) == b'':
                    disconnected.set()
            except ConnectionResetError:
                disconnected.set()
            except socket.timeout:
                pass
            self.close_connection = True

    with ThreadingHTTPServer(('127.0.0.1', 0), Model) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{httpd.server_port}', opened, disconnected, prompts
        finally:
            httpd.shutdown()
            thread.join()


@pytest.fixture
def web_app(model_server, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(server, '_fetch_models', lambda: ['test'])
    monkeypatch.setattr(server, 'CFG_REF', dict(server.CFG_REF))
    cfg = Config(model_server[0], 'mock', 'test', project=tmp_path, cwd=tmp_path)
    return server.create_app(cfg, SkillRegistry(tmp_path))


def test_cancel_before_model_headers_and_send_next_turn(web_app, model_server):
    _, opened, disconnected, prompts = model_server
    cfg = server.CFG_REF['config']
    cfg.stream = False
    api = web_app.test_client()
    reply = api.post('/api/chat', json={'session': 'stop', 'message': '等待响应头'}, buffered=False)
    snap = api.get('/api/session/stop/run').json
    assert opened.wait(3)
    assert not api.post('/api/cancel', json={'session': 'stop', 'run': 'stale'}).json['cancelled']
    assert api.post('/api/cancel', json={'session': 'stop', 'run': snap['run']}).json['cancelled']
    assert disconnected.wait(3), 'model API connection stayed open after cancelling'
    payload = reply.get_data(as_text=True)
    assert 'event: done' in payload and '"cancelled": true' in payload
    assert 'event: end' in payload and '"state": "cancelled"' in payload
    assert prompts == ['等待响应头']
    reply = api.post('/api/chat', json={'session': 'stop', 'message': '继续'})
    assert '下一轮正常' in reply.get_data(as_text=True)


def test_stop_button_disconnects_active_stream(web_app, model_server):
    playwright = pytest.importorskip('playwright.sync_api')
    from werkzeug.serving import make_server

    _, _, disconnected, prompts = model_server
    httpd = make_server('127.0.0.1', 0, web_app, threaded=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except playwright.Error as error:
                pytest.skip(f'Chromium not available: {error}')
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{httpd.server_port}')
            page.locator('#input').fill('流式')
            page.locator('#sendBtn').click()
            page.get_by_text('已收到正文', exact=True).wait_for(timeout=5000)
            page.locator('#stopBtn').click()
            page.get_by_text('本轮已停止', exact=True).wait_for(timeout=3000)
            assert page.get_by_text('已收到正文', exact=True).is_visible()
            page.locator('#stopBtn').wait_for(state='hidden', timeout=3000)
            assert disconnected.wait(3)
            assert prompts == ['流式']
            browser.close()
    finally:
        httpd.shutdown()
        thread.join()


def test_cancel_interrupts_retry_delay_and_skips_fallback(monkeypatch):
    client = AnthropicClient('http://unused.invalid', 'mock', 'primary', 128,
                             fallback_models=['alternate'])
    client.cancel_event = threading.Event()
    backoff = threading.Event()
    models = []

    def overloaded(payload, *_args):
        models.append(payload['model'])
        raise APIError('rate limited', status=429, retryable=True, retry_after=60)

    def retry_delay(*_args):
        backoff.set()
        return 60

    monkeypatch.setattr(client, '_stream', overloaded)
    monkeypatch.setattr(client, '_retry_delay', retry_delay)

    def stop_at_backoff():
        if backoff.wait(2):
            client.cancel_event.set()

    stopper = threading.Thread(target=stop_at_backoff)
    stopper.start()
    try:
        with pytest.raises(RequestCancelled):
            client.create(system='', tools=[], messages=[])
    finally:
        stopper.join()
    assert models == ['primary']


def test_cancel_rejects_pending_command(web_app, tmp_path, monkeypatch):
    server.CFG_REF['config'].permission = 'ask'

    def tool_call(_client, **_kwargs):
        return ([{'type': 'tool_use', 'id': 'shell', 'name': 'Bash',
                  'input': {'command': 'touch was_run'}}], 'tool_use', 1)

    monkeypatch.setattr(AnthropicClient, 'create', tool_call)
    api = web_app.test_client()
    turn = api.post('/api/chat', json={'session': 'confirm', 'message': '等待批准'}, buffered=False)
    for frame in turn.response:
        if b'event: confirm' in frame:
            break
    else:
        pytest.fail('the model did not reach the command confirmation')

    turn.close()
    snap = api.get('/api/session/confirm/run').json
    assert snap['running'] and snap['pending_confirm']['command'] == 'touch was_run'
    resumed = api.get('/api/session/confirm/stream', buffered=False)
    reply = api.post('/api/cancel', json={'session': 'confirm'})
    assert reply.json['cancelled'] is True
    assert '"state": "cancelled"' in resumed.get_data(as_text=True)
    assert api.get('/api/session/confirm/run').json['pending_confirm'] is None
    assert not (tmp_path / 'was_run').exists()


@pytest.mark.parametrize('approve', [True, False], ids=['approve', 'stop'])
def test_handle_pending_command_after_page_refresh(web_app, tmp_path, monkeypatch, approve):
    playwright = pytest.importorskip('playwright.sync_api')
    from werkzeug.serving import make_server

    server.CFG_REF['config'].permission = 'ask'

    def tool_call(_client, *, messages, **_kwargs):
        last = messages[-1]['content']
        if isinstance(last, list) and any(b['type'] == 'tool_result' for b in last):
            return ([{'type': 'text', 'text': '命令已处理'}], 'end_turn', 1)
        return ([{'type': 'tool_use', 'id': 'shell', 'name': 'Bash',
                  'input': {'command': 'touch was_run'}}], 'tool_use', 1)

    monkeypatch.setattr(AnthropicClient, 'create', tool_call)
    httpd = make_server('127.0.0.1', 0, web_app, threaded=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except playwright.Error as error:
                pytest.skip(f'Chromium not available: {error}')
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{httpd.server_port}')
            page.get_by_text('已连接', exact=True).wait_for(timeout=5000)
            page.locator('#permSel').select_option('auto')
            page.locator('#permSel').select_option('ask')
            page.locator('#input').fill('等待批准')
            page.locator('#sendBtn').click()
            page.locator('#approveBtn').wait_for(timeout=5000)
            assert not (tmp_path / 'was_run').exists()
            page.reload()
            page.locator('#approveBtn').wait_for(timeout=12000)
            assert page.locator('#cmdText').inner_text() == 'touch was_run'
            assert not (tmp_path / 'was_run').exists()
            if approve:
                page.locator('#approveBtn').click()
                page.get_by_text('命令已处理', exact=True).wait_for(timeout=5000)
            else:
                page.locator('#stopConfirmBtn').click()
                page.get_by_text('本轮已停止', exact=True).wait_for(timeout=5000)
            assert (tmp_path / 'was_run').exists() == approve
            browser.close()
    finally:
        for session in server.CFG_REF['sessions'].values():
            session.cancel()
        httpd.shutdown()
        thread.join()
