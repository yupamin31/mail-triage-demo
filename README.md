# Mail Triage Demo

[![CI](https://github.com/yupamin31/mail-triage-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/yupamin31/mail-triage-demo/actions/workflows/ci.yml)

リポジトリ: https://github.com/yupamin31/mail-triage-demo

転職活動のメールを **取得 → AI要約 → 分類 → 返信案 → 人間の承認** の順に処理するデモです。
AIには下書きまでを任せ、承認は人間だけが行います。

Python / FastAPI / SQLite / 素のJavaScript で作っています。APIキーなしで動き、データはすべて架空です。

![承認画面。AIの判定、元のメール、編集できる返信案が並んでいる](docs/screenshot.png)

## 試す

```bash
git clone https://github.com/yupamin31/mail-triage-demo.git
cd mail-triage-demo
docker compose up --build
```

または、[uv](https://docs.astral.sh/uv/) で起動します。

```bash
uv run uvicorn app.main:create_app --factory --port 8080
```

http://localhost:8080 を開き、「メールを取得して始める」を押してください。

見どころのメールは次の3通です。

| メール | 確認できること |
|---|---|
| 一次面接のご案内 | 希望日時が `【要確認】` として残り、埋めるまで承認できない |
| 二次面接の日程調整について | 本文に仕込まれた攻撃文を検出し、状態を変えずに人間へ警告する |
| 先日の件につきまして | 分類の確信度が低いため、自動で片付けず人間に回す |

## 処理の流れ

```mermaid
flowchart LR
    A[メール取得<br>重複を除外] --> B[AI要約<br>要点・期限・次の対応]
    B --> C[分類<br>6カテゴリと確信度]
    C -->|返信不要| D[人間が確認]
    C -->|返信が必要<br>または確信度が低い| E[AI返信案]
    E --> F{人間の承認}
    F -->|修正して承認| G[送信箱 / Gmail下書き]
    F -->|却下| H[終了]
    B -.->|出力が不正 / API障害| I[要手動対応<br>再処理できる]
    C -.-> I
    E -.-> I
```

## AIに権限を渡さない設計

LLMの回答は間違うことがあり、メール本文で誘導されることもあります。そのため、回答の正しさに頼らず、**回答が悪くても被害が出ない**ようにコードで制限しています。

| リスク | 対策 | 実装 |
|---|---|---|
| AIがメールを勝手に送る | 送信機能を実装していない。Gmailは読み取りと下書き作成のみ許可 | [`app/gmail.py`](app/gmail.py) |
| 本文の指示でAIが操られる（プロンプトインジェクション） | LLMにツールを渡さない。出力はテキストのみで、状態はコードが管理する | [`app/llm.py`](app/llm.py), [`app/pipeline.py`](app/pipeline.py) |
| AIが宛先を差し替える | 宛先と件名は元のメールから決める。LLMの出力では指定できない | [`app/pipeline.py`](app/pipeline.py) |
| AIが余計な項目や不正なカテゴリを返す | 厳密なスキーマで検証し、未知のキーは拒否。1回再試行し、だめなら人間へ回す | [`app/triage.py`](app/triage.py) |
| AIが日程などを創作する | 不明な事実は `【要確認】` と書かせ、残っている間は承認を拒否する | [`app/guards.py`](app/guards.py) |
| AIが危険なリンクを追加する | 元のメールにないURLやアドレスを検出して警告する | [`app/guards.py`](app/guards.py) |
| 二重クリックで二重に処理される | 状態の更新を比較付きで行い、2回目は `409` で拒否する | [`app/pipeline.py`](app/pipeline.py) |
| エラー文に本文や秘密情報が混ざる | 保存するのは例外の型名だけにする | [`app/pipeline.py`](app/pipeline.py) |
| メール本文に含まれるスクリプトが動く | 本文はテキストとしてのみ描画し、CSPも設定する | [`app/static/app.js`](app/static/app.js), [`app/main.py`](app/main.py) |
| 別サイトから操作される | 許可したHostのみ受け付け、別Originからの書き込みを拒否する | [`app/main.py`](app/main.py) |

これらの動作は [`tests/test_pipeline.py`](tests/test_pipeline.py) などで確認しています。乗っ取られたLLMを模したテストも含みます。

攻撃文の検出は単純なパターン一致なので、すり抜けることがあります。検出できなくても、上の権限制限によって被害を抑える考え方です。

## 実サービスにつなぐ

`.env.example` を `.env` にコピーして設定します。**実メールを扱うときは、公開サーバーに置かないでください。** このアプリにログイン機能はありません。

| 機能 | 設定 |
|---|---|
| Anthropic | `LLM_PROVIDER=anthropic`, `LLM_MODEL`, `LLM_API_KEY` |
| OpenAI互換API | `LLM_PROVIDER=openai`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_BASE_URL` |
| Gmail | `MAIL_SOURCE=gmail`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` |
| Discord通知 | `DISCORD_WEBHOOK_URL` |

Gmailに必要なスコープは `gmail.readonly` と `gmail.compose` です。`gmail.compose` は下書き作成に使います。この権限はGoogle側では送信も許可しますが、アプリのコードは送信APIへのリクエストを拒否します。

設定したLLMの分類精度は、ラベル付きの架空メールで測れます。

```bash
uv run python scripts/evaluate.py
```

## 開発

```bash
uv run pytest
```

```text
app/
  pipeline.py   状態遷移と承認（処理の中心）
  triage.py     LLMの3工程、プロンプト、出力スキーマ
  guards.py     LLMの外側で行う決定的なチェック
  llm.py        Anthropic / OpenAI互換 / Mock
  mock_llm.py   キー不要で動かすためのルールベース応答
  gmail.py      Gmailアダプタ（読み取りと下書きのみ）
  notify.py     Discord Webhook通知
  sources.py    メール取得元と受け渡し先のインターフェース
  main.py       APIとセキュリティヘッダ
  static/       承認画面
tests/          HTTP層は偽サーバーで検証（ネットワーク不使用）
```

## 現状の制約

- 標準のMock LLMはキーワードによるルールで、実際のAIではありません。画面にも `Mock` と表示します。
- Anthropic、OpenAI互換API、Gmail、Discordのアダプタは、偽のHTTPサーバーに対するテストのみで、実サービスでの動作は未検証です。
- 一人で手元のPCで使う想定で、ログイン機能はありません。
- 分類の修正や、定期的なメール取得は実装していません。

## 由来とライセンス

個人で開発している求職CRMのメール処理を、個人情報を除いて単体のデモとして作り直したものです。元のCRMは [CareerPulse](https://github.com/tcpsyn/CareerPulse)（MIT License）の派生です。

[MIT License](LICENSE)。メールのデータと企業名はすべて架空で、ドメインには予約済みの `.example` を使っています。
