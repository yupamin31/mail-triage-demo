import json
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.llm import MockLLM
from app.main import create_app
from app.pipeline import Pipeline
from app.sources import FixtureSource, IncomingMail, SimulatedDelivery


def demo_settings(tmp_path, **overrides):
    return Settings(_env_file=None, db_path=str(tmp_path / 'test.db'), mock_llm_delay_ms=0, **overrides)


class ScriptedLLM:
    """Plays a compromised or broken model: it returns whatever the test scripts for each task."""
    label = 'scripted'

    def __init__(self, **replies):
        self.replies = replies
        self.calls = []

    async def complete(self, task, system, payload):
        self.calls.append((task, system, payload))
        reply = self.replies[task]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)


GOOD_REPLIES = {
    'summarize': {'summary': '要約', 'deadline': '記載なし', 'next_action': '確認のみ'},
    'classify': {'category': 'interview', 'confidence': 0.9, 'reason': '理由'},
    'draft': {'body': '返信本文'},
}


class OneMail:
    label = 'one-mail'

    def __init__(self, body='本文です', sender='担当 <hr@company.example>'):
        self.mail = IncomingMail('m1', sender, '件名', body, '2026-11-01T00:00:00+00:00', thread_id='t1')

    async def fetch(self):
        return [self.mail]


class RecordingDelivery:
    kind = 'simulated'

    def __init__(self, error=None):
        self.replies = []
        self.error = error

    async def deliver(self, reply):
        if self.error:
            raise self.error
        self.replies.append(reply)
        return f'ref-{reply.message_id}'


@pytest.fixture
async def make_pipeline(tmp_path):
    databases = []

    async def build(llm=None, source=None, delivery=None, notifier=None):
        db = Database(str(tmp_path / f'pipeline{len(databases)}.db'))
        await db.connect()
        databases.append(db)
        return Pipeline(db, llm or MockLLM(), source or FixtureSource(), delivery or SimulatedDelivery(), notifier)

    yield build
    for db in databases:
        await db.close()


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(demo_settings(tmp_path))) as test_client:
        yield test_client


def wait_until_idle(client, timeout=5):
    deadline = time.monotonic() + timeout
    while client.get('/api/status').json()['processing']:
        assert time.monotonic() < deadline, 'worker did not finish'
        time.sleep(0.01)
