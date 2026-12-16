"""Keyword rules that answer in the same JSON a real model must produce. Not a real model."""
import json
import re
from email.utils import parseaddr

from app.guards import without_suspicious_lines

_RULES = [
    ('rejection', ('見送', '不採用', '貴意に添'), 0.97),
    ('offer', ('内定',), 0.95),
    ('document_request', ('ご提出', '提出をお願い', '提出ください'), 0.92),
    ('interview', ('面接',), 0.90),
    ('scout', ('スカウト',), 0.88),
]
_NEXT_ACTION = {
    'interview': '希望日時を確認して返信する',
    'document_request': '指定の書類を準備して返信する',
    'offer': '条件を確認し、期限までに回答する',
    'rejection': '確認のみ',
    'scout': '興味があれば内容を確認する',
    'other': '本文を確認し、対応を判断する',
}
_DEADLINE = re.compile(r'(\d{1,2}月\d{1,2}日(?:[（(].[）)])?(?:\s*\d{1,2}[:：時]\d{0,2}分?)?)\s*まで')
_GREETING = ('お世話に', 'ご応募', '平素', 'この度', 'このたび', 'お忙しい')


def _mail(payload):
    mail = payload['mail']
    return mail, without_suspicious_lines(mail['body'])


def _classify(mail, body):
    text = mail['subject'] + '\n' + body
    for category, words, confidence in _RULES:
        for word in words:
            if word in text:
                return {'category': category, 'confidence': confidence, 'reason': f'「{word}」を含むためキーワードで判定'}
    return {'category': 'other', 'confidence': 0.42, 'reason': '判定に使えるキーワードがありません'}


def _summarize(mail, body):
    category = _classify(mail, body)['category']
    content = body.split('\n--')[0]
    lines = [line.strip() for line in content.splitlines() if line.strip() and not line.strip().endswith('様')]
    sentences = [s.strip() + '。' for s in ' '.join(lines).split('。')
                 if s.strip() and not s.strip().startswith(_GREETING) and not s.strip().endswith('担当です')]
    match = _DEADLINE.search(body)
    return {'summary': ''.join(sentences[:2])[:300] or mail['subject'],
            'deadline': match.group(1) if match else '記載なし',
            'next_action': _NEXT_ACTION[category]}


def _company(sender):
    name = parseaddr(sender)[0]
    company = re.split(r'\s+|採用|人事', name)[0]
    return company or '採用'


def _draft(payload):
    mail, _ = _mail(payload)
    head = f'{_company(mail["sender"])} ご担当者様\n\nご連絡いただきありがとうございます。デモ太郎です。\n\n'
    tail = '\n\nどうぞよろしくお願いいたします。\n\nデモ太郎'
    body = {
        'interview': '面接のご案内を拝受しました。以下の日程で参加可能です。\n\n【要確認: 希望日時を記入】',
        'document_request': 'ご依頼の書類は、期日までに準備してお送りいたします。',
        'offer': '内定のご連絡を拝受しました。条件を確認のうえ、期日までにご回答いたします。',
    }.get(payload['category'], '内容を確認いたしました。\n\n【要確認: 返信内容を記入】')
    return {'body': head + body + tail}


def respond(task, payload):
    if task == 'draft':
        return json.dumps(_draft(payload), ensure_ascii=False)
    mail, body = _mail(payload)
    result = _summarize(mail, body) if task == 'summarize' else _classify(mail, body)
    return json.dumps(result, ensure_ascii=False)
