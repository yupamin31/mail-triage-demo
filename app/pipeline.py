"""The state machine. Only a human call can move a message past awaiting_approval.

queued -> processing -> awaiting_approval -> delivering -> approved
                    |                    \\-> rejected
                    |-> no_reply_needed -> reviewed
                    \\-> needs_manual -> queued (retry)
"""
import json
import logging
from datetime import datetime, timezone
from email.utils import parseaddr

from app import guards, triage
from app.sources import OutgoingReply

logger = logging.getLogger(__name__)


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class InvalidDraft(Exception):
    pass


class DeliveryFailed(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def reply_subject(subject):
    return subject if subject.lower().startswith('re:') else 'Re: ' + subject


class Pipeline:
    def __init__(self, db, llm, source, delivery, notifier=None):
        self.db = db
        self.llm = llm
        self.source = source
        self.delivery = delivery
        self.notifier = notifier

    async def _event(self, conn, message_id, actor, action, **detail):
        await conn.execute('INSERT INTO events(message_id,actor,action,detail,created_at) VALUES(?,?,?,?,?)',
                           (message_id, actor, action, json.dumps(detail, ensure_ascii=False), now()))

    async def _update(self, message_id, actor=None, action=None, detail=None, **fields):
        fields['updated_at'] = now()
        columns = ','.join(f'{name}=?' for name in fields)
        async with self.db.tx() as conn:
            await conn.execute(f'UPDATE messages SET {columns} WHERE id=?', (*fields.values(), message_id))
            if action:
                await self._event(conn, message_id, actor, action, **(detail or {}))

    async def _transition(self, message_id, expected, new_status, actor, action, **detail):
        """Compare-and-set, so two clicks or two tabs cannot both act on the same message."""
        async with self.db.tx() as conn:
            cursor = await conn.execute('UPDATE messages SET status=?,updated_at=? WHERE id=? AND status=?',
                                        (new_status, now(), message_id, expected))
            changed = cursor.rowcount == 1
            if changed:
                await self._event(conn, message_id, actor, action, **detail)
        if not changed:
            if not await self.db.one('SELECT id FROM messages WHERE id=?', (message_id,)):
                raise NotFound(message_id)
            raise Conflict(message_id)

    async def recover(self):
        """Work interrupted by a restart returns to a state a person or the worker can pick up."""
        async with self.db.tx() as conn:
            await conn.execute("UPDATE messages SET status='queued',current_step=NULL WHERE status='processing'")
            await conn.execute("UPDATE messages SET status='awaiting_approval' WHERE status='delivering'")

    async def ingest(self):
        inserted = 0
        for mail in await self.source.fetch():
            async with self.db.tx() as conn:
                cursor = await conn.execute(
                    '''INSERT OR IGNORE INTO messages
                       (source,external_id,thread_id,rfc_message_id,sender,recipient,subject,body,received_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)''',
                    (self.source.label, mail.external_id, mail.thread_id, mail.rfc_message_id, mail.sender,
                     parseaddr(mail.sender)[1] or None, mail.subject, mail.body, mail.received_at, now()))
                if cursor.rowcount == 1:
                    inserted += 1
                    await self._event(conn, cursor.lastrowid, 'system', 'fetched')
        return inserted

    async def pending_ids(self):
        return [r['id'] for r in await self.db.all("SELECT id FROM messages WHERE status='queued' ORDER BY id")]

    async def process_pending(self):
        # Re-reads the queue so mail fetched while this loop runs is not left behind.
        while ids := await self.pending_ids():
            for message_id in ids:
                await self.process(message_id)

    async def process(self, message_id):
        await self._transition(message_id, 'queued', 'processing', 'system', 'processing_started')
        message = await self.db.one('SELECT * FROM messages WHERE id=?', (message_id,))
        try:
            await self._run_steps(message)
        except Exception as error:
            # Exception text can contain mail content or credentials, so only the type is stored.
            logger.warning('Processing failed for message %s: %s', message_id, type(error).__name__)
            await self._update(message_id, 'system', 'processing_failed', {'error': type(error).__name__},
                               status='needs_manual', current_step=None, error=type(error).__name__)

    async def _run_steps(self, message):
        message_id = message['id']
        warnings = []
        signals = guards.suspicious_lines(message['body'])
        if signals:
            warnings.append({'code': 'injection_suspected', 'detail': signals[:3]})

        await self._update(message_id, current_step='summarize')
        summary = await triage.summarize(self.llm, message)
        await self._update(message_id, 'ai', 'summarized', summary=summary.summary, deadline=summary.deadline,
                           next_action=summary.next_action, current_step='classify')

        classification = await triage.classify(self.llm, message)
        if classification.confidence < triage.LOW_CONFIDENCE:
            warnings.append({'code': 'low_confidence', 'detail': [str(classification.confidence)]})
        await self._update(message_id, 'ai', 'classified',
                           {'category': classification.category, 'confidence': classification.confidence},
                           category=classification.category, confidence=classification.confidence,
                           category_reason=classification.reason, warnings=json.dumps(warnings, ensure_ascii=False),
                           current_step='draft')

        if not triage.needs_reply(classification):
            await self._update(message_id, 'system', 'no_reply_needed', status='no_reply_needed', current_step=None)
            return

        draft = await triage.draft_reply(self.llm, message, summary, classification.category)
        if not message['recipient']:
            raise ValueError('no_reply_address')
        links = guards.unverified_links(draft.body, message['body'])
        if links:
            warnings.append({'code': 'unverified_link', 'detail': links[:5]})
        await self._update(message_id, 'ai', 'draft_created', status='awaiting_approval', current_step=None,
                           ai_draft=draft.body, warnings=json.dumps(warnings, ensure_ascii=False))
        await self._notify(message_id)

    async def _notify(self, message_id):
        if not self.notifier:
            return
        try:
            await self.notifier.awaiting_approval(await self.db.one('SELECT * FROM messages WHERE id=?', (message_id,)))
        except Exception as error:
            # A notification problem must not hold up the draft that is already waiting.
            await self._update(message_id, 'system', 'notify_failed', {'error': type(error).__name__})

    async def approve(self, message_id, body, reviewer='demo-reviewer'):
        if guards.has_placeholder(body):
            raise InvalidDraft('placeholder')
        await self._transition(message_id, 'awaiting_approval', 'delivering', 'human', 'approval_started', reviewer=reviewer)
        message = await self.db.one('SELECT * FROM messages WHERE id=?', (message_id,))
        # The recipient and subject come from the original mail, never from model output.
        reply = OutgoingReply(message_id, message['recipient'], reply_subject(message['subject']), body,
                              thread_id=message['thread_id'], in_reply_to=message['rfc_message_id'])
        try:
            reference = await self.delivery.deliver(reply)
        except Exception as error:
            await self._transition(message_id, 'delivering', 'awaiting_approval', 'system', 'delivery_failed',
                                   error=type(error).__name__)
            raise DeliveryFailed(type(error).__name__) from error
        async with self.db.tx() as conn:
            await conn.execute("UPDATE messages SET status='approved',final_body=?,updated_at=? WHERE id=?",
                               (body, now(), message_id))
            await conn.execute('''INSERT INTO outbox(message_id,recipient,subject,body,delivery,external_ref,created_at)
                                  VALUES(?,?,?,?,?,?,?)''',
                               (message_id, reply.recipient, reply.subject, body, self.delivery.kind, reference, now()))
            await self._event(conn, message_id, 'human', 'approved', reviewer=reviewer,
                              edited=body != message['ai_draft'], delivery=self.delivery.kind)

    async def reject(self, message_id, reason='', reviewer='demo-reviewer'):
        await self._transition(message_id, 'awaiting_approval', 'rejected', 'human', 'rejected',
                               reviewer=reviewer, reason=reason)

    async def acknowledge(self, message_id, reviewer='demo-reviewer'):
        await self._transition(message_id, 'no_reply_needed', 'reviewed', 'human', 'reviewed', reviewer=reviewer)

    async def retry(self, message_id):
        await self._transition(message_id, 'needs_manual', 'queued', 'human', 'retry_requested')

    async def reset(self):
        async with self.db.tx() as conn:
            await conn.execute('DELETE FROM messages')
