"""FastAPI app: the JSON API and the static approval screen."""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import Settings
from app.db import Database
from app.gmail import GmailClient
from app.llm import build_llm
from app.notify import DiscordWebhook
from app.pipeline import Conflict, DeliveryFailed, InvalidDraft, NotFound, Pipeline
from app.sources import FixtureSource, SimulatedDelivery

logger = logging.getLogger(__name__)
STATIC = Path(__file__).parent / 'static'
SECURITY_HEADERS = {
    'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
}
LIST_COLUMNS = ('id,sender,subject,received_at,status,current_step,category,confidence,deadline,warnings,updated_at')


class ApproveRequest(BaseModel):
    body: str = Field(min_length=1, max_length=5000, pattern=r'\S')


class RejectRequest(BaseModel):
    reason: str = Field(default='', max_length=500)


def build_source_and_delivery(settings):
    if settings.mail_source == 'gmail':
        gmail = GmailClient(settings.gmail_client_id, settings.gmail_client_secret.get_secret_value(),
                            settings.gmail_refresh_token.get_secret_value(),
                            settings.gmail_query, settings.gmail_max_results)
        return gmail, gmail
    return FixtureSource(), SimulatedDelivery()


def build_notifier(settings):
    if settings.discord_webhook_url:
        return DiscordWebhook(settings.discord_webhook_url.get_secret_value(), settings.public_base_url)
    return None


def create_app(settings=None, llm=None, source=None, delivery=None, notifier=None):
    settings = settings or Settings()
    default_source, default_delivery = build_source_and_delivery(settings)
    source, delivery = source or default_source, delivery or default_delivery

    @asynccontextmanager
    async def lifespan(app):
        db = Database(settings.db_path)
        await db.connect()
        app.state.db = db
        app.state.worker = None
        app.state.pipeline = Pipeline(db, llm or build_llm(settings), source, delivery,
                                      notifier or build_notifier(settings))
        await app.state.pipeline.recover()
        start_worker(app)
        yield
        await stop_worker(app)
        await db.close()

    app = FastAPI(title='Mail Triage Demo', lifespan=lifespan, docs_url='/api/docs', openapi_url='/api/openapi.json',
                  redoc_url=None)
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=[h.strip() for h in settings.allowed_hosts.split(',')] + ['testserver'])

    @app.middleware('http')
    async def guard_requests(request: Request, call_next):
        origin = request.headers.get('origin')
        # The app has no login and is meant for localhost, so other sites must not be able to drive it.
        if request.method not in ('GET', 'HEAD') and origin and urlparse(origin).netloc != request.headers.get('host'):
            return JSONResponse({'detail': 'cross_origin_request'}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith('/api/docs'):
            return response
        response.headers.update(SECURITY_HEADERS)
        return response

    def start_worker(app):
        if app.state.worker is None or app.state.worker.done():
            app.state.worker = asyncio.create_task(app.state.pipeline.process_pending())

    async def stop_worker(app):
        if app.state.worker and not app.state.worker.done():
            app.state.worker.cancel()
            await asyncio.gather(app.state.worker, return_exceptions=True)

    async def pipeline_call(call):
        try:
            return await call
        except NotFound:
            raise HTTPException(404, 'message_not_found')
        except Conflict:
            raise HTTPException(409, 'message_state_changed')
        except InvalidDraft:
            raise HTTPException(422, 'draft_has_placeholder')
        except DeliveryFailed:
            raise HTTPException(502, 'delivery_failed')

    def decode(row):
        return {**row, 'warnings': json.loads(row['warnings'])}

    @app.get('/healthz')
    async def healthz():
        return {'ok': True}

    @app.get('/api/status')
    async def status(request: Request):
        state = request.app.state
        counts = await state.db.all('SELECT status,COUNT(*) count FROM messages GROUP BY status')
        worker = state.worker
        return {'llm': state.pipeline.llm.label, 'source': source.label, 'delivery': delivery.kind,
                'demo': settings.mail_source == 'fixture',
                'processing': bool(worker and not worker.done()),
                'counts': {row['status']: row['count'] for row in counts}}

    @app.post('/api/mail/sync', status_code=202)
    async def sync_mail(request: Request):
        try:
            inserted = await request.app.state.pipeline.ingest()
        except Exception as error:
            logger.warning('Mail fetch failed: %s', type(error).__name__)
            raise HTTPException(502, 'mail_fetch_failed')
        start_worker(request.app)
        return {'inserted': inserted}

    @app.get('/api/messages')
    async def list_messages(request: Request):
        rows = await request.app.state.db.all(f'SELECT {LIST_COLUMNS} FROM messages ORDER BY received_at DESC, id DESC')
        return [decode(row) for row in rows]

    @app.get('/api/messages/{message_id}')
    async def get_message(message_id: int, request: Request):
        db = request.app.state.db
        row = await db.one('SELECT * FROM messages WHERE id=?', (message_id,))
        if not row:
            raise HTTPException(404, 'message_not_found')
        events = await db.all('SELECT actor,action,detail,created_at FROM events WHERE message_id=? ORDER BY id', (message_id,))
        outbox = await db.one('SELECT recipient,subject,body,delivery,external_ref,created_at FROM outbox WHERE message_id=?', (message_id,))
        return {**decode(row), 'events': [{**e, 'detail': json.loads(e['detail'])} for e in events], 'outbox': outbox}

    @app.post('/api/messages/{message_id}/approve')
    async def approve(message_id: int, payload: ApproveRequest, request: Request):
        await pipeline_call(request.app.state.pipeline.approve(message_id, payload.body))
        return {'ok': True}

    @app.post('/api/messages/{message_id}/reject')
    async def reject(message_id: int, payload: RejectRequest, request: Request):
        await pipeline_call(request.app.state.pipeline.reject(message_id, payload.reason))
        return {'ok': True}

    @app.post('/api/messages/{message_id}/acknowledge')
    async def acknowledge(message_id: int, request: Request):
        await pipeline_call(request.app.state.pipeline.acknowledge(message_id))
        return {'ok': True}

    @app.post('/api/messages/{message_id}/retry')
    async def retry(message_id: int, request: Request):
        await pipeline_call(request.app.state.pipeline.retry(message_id))
        start_worker(request.app)
        return {'ok': True}

    @app.post('/api/demo/reset')
    async def reset(request: Request):
        if settings.mail_source != 'fixture':
            raise HTTPException(404, 'demo_only')
        await stop_worker(request.app)
        await request.app.state.pipeline.reset()
        return {'ok': True}

    app.mount('/', StaticFiles(directory=STATIC, html=True), name='static')
    return app
