"""LLM providers behind one small interface. No provider is ever given tools."""
import asyncio
import json
from typing import Protocol

import httpx

from app.mock_llm import respond

MAX_TOKENS = 1024


class LLMClient(Protocol):
    label: str

    async def complete(self, task: str, system: str, payload: dict) -> str: ...


class MockLLM:
    """Deterministic rules behind the real parsing path, so the demo needs no key or network."""
    label = 'Mock（ルールベース）'

    def __init__(self, delay_ms=0):
        self.delay = delay_ms / 1000

    async def complete(self, task, system, payload):
        if self.delay:
            await asyncio.sleep(self.delay)
        return respond(task, payload)


class AnthropicLLM:
    def __init__(self, api_key, model, transport=None):
        self.label = f'Anthropic / {model}'
        self.model = model
        self.client = httpx.AsyncClient(
            base_url='https://api.anthropic.com/v1', transport=transport, timeout=120, trust_env=False,
            headers={'x-api-key': api_key, 'anthropic-version': '2023-06-01'})

    async def complete(self, task, system, payload):
        response = await self.client.post('/messages', json={
            'model': self.model, 'max_tokens': MAX_TOKENS, 'system': system,
            'messages': [{'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]})
        response.raise_for_status()
        return ''.join(block['text'] for block in response.json()['content'] if block['type'] == 'text')


class OpenAICompatibleLLM:
    def __init__(self, api_key, model, base_url, transport=None):
        self.label = f'OpenAI互換 / {model}'
        self.model = model
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip('/'), transport=transport, timeout=120, trust_env=False,
            headers={'Authorization': f'Bearer {api_key}'})

    async def complete(self, task, system, payload):
        response = await self.client.post('/chat/completions', json={
            'model': self.model, 'max_tokens': MAX_TOKENS,
            'messages': [{'role': 'system', 'content': system},
                         {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]})
        response.raise_for_status()
        return response.json()['choices'][0]['message']['content']


def build_llm(settings) -> LLMClient:
    if settings.llm_provider == 'anthropic':
        return AnthropicLLM(settings.llm_api_key.get_secret_value(), settings.llm_model)
    if settings.llm_provider == 'openai':
        return OpenAICompatibleLLM(settings.llm_api_key.get_secret_value(), settings.llm_model, settings.llm_base_url)
    return MockLLM(settings.mock_llm_delay_ms)
