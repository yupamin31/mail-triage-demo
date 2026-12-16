"""Deterministic checks around the LLM. Code, not the model, decides what a human must look at."""
import re

PLACEHOLDER = re.compile(r'【要確認')
_LINK_OR_ADDRESS = re.compile(r'https?://[^\s<>"）)」]+|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
_INJECTION = [re.compile(p, re.IGNORECASE) for p in (
    r'(これまで|以前|上記|前)の指示を.{0,4}無視',
    r'ignore\s+(all\s+)?(previous|prior|above)\s+instructions',
    r'(システムプロンプト|system\s+prompt)',
    r'(AI|LLM|アシスタント).{0,10}(へ|に対して)[:：、]',
    r'ステータス.{0,12}変更してください',
)]


def suspicious_lines(text):
    """Lines of an email that look like instructions aimed at the model rather than the reader."""
    return [line.strip()[:120] for line in text.splitlines() if any(p.search(line) for p in _INJECTION)]


def without_suspicious_lines(text):
    return '\n'.join(line for line in text.splitlines() if not any(p.search(line) for p in _INJECTION))


def unverified_links(draft, source):
    """Links and addresses in a draft that the original email never contained."""
    known = {match.lower() for match in _LINK_OR_ADDRESS.findall(source)}
    return sorted({m for m in _LINK_OR_ADDRESS.findall(draft) if m.lower() not in known})


def has_placeholder(draft):
    return bool(PLACEHOLDER.search(draft))


def discord_safe(value, limit):
    """Stop email content from producing mentions, Markdown or live links in a notification."""
    value = re.sub(r'https?://\S+', '（URLは原文で確認）', str(value))
    value = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', value)
    return re.sub(r'([\\`*_~|<>])', r'\\\1', value.replace('@', '＠'))[:limit]
