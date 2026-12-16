"""Measure classification accuracy on the labeled fixtures with the configured LLM provider.

    uv run python scripts/evaluate.py
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings
from app.llm import build_llm
from app.sources import FIXTURES
from app.triage import classify


async def main():
    settings = Settings()
    llm = build_llm(settings)
    records = json.loads(FIXTURES.read_text(encoding='utf-8'))
    correct = 0
    for record in records:
        result = await classify(llm, record)
        match = result.category == record['expected_category']
        correct += match
        print(f"{'OK ' if match else 'NG '} {record['external_id']} expected={record['expected_category']} "
              f"actual={result.category} confidence={result.confidence:.2f}")
    print(f'{llm.label}: {correct}/{len(records)} correct')


if __name__ == '__main__':
    asyncio.run(main())
