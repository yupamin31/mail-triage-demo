from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import demo_settings, wait_until_idle


def synced(client):
    assert client.post('/api/mail/sync').status_code == 202
    wait_until_idle(client)
    return client.get('/api/messages').json()


def find(messages, subject):
    return next(m for m in messages if m['subject'] == subject)


def test_status_reports_a_keyless_demo(client):
    status = client.get('/api/status').json()
    assert status['demo'] is True
    assert status['delivery'] == 'simulated'
    assert 'Mock' in status['llm']


def test_full_flow_through_the_api(client):
    messages = synced(client)
    assert len(messages) == 7
    message = find(messages, '職務経歴書のご提出のお願い')
    detail = client.get(f"/api/messages/{message['id']}").json()
    assert detail['status'] == 'awaiting_approval'
    response = client.post(f"/api/messages/{message['id']}/approve", json={'body': detail['ai_draft']})
    assert response.status_code == 200
    detail = client.get(f"/api/messages/{message['id']}").json()
    assert detail['status'] == 'approved'
    assert detail['outbox']['delivery'] == 'simulated'
    assert detail['outbox']['recipient'] == 'hr@kaku-cloud.example'
    assert [e['actor'] for e in detail['events']].count('human') == 2


def test_approve_status_codes(client):
    messages = synced(client)
    interview = find(messages, '一次面接のご案内（バックエンドエンジニア職）')
    url = f"/api/messages/{interview['id']}/approve"
    assert client.post(url, json={'body': '【要確認: 希望日時】'}).status_code == 422
    assert client.post(url, json={'body': '   '}).status_code == 422
    assert client.post('/api/messages/9999/approve', json={'body': 'x'}).status_code == 404
    assert client.post(url, json={'body': '11月4日で参加できます'}).status_code == 200
    assert client.post(url, json={'body': '11月4日で参加できます'}).status_code == 409


def test_acknowledge_only_applies_to_no_reply_mail(client):
    messages = synced(client)
    rejection = find(messages, '選考結果のご連絡')
    interview = find(messages, '一次面接のご案内（バックエンドエンジニア職）')
    assert client.post(f"/api/messages/{rejection['id']}/acknowledge").status_code == 200
    assert client.post(f"/api/messages/{interview['id']}/acknowledge").status_code == 409


def test_reset_clears_demo_data(client):
    synced(client)
    assert client.post('/api/demo/reset').status_code == 200
    assert client.get('/api/messages').json() == []


def test_cross_origin_writes_are_refused(client):
    response = client.post('/api/demo/reset', headers={'Origin': 'https://evil.example'})
    assert response.status_code == 403
    same_origin = client.post('/api/demo/reset', headers={'Origin': 'http://testserver'})
    assert same_origin.status_code == 200


def test_unknown_host_is_refused(client):
    assert client.get('/api/status', headers={'Host': 'evil.example'}).status_code == 400


def test_security_headers_and_static_page(client):
    response = client.get('/')
    assert response.status_code == 200
    assert 'Mail Triage Demo' in response.text
    assert "default-src 'self'" in response.headers['content-security-policy']
    assert response.headers['x-content-type-options'] == 'nosniff'


def test_database_survives_restart(tmp_path):
    settings = demo_settings(tmp_path)
    with TestClient(create_app(settings)) as first:
        count = len(synced(first))
    with TestClient(create_app(settings)) as second:
        assert len(second.get('/api/messages').json()) == count
