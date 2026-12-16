"""Optional Gmail adapter. It can read mail and create drafts; sending is not implemented."""
import base64
from datetime import datetime, timezone
from email.message import EmailMessage, Message
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from app.sources import IncomingMail

API = 'https://gmail.googleapis.com/gmail/v1/users/me/'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
SCOPES = ('https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.compose')


def is_allowed(method, path):
    # An explicit allowlist also stops a future caller from sending or deleting mail by accident.
    return (method == 'GET' and (path == 'messages' or path.startswith('messages/')) and not path.endswith('/send')
            ) or (method == 'POST' and path == 'drafts')


def decode_part(raw, charset):
    """Gmail can return ISO-2022-JP mail already transcoded to UTF-8 under the old charset header."""
    for candidate in (charset, 'utf-8'):
        try:
            return raw.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode('utf-8', errors='replace')


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def html_to_text(html):
    extractor = _TextExtractor()
    extractor.feed(html)
    return '\n'.join(extractor.parts)


def message_body(payload):
    plain, html = [], []

    def visit(part):
        encoded = part.get('body', {}).get('data')
        if encoded:
            content_type = next((h['value'] for h in part.get('headers', [])
                                 if h['name'].lower() == 'content-type'), '')
            header = Message()
            header['Content-Type'] = content_type
            raw = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4))
            text = decode_part(raw, header.get_content_charset() or 'utf-8')
            if part.get('mimeType') == 'text/plain':
                plain.append(text)
            elif part.get('mimeType') == 'text/html':
                html.append(text)
        for child in part.get('parts', []):
            visit(child)

    visit(payload)
    return '\n'.join(plain) if plain else html_to_text('\n'.join(html))


class GmailClient:
    label = 'Gmail'
    kind = 'gmail_draft'

    def __init__(self, client_id, client_secret, refresh_token, query, max_results, transport=None):
        self._credentials = {'client_id': client_id, 'client_secret': client_secret,
                             'refresh_token': refresh_token, 'grant_type': 'refresh_token'}
        self.query = query
        self.max_results = max_results
        self.client = httpx.AsyncClient(timeout=30, trust_env=False, transport=transport)

    async def _request(self, method, path, **kwargs):
        if not is_allowed(method, path):
            raise PermissionError(f'Gmail operation is not allowed: {method} {path}')
        token = await self.client.post(TOKEN_URL, data=self._credentials)
        token.raise_for_status()
        response = await self.client.request(
            method, API + path, headers={'Authorization': 'Bearer ' + token.json()['access_token']}, **kwargs)
        response.raise_for_status()
        return response.json()

    async def fetch(self):
        listing = await self._request('GET', 'messages', params={'q': self.query, 'maxResults': self.max_results})
        mails = []
        for ref in listing.get('messages', []):
            message = await self._request('GET', 'messages/' + quote(ref['id'], safe=''), params={'format': 'full'})
            payload = message.get('payload', {})
            headers = {h['name'].lower(): h['value'] for h in payload.get('headers', [])}
            received = datetime.fromtimestamp(int(message.get('internalDate', '0')) / 1000, timezone.utc)
            mails.append(IncomingMail(
                external_id=message['id'], thread_id=message.get('threadId'),
                rfc_message_id=headers.get('message-id'), sender=headers.get('from', ''),
                subject=headers.get('subject', ''), body=message_body(payload) or message.get('snippet', ''),
                received_at=received.isoformat()))
        return mails

    async def deliver(self, reply):
        draft = EmailMessage()
        draft['To'] = reply.recipient
        draft['Subject'] = reply.subject
        if reply.in_reply_to:
            draft['In-Reply-To'] = reply.in_reply_to
            draft['References'] = reply.in_reply_to
        draft.set_content(reply.body)
        message = {'raw': base64.urlsafe_b64encode(draft.as_bytes()).decode()}
        if reply.thread_id:
            message['threadId'] = reply.thread_id
        return (await self._request('POST', 'drafts', json={'message': message}))['id']
