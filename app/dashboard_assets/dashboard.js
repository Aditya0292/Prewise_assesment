'use strict';
const SVG_NS = 'http://www.w3.org/2000/svg';
const RING_CIRCUMFERENCE = 2 * Math.PI * 64;
const el = id => document.getElementById(id);
let token = '', selected = null, data = null, leads = [], refreshId = 0;

const make = (tag, text = '', className = '') => {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
};
const svgEl = (tag, attrs = {}, text = '') => {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  if (text) node.textContent = text;
  return node;
};
const append = (parent, ...nodes) => parent.append(...nodes);
const empty = text => make('p', text, 'empty');
const button = (text, fn, cls = '') => {
  const node = make('button', text, cls);
  node.type = 'button';
  node.addEventListener('click', () => perform(fn, node));
  return node;
};
const pretty = value => String(value ?? '—').replaceAll('_', ' ').toLowerCase();
const percent = value => Number.isFinite(value) ? (value * 100).toFixed(1) + '%' : 'N/A';
const short = id => String(id).slice(0, 8);
const decode = value => String(value ?? '').replace(/&(?:amp|lt|gt|quot|#x27);/g, match => ({
  '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#x27;': "'"
})[match]);

async function api(path, body) {
  const response = await fetch('/reviewer' + path, {
    headers: { Authorization: 'Bearer ' + token, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
    ...(body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) }),
    cache: 'no-store'
  });
  if (!response.ok) throw new Error(
    response.status === 401 ? 'Invalid or expired reviewer token.'
      : response.status === 409 ? 'Data changed. Refresh and try again.'
        : response.status === 403 ? 'This action requires permission.'
          : 'Request failed (' + response.status + ').'
  );
  return response.json();
}

async function perform(fn, target) {
  if (target) target.disabled = true;
  el('status').textContent = 'Working…';
  try { await fn(); el('status').textContent = ''; }
  catch (error) { el('status').textContent = error.message; }
  finally { if (target && target.isConnected) target.disabled = false; }
}

function setRing(ratio, valueText, labelText) {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
  el('ring-progress').setAttribute('stroke-dashoffset', (RING_CIRCUMFERENCE * (1 - clamped)).toFixed(2));
  el('ring-value').textContent = valueText;
  el('ring-label').textContent = labelText;
}

function renderEvalChart(evaluations) {
  const box = el('eval-chart');
  box.replaceChildren();
  if (!evaluations.length) return;
  const latest = evaluations[evaluations.length - 1];
  el('eval-headline').textContent = percent(latest.accuracy);
  el('tick-eval').textContent = percent(latest.accuracy);
  el('tick-recall').textContent = percent(latest.hot_recall);
  setRing(latest.hot_recall ?? 0, percent(latest.hot_recall), 'HOT RECALL');

  const bars = [];
  for (const item of evaluations) {
    bars.push({ label: item.variant + ' ACC', val: item.accuracy ?? 0, active: false });
    bars.push({ label: item.variant + ' RTE', val: item.routing ?? 0, active: item.variant === 'B' });
  }
  const svg = svgEl('svg', { viewBox: '0 0 240 120', role: 'img' });
  const count = bars.length || 1;
  const slot = 240 / count;
  const barW = Math.min(34, slot - 12);
  bars.forEach((b, idx) => {
    const h = Math.max(8, Math.round(b.val * 78));
    const x = Math.round(idx * slot + (slot - barW) / 2);
    const y = 96 - h;
    svg.append(
      svgEl('rect', { x, y, width: barW, height: h, class: b.active ? 'bar-slate' : 'bar-stone' }),
      svgEl('text', { x: x + barW / 2, y: Math.max(11, y - 5), class: 'bar-top' }, percent(b.val)),
      svgEl('text', { x: x + barW / 2, y: 112, class: 'bar-label' }, b.label)
    );
  });
  box.append(svg);
}

function renderLeads() {
  const filtered = leads.filter(lead => !el('filter').value || lead.state === el('filter').value);
  el('leads').replaceChildren();
  if (!filtered.length) append(el('leads'), empty('No matching owned leads.'));
  for (const lead of filtered) {
    const item = make('div', '', 'item row');
    const copy = make('div');
    append(copy, make('strong', 'Lead ' + short(lead.id)), make('div', pretty(lead.state) + ' · ' + lead.original_source, 'small'));
    append(item, copy, button('Open', () => openLead(lead.id)));
    append(el('leads'), item);
  }
}

async function refresh() {
  const current = ++refreshId;
  const [dashboard, queue, owned] = await Promise.all([api('/dashboard'), api('/reviews'), api('/leads')]);
  if (current !== refreshId) return;
  data = dashboard;
  leads = owned;
  el('workspace').hidden = false;
  el('login').hidden = true;
  el('mode').textContent = dashboard.mode;
  el('refresh').disabled = false;
  el('signout').disabled = false;
  el('reviewer-chip').textContent = 'REVIEWER · ' + short(dashboard.reviewer_id);
  el('freshness').textContent = 'Updated ' + new Date(dashboard.as_of).toLocaleString() + ' · Reviewer ' + short(dashboard.reviewer_id);
  el('lead-count').textContent = owned.length;
  el('review-count').textContent = queue.length;
  el('job-count').textContent = dashboard.failed_jobs.length;
  el('policy-name').textContent = dashboard.policy.version;
  el('policy-name').title = dashboard.policy.version;
  el('tick-rubric').textContent = dashboard.policy.version;
  el('tick-thresholds').textContent = dashboard.policy.warm_min + ' / ' + dashboard.policy.hot_min;
  el('rubric-bar').setAttribute('width', String(Math.round((dashboard.policy.hot_min || 75) * 2)));
  el('policy-panel').hidden = !dashboard.policy_admin;

  el('reviews').replaceChildren();
  if (!queue.length) append(el('reviews'), empty('No active reviews.'));
  for (const review of queue) {
    const item = make('div', '', 'item row'), copy = make('div');
    append(copy, make('strong', pretty(review.urgency) + ' review'), make('div', review.reasons.map(pretty).join(', '), 'small'));
    const act = review.state === 'CLAIMED'
      ? button('Open', () => openLead(review.lead_id))
      : button('Claim', async () => {
        await api('/reviews/' + review.id + '/claim', { expected_version: review.conversation_version });
        selected = review.lead_id;
        await refresh();
      }, 'primary');
    append(item, copy, act);
    append(el('reviews'), item);
  }
  renderLeads();

  el('jobs').replaceChildren();
  if (!dashboard.failed_jobs.length) append(el('jobs'), empty('No failed jobs assigned to you.'));
  for (const job of dashboard.failed_jobs) {
    const item = make('div', '', 'item row');
    append(item, make('span', pretty(job.kind) + ' · ' + pretty(job.state)), button('Inspect', () => openLead(job.lead_id)));
    append(el('jobs'), item);
  }

  el('evaluation').replaceChildren();
  if (!dashboard.evaluation.length) {
    el('eval-headline').textContent = '—';
    setRing(0, '—', 'HOT RECALL');
    append(el('evaluation'), empty('No aggregate evaluation report available.'));
  } else {
    renderEvalChart(dashboard.evaluation);
    for (const evaluation of dashboard.evaluation) {
      const item = make('div', '', 'item');
      append(
        item,
        make('strong', 'Variant ' + evaluation.variant + ' · ' + evaluation.mode),
        make('p', evaluation.n + ' leads · Accuracy ' + percent(evaluation.accuracy) + ' · Hot recall ' + percent(evaluation.hot_recall) + ' · Routing ' + percent(evaluation.routing))
      );
      append(el('evaluation'), item);
    }
  }
  if (selected) await openLead(selected);
}

async function openLead(id) {
  selected = id;
  const target = el('detail');
  target.replaceChildren(empty('Loading lead…'));
  const lead = await api('/leads/' + id);
  if (selected !== id) return;
  target.replaceChildren();
  append(
    target,
    make('h3', 'Lead ' + short(lead.id)),
    make('p', pretty(lead.state) + ' · ' + lead.original_source + ' · Owner ' + short(lead.owner_id) + ' · Consent ' + pretty(lead.consent))
  );
  if (lead.consent !== 'SUPPRESSED') {
    append(target, button('Record opt-out', async () => {
      await api('/leads/' + id + '/opt-out', { expected_version: lead.conversation_version });
      await refresh();
    }, 'danger'));
  }
  const decision = lead.decision;
  if (decision) {
    setRing(Number(decision.score) / 100, String(decision.score), decision.label + ' SCORE');
    append(
      target,
      make('h3', 'Decision'),
      make('div', decision.score + ' / 100 · ' + decision.label, 'score'),
      make('p', 'Confidence ' + percent(Number(decision.confidence)) + ' · ' + decision.policy_version + ' · ' + pretty(decision.action)),
      make('p', decision.reason)
    );
    const points = make('div', '', 'points');
    for (const [name, component] of Object.entries(decision.components || {})) {
      const point = make('div', '', 'point');
      append(point, make('strong', pretty(name) + ' · ' + component.points), make('span', component.quote || 'No evidence', 'small'));
      append(points, point);
    }
    append(target, points);
    const form = make('form', '', 'feedback-form');
    const choice = make('select');
    for (const label of ['HOT', 'WARM', 'COLD']) if (label !== decision.label) choice.append(make('option', label));
    choice.setAttribute('aria-label', 'Corrected label');
    const reason = make('textarea');
    reason.placeholder = 'Reason for correction';
    reason.required = true;
    reason.minLength = 5;
    reason.maxLength = 500;
    reason.setAttribute('aria-label', 'Correction reason');
    const submit = make('button', 'Submit correction', 'primary');
    form.addEventListener('submit', event => {
      event.preventDefault();
      perform(async () => {
        await api('/leads/' + id + '/feedback', {
          decision_id: decision.id,
          expected_version: lead.conversation_version,
          corrected_label: choice.value,
          reason: reason.value
        });
        await refresh();
      }, submit);
    });
    append(form, choice, reason, submit);
    append(target, make('h3', 'Feedback'), form);
  } else {
    append(target, empty('No decision recorded yet.'));
  }

  for (const feedback of lead.feedback || []) {
    const item = make('div', '', 'item');
    append(item, make('strong', feedback.corrected_label + ' · ' + (feedback.approved_at ? 'Approved' : 'Pending approval')), make('p', feedback.reason));
    if (data.policy_admin && !feedback.approved_at) {
      append(item, button('Approve correction', async () => {
        await api('/feedback/' + feedback.id + '/approve', { expected_version: lead.conversation_version });
        await refresh();
      }));
    }
    append(target, item);
  }

  append(target, make('h3', 'Conversation'));
  for (const message of [...lead.messages].reverse()) {
    const bubble = make('div', '', 'bubble');
    append(bubble, make('div', message.role + ' · ' + message.source + ' · ' + new Date(message.created_at).toLocaleString(), 'small'), make('div', decode(message.body_escaped)));
    append(target, bubble);
  }
  if (!lead.messages.length) append(target, empty('No conversation messages.'));
  append(target, make('h3', 'Failed jobs'));
  for (const job of lead.failed_jobs || []) append(target, make('p', pretty(job.kind) + ' · ' + pretty(job.state) + ' · ' + job.attempts + ' attempts'));
  if (!lead.failed_jobs?.length) append(target, empty('No failed jobs for this lead.'));
}

el('login-form').addEventListener('submit', event => {
  event.preventDefault();
  token = el('token').value;
  el('token').value = '';
  perform(refresh, event.submitter);
});
el('refresh').addEventListener('click', () => perform(refresh, el('refresh')));
el('filter').addEventListener('change', renderLeads);
el('signout').addEventListener('click', () => {
  token = ''; selected = null; data = null; leads = []; ++refreshId; location.reload();
});
el('policy-form').addEventListener('submit', event => {
  event.preventDefault();
  perform(async () => {
    const result = await api('/policies', { warm_min: Number(el('warm').value), hot_min: Number(el('hot').value) });
    const box = el('comparison');
    box.replaceChildren(make('p', result.baseline_correct + '/' + result.support + ' baseline → ' + result.candidate_correct + '/' + result.support + ' candidate · ' + result.regressions + ' regressions'));
    if (result.candidate_correct > result.baseline_correct && !result.regressions) {
      append(box, button('Promote policy', async () => {
        await api('/policies/' + result.version + '/promote', {});
        box.replaceChildren(make('p', 'Policy promoted.'));
        await refresh();
      }, 'primary'));
    }
  }, event.submitter);
});
