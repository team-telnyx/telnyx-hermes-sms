"""Webhook signature, inbound media and profile-secret guarantees."""

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import make_mocked_request

from agent import secret_scope
from gateway.config import PlatformConfig
from gateway.platforms.base import BasePlatformAdapter

import adapter

TELNYX_URL = 'https://media.telnyx.com/cat.png'


def make_adapter(monkeypatch, **env):
    for name in list(os.environ):
        if name.startswith('TELNYX_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('TELNYX_API_KEY', 'KEY_test')
    monkeypatch.setenv('TELNYX_SMS_FROM_NUMBER', '+15550000001')
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return adapter.TelnyxSmsAdapter(PlatformConfig(enabled=True, extra={}))


class FakeMedia:
    def __init__(self, status=200, headers=None, body=b'png-bytes'):
        self.status = status
        self.headers = {'Content-Type': 'image/png'} if headers is None else headers
        self.content = SimpleNamespace(iter_chunked=self._chunks)
        self._body = body

    async def _chunks(self, size):
        for start in range(0, len(self._body), size):
            yield self._body[start:start + size]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def fake_media(monkeypatch, response):
    requests = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def get(self, url, **kwargs):
            requests.append((url, kwargs))
            return response

    monkeypatch.setattr(adapter, '_new_media_session', Session)
    return requests


@pytest.mark.asyncio
async def test_connect_refuses_without_public_key(monkeypatch):
    sms = make_adapter(monkeypatch)
    assert await sms.connect() is False
    assert sms._runner is None


@pytest.mark.asyncio
async def test_unsigned_webhook_is_rejected_by_default(monkeypatch):
    sms = make_adapter(monkeypatch)
    delivered = []

    async def handle(event):
        delivered.append(event)

    sms.handle_message = handle
    request = make_mocked_request('POST', '/webhooks/telnyx/sms')
    request._read_bytes = json.dumps({'data': {
        'event_type': 'message.received',
        'payload': {'id': 'm', 'from': {'phone_number': '+15550000002'}, 'text': 'forged'},
    }}).encode()
    response = await sms._handle_webhook(request)
    await asyncio.sleep(0)
    assert response.status == 403
    assert delivered == []


@pytest.mark.parametrize('url', [
    'http://media.telnyx.com/a.png',
    'https://evil.example/a.png',
    'https://media.telnyx.com.evil.example/a.png',
    'https://evil.example@media.telnyx.com/a.png',
    'https://media.telnyx.com:8443/a.png',
    'https://127.0.0.1/a.png',
    'https://169.254.169.254/latest/meta-data',
    'file:///etc/passwd',
])
@pytest.mark.asyncio
async def test_media_outside_telnyx_hosts_is_never_requested(monkeypatch, url):
    sms = make_adapter(monkeypatch)
    requests = fake_media(monkeypatch, FakeMedia())
    assert await sms._download_inbound_media([url]) == []
    assert requests == []


def test_private_address_refused_even_if_listed(monkeypatch):
    for host in ('127.0.0.1', '10.0.0.1', '169.254.169.254', '[::1]', '[::ffff:127.0.0.1]'):
        bare = host.strip('[]')
        assert not adapter._is_allowed_media_url(f'https://{host}/a', frozenset({bare}))


@pytest.mark.asyncio
async def test_resolver_refuses_names_that_point_inside():
    session = adapter._new_media_session()
    try:
        with pytest.raises(OSError, match='non-public'):
            await session.connector._resolver.resolve('localhost', 443)
    finally:
        await session.close()


@pytest.mark.parametrize('url', [TELNYX_URL, 'https://tlnx-mms-media.s3.us-east-1.amazonaws.com/x'])
@pytest.mark.asyncio
async def test_telnyx_media_downloads_without_redirects(monkeypatch, url):
    sms = make_adapter(monkeypatch)
    requests = fake_media(monkeypatch, FakeMedia())
    paths = await sms._download_inbound_media([url])
    assert requests == [(url, {'allow_redirects': False})]
    assert open(paths[0], 'rb').read() == b'png-bytes'
    assert paths[0].endswith('.png')
    await sms.disconnect()
    assert not os.path.exists(paths[0])


@pytest.mark.parametrize('response', [
    FakeMedia(headers={}),
    FakeMedia(headers={'Content-Type': 'text/html'}),
    FakeMedia(status=302),
    FakeMedia(body=b'x' * (5 * 1024 * 1024 + 1)),
])
@pytest.mark.asyncio
async def test_bad_media_responses_are_dropped(monkeypatch, response):
    sms = make_adapter(monkeypatch)
    fake_media(monkeypatch, response)
    assert await sms._download_inbound_media([TELNYX_URL]) == []


@pytest.mark.asyncio
async def test_media_is_deleted_after_the_turn(monkeypatch):
    """Drives the real Hermes turn pipeline, not the hook by hand."""
    sms = make_adapter(monkeypatch, TELNYX_SMS_INSECURE_NO_SIGNATURE='true')
    fake_media(monkeypatch, FakeMedia())
    seen = {}

    async def agent_turn(event):
        seen['paths'] = list(event.media_urls)
        seen['existed'] = all(os.path.exists(path) for path in event.media_urls)
        return None

    sms.set_message_handler(agent_turn)
    request = make_mocked_request('POST', '/webhooks/telnyx/sms')
    request._read_bytes = json.dumps({'data': {
        'event_type': 'message.received',
        'payload': {
            'id': 'm1',
            'from': {'phone_number': '+15550000002'},
            'text': 'look',
            'media': [{'url': TELNYX_URL}],
        },
    }}).encode()
    assert (await sms._handle_webhook(request)).status == 200
    for _ in range(200):
        if seen and not os.path.exists(seen['paths'][0]):
            break
        await asyncio.sleep(0.02)
    assert seen['existed'] is True
    assert not os.path.exists(seen['paths'][0])


@pytest.mark.asyncio
async def test_queued_message_media_is_deleted(monkeypatch, tmp_path):
    """A message queued mid-turn reaches the hooks with Hermes' retained copy."""
    sms = make_adapter(monkeypatch)
    fake_media(monkeypatch, FakeMedia())
    [downloaded] = await sms._download_inbound_media([TELNYX_URL])
    retained = tmp_path / os.path.basename(downloaded)
    retained.write_bytes(b'copy')
    event = SimpleNamespace(media_urls=[str(retained)], message_id='m2')
    await sms.on_processing_complete(event, None)
    assert not os.path.exists(downloaded)
    assert retained.exists()
    # Hermes runs the hooks for queued messages only when this one is overridden.
    assert type(sms).on_processing_start is not BasePlatformAdapter.on_processing_start


def test_secrets_come_from_the_profile_scope(monkeypatch):
    monkeypatch.setenv('TELNYX_API_KEY', 'KEY_process')
    token = secret_scope.set_secret_scope({'TELNYX_API_KEY': 'KEY_profile'})
    try:
        assert adapter._env('TELNYX_API_KEY') == 'KEY_profile'
    finally:
        secret_scope.reset_secret_scope(token)
    assert adapter._env('TELNYX_API_KEY') == 'KEY_process'
