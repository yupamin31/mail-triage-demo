"""Where mail comes from and where approved replies go."""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

FIXTURES = Path(__file__).parent / 'fixtures' / 'emails.json'


@dataclass(frozen=True)
class IncomingMail:
    external_id: str
    sender: str
    subject: str
    body: str
    received_at: str
    thread_id: str | None = None
    rfc_message_id: str | None = None


@dataclass(frozen=True)
class OutgoingReply:
    message_id: int
    recipient: str
    subject: str
    body: str
    thread_id: str | None = None
    in_reply_to: str | None = None


class MailSource(Protocol):
    label: str

    async def fetch(self) -> list[IncomingMail]: ...


class Delivery(Protocol):
    """Hands an approved reply on. No implementation in this project can send email."""
    kind: str

    async def deliver(self, reply: OutgoingReply) -> str: ...


class FixtureSource:
    label = 'デモデータ（架空）'

    async def fetch(self):
        records = json.loads(FIXTURES.read_text(encoding='utf-8'))
        return [IncomingMail(r['external_id'], r['sender'], r['subject'], r['body'], r['received_at'],
                             thread_id=r['external_id']) for r in records]


class SimulatedDelivery:
    kind = 'simulated'

    async def deliver(self, reply):
        return f'simulated-{reply.message_id}'
