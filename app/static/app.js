// Email content is untrusted: it only ever reaches the DOM through text nodes.
const CATEGORY = { interview: '面接案内', document_request: '書類依頼', offer: '内定', rejection: '不採用', scout: 'スカウト', other: 'その他' };
const STATUS = { queued: '待機中', processing: 'AI処理中', awaiting_approval: '承認待ち', delivering: '受け渡し中', approved: '承認済み', rejected: '却下', no_reply_needed: '返信不要', reviewed: '確認済み', needs_manual: '要手動対応' };
const FILTERS = [
  ['all', 'すべて', () => true],
  ['awaiting', '承認待ち', m => m.status === 'awaiting_approval'],
  ['no_reply', '返信不要', m => m.status === 'no_reply_needed'],
  ['done', '完了', m => ['approved', 'rejected', 'reviewed'].includes(m.status)],
  ['manual', '要手動', m => m.status === 'needs_manual'],
];
const WARNING = {
  injection_suspected: ['プロンプトインジェクションの疑い', 'メール本文にAI宛の指示らしき文があります。状態の変更と送信はコード側で止めています。下書きの内容を確認してください。'],
  low_confidence: ['分類の確信度が低いメールです', '自動で返信不要にはせず、人間の判断に回しています。'],
  unverified_link: ['元のメールにないリンクやアドレスがあります', 'AIが追加した可能性があります。不要なら削除してください。'],
};
const ACTION = { fetched: 'メールを取得', processing_started: '処理を開始', summarized: '要約を作成', classified: '分類を実行', draft_created: '返信案を作成', no_reply_needed: '返信不要と判定', approval_started: '承認操作を開始', approved: '返信案を承認', rejected: '返信案を却下', reviewed: '確認済みにした', retry_requested: '再処理を依頼', processing_failed: '処理に失敗', delivery_failed: '受け渡しに失敗', notify_failed: '通知に失敗' };
const ACTOR = { system: 'システム', ai: 'AI', human: '人間' };
const ERROR = { draft_has_placeholder: '「【要確認」の箇所が残っています', message_state_changed: 'このメールは別の操作で更新されました', delivery_failed: '受け渡しに失敗しました。承認待ちに戻しています', mail_fetch_failed: 'メールを取得できませんでした', cross_origin_request: '別サイトからの操作は受け付けません' };
const PLACEHOLDER = /【要確認/;

const state = { status: null, messages: [], filter: 'all', selectedId: null, detail: null, renderedKey: null, renderedId: null, pollTimer: null };
const $ = id => document.getElementById(id);

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat().filter(child => child != null && child !== false));
  return node;
}

async function api(path, options = {}) {
  const response = await fetch('/api' + path, options.body === undefined ? { method: options.method } : {
    method: options.method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options.body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(ERROR[data.detail] || '処理に失敗しました');
  return data;
}

function toast(text) {
  const node = $('toast');
  node.textContent = text;
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 4000);
}

function formatTime(iso, withYear = false) {
  const options = { timeZone: 'Asia/Tokyo', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' };
  if (withYear) options.year = 'numeric';
  return new Date(iso).toLocaleString('ja-JP', options);
}

function statusChip(status) {
  const kind = { awaiting_approval: 'awaiting', needs_manual: 'fail', processing: 'busy', queued: 'busy', delivering: 'busy' }[status] || '';
  return h('span', { class: 'chip ' + kind }, STATUS[status] || status);
}

function renderRuntime() {
  const { status } = state;
  if (!status) return;
  const delivery = status.delivery === 'simulated' ? 'シミュレーション（送信なし）' : 'Gmail下書き（送信なし）';
  $('runtime').replaceChildren(...[['LLM', status.llm], ['メール', status.source], ['承認後の処理', delivery]].map(
    ([term, value]) => h('div', {}, h('dt', {}, term), h('dd', {}, value))));
  $('reset').hidden = !status.demo || !state.messages.length;
  $('sync').disabled = status.processing;
  $('sync').textContent = status.processing ? 'AIが処理中…' : 'メールを取得';
}

function renderFilters() {
  $('filters').replaceChildren(...FILTERS.map(([key, label, test]) => h('button', {
    type: 'button', class: 'filter', 'aria-pressed': String(state.filter === key),
    onclick: () => { state.filter = key; renderFilters(); renderList(); },
  }, `${label} ${state.messages.filter(test).length}`)));
}

function renderList() {
  const test = FILTERS.find(([key]) => key === state.filter)[2];
  const visible = state.messages.filter(test);
  $('messages').replaceChildren(...(visible.length ? visible.map(message => h('li', {}, h('button', {
    type: 'button', class: 'message-item', 'aria-current': String(message.id === state.selectedId),
    onclick: () => { location.hash = `#/m/${message.id}`; },
  },
    h('span', { class: 'item-subject' }, message.subject),
    h('span', { class: 'item-sender' }, message.sender),
    h('span', { class: 'item-meta' },
      statusChip(message.status),
      message.category && h('span', { class: 'chip' }, CATEGORY[message.category]),
      message.warnings.length > 0 && h('span', { class: 'chip warn' }, '要注意'),
      message.deadline && message.deadline !== '記載なし' && h('span', { class: 'chip' }, `期限 ${message.deadline}`)),
  ))) : [h('li', { class: 'list-empty' }, 'この条件のメールはありません')]));
}

function renderWelcome() {
  $('detail').replaceChildren(h('div', { class: 'welcome' },
    h('h2', {}, '架空の転職メール7通で、AIと人間の分担を試せます'),
    h('p', {}, '実在の人物やメールは使っていません。APIキーも不要です。'),
    h('ol', { class: 'flow' }, [
      ['メール取得', '重複を除いて取り込みます'],
      ['AI要約', '要点、返信期限、次の対応を抽出します'],
      ['分類', '面接案内や不採用などに分けます'],
      ['返信案', '不明な事実は【要確認】として残します'],
      ['人間の承認', '修正、承認、却下は人間だけが行います'],
    ].map(([title, text]) => h('li', {}, h('div', {}, title, h('span', {}, text))))),
    h('button', { type: 'button', class: 'button primary', onclick: sync }, 'メールを取得して始める')));
}

function stepStates(m) {
  const failed = m.status === 'needs_manual';
  const noReply = ['no_reply_needed', 'reviewed'].includes(m.status);
  const stage = (done, active) => done ? 'done' : m.current_step === active ? 'current' : failed && !done ? 'failed' : 'pending';
  let approval = 'pending';
  if (['awaiting_approval', 'delivering'].includes(m.status)) approval = 'current';
  if (['approved', 'rejected'].includes(m.status)) approval = 'done';
  if (noReply) approval = 'skipped';
  return [
    ['取得', 'done'],
    ['要約', stage(m.summary, 'summarize')],
    ['分類', stage(m.category, 'classify')],
    ['返信案', noReply ? 'skipped' : stage(m.ai_draft, 'draft')],
    ['承認', approval],
  ];
}

function renderWarnings(m) {
  return m.warnings.map(warning => {
    const [title, text] = WARNING[warning.code] || [warning.code, ''];
    return h('div', { class: 'alert', role: 'alert' }, h('strong', {}, title), h('p', {}, text),
      warning.code !== 'low_confidence' && warning.detail.map(line => h('code', {}, line)));
  });
}

function renderAnalysis(m) {
  const facts = [];
  if (m.category) {
    facts.push(['分類', h('span', { class: 'category-line' }, h('span', { class: 'chip' }, CATEGORY[m.category]),
      `確信度 ${Math.round(m.confidence * 100)}%`)]);
    facts.push(['判定理由', m.category_reason]);
  }
  if (m.summary) facts.push(['要約', m.summary], ['返信期限', m.deadline], ['次の対応', m.next_action]);
  return h('section', { class: 'card' }, h('h3', {}, 'AIの判定'),
    facts.length ? h('dl', { class: 'facts' }, facts.map(([term, value]) => h('div', {}, h('dt', {}, term), h('dd', {}, value))))
      : h('p', { class: 'note' }, m.status === 'needs_manual' ? '判定結果はありません' : '処理を待っています…'));
}

function renderDraftEditor(m) {
  const input = h('textarea', { class: 'draft-input', id: 'draft-body', 'aria-label': '返信案の本文', maxlength: '5000' });
  input.value = m.ai_draft;
  const hint = h('p', { class: 'draft-hint' });
  const reason = h('input', { class: 'reject-reason', 'aria-label': '却下の理由（任意）', placeholder: '却下の理由（任意）', maxlength: '500' });
  const label = state.status?.delivery === 'simulated' ? '承認して送信箱へ' : '承認してGmail下書きを作成';
  const approve = h('button', { type: 'button', class: 'button primary', id: 'approve', onclick: () => act(m.id, 'approve', { body: input.value }, '承認しました') }, label);
  const reject = h('button', { type: 'button', class: 'button danger', id: 'reject', onclick: () => act(m.id, 'reject', { reason: reason.value }, '却下しました') }, '却下');
  const check = () => {
    const blocked = PLACEHOLDER.test(input.value);
    approve.disabled = blocked || !input.value.trim();
    hint.textContent = blocked ? '「【要確認】」の箇所を埋めると承認できます' : '';
  };
  input.addEventListener('input', check);
  check();
  return h('section', { class: 'card' },
    h('div', { class: 'card-heading' }, h('h3', {}, 'AIの返信案（編集できます）'), h('span', { class: 'note' }, 'このアプリにメール送信機能はありません')),
    h('p', { class: 'draft-to' }, `宛先: ${m.recipient}（元のメールの差出人に固定）`),
    input, hint, h('div', { class: 'draft-actions' }, approve, reject, reason));
}

function renderOutcome(m) {
  if (m.status === 'approved' && m.outbox) {
    const text = m.outbox.delivery === 'simulated' ? '承認済み: 送信箱に保存しました（実際には送信していません）' : '承認済み: Gmailに下書きを作成しました（送信はしていません）';
    return h('section', { class: 'card' }, h('h3', {}, '承認した返信'), h('p', { class: 'result' }, text),
      h('p', { class: 'draft-to' }, `宛先: ${m.outbox.recipient} / 件名: ${m.outbox.subject}`), h('pre', { class: 'mail-body' }, m.outbox.body));
  }
  if (m.status === 'rejected') return h('section', { class: 'card' }, h('h3', {}, '却下した返信案'), h('pre', { class: 'mail-body' }, m.ai_draft));
  if (m.status === 'no_reply_needed') {
    return h('section', { class: 'card' }, h('h3', {}, '返信不要と判定'), h('p', { class: 'note' }, '分類の結果、返信案は作成していません。内容を確認してください。'),
      h('div', { class: 'draft-actions' }, h('button', { type: 'button', class: 'button primary', onclick: () => act(m.id, 'acknowledge', undefined, '確認済みにしました') }, '確認済みにする')));
  }
  if (m.status === 'needs_manual') {
    return h('div', { class: 'alert fail', role: 'alert' }, h('strong', {}, 'AIの処理に失敗しました'),
      h('p', {}, `状態は変更していません。原因: ${m.error}`),
      h('div', { class: 'draft-actions' }, h('button', { type: 'button', class: 'button', onclick: () => act(m.id, 'retry', undefined, '再処理を開始しました') }, '再処理')));
  }
  return null;
}

function eventDetail(event) {
  const { detail } = event;
  if (event.action === 'classified') return `${CATEGORY[detail.category]}（${Math.round(detail.confidence * 100)}%）`;
  if (event.action === 'approved') return detail.edited ? 'AI案を修正して承認' : '修正なしで承認';
  if (event.action === 'rejected') return detail.reason || '';
  return detail.error || '';
}

function renderDetail() {
  const m = state.detail;
  const workspace = $('workspace');
  workspace.classList.toggle('empty', !state.messages.length);
  workspace.classList.toggle('has-selection', Boolean(m));
  if (!state.messages.length) { state.renderedKey = 'welcome'; renderWelcome(); return; }
  if (!m) { state.renderedKey = null; $('detail').replaceChildren(h('p', { class: 'list-empty' }, 'メールを選んでください')); return; }
  state.renderedKey = `${m.id}:${m.updated_at}`;
  // A new message starts from the top, where its warnings are.
  if (state.renderedId !== m.id) { $('detail').scrollTop = 0; scrollTo(0, 0); }
  state.renderedId = m.id;
  $('detail').replaceChildren(h('div', { class: 'detail-inner' },
    h('button', { type: 'button', class: 'button back', onclick: () => { location.hash = ''; } }, '← 一覧へ'),
    h('div', { class: 'detail-head' }, h('h2', {}, m.subject), h('p', {}, `${m.sender} ・ ${formatTime(m.received_at, true)}`)),
    h('ol', { class: 'stepper', 'aria-label': '処理の進み具合' }, stepStates(m).map(([label, s]) => h('li', { class: 'step ' + s, 'aria-current': s === 'current' ? 'step' : false }, label))),
    renderWarnings(m),
    h('div', { class: 'columns' }, renderAnalysis(m),
      h('section', { class: 'card' }, h('div', { class: 'card-heading' }, h('h3', {}, '元のメール'), h('span', { class: 'note' }, '外部データとして扱います')),
        h('pre', { class: 'mail-body' }, m.body))),
    m.status === 'awaiting_approval' && renderDraftEditor(m),
    renderOutcome(m),
    h('section', { class: 'card' }, h('h3', {}, '監査ログ'), h('ol', { class: 'timeline' }, m.events.map(event => h('li', {},
      h('time', { datetime: event.created_at }, formatTime(event.created_at)),
      h('span', { class: 'actor ' + event.actor }, ACTOR[event.actor]),
      h('span', {}, [ACTION[event.action] || event.action, eventDetail(event) && ` ・ ${eventDetail(event)}`].filter(Boolean).join(''))))))));
}

function selectedFromHash() {
  const match = location.hash.match(/^#\/m\/(\d+)$/);
  return match ? Number(match[1]) : null;
}

async function refresh() {
  [state.status, state.messages] = await Promise.all([api('/status'), api('/messages')]);
  state.selectedId = selectedFromHash();
  if (state.selectedId === null && state.messages.length && matchMedia('(min-width: 861px)').matches) {
    const first = state.messages.find(m => m.status === 'awaiting_approval') || state.messages[0];
    state.selectedId = first.id;
  }
  const row = state.messages.find(m => m.id === state.selectedId);
  if (!row) { state.selectedId = null; state.detail = null; }
  renderRuntime();
  renderFilters();
  renderList();
  // Re-rendering only on a real change keeps an in-progress edit in the textarea.
  const key = row ? `${row.id}:${row.updated_at}` : state.messages.length ? null : 'welcome';
  if (key !== state.renderedKey || !row) {
    if (row) state.detail = await api(`/messages/${row.id}`);
    renderDetail();
  }
  clearTimeout(state.pollTimer);
  if (state.status.processing) state.pollTimer = setTimeout(() => refresh().catch(showError), 500);
}

function showError(error) { toast(error.message); }

async function sync() {
  try {
    const { inserted } = await api('/mail/sync', { method: 'POST' });
    if (!inserted) toast('新しいメールはありません');
    await refresh();
  } catch (error) { showError(error); }
}

async function act(id, action, body, message) {
  try {
    await api(`/messages/${id}/${action}`, { method: 'POST', body });
    toast(message);
    // Stay on this message so the outcome is visible instead of jumping to the next one.
    history.replaceState(null, '', `#/m/${id}`);
    state.renderedKey = null;
    await refresh();
  } catch (error) { showError(error); state.renderedKey = null; await refresh().catch(showError); }
}

$('sync').addEventListener('click', sync);
$('reset').addEventListener('click', async () => {
  try {
    await api('/demo/reset', { method: 'POST' });
    state.detail = null; state.renderedKey = null;
    history.replaceState(null, '', location.pathname);
    await refresh();
  } catch (error) { showError(error); }
});
addEventListener('hashchange', () => { state.renderedKey = null; refresh().catch(showError); });
refresh().catch(showError);
