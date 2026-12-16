"""Optional Discord webhook telling a person that a draft is waiting for approval."""
import httpx

from app.guards import discord_safe


def approval_text(message, base_url):
    return ('承認待ちのメールがあります\n件名: ' + discord_safe(message['subject'], 160)
            + '\n要約: ' + discord_safe(message['summary'], 700)
            + '\n返信期限: ' + discord_safe(message['deadline'], 150)
            + '\n\n' + base_url.rstrip('/') + '/#/m/' + str(message['id']))[:2000]


class DiscordWebhook:
    def __init__(self, url, base_url, transport=None):
        self.url = url
        self.base_url = base_url
        self.client = httpx.AsyncClient(timeout=15, trust_env=False, transport=transport)

    async def awaiting_approval(self, message):
        response = await self.client.post(self.url, json={
            'content': approval_text(message, self.base_url), 'allowed_mentions': {'parse': []}})
        response.raise_for_status()
