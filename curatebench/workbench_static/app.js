'use strict';
const $ = (id) => document.getElementById(id);
const esc = (value) =>
  String(value ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
const nice = (value) => String(value || '').replaceAll('_', ' ');
const pct = (n) => (n == null ? '—' : (n * 100).toFixed(1) + '%');
const tracks = { B: 'B · Blind', A1: 'A1 · Gene list', A2: 'A2 · Per gene' };
const settingNames = {
  prompt_version: 'Prompt version', section_mode: 'Article sections', max_input_tokens: 'Input limit',
  temperature: 'Temperature', top_p: 'Top-p', top_k: 'Top-k', seed: 'Seed',
  reasoning_effort: 'Reasoning effort', qwen_enable_thinking: 'Thinking enabled',
  repetition_penalty: 'Repetition penalty', no_repeat_ngram_size: 'No-repeat n-gram size',
  service_tier: 'Service tier', actual_device: 'Device', actual_dtype: 'Precision type',
};
const yesNo = v => v == null ? '—' : v ? 'Yes' : 'No';
const precisePct = v => v == null ? '—' : (v * 100).toFixed(2) + '%';
function compactTable(headers, rows, caption) {
  const cell = v => '<td>' + esc(v ?? '—') + '</td>';
  return `<div class="compact-scroll" tabindex="0" role="region" aria-label="${esc(caption)}">
    <table class="compact-grid" aria-label="${esc(caption)}">
    <thead><tr>${headers.map(k => '<th scope="col">' + esc(k) + '</th>').join('')}</tr></thead>
    <tbody>${rows.map(row => '<tr>' + row.map(cell).join('') + '</tr>').join('')}</tbody></table></div>`;
}
function compareTabs(studies) {
  return `<div class="segments compare-tabs" role="group" aria-label="Comparison scope">
    <button id="single-paper" aria-pressed="${!studies}" ${state.detail ? '' : 'disabled'}>This paper</button>
    <button id="study-reports" aria-pressed="${studies}">Study reports</button></div>`;
}
const labels = { TP: 'Matched', FP: 'No annotation match', FN: 'Missed by AI', UNSCORED: 'Unscored' };
const categories = {
  biological_processes: 'Biological process',
  molecular_functions: 'Molecular function',
  cellular_component: 'Cellular component',
  gene_expression: 'Gene expression',
  relevance_to_disease: 'Disease relevance',
  pathways: 'Pathway',
  interactions: 'Interaction',
  modifiers: 'Modifier',
};
const stages = {
  judge_adjusted_complete: 'Semantic review complete',
  judge_adjusted_partial: 'Partial semantic review',
  deterministic_pre_judge: 'Exact matching only',
  no_candidates_for_review: 'No semantic candidates',
  not_evaluated: 'Unscored',
};
const option = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`;
const field = (label, control) => `<label class="field">${esc(label)}${control}</label>`;
const empty = (text) => `<p class="empty">${esc(text)}</p>`;
const block = (label, text) => `<div><span class="kicker">${esc(label)}</span><p>${esc(text)}</p></div>`;
const normalizeStatus = (s) => (['TP', 'FP', 'FN'].includes(s) ? s : 'UNSCORED');
const state = {
  catalog: null,
  pmid: '',
  run: '',
  view: null,
  detail: null,
  human: null,
  tab: 'facts',
  filter: 'all',
  search: '',
  selected: null,
  annotationFilters: { search: '', category: '', page: 0 },
  seq: 0,
  job: null,
};
const paper = () => state.catalog?.papers.find((p) => p.pmid === state.pmid);
const runs = () => paper()?.runs || [];
const ctx = () => ({ pmid: state.pmid, run: state.run, paper_sha256: state.view.paper_sha256 });
const qs = (params) => new URLSearchParams(params).toString();
async function api(path, payload) {
  const response = await fetch(
    '/api/' + path,
    payload === undefined
      ? {}
      : {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: typeof payload === 'string' ? payload : JSON.stringify(payload),
        },
  );
  const data = await response.json();
  if (!response.ok) throw Error(data.error || 'Request failed');
  return data;
}
function message(text = '', error = false) {
  $('message').textContent = text;
  $('message').className = error ? 'error' : '';
}
function showError(err) {
  const box = $('modal').open ? $('form-error') : null;
  if (box) {
    box.textContent = err.message;
    box.className = 'alert error';
    box.scrollIntoView({ block: 'nearest' });
  } else message(err.message, true);
}
function on(id, event, callback) {
  const el = $(id);
  if (el)
    el.addEventListener(event, (e) =>
      Promise.resolve()
        .then(() => callback(e))
        .catch(showError),
    );
}
function modal(title, body) {
  $('dialog-title').textContent = title;
  $('dialog-body').innerHTML = '<p id="form-error" role="alert" class="alert"></p>' + body;
  if (!$('modal').open) $('modal').showModal();
}
function closeModal() {
  $('modal').close();
}
function form(id, action) {
  $(id).onsubmit = async (e) => {
    e.preventDefault();
    const button = e.submitter;
    if (button) button.disabled = true;
    try {
      await action(e);
    } catch (err) {
      showError(err);
    } finally {
      if (button) button.disabled = false;
    }
  };
}
const refreshCatalog = async () => {
  state.catalog = await api('catalog');
};
// Render a bounded page while searching the full collection. Keep the underlying
// record with each row so filtering cannot change the identity of a selection.
const pageSize = 10;
function choiceList(list, search, entries, choose, include = () => true) {
  const bar = document.createElement('div');
  bar.className = 'choice-pages';
  bar.innerHTML = '<small role="status"></small><button type="button">Previous</button><button type="button">Next</button>';
  list.after(bar);
  const [count, prev, next] = bar.children;
  for (const row of entries)
    row.key = [row.title, row.pmid ? 'PMID ' + row.pmid : row.info, row.search].join(' ').toLowerCase();
  let matches, start;
  function renderPage() {
    const page = matches.slice(start, start + pageSize);
    list.innerHTML = page.length
      ? page.map((row, i) =>
          `<li><button type="button" data-index="${i}" ${row.pmid ? `data-pmid="${esc(row.pmid)}"` : ''}
           ${row.current ? 'aria-current="true"' : ''}>${esc(row.title)}
           ${row.info ? `<small>${esc(row.info)}</small>` : ''}</button></li>`,
        ).join('')
      : '<li class="empty">No matches. Try another search or clear the filters.</li>';
    list.scrollTop = 0;
    const total = matches.length;
    count.textContent = total > 1 ? `${start + 1}–${start + page.length} of ${total}` : total === 1 ? '1 match' : '';
    prev.disabled = start === 0;
    next.disabled = start + pageSize >= total;
    prev.hidden = next.hidden = total <= pageSize;
    bar.hidden = entries.length <= pageSize;
  }
  function filter(initial = false) {
    const words = search.value.trim().toLowerCase().split(/\s+/);
    matches = entries.filter((row) => include(row.item) && words.every((word) => row.key.includes(word)));
    const index = initial ? matches.findIndex((row) => row.current) : 0;
    start = Math.floor(Math.max(0, index) / pageSize) * pageSize;
    renderPage();
    if (initial && index > 0) list.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' });
  }
  prev.onclick = () => { start -= pageSize; renderPage(); };
  next.onclick = () => { start += pageSize; renderPage(); };
  search.oninput = () => filter();
  search.onkeydown = (e) => {
    if (e.isComposing) return;
    if (e.key === 'Enter' && matches.length === 1) {
      // Closing the picker restores focus to the opener before keypress.
      e.preventDefault();
      list.querySelector('button')?.click();
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      list.querySelector('button')?.focus();
    }
  };
  list.onclick = async (e) => {
    const button = e.target.closest('button[data-index]');
    if (!button) return;
    try {
      await choose(matches[start + Number(button.dataset.index)].item);
    } catch (err) {
      showError(err);
    }
  };
  filter(true);
  return () => filter();
}

// Short menus stay native. Long menus use the same searchable list as Choose
// paper. Only a confirmed choice changes the original form or its dependent fields.
function searchableSelect(id, title, describe = () => '') {
  const select = $(id);
  $(id + '-picker')?.remove();
  select.oninvalid = null;
  const longVersion = id === 'run' && select.options.length > 1 && [...select.options].some(
    (opt) => opt.textContent.length > (matchMedia('(max-width: 540px)').matches ? 32 : 55),
  );
  select.hidden = longVersion || select.options.length - Number(select.options[0]?.value === '') > 8;
  if (!select.hidden) return;
  const button = document.createElement('button');
  button.id = id + '-picker';
  button.type = 'button';
  button.className = 'open-picker';
  button.setAttribute('aria-haspopup', 'dialog');
  select.before(button);
  function display() {
    button.textContent = select.selectedOptions[0]?.textContent || title;
    button.setAttribute('aria-label', title + ' · ' + button.textContent);
  }
  display();
  button.onclick = () => {
    const picker = document.createElement('dialog');
    picker.id = 'choice-dialog';
    picker.setAttribute('aria-labelledby', 'choice-title');
    picker.innerHTML = `<div class="dialog-head"><h2 id="choice-title">${esc(title)}</h2>
      <button class="link" type="button">Cancel</button></div>
      <div class="choice-body"><input type="search" autofocus aria-label="Search choices" placeholder="Search by name or ID">
      <ul class="paper-list"></ul></div>`;
    document.body.append(picker);
    picker.querySelector('button').onclick = () => picker.close();
    picker.onclose = () => picker.remove();
    picker.showModal();
    const entries = [...select.options].filter((opt) => !opt.disabled && (!select.required || opt.value))
      .map((opt) => ({ item: opt.value, title: opt.textContent, info: describe(opt.value),
        search: opt.value, current: opt.selected }));
    choiceList(picker.querySelector('ul'), picker.querySelector('input'), entries, (value) => {
      picker.close();
      if (select.value === value) return;
      select.value = value;
      display();
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
  };
  select.oninvalid = (e) => {
    e.preventDefault();
    button.click();
  };
}
function protocol(r) {
  return r.policy === 'exact_first_all_pairs_v2' ? 'v2' : r.policy === 'top_one_v1' ? 'v1' : nice(r.policy);
}
function modelName(r) {
  // A model ID can have different display names across historical and local studies.
  const label = runs().find(v => v.model === r.model && !v.received && v.label && v.label !== v.model)?.label;
  return (label || r.label || r.model)
    .replace(/^[^/ ]+\//, '')
    .replace(/ \((?:Sail|Codex)\)$/i, '')
    .replace(/^Codex CLI \(default model\)/i, 'Unspecified model');
}
const tokenCount = (value) =>
  value == null || value === '' || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('en-US');
const outputLimit = (r) => r?.settings?.max_new_tokens ?? null;
const limitKey = (r) => String(outputLimit(r) ?? 'unknown');
const limitText = (r) => outputLimit(r) == null ? 'Limit unrecorded' : tokenCount(outputLimit(r)) + ' tokens/call';
function limitsFor(pool) {
  const values = [...new Set(pool.map(limitKey))];
  values.sort((a,b) => (Number(a) || Infinity) - (Number(b) || Infinity));
  return values.map((key) => option(key, key === 'unknown' ? 'Not recorded' : tokenCount(key) + ' tokens')).join('');
}
function runDetails(run) {
  const settings = run.settings || {};
  const entries = [
    ['Extraction model', run.model],
    ['Matching policy', protocol(run) || 'Not recorded'],
    ...(run.has_review ? [['Judge model', run.judge_model || 'Not recorded']] : []),
    ['Output limit', limitText(run)],
    ...Object.entries(settingNames).filter(([key]) => settings[key] != null).map(([key, label]) => {
      const value = settings[key];
      return [label, typeof value === 'boolean' ? yesNo(value) : value];
    }),
    ['Run ID', run.run_id],
    ['Result ID', run.id],
  ];
  return entries.map(([label, value]) => '<dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd>').join('');
}
function runLabel(r) {
  const stage = r.has_review ? 'With judge' : 'Exact only';
  return [modelName(r), limitText(r), stage, protocol(r)].join(' · ');
}
// Keep the exact saved version when possible. The catalog already orders results
// by priority, independently of when the files were copied onto this computer.
function matchingRun(pool, cur) {
  if (!cur) return pool[0];
  const signature = (r) => (r.run_id || '').replace(/_(?:b|a1|a2)(?=_|$)/gi, '_track');
  const comparable = (r) => r.policy === cur.policy && r.has_review === cur.has_review;
  const sameLimit = (r) => limitKey(r) === limitKey(cur);
  return (
    pool.find((r) => r.id === cur.id) ||
    pool.find(
      (r) =>
        r.model === cur.model &&
        sameLimit(r) &&
        comparable(r) &&
        signature(r) === signature(cur) &&
        r.received === cur.received &&
        (!r.received || r.label === cur.label),
    ) ||
    pool.find((r) => !r.received && sameLimit(r) && comparable(r) &&
      r.settings?.prompt_version === cur.settings?.prompt_version && r.settings?.section_mode === cur.settings?.section_mode) ||
    pool.find((r) => !r.received && sameLimit(r) && comparable(r)) ||
    pool.find((r) => !r.received && sameLimit(r) && r.has_review) ||
    pool.find((r) => !r.received && sameLimit(r)) ||
    pool.find((r) => !r.received && comparable(r)) ||
    pool.find((r) => !r.received && r.has_review) ||
    pool.find((r) => !r.received) ||
    pool[0]
  );
}
function versionLabel(r) {
  const source = r.received ? r.label.slice(r.model.length).replace(/^ · /, '') : r.job_id ? 'Local run' : '';
  const review = r.judge_model ? 'Judge · ' + modelName({model: r.judge_model}) : 'Judge review';
  return [protocol(r), r.received ? source || 'Shared review' : source,
    r.has_review ? review : 'Exact matches only'].filter(Boolean).join(' · ');
}
function versionOptions(pool) {
  const labels = pool.map(versionLabel);
  const repeated = (values, text) => values.indexOf(text) !== values.lastIndexOf(text);
  const choices = pool.map((r, i) => {
    const label = labels[i];
    if (!repeated(labels, label)) return label;
    const config = r.settings || {};
    const differences = [];
    for (const [key, label] of [['prompt_version',''], ['section_mode',''], ['temperature','T '], ['top_p','Top-p ']]) {
      if (config[key] != null && pool.some((other) => other.settings?.[key] !== config[key]))
        differences.push(label + nice(String(config[key])));
    }
    if (differences.length) return [label, ...differences].join(' · ');
    // Use the run's recorded date. File modification times change during handoff.
    const stamp = /^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})\d+Z)?_/.exec(r.run_id);
    if (!stamp) return label;
    const [, year, month, day, hour, minute] = stamp;
    const time = hour ? ` ${hour}:${minute} UTC` : '';
    return `${label} · ${year}-${month}-${day}${time}`;
  });
  return pool
    .map((r, i) => option(r.id, choices[i] + (repeated(choices, choices[i]) ? ' · ' + r.id.slice(-6) : '')))
    .join('');
}

const trackNames = { B: 'AI finds the genes', A1: 'All supplied genes together', A2: 'One supplied gene at a time' };
function controls() {
  const d = state.detail;
  $('pmid').textContent = 'PMID ' + state.pmid;
  $('title').textContent = state.view.record.title || paper()?.title || 'Untitled paper';
  $('title').title = $('title').textContent;
  document.title = 'PMID ' + state.pmid + ' · CurateBench';
  $('annotations').disabled = $('article').disabled = false;
  $('compare').disabled = false;
  $('details').disabled = !d && !state.job;
  $('change-run').hidden = state.tab !== 'facts' || runs().length < 2;
  if (state.tab === 'studies' || (state.tab === 'compare' && !d)) {
    $('result').textContent = 'Comparing results across papers';
    return;
  }
  if (state.tab === 'compare' || state.tab === 'annotations') {
    $('result').textContent = d
      ? [modelName(d.run), tracks[d.track], limitText(d.run)].join(' · ')
      : 'No saved predictions';
    return;
  }
  if (!d) {
    $('result').textContent = 'No saved predictions';
    return;
  }
  const model = modelName(d.run);
  let score = '';
  if (d.metrics.TP != null && d.paper_available && d.references.length)
    score = d.metrics.TP + ' of ' + d.references.length + ' annotations matched';
  else if (d.metrics.TP == null) score = 'Awaiting evaluation';
  else score = 'No reference facts';
  const stage =
    d.score_stage === 'deterministic_pre_judge'
      ? 'Exact matches only'
      : d.score_stage === 'judge_adjusted_partial'
        ? 'Partial review'
        : '';
  const version = protocol(d.run);
  $('result').textContent = [model, tracks[d.track], limitText(d.run), version && 'Rules ' + version, score, stage].filter(Boolean).join(' · ');
}
async function chooseResult() {
  await refreshCatalog();
  const opts = runs(),
    current = state.detail.run;
  if (!opts.length) throw Error('This result is unavailable. Choose another paper or sync local files.');
  // One choice per model. A saved extraction may have several scoring passes
  // and shared reviews, each with its own stable result ID.
  const models = new Map();
  for (const r of opts) {
    if (!models.has(r.model) || (!r.received && r.label && r.label !== r.model)) {
      models.set(r.model, modelName(r.received ? { model: r.model } : r));
    }
  }
  const names = [...models.values()];
  const choices = [...models]
    .sort((a, b) => a[1].localeCompare(b[1], 'en', { numeric: true }))
    .map(([id, name]) => option(id, names.indexOf(name) === names.lastIndexOf(name) ? name : id));
  modal(
    'Choose a saved result',
    `<form id="result-form">
    ${field('AI model', '<select id="model">' + choices.join('') + '</select>')}
    ${field('How the AI looked for genes', '<select id="track"></select>')}
    <label id="limit-field" class="field"><span id="limit-label"></span><select id="result-limit"></select></label>
    <small id="limit-note" class="selection-note" role="status" hidden></small>
    ${field('Scoring version', '<select id="run"></select>')}
    <small id="version-note" class="selection-note" role="status" hidden></small>
    <details id="versions">
      <summary>Run details</summary>
      <dl id="run-summary" class="readout"></dl>
    </details>
    <div class="result-actions"><small>Opens a saved result without running AI.</small><button class="primary">Open result</button></div></form>`,
  );
  // A single saved value is information, not a choice. Retain the underlying
  // select for the same model / method / limit / version selection logic.
  function showField(id) {
    const select = $(id);
    const label = select.closest('label');
    label.querySelector('.fixed-value')?.remove();
    const fixed = select.options.length === 1;
    label.classList.toggle('fixed-field', fixed);
    if (fixed) {
      select.hidden = true;
      const value = document.createElement('span');
      value.className = 'fixed-value';
      value.textContent = select.selectedOptions[0].textContent;
      label.append(value);
    }
  }
  let selected = current;
  const picked = new Map();
  function preview() {
    selected = opts.find((r) => r.id === $('run').value);
    picked.set(JSON.stringify([selected.model, selected.track, limitKey(selected)]), selected);
    $('run-summary').innerHTML = runDetails(selected);
    const changes = [];
    if (selected.policy !== current.policy) changes.push('scoring version');
    if (!!selected.has_review !== !!current.has_review) changes.push('review stage');
    else if (selected.judge_model !== current.judge_model && selected.has_review) changes.push('judge model');
    const warning = $('version-note');
    warning.hidden = !changes.length;
    warning.textContent = changes.length
      ? 'Changing the ' + changes.join(' and ') + ' can change which statements match.'
      : '';
  }
  const matchingScope = () => opts.filter((r) => r.model === $('model').value && r.track === $('track').value);
  function updateVersions() {
    const scope = [$('model').value, $('track').value, $('result-limit').value];
    const pool = matchingScope().filter((r) => limitKey(r) === scope[2]);
    const target = picked.get(JSON.stringify(scope)) || matchingRun(pool, selected);
    $('run').innerHTML = versionOptions(pool);
    $('run').value = target.id;
    searchableSelect('run', 'Choose a saved version', (id) => pool.find((r) => r.id === id).run_id);
    showField('run');
    preview();
  }
  function updateLimits() {
    const pool = matchingScope();
    const wanted = limitKey(selected);
    const select = $('result-limit');
    select.innerHTML = limitsFor(pool);
    select.value = limitKey(matchingRun(pool, selected));
    select.disabled = select.options.length === 1;
    $('limit-label').textContent = $('track').value === 'A2' ? 'Answer limit per gene' : 'Answer limit per paper';
    searchableSelect('result-limit', 'Choose an output limit');
    showField('result-limit');
    const note = $('limit-note');
    note.textContent = wanted !== select.value
      ? 'The previous limit is unavailable for this selection. Check the new limit above.' : '';
    note.hidden = !note.textContent;
    updateVersions();
  }
  function updateMethods() {
    const methods = Object.keys(tracks).filter((t) =>
      opts.some((r) => r.model === $('model').value && r.track === t),
    );
    $('track').innerHTML = methods.map((t) => option(t, trackNames[t] + ' (' + t + ')')).join('');
    if (methods.includes(selected.track)) $('track').value = selected.track;
    $('track').hidden = false;
    showField('track');
    updateLimits();
  }
  if (models.has(current.model)) $('model').value = current.model;
  searchableSelect('model', 'Choose a model');
  showField('model');
  $('model').onchange = updateMethods;
  $('track').onchange = updateLimits;
  $('result-limit').onchange = () => {
    $('limit-note').hidden = true;
    updateVersions();
  };
  $('run').onchange = preview;
  updateMethods();
  form('result-form', async () => {
    await selectPaper(state.pmid, selected.id, selected.id !== state.run);
    closeModal();
  });
}
async function selectPaper(pmid, runId, reset = true) {
  const token = ++state.seq;
  const options = state.catalog.papers.find((p) => p.pmid === pmid)?.runs || [];
  const before = state.detail?.run;
  const similar = before && runId === state.run && pmid !== state.pmid
    ? options.filter((r) => r.model === before.model && r.track === before.track && !r.received) : [];
  const run = options.find((r) => r.id === runId)?.id || matchingRun(similar, before)?.id || options[0]?.id || '';
  $('content').setAttribute('aria-busy', 'true');
  $('content').inert = true;
  $('new-run').disabled = $('export').disabled = true;
  try {
    const value = await api('paper?' + qs({ pmid, run }));
    if (token !== state.seq) return;
    Object.assign(state, value, { pmid, run });
    if (reset)
      Object.assign(state, {
        selected: null,
        annotationFilters: { search: '', category: '', page: 0 },
        search: '',
        filter: 'all',
        tab: run ? 'facts' : 'annotations',
      });
    if (!state.job) {
      const moved = before && runId === before.id && value.detail?.run && value.detail.run.id !== before.id;
      const next = value.detail?.run;
      message(moved && (before.model !== next.model || before.track !== next.track ||
                        limitKey(before) !== limitKey(next) || before.policy !== next.policy ||
                        before.has_review !== next.has_review)
        ? 'The previous settings are unavailable for this paper. Check the selected result above.' : '');
    }
    history.replaceState(null, '', '?' + qs({ pmid, run }));
    controls();
    render();
    if (reset) window.scrollTo(0, 0);
  } catch (err) {
    if (token === state.seq && state.view) controls();
    throw err;
  } finally {
    if (token === state.seq) {
      $('content').setAttribute('aria-busy', 'false');
      $('content').inert = false;
      $('export').disabled = !state.view;
      $('new-run').disabled = !state.view || !!state.job;
    }
  }
}

function render() {
  const d = state.detail,
    h = state.human;
  $('back').hidden = state.tab === 'facts' || (!d && state.tab === 'annotations');
  $('back').textContent = d ? 'Back to review' : 'Back to annotations';
  $('change-run').hidden = state.tab !== 'facts' || runs().length < 2;
  const warnings = [...(d?.warnings || [])];
  if (h?.references_changed && state.tab === 'facts')
    warnings.push('This table shows the original annotations. Your review uses the edited annotations.');
  if (h?.received_references_changed && state.tab === 'facts')
    warnings.push('The shared annotations differ from yours. Compare them in More → Edit annotations.');
  $('warning').hidden = !warnings.length;
  $('warning').textContent = warnings.join(' ');
  if (state.tab === 'annotations') annotationView();
  else if (state.tab === 'compare') compareView().catch(showError);
  else if (state.tab === 'studies') studyView().catch(showError);
  else if (state.tab === 'details') runView();
  else comparisonView();
}
function openView(view) {
  if (!state.view) return;
  state.tab = view;
  controls();
  if (!state.job) message();
  render();
  window.scrollTo(0, 0);
}
function rows() {
  const d = state.detail;
  if (!d) return [];
  const assigned = new Set();
  const pred = new Map(d.predictions.map((p) => [p.prediction_id, p]));
  const pairs = d.references.map((r) => {
    const p = pred.get(r.prediction_id);
    if (p) assigned.add(p.prediction_id);
    return { id: 'r:' + r.ground_truth_id, r, p, status: r.status };
  });
  for (const p of d.predictions) {
    if (!assigned.has(p.prediction_id))
      pairs.push({ id: 'p:' + p.prediction_id, p, status: normalizeStatus(p.status) });
  }
  return pairs;
}
function decisionFor(p, review = state.human) {
  return p && review?.decisions?.find((h) => h.prediction_id === p.prediction_id);
}
function eligible(p) {
  return p && state.catalog.categories.includes(p.category);
}

function reviewLabel(verdict) {
  return verdict.verdict === 'match' ? 'Match' : 'No match';
}
function personalResult(row) {
  const review = decisionFor(row.p);
  if (review) {
    if (row.status === 'TP' && review.verdict === 'match' && review.agrees_with_pipeline === false)
      return 'Different match';
    return reviewLabel(review);
  }
  if (
    !state.human.references_changed &&
    row.status === 'FN' &&
    state.human.decisions.some((h) => h.ground_truth_id === row.r.ground_truth_id)
  )
    return 'Linked';
  return '';
}
function comparisonView() {
  const d = state.detail;
  if (!d) {
    $('content').innerHTML = empty(
      'Add reference annotations or choose More → Run a model to extract facts.',
    );
    return;
  }
  const all = rows(),
    counts = state.human.counts;
  const reviewed = counts.matched + counts.no_match;
  const options = [option('all', 'All facts')];
  if (counts.scorable) {
    options.push(
      option('open', 'Predictions to review'),
      option('done', 'Reviewed by me'),
      option('different', 'I disagree with the result'),
    );
  }
  if (d.received) options.push(option('peer', 'Reviewed by collaborator'));
  for (const [id, label] of Object.entries(labels)) {
    const n = all.filter((x) => x.status === id).length;
    if (n) options.push(option(id, label + ' (' + n + ')'));
  }
  $('content').innerHTML = `<div class="workspace">
    <section class="alignment" aria-label="Paper facts">
      <div class="list-controls">
        <input id="fact-search" type="search" aria-label="Search facts" placeholder="Search gene or term">
        <select id="filter" aria-label="Filter facts">${options.join('')}</select>
      </div>
      <div class="table-wrap"><table><thead><tr><th>Gene</th><th>Human annotation</th><th>AI prediction</th><th>System result</th></tr></thead><tbody id="fact-body"></tbody></table></div>
    </section>
    <aside id="inspector" aria-label="Review selected fact"></aside>
  </div>`;
  $('fact-search').value = state.search;
  $('filter').value = state.filter;
  if (!$('filter').value) $('filter').value = state.filter = 'all';
  function update() {
    const search = state.search.toLowerCase().trim();
    const filtered = all.filter((x) => {
      const h = decisionFor(x.p);
      if (state.filter === 'open' && (!eligible(x.p) || h)) return false;
      if (state.filter === 'different' && h?.agrees_with_pipeline !== false) return false;
      if (state.filter === 'peer' && !decisionFor(x.p, d.received)) return false;
      if (state.filter === 'done' && !h) return false;
      if (Object.hasOwn(labels, state.filter) && x.status !== state.filter) return false;
      return (
        !search ||
        [
          x.r?.gene,
          x.p?.gene,
          x.r?.term,
          x.p?.term,
          x.p?.statement,
          x.r?.annotation,
          x.r?.ontology_id,
          nice(x.p?.category || x.r?.category),
        ].some((t) =>
          String(t ?? '')
            .toLowerCase()
            .includes(search),
        )
      );
    });
    if (!filtered.some((x) => x.id === state.selected)) {
      const first =
        filtered.find((x) => d.received && decisionFor(x.p, d.received)) ||
        filtered.find((x) => x.p?.match_method === 'llm_judge' && !decisionFor(x.p)) ||
        filtered.find((x) => x.p && eligible(x.p) && !decisionFor(x.p)) ||
        filtered[0];
      state.selected = first?.id;
    }
    const body = $('fact-body');
    body.innerHTML =
      filtered
        .map((x, i) => {
          const gene = x.r?.gene || x.p?.gene;
          const personal = personalResult(x);
          const status = normalizeStatus(x.status);
          return `<tr class="fact-row" data-i="${i}">
        <td><button class="fact-select" aria-label="Review ${esc(gene + ' ' + (x.r?.term || x.p?.term || x.p?.statement))}">${esc(gene)}</button></td>
        <td>${esc(x.r?.term || '—')}</td>
        <td>${esc(x.p?.term || x.p?.statement || '—')}</td>
        <td><span class="status ${status.toLowerCase()}">${labels[status]}</span>${personal ? '<small class="mine">You: ' + personal + '</small>' : ''}</td></tr>`;
        })
        .join('') ||
      `<tr><td colspan="4" class="empty">${all.length ? 'No matching facts. <button class="link" id="clear-filters">Show all</button>' : 'No facts were recorded.'}</td></tr>`;
    on('clear-filters', 'click', () => {
      state.filter = 'all';
      state.search = '';
      comparisonView();
    });
    function pick(index) {
      if (!filtered[index]) return;
      state.selected = filtered[index].id;
      const prev = body.querySelector('.selected');
      prev?.classList.remove('selected');
      prev?.querySelector('button').removeAttribute('aria-current');
      body.rows[index].classList.add('selected');
      body.rows[index].querySelector('button').setAttribute('aria-current', 'true');
      inspector(filtered[index], reviewed, counts.scorable);
    }
    body.onclick = (e) => {
      const tr = e.target.closest('tr[data-i]');
      if (!tr) return;
      pick(Number(tr.dataset.i));
      if (matchMedia('(max-width:850px)').matches) $('inspector').scrollIntoView({ block: 'start' });
    };
    const index = filtered.findIndex((x) => x.id === state.selected);
    if (index >= 0) pick(index);
    else
      $('inspector').innerHTML = empty(
        state.filter === 'open' && !counts.unreviewed
          ? 'All eligible predictions reviewed.'
          : 'Choose a fact to see the comparison.',
      );
    const selected = body.querySelector('.selected');
    if (selected) {
      const wrap = selected.closest('.table-wrap');
      if (
        selected.offsetTop < wrap.scrollTop + 40 ||
        selected.offsetTop + selected.offsetHeight > wrap.scrollTop + wrap.clientHeight
      ) {
        wrap.scrollTop = Math.max(0, selected.offsetTop - 90);
      }
    }
  }
  $('filter').onchange = (e) => {
    state.filter = e.target.value;
    update();
  };
  $('fact-search').oninput = (e) => {
    state.search = e.target.value;
    update();
  };
  update();
}
function inspectReview(label, review, p, refs) {
  const verdict = decisionFor(p, review);
  if (!review || !verdict) return '';
  const ref = refs.find((r) => r.ground_truth_id === verdict.ground_truth_id);
  const text = ref ? 'Matched to ' + (ref.annotation || ref.term) : 'No match';
  return `<div class="section-line">${block(label, text)}${verdict.reason ? '<p class="small">' + esc(verdict.reason) + '</p>' : ''}</div>`;
}

function sameScope(p, r) {
  const gene = (value) =>
    value
      .toLowerCase()
      .replace(/[^a-z0-9-]+/g, ' ')
      .trim();
  return gene(p.gene) === gene(r.gene) && p.category === r.category;
}
function availableReferences(p) {
  const assigned = new Set(
    state.human.decisions.filter((h) => h.prediction_id !== p.prediction_id).map((h) => h.ground_truth_id),
  );
  return state.view.references.filter((r) => sameScope(p, r) && !assigned.has(r.ground_truth_id));
}
function showFact(id) {
  Object.assign(state, { selected: id, filter: 'all', search: '' });
  comparisonView();
  if (matchMedia('(max-width:850px)').matches) $('inspector').scrollIntoView({ block: 'start' });
}
function nextUnreviewed() {
  const list = rows();
  const index = list.findIndex((x) => x.id === state.selected);
  const next = [...list.slice(index + 1), ...list.slice(0, index)].find(
    (x) => eligible(x.p) && !decisionFor(x.p),
  );
  if (next) showFact(next.id);
}
function decisionExplanation(p, selectedPair) {
  const method = p.review_status;
  const explanations = {
    semantic_match: [
      'AI judge · Match',
      selectedPair?.reason || p.judge_reason || 'The statements describe the same fact.',
    ],
    exact_match: ['Exact match', 'The gene, category and term agree after standardizing the wording.'],
    unreviewed: ['Judge review incomplete', 'Some possible matches have not been assessed.'],
    reviewed_no_match: [
      'No annotation matched',
      'The automatic review did not link this prediction to an annotation.',
    ],
    no_candidate: ['No annotation matched', 'No remaining annotation has this gene and category.'],
    unscored: ['Not scored', 'This category is unscored or the annotations are still in progress.'],
  };
  const [label, reason] = explanations[method] || ['Automatic decision', 'No decision recorded.'];
  return `<section class="rationale">${block(label, reason)}</section>`;
}

function otherComparisons(p, selectedPair) {
  const rest = (p.candidates || []).filter((pair) => pair !== selectedPair);
  if (!rest.length) return '';
  const title = selectedPair ? 'Other annotations considered' : 'Candidate annotations';
  return `<details class="other-comparisons"><summary>${title} (${rest.length})</summary>
    <p>${selectedPair ? 'Other possible matches' : 'Possible matches'} for “${esc(p.term || p.statement)}”</p>
    ${rest.map(pair => `<div class="alternative"><strong>${esc(pair.ground_truth_term || pair.ground_truth_id)}</strong>
      <span>${esc(pairOutcome(pair))}</span>${pair.reason ? '<p>' + esc(pair.reason) + '</p>' : ''}</div>`).join('')}
    </details>`;
}

function pairOutcome(pair) {
  if (!pair) return 'This pair was not assessed.';
  if (pair.equivalent == null) return 'Awaiting the judge’s decision.';
  if (pair.equivalent === false) return 'Different meaning';
  return pair.judge_assignment === 'accepted_one_to_one'
    ? 'Matched by the judge.'
    : 'Equivalent, but not assigned to this pair.';
}

function evidenceView(evidence) {
  if (!evidence.length) return '';
  function quote(ev, i) {
    const source = `<button type="button" class="evidence-link" data-i="${i}">${ev.from_paper ? 'Show in article' : 'Search article'}</button>`;
    const extra = ev.judge_reason
      ? `<details class="expand"><summary>How well does this support the claim?</summary><p>${esc(ev.judge_reason)}</p></details>`
      : '';
    return `<div class="quote"><div class="caption"><strong>${i ? 'Additional passage' : 'Passage cited by the AI'}</strong>${source}</div>
      ${ev.from_paper ? '' : '<small class="quote-warning">Exact quote not found in the article.</small>'}
      <blockquote>${esc(ev.evidence_sentence || 'No sentence supplied')}</blockquote>${extra}</div>`;
  }
  return `<section class="evidence">${quote(evidence[0], 0)}
    ${
      evidence.length > 1
        ? `<details class="expand"><summary>More passages (${evidence.length - 1})</summary>${evidence
            .slice(1)
            .map((ev, i) => quote(ev, i + 1))
            .join('')}</details>`
        : ''
    }</section>`;
}

function bindEvidence(container, evidence) {
  container.querySelectorAll('.evidence-link').forEach((button) => {
    button.onclick = () => readArticle(evidence[Number(button.dataset.i)]);
  });
}

function predictionReview(p, currentRef, reviewed, total) {
  if (!eligible(p)) return '';
  if (state.view.annotation_status !== 'complete')
    return '<div class="review-box"><p>Complete the human annotations before reviewing predictions.</p><button class="link" id="manage-refs">Edit annotations</button></div>';
  const human = decisionFor(p);
  const progress = `<small class="progress">${reviewed} of ${total} ${total === 1 ? 'prediction' : 'predictions'} reviewed</small>`;
  if (human) {
    const verdict = state.view.references.find((ref) => ref.ground_truth_id === human.ground_truth_id);
    const different = verdict && verdict.ground_truth_id !== currentRef?.ground_truth_id;
    return `<section class="review-box"><div class="caption"><strong>Your review · ${reviewLabel(human)}</strong>${progress}</div>
      ${different ? '<p>' + esc(verdict.annotation || verdict.term) + '</p>' : ''}
      ${human.reason ? '<p class="small">' + esc(human.reason) + '</p>' : ''}
      <div class="buttons">${state.human.counts.unreviewed ? '<button id="next-fact" class="primary">Next unreviewed</button>' : ''}
      <button id="edit-verdict" class="link">Edit review</button></div></section>`;
  }
  const refs = availableReferences(p);
  const direct = currentRef && refs.some((ref) => ref.ground_truth_id === currentRef.ground_truth_id);
  let question = direct
    ? 'Do the annotation and AI prediction mean the same thing?'
    : 'Does this prediction match an available annotation?';
  if (!refs.length) question = 'No unused annotation has this gene and category.';
  return `<section class="review-box"><div class="caption"><strong>Your review</strong>${progress}</div>
    <p>${question}</p><div class="buttons">
    ${refs.length ? `<button class="primary" id="match" data-ref="${esc(direct ? currentRef.ground_truth_id : '')}">${direct ? 'Match' : 'Choose a match'}</button>` : ''}
    <button id="no-match" title="Record that no annotation matches this prediction">No match</button>
    ${direct && refs.length > 1 ? '<button class="link" id="other">Choose another annotation</button>' : ''}
    ${!refs.length ? '<button class="link" id="manage-refs">Edit annotations</button>' : ''}</div></section>`;
}

function missingReview(r, currentRef, alternatives) {
  if (r.status !== 'FN') return '<p class="small">Complete the annotations to evaluate this paper.</p>';
  const linked = currentRef && state.human.decisions.find((h) => h.ground_truth_id === r.ground_truth_id);
  if (linked) {
    const linkedPrediction = state.detail.predictions.find((p) => p.prediction_id === linked.prediction_id);
    return `<section class="review-box">${block('You linked this prediction', linkedPrediction.statement)}
      <button class="link" id="view-linked">View your review</button></section>`;
  }
  if (!alternatives.length)
    return (
      '<section class="rationale">' +
      block('Why it was missed', 'The model returned no statements for this gene in this category.') +
      '</section>'
    );
  const pairs = alternatives.map((p) =>
    p.candidates?.find((pair) => pair.ground_truth_id === r.ground_truth_id),
  );
  const rejected = pairs.filter((pair) => pair?.equivalent === false).length;
  const note =
    rejected === pairs.length
      ? 'The judge checked all of them and found no equivalent statement.'
      : 'No statement was assigned to this annotation.';
  const canLink = currentRef && state.view.annotation_status === 'complete';
  const count = alternatives.length;
  const found = count === 1 ? 'The AI made one prediction' : `The AI made ${count} predictions`;
  return `<section class="rationale">${block('Why it was missed', found + ' for this gene in the same category. ' + note)}</section>
    <section class="review-box"><div class="caption"><strong>Your review</strong></div>
    <p>${canLink ? 'Check the predictions and link one if it describes the same fact.' : 'Review the predictions against the saved annotation.'}</p>
    <div class="buttons"><button class="primary" id="link-prediction">Review ${count === 1 ? 'prediction' : count + ' predictions'}</button></div></section>`;
}

// Keep the biological terms together. Preserve the exact wording, including
// qualifiers, even when the model and curator used the same ontology term.
function factComparison(r, p, referenceLabel, editable, status) {
  const annotation = r?.annotation || r?.term;
  const statement = p?.statement || p?.term;
  const hasWording = (r?.term && r.term !== annotation) || (p?.term && p.term !== statement);
  const emptyRef = status === 'FP' ? 'No matching annotation' : 'No annotation assigned';
  const emptyPred = status === 'FN' ? 'No matching prediction' : 'No prediction assigned';
  return `<div class="comparison">
    <div class="pair">
      <section class="reference">
        <h3>${referenceLabel}</h3>
        ${r ? '<p>' + esc(r.term || annotation) + '</p>' : '<p class="absent">' + emptyRef + '</p>'}
        ${r?.ontology_id ? '<span class="ontology">' + esc(r.ontology_id) + '</span>' : ''}
      </section>
      <section class="prediction">
        <h3>AI prediction</h3>
        ${p ? '<p>' + esc(p.term || statement) + '</p>' : '<p class="absent">' + emptyPred + '</p>'}
      </section>
    </div>
    ${editable ? '<button id="edit-ref" class="link">Edit annotation</button>' : ''}
    ${hasWording ? `<details id="wording"><summary>Full wording</summary>
      ${r ? block(referenceLabel, annotation) : ''}
      ${p ? block('AI prediction', statement) : ''}
    </details>` : ''}
    </div>`;
}

function inspector(x, reviewed, total) {
  const { r, p } = x;
  const peer = state.detail.received;
  const category = r?.category || p.category;
  const evidence = p?.evidence || [];
  const related = p?.candidates?.find(
    (c) => c.ground_truth_id === r?.ground_truth_id && c.equivalent === true,
  );
  const currentRef = r && !state.human.references_changed ? r : null;
  const refIndex = currentRef
    ? state.view.references.findIndex((ref) => ref.ground_truth_id === r.ground_truth_id)
    : -1;
  const facts = state.view.record.facts || [];
  const editable =
    refIndex < 0 ? null : facts.filter((f) => state.catalog.categories.includes(f.category))[refIndex];
  const alternatives = r && !p ? state.detail.predictions.filter((pred) => sameScope(pred, r)) : [];
  const referenceLabel = state.human.references_changed ? 'Original human annotation' : 'Human annotation';
  const status = normalizeStatus(x.status);
  const reviewerContext = peer
    ? inspectReview('Shared by ' + (peer.reviewer || 'a collaborator'), peer, p, peer.references) +
      inspectReview('Your original review', state.original_review, p, state.view.references)
    : '';
  $('inspector').innerHTML = `<div class="review-head">
    <h2>${esc(r?.gene || p.gene)}</h2><span>${esc(categories[category] || nice(category))}</span>
    <button id="back-list" class="link">Back to facts</button></div>
    ${factComparison(r, p, referenceLabel, editable, status)}
    ${p ? decisionExplanation(p, related) : ''}
    ${evidenceView(evidence)}
    ${reviewerContext}
    ${p ? predictionReview(p, currentRef, reviewed, total) : missingReview(r, currentRef, alternatives)}
    ${p ? otherComparisons(p, related) : ''}`;
  on('back-list', 'click', () => document.querySelector('.alignment').scrollIntoView({ block: 'start' }));
  on('next-fact', 'click', nextUnreviewed);
  on('manage-refs', 'click', () => openView('annotations'));
  on('edit-ref', 'click', () => annotationForm(facts.indexOf(editable)));
  on('other', 'click', () => verdictForm(p, null, true));
  on('edit-verdict', 'click', () => verdictForm(p, decisionFor(p)));
  on('match', 'click', () => {
    const id = $('match').dataset.ref;
    return id ? saveVerdict(p, 'match', id) : verdictForm(p, null, true);
  });
  on('no-match', 'click', () => saveVerdict(p, 'no_match'));
  on('link-prediction', 'click', () =>
    linkPrediction(r, alternatives, currentRef && state.view.annotation_status === 'complete'),
  );
  on('view-linked', 'click', () => {
    const linked = state.human.decisions.find((h) => h.ground_truth_id === r.ground_truth_id);
    showFact(rows().find((row) => row.p?.prediction_id === linked.prediction_id).id);
  });
  bindEvidence($('inspector'), evidence);
}

async function saveVerdict(p, verdict, groundTruthId = null, reason = '') {
  const scope = ctx(),
    review = state.human;
  const panel = $('inspector');
  const activeForm = $('modal').open && $('dialog-body').querySelector('form');
  panel.inert = true;
  try {
    const saved = await api('decisions', {
      ...scope,
      prediction_id: p.prediction_id,
      verdict,
      ground_truth_id: groundTruthId,
      reason,
      expected_version: review.version,
      scope_id: review.scope_id,
    });
    if (scope.run !== state.run || scope.pmid !== state.pmid || review.scope_id !== state.human?.scope_id)
      return;
    if (activeForm?.isConnected) closeModal();
    state.human = saved;
    // Keep the saved item in view even if the decision removes it from a filtered list.
    if (['open', 'done', 'different'].includes(state.filter)) state.filter = 'all';
    const selected = rows().find((row) => row.p?.prediction_id === p.prediction_id);
    if (selected && selected.id !== state.selected) {
      Object.assign(state, { selected: selected.id, search: '', filter: 'all' });
    }
    render();
    message(saved.completed ? 'All predictions reviewed. See Scores and run details for your results.' : '');
  } finally {
    panel.inert = false;
  }
}
function verdictForm(p, previous, choose = false) {
  const available = availableReferences(p);
  modal(
    'Review AI statement',
    `<form id="verdict-form">
    ${block('AI extraction', p.statement)}
    ${field('Your decision', '<select id="verdict">' + (available.length ? option('match', 'Match an annotation') : '') + option('no_match', 'No match') + (previous ? option('clear', 'Remove my review') : '') + '</select>')}
    ${field('Annotation', '<select required id="ref-choice">' + option('', 'Choose the matching annotation') + available.map((r) => option(r.ground_truth_id, (r.annotation || r.term) + (r.ontology_id ? ' · ' + r.ontology_id : ''))).join('') + '</select>')}
    ${field('Note (optional)', '<textarea id="reason" rows="3"></textarea>')}
    <div><button class="primary">Save review</button></div></form>`,
  );
  if (previous) $('verdict').value = previous.verdict;
  if (!choose && previous?.ground_truth_id) $('ref-choice').value = previous.ground_truth_id;
  searchableSelect('ref-choice', 'Choose an annotation');
  $('reason').value = previous?.reason || '';
  const sync = () => {
    const match = $('verdict').value === 'match';
    $('ref-choice').disabled = !match;
    $('ref-choice').parentElement.hidden = !match;
    $('reason').parentElement.hidden = $('verdict').value === 'clear';
  };
  $('verdict').onchange = sync;
  sync();
  form('verdict-form', () =>
    saveVerdict(
      p,
      $('verdict').value,
      $('ref-choice').disabled ? null : $('ref-choice').value,
      $('verdict').value === 'clear' ? '' : $('reason').value,
    ),
  );
}

function linkPrediction(r, alternatives, canLink) {
  modal(
    'Review possible matches',
    `<form id="link-form">
    ${block('Human annotation', r.annotation || r.term)}
    ${field('AI prediction', '<select required id="prediction-choice">' + option('', 'Choose a prediction') + alternatives.map((p, i) => option(p.prediction_id, i + 1 + '. ' + (p.term || p.statement) + (decisionFor(p) ? ' · reviewed' : ''))).join('') + '</select>')}
    <div id="link-preview" aria-live="polite"></div>
    <div id="link-actions" hidden>
      ${canLink ? field('Note (optional)', '<textarea id="reason" rows="2"></textarea>') : ''}
      <div class="buttons">${canLink ? '<button class="primary">Save match</button>' : ''}
        <button type="button" class="link" id="inspect-alternative">View full prediction</button></div>
    </div></form>`,
  );
  const selected = () => alternatives.find((p) => p.prediction_id === $('prediction-choice').value);
  searchableSelect('prediction-choice', 'Choose a prediction');
  $('prediction-choice').onchange = () => {
    const p = selected();
    $('link-actions').hidden = !p;
    $('link-preview').replaceChildren();
    if ($('reason')) $('reason').value = '';
    if (!p) return;
    const candidate = p.candidates?.find((c) => c.ground_truth_id === r.ground_truth_id);
    $('link-preview').innerHTML = `<div class="stack">
      ${block('AI prediction', p.statement || p.term)}
      <div class="rationale">${block(pairOutcome(candidate), candidate?.reason || '')}</div>
      ${evidenceView(p.evidence || [])}
      ${decisionFor(p) && canLink ? '<p class="notice">Saving replaces your previous decision for this prediction.</p>' : ''}</div>`;
    bindEvidence($('link-preview'), p.evidence);
  };
  on('inspect-alternative', 'click', () => {
    const p = selected();
    if (!p) return;
    closeModal();
    showFact(rows().find((row) => row.p?.prediction_id === p.prediction_id).id);
  });
  form('link-form', () => {
    if (canLink && selected()) return saveVerdict(selected(), 'match', r.ground_truth_id, $('reason').value);
  });
}

// Keep the selected fact, filters and scroll position underneath the reader.
function readArticle(evidence = null) {
  if (!state.view || $('reader').open) return;
  const page = { article: true, pmid: state.pmid, run: state.run, evidence };
  history.pushState(page, '', location.pathname + location.search + '#article');
  showArticle(evidence);
}
function showArticle(evidence) {
  const reader = $('reader');
  const sections = state.detail?.paper?.sections || state.view.record.sections || [];
  const article = reader.querySelector('article');
  $('article-title').textContent = $('title').textContent;
  $('source-search').value = '';
  $('return-facts').textContent =
    $('link-form') && $('modal').open
      ? 'Back to prediction'
      : state.tab === 'facts'
        ? 'Back to review'
        : 'Back to ' +
          ({ annotations: 'annotations', compare: 'comparison', details: 'run details' }[state.tab] ||
            'review');
  function draw() {
    const q = $('source-search').value.trim();
    const phrase = q || (evidence?.from_paper ? evidence.evidence_sentence?.trim() : '') || '';
    const escaped = phrase.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+');
    const regex = phrase ? new RegExp(escaped, 'ig') : null;
    let count = 0;
    const parts = sections.map((section, i) => {
      const str = section.text || '';
      const highlight = q || i === evidence?.section_index;
      const matches = regex && highlight ? [...str.matchAll(regex)] : [];
      if (q && !matches.length) return '';
      count++;
      let last = 0,
        body = '';
      for (const match of matches) {
        body += esc(str.slice(last, match.index)) + '<mark>' + esc(match[0]) + '</mark>';
        last = match.index + match[0].length;
      }
      return `<section id="section-${i}"><h3>${esc(nice(section.section_type))}</h3><p>${body + esc(str.slice(last))}</p></section>`;
    });
    $('sections').innerHTML = parts.join('') || empty('No matching sections.');
    const mark = $('sections').querySelector('mark');
    $('source-count').textContent =
      !q && evidence
        ? mark
          ? 'Cited passage highlighted'
          : 'Exact quote not found. Try a few keywords.'
        : count + ' of ' + sections.length + ' sections';
    article.scrollTop = 0;
    if (!q && evidence && mark) mark.scrollIntoView({ block: 'center' });
  }
  $('source-search').oninput = draw;
  reader.showModal();
  draw();
  const needsSearch = evidence && !$('sections').querySelector('mark');
  $(needsSearch ? 'source-search' : 'return-facts').focus({ preventScroll: true });
}
function closeArticle() {
  if (history.state?.article) history.back();
  else $('reader').close();
}
on('return-facts', 'click', closeArticle);
// A populated search input consumes Escape before the dialog can handle it.
$('source-search').addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || event.isComposing) return;
  event.preventDefault();
  closeArticle();
});
$('reader').addEventListener('cancel', (event) => {
  event.preventDefault();
  closeArticle();
});
window.addEventListener('popstate', (event) => {
  const back = event.state;
  if (back?.article && back.pmid === state.pmid && back.run === state.run) {
    if (!$('reader').open) showArticle(back.evidence);
  } else if ($('reader').open) $('reader').close();
});

// Compare one paper at a time. Keep exact, reviewed and distinct judge protocols separate.
function scoreGroups(rows) {
  const groups = new Map();
  const exactKeys = new Set();
  function include(row) {
    const judge = row.mode === 'reviewed' ? row.fact_judge_protocol : null;
    const key = JSON.stringify([row.policy, row.mode, judge]);
    if (!groups.has(key)) groups.set(key, { mode: row.mode, policy: row.policy, judge, rows: [] });
    groups.get(key).rows.push(row);
  }
  const exactKey = r => JSON.stringify([r.run.run_id, r.run.model, r.track, r.policy, r.run.received ? r.run.id : null]);
  for (const row of rows) {
    include(row);
    if (row.mode === 'exact') exactKeys.add(exactKey(row));
  }
  // Use the saved pre-judge counts even when only the reviewed view was published.
  for (const row of rows) {
    if (row.mode === 'reviewed' && row.exact_metrics?.TP != null && !exactKeys.has(exactKey(row))) {
      include({ ...row, mode: 'exact', metrics: row.exact_metrics, beforeReview: true });
      exactKeys.add(exactKey(row));
    }
  }
  const list = [...groups.values()];
  for (const g of list) {
    const protocols = list.filter((x) => x.mode === g.mode && x.policy === g.policy);
    const label = g.mode === 'reviewed' ? 'With judge review' : 'Exact matches';
    const suffix = protocols.length > 1 ? ' · ' + (g.judge ? g.judge.slice(0, 7) : 'Unrecorded judge') : '';
    g.name = label + ' · ' + (protocol(g) || 'Unknown policy') + suffix;
  }
  return list;
}
const metricLabels = { precision: 'Precision', recall: 'Recall', f1: 'F1' };
function scoreGuide() {
  return `<details class="score-guide"><summary>How to read these scores</summary>
    <p><strong>B</strong> lets the AI find genes. <strong>A1</strong> gives it the whole gene list. <strong>A2</strong> asks about each gene separately.</p>
    <p><strong>Precision</strong> · Of the AI predictions scored, what share matched an annotation?</p>
    <p><strong>Recall</strong> · Of the reference annotations, what share did the AI recover?</p>
    <p><strong>F1</strong> · A combined score. It is high only when both precision and recall are high.</p>
    <p><strong>Exact</strong> uses standardized terms. <strong>Judge review</strong> also allows different wording with the same meaning. Check the cited passage separately for evidence.</p>
  </details>`;
}
const factCounts = { TP: 'Matched', FP: 'Unmatched', FN: 'Missed' };
const metricHelp = {
  precision: 'Share of scored AI predictions that match a reference annotation.',
  recall: 'Share of reference annotations matched by the AI.',
  f1: 'Harmonic mean of precision and recall.',
  TP: 'AI predictions matched to an annotation.',
  FP: 'Scored predictions with no matching annotation.',
  FN: 'Annotations with no matching prediction.',
  limit: 'Maximum output tokens per extraction call. A2 has a separate limit for each gene.',
};
const compareColumns = { model: 'Model', track: 'Method', limit: 'Limit / call', ...factCounts, ...metricLabels };
function comparisonRows(entries, sortKey, descending) {
  const value = (row) =>
    sortKey === 'model' ? modelName(row.run) : sortKey === 'track' ? row.track :
      sortKey === 'limit' ? outputLimit(row.run) : row.metrics[sortKey];
  const sorted = [...entries].sort((a, b) => {
    const x = value(a),
      y = value(b);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    const diff = typeof x === 'number' ? x - y : x.localeCompare(y, 'en', { numeric: true });
    return (
      diff * (descending ? -1 : 1) ||
      modelName(a.run).localeCompare(modelName(b.run)) ||
      a.track.localeCompare(b.track) || (outputLimit(a.run) || Infinity) - (outputLimit(b.run) || Infinity)
    );
  });
  const limits = {};
  for (const key of Object.keys(metricLabels)) {
    const values = entries.map((r) => r.metrics[key]).filter(Number.isFinite);
    if (new Set(values).size > 1) limits[key] = [Math.min(...values), Math.max(...values)];
  }
  const cell = (m, k) => {
    const n = m[k],
      range = limits[k];
    const mark = range && n === range[1] ? 'highest' : range && n === range[0] ? 'lowest' : '';
    const score = Number.isFinite(n) ? (n * 100).toFixed(2) + '%' : '—';
    return `<td class="metric ${k} ${mark}" data-label="${metricLabels[k]}"><span>${score}</span>${mark ? '<span class="sr-only"> ' + mark + '</span>' : ''}</td>`;
  };
  const html = sorted
    .map((row) => {
      const { run, metrics: m } = row,
        current = run.id === state.run;
      const duplicate = entries.some((r) => r !== row && r.run.model === run.model && r.track === row.track &&
        outputLimit(r.run) === outputLimit(run));
      const meta = [
        current ? 'Current' : '',
        row.unusable ? 'No usable output' : '',
        duplicate ? 'ID ' + run.id.slice(-6) : '',
      ]
        .filter(Boolean)
        .join(' · ');
      return `<tr class="${current ? 'active-run' : ''}">
      <td><button class="link" data-compare="${esc(run.id)}" ${row.beforeReview ? 'data-before-review' : ''} ${current ? 'aria-current="true"' : ''}>${esc(modelName(run))}</button>
      ${meta ? '<small class="tagline">' + esc(meta) + '</small>' : ''}</td>
      <td>${esc(tracks[row.track])}</td>
      <td class="limit-cell" data-label="Limit / call">${tokenCount(outputLimit(run))}${row.hit_output_token_limit && outputLimit(run) ? '<small class="limit-hit">Limit hit</small>' : ''}</td>
      ${Object.keys(factCounts)
        .map((k) => `<td data-label="${factCounts[k]}">${m[k] ?? '—'}</td>`)
        .join('')}
      ${Object.keys(metricLabels)
        .map((k) => cell(m, k))
        .join('')}
    </tr>`;
    })
    .join('');
  return { html, highlight: !!Object.keys(limits).length };
}
async function compareView() {
  const d = state.detail,
    pmid = state.pmid;
  if (!d) return studyView();
  $('content').innerHTML = `<section class="panel tool-panel" id="compare-page">
    <div class="tool-heading">
      <div><h2>Compare results</h2>${compareTabs(false)}</div>
      <div id="score-groups"></div>
    </div>
    <p class="small">PMID ${esc(pmid)} · Same paper and annotations. Select a model in the table to review its predictions.</p>
    ${scoreGuide()}
    <div id="compare-tools"></div>
    <div id="compare-body"></div>
    <p class="small tool-footer" id="comparison-note" role="status">Checking saved results…</p>
  </section>`;
  const page = $('compare-page'),
    note = $('comparison-note');
  on('study-reports','click',() => openView('studies'));
  let data;
  try {
    data = await api('comparison?' + qs({ ...ctx(), fingerprint: d.fingerprint }));
  } catch (err) {
    if (page.isConnected)
      note.textContent = err.message + ' If the workbench was updated, restart the local server and reload.';
    return;
  }
  if (!page.isConnected) return;
  const groups = scoreGroups(data.rows),
    skipped = data.skipped;
  const omitted = [
    skipped.different ? skipped.different + ' with different inputs' : '',
    skipped.incomplete ? skipped.incomplete + ' incomplete or unscored' : '',
    skipped.unavailable ? skipped.unavailable + ' unavailable' : '',
  ].filter(Boolean);
  const excluded = omitted.length ? ' Excluded ' + omitted.join(', ') + '.' : '';
  if (!groups.length) {
    note.textContent = 'No comparable scores are available for this paper.' + excluded;
    return;
  }
  const selected = groups.findIndex((g) => g.rows.some((r) => r.run.id === state.run && !r.beforeReview));
  $('score-groups').innerHTML =
    `<label class="inline-select">Scoring <select id="score-group">${groups.map((g, i) => option(i, g.name + ' (' + g.rows.length + ')')).join('')}</select></label>`;
  $('score-group').value = String(Math.max(0, selected));
  searchableSelect('score-group', 'Choose a scoring group');
  $('compare-tools').innerHTML = `<div class="toolbar">
    <div class="segments" role="group" aria-label="Extraction method">
    ${Object.entries({ all: 'All methods', ...tracks })
      .map(([k, t]) => `<button data-track="${k}" aria-pressed="${k === 'all'}">${t}</button>`)
      .join('')}
    </div>
    <select aria-label="Filter by model" id="compare-model"></select>
    <select aria-label="Filter by output limit per call" id="compare-limit"></select>
    <span id="compare-count" class="small" role="status"></span></div>
    <details id="compare-extra" hidden><summary>More filters</summary><div id="compare-parameters" class="toolbar"></div></details>`;
  $('compare-body').innerHTML =
    `<div class="grid-scroll compare-scroll" tabindex="0" aria-label="Saved system scores">
    <table class="data-grid score-grid">
    <thead><tr>${Object.entries(compareColumns)
      .map(
        ([k, title]) =>
          `<th scope="col" aria-sort="none"><button data-sort="${k}" title="${esc(metricHelp[k] || 'Sort by ' + title)}">${title}<span aria-hidden="true"></span></button></th>`,
      )
      .join('')}</tr></thead>
    <tbody id="comparison-results"></tbody></table></div>
    <div class="compare-key"><span id="sort-summary"></span><span id="extremes"><span class="key-high">Highest</span><span class="key-low">Lowest</span> per visible column</span></div>`;
  let track = 'all',
    sort = 'f1',
    descending = true;
  const group = () => groups[Number($('score-group').value)];
  const sameMethodModel = (r) => (track === 'all' || r.track === track) &&
    (!$('compare-model').value || r.run.model === $('compare-model').value);
  const settingKey = (run, k) => String(run.settings?.[k] ?? 'unknown');
  function updateParameters(rows) {
    const extra = $('compare-parameters');
    const previous = new Map([...extra.querySelectorAll('select')].map(s => [s.dataset.setting, s.value]));
    extra.replaceChildren();
    for (const [key, label] of Object.entries(settingNames)) {
      const values = [...new Set(rows.map(r => settingKey(r.run, key)))];
      if (values.length < 2) continue;
      const input = 'filter-' + key;
      values.sort((a,b) => a.localeCompare(b, 'en', {numeric:true}));
      extra.insertAdjacentHTML('beforeend', field(label, `<select data-setting="${key}" id="${input}">` +
        option('', 'All') + values.map(v => option(v, v === 'unknown' ? 'Not recorded' : nice(v))).join('') + '</select>'));
      if (values.includes(previous.get(key))) $(input).value = previous.get(key);
      $(input).onchange = () => redraw(false);
      searchableSelect(input, 'Filter by ' + label);
    }
    $('compare-extra').hidden = !extra.childElementCount;
  }
  const redraw = (refreshOptions = true) => {
    const g = group(), limit = $('compare-limit');
    const subset = g.rows.filter(sameMethodModel);
    const previous = limit.value;
    limit.innerHTML = option('', 'All output limits') + limitsFor(subset.map(r => r.run));
    if (subset.some(r => limitKey(r.run) === previous)) limit.value = previous;
    searchableSelect('compare-limit', 'Filter by output limit');
    const withinLimit = subset.filter(r => !limit.value || limitKey(r.run) === limit.value);
    if (refreshOptions) updateParameters(withinLimit);
    const filters = [...$('compare-parameters').querySelectorAll('select')].filter(s => s.value);
    $('compare-extra').querySelector('summary').textContent = filters.length ? 'More filters (' + filters.length + ')' : 'More filters';
    const visible = withinLimit.filter(r => filters.every(f => settingKey(r.run, f.dataset.setting) === f.value));
    const { html, highlight } = comparisonRows(visible, sort, descending);
    $('comparison-results').innerHTML =
      html || '<tr><td colspan="9" class="empty">No saved results for these filters. Try clearing a filter.</td></tr>';
    $('compare-count').textContent = visible.length + (visible.length === 1 ? ' result' : ' results');
    $('extremes').hidden = !highlight;
    $('sort-summary').textContent =
      'Sorted by ' + compareColumns[sort] + ' · ' + (descending ? 'descending' : 'ascending');
    page.querySelectorAll('button[data-sort]').forEach((b) => {
      const active = b.dataset.sort === sort;
      b.parentNode.setAttribute('aria-sort', active ? (descending ? 'descending' : 'ascending') : 'none');
      b.querySelector('span').textContent = active ? (descending ? '↓' : '↑') : '↕';
    });
    page.querySelectorAll('[data-track]').forEach((b) => {
      b.setAttribute('aria-pressed', String(track === b.dataset.track));
      b.disabled = b.dataset.track !== 'all' && !g.rows.some((r) => r.track === b.dataset.track);
    });
    page.querySelector('.grid-scroll').scrollTop = 0;
    const warnings = [];
    if (selected === -1) warnings.push('The open result is unscored or incomplete.');
    if (g.mode === 'reviewed' && !g.judge) warnings.push('These records have no verified judge ID.');
    if (g.mode === 'reviewed' && g.judge && g.rows[0].run.judge_model)
      warnings.push('Judge · ' + modelName({model:g.rows[0].run.judge_model}) + '.');
    if (visible.some(r => r.beforeReview)) warnings.push('For a reviewed run, select its model to see both scores.');
    if (visible.some(r => outputLimit(r.run) == null)) warnings.push('A dash means the limit was not recorded.');
    if (visible.length > 1 && new Set(visible.map(r => r.track)).size === 1) {
      const hashes = new Set(visible.map(r => r.input_prompt_sha256));
      if (hashes.size > 1 && !hashes.has(null) && !hashes.has(undefined)) warnings.push('The saved prompts differ.');
      else if (hashes.size === 1 && visible[0].input_prompt_sha256) warnings.push('Same saved prompt.');
    }
    if (visible.some((r) => r.unusable))
      warnings.push('Runs without usable output count missed annotations.');
    note.textContent = warnings.join(' ') + excluded || 'Select a model to review its predictions.';
  };
  function updateGroup() {
    const previous = $('compare-model').value;
    const models = new Map();
    for (const r of group().rows)
      if (!models.has(r.run.model))
        models.set(r.run.model, modelName(r.run.received ? { model: r.run.model } : r.run));
    const opts = [...models].sort((a, b) => a[1].localeCompare(b[1]));
    $('compare-model').innerHTML =
      option('', 'All models') +
      opts.map(([k, v]) => option(k, opts.some(([id, n]) => id !== k && v === n) ? k : v)).join('');
    if (models.has(previous)) $('compare-model').value = previous;
    searchableSelect('compare-model', 'Filter by model');
    if (!group().rows.some(r => r.track === track)) track = 'all';
    redraw();
  }
  page.querySelectorAll('[data-track]').forEach(
    (b) =>
      (b.onclick = () => {
        track = b.dataset.track;
        redraw();
      }),
  );
  page.querySelectorAll('[data-sort]').forEach(
    (b) =>
      (b.onclick = () => {
        const key = b.dataset.sort;
        descending = sort === key ? !descending : !['model', 'track', 'limit', 'FP', 'FN'].includes(key);
        sort = key;
        redraw(false);
      }),
  );
  on('comparison-results', 'click', async (e) => {
    const b = e.target.closest('[data-compare]');
    if (!b) return;
    const id = b.dataset.compare;
    if (!runs().some((r) => r.id === id)) await refreshCatalog();
    if (!page.isConnected || state.pmid !== pmid) return;
    if (!runs().some((r) => r.id === id)) throw Error('This result is no longer available. Reload the page.');
    await selectPaper(pmid, id);
    if (b.hasAttribute('data-before-review') && state.run === id) openView('details');
  });
  $('compare-model').onchange = redraw;
  $('compare-limit').onchange = redraw;
  $('score-group').onchange = updateGroup;
  updateGroup();
}

function sharedAnnotations(peer) {
  if (!peer) return '';
  const differs = state.human.received_references_changed;
  return `<details class="received" ${differs ? 'open' : ''}>
    <summary>Annotations from ${esc(peer.reviewer || 'collaborator')} · ${peer.references.length} facts · ${differs ? 'different from local' : 'same as local'}</summary>
    <div class="stack">${peer.references.map((r) => block(r.gene + ' · ' + nice(r.category), r.annotation || r.term)).join('')}</div>
    ${differs ? '<button id="use-shared">Copy as a new local revision</button>' : ''}
  </details>`;
}
function annotationHistory() {
  const v = state.view;
  modal(
    'Revision history',
    `<p class="small">Read-only · Revision ${v.revision} is active.</p>
    <div class="revision-list">${[...v.history]
      .reverse()
      .map(
        (h) => `
      <details class="revision" data-revision="${h.revision}">
        <summary>Revision ${h.revision} ${h.revision === v.revision ? '· Current' : ''}
          <small>${h.created_at ? esc(new Date(h.created_at).toLocaleString()) : 'Original annotations'} · ${esc(h.annotation_status)} · ${h.fact_count} ${h.fact_count === 1 ? 'fact' : 'facts'}</small>
        </summary>
        <div class="revision-preview" role="status"></div>
      </details>`,
      )
      .join('')}</div>`,
  );
  function list(label, facts) {
    if (!facts.length) return '';
    return `<h3>${label} (${facts.length})</h3><ul>${facts
      .map(
        (
          f,
        ) => `<li><strong>${esc(f.gene_name)}</strong> · ${esc(categories[f.category] || nice(f.category))} ${esc(f.ontology_id || '')}
      <p>${esc(f.statement || f.ontology_label)}</p></li>`,
      )
      .join('')}</ul>`;
  }
  const query = ctx();
  $('dialog-body')
    .querySelectorAll('.revision')
    .forEach((el) => {
      const box = el.querySelector('.revision-preview');
      el.ontoggle = async () => {
        if (!el.open || box.hasChildNodes()) return;
        box.textContent = 'Reading revision…';
        try {
          const h = await api('annotation-history?' + qs({ ...query, revision: el.dataset.revision }));
          if (!box.isConnected) return;
          if (!h.revision) {
            box.innerHTML = list('Original annotations', h.facts) || '<p>No original annotations.</p>';
            return;
          }
          const changed = h.annotation_status !== h.previous_status;
          box.innerHTML =
            (changed
              ? `<p>Status changed from ${esc(h.previous_status)} to ${esc(h.annotation_status)}.</p>`
              : '') +
            list('Added', h.added) +
            list('Removed', h.removed) +
            (!h.added.length && !h.removed.length ? '<p>No changes to the facts.</p>' : '') +
            (h.facts.length
              ? `<details class="expand"><summary>All annotations in this revision</summary>${list('Annotations', h.facts)}</details>`
              : '');
        } catch (err) {
          box.textContent =
            err.message + ' If the workbench was updated, restart the local server and reload.';
        }
      };
    });
}
function annotationView() {
  const v = state.view,
    facts = v.record.facts || [],
    peer = state.detail?.received;
  const filters = state.annotationFilters;
  const categoriesHere = [...new Set(facts.map((f) => f.category))];
  const complete = v.annotation_status === 'complete';
  $('content').innerHTML = `<section class="panel tool-panel" id="annotation-page">
    <div class="tool-heading">
      <div><h2>Reference annotations</h2><p class="small">Revision ${v.revision} · ${complete ? 'Complete' : 'Pending'} · ${facts.length} ${facts.length === 1 ? 'fact' : 'facts'}</p></div>
      <div class="tool-actions"><button id="revision-history">Revision history (${v.history.length})</button><button id="add-fact" class="primary">Add annotation</button></div>
    </div>
    ${state.human?.references_changed ? '<p class="notice">You edited the annotations. Saved scores still use the original reference set.</p>' : ''}
    ${sharedAnnotations(peer)}
    <div class="toolbar" ${facts.length ? '' : 'hidden'}>
      <input type="search" id="annotation-search" aria-label="Search annotations" placeholder="Search gene, term or ontology ID">
      <select id="annotation-category" aria-label="Filter by category">${option('', 'All categories') + categoriesHere.map((c) => option(c, categories[c] || nice(c))).join('')}</select>
      <span class="small">Select a row to edit</span>
    </div>
    <div id="annotation-table"></div>
    <div class="tool-footer paging">
      <button id="change-status">${complete ? 'Reopen annotations' : 'Mark annotations complete'}</button>
      <span class="small" role="status" id="annotation-range"></span>
      <div id="annotation-pages"><button id="annotation-prev">Previous</button><button id="annotation-next">Next</button></div>
    </div>
  </section>`;
  const search = $('annotation-search'),
    category = $('annotation-category');
  if (!categoriesHere.includes(filters.category)) filters.category = '';
  if (!facts.length) filters.search = '';
  search.value = filters.search;
  category.value = filters.category;
  function showPage() {
    const term = filters.search.trim().toLowerCase();
    // Retain the record index through filtering and paging, including repeated gene names.
    const matches = facts
      .map((f, index) => ({ f, index }))
      .filter(
        ({ f }) =>
          (!filters.category || filters.category === f.category) &&
          (!term ||
            [
              f.gene_name,
              f.gene_id,
              f.statement,
              f.ontology_label,
              f.ontology_id,
              categories[f.category],
            ].some((x) =>
              String(x ?? '')
                .toLowerCase()
                .includes(term),
            )),
      );
    const size = 9;
    filters.page = Math.max(0, Math.min(filters.page, Math.ceil(matches.length / size) - 1));
    const start = filters.page * size,
      page = matches.slice(start, start + size);
    $('annotation-table').innerHTML = page.length
      ? `<table class="data-grid annotation-grid">
      <thead><tr><th>Gene</th><th>Category</th><th>Annotation</th><th>Ontology ID</th></tr></thead>
      <tbody>${page
        .map(
          ({ f, index }) => `<tr data-record="${index}">
          <td><strong>${esc(f.gene_name)}</strong></td>
          <td>${esc(categories[f.category] || nice(f.category))}</td>
          <td><button class="link" data-edit="${index}" aria-label="Edit ${esc(f.statement || f.ontology_label)}">${esc(f.statement || f.ontology_label)}</button></td>
          <td>${esc(f.ontology_id || '—')}</td></tr>`,
        )
        .join('')}</tbody></table>`
      : facts.length
        ? '<p class="empty">No annotations match. <button id="reset-annotations" class="link">Clear filters</button></p>'
        : empty(
            'Add the first reference annotation, or mark the paper complete if it has no reference facts.',
          );
    $('annotation-range').textContent = matches.length
      ? `${start + 1}–${start + page.length} of ${matches.length}`
      : '';
    $('annotation-pages').hidden = matches.length <= size;
    $('annotation-prev').disabled = start === 0;
    $('annotation-next').disabled = start + size >= matches.length;
    on('reset-annotations', 'click', () => {
      search.value = category.value = '';
      filter();
    });
  }
  function filter() {
    Object.assign(filters, { search: search.value, category: category.value, page: 0 });
    showPage();
  }
  search.oninput = category.onchange = filter;
  function turnPage(delta) {
    filters.page += delta;
    showPage();
    if ($('annotation-table').getBoundingClientRect().top < 0)
      $('annotation-page').scrollIntoView({ block: 'start' });
  }
  $('annotation-prev').onclick = () => turnPage(-1);
  $('annotation-next').onclick = () => turnPage(1);
  $('annotation-table').onclick = (e) => {
    const row = e.target.closest('[data-record]');
    if (row) annotationForm(Number(row.dataset.record));
  };
  on('revision-history', 'click', annotationHistory);
  showPage();
  on('use-shared', 'click', () => {
    modal(
      'Copy shared annotations',
      `<form id="copy-form">
      <p>Use ${peer.references.length} shared facts as a new ${esc(peer.annotation_status)} revision? Previous annotations and verdicts stay in the local history. Reviews on the new revision start empty.</p>
      <div><button class="primary">Save new revision</button></div></form>`,
    );
    form('copy-form', () => saveFacts(peer.facts ?? peer.references, peer.annotation_status));
  });
  on('add-fact', 'click', () => annotationForm());
  on('change-status', 'click', () => {
    const status = v.annotation_status === 'pending' ? 'complete' : 'pending';
    modal(
      'Change annotation status',
      '<form id="status-form"><p>' +
        esc(
          status === 'complete'
            ? 'Use the current ' +
                facts.length +
                ' reference facts as a completed annotation set for this paper?'
            : 'Mark the reference as pending while you continue annotation?',
        ) +
        '</p><p class="small">This starts a new revision. Existing reviews stay with the earlier version.</p><div><button class="primary">Save as ' +
        status +
        '</button></div></form>',
    );
    form('status-form', () => saveFacts(facts, status));
  });
}
async function saveFacts(facts, status) {
  const revision = state.view.revision;
  const saved = await api('annotations', {
    ...ctx(),
    facts,
    annotation_status: status,
    expected_revision: state.view.revision,
  });
  closeModal();
  if (state.tab === 'facts') state.tab = 'annotations';
  await selectPaper(state.pmid, state.run, false);
  message(
    saved.revision === revision
      ? 'No changes to save.'
      : 'Saved annotation revision ' + state.view.revision + '.',
  );
}
function annotationForm(index) {
  const facts = state.view.record.facts || [],
    f = facts[index] || {};
  modal(
    index === undefined ? 'Add annotation' : 'Edit annotation',
    '<form id="annotation-form">' +
      (state.human?.version
        ? '<p class="notice">Editing annotations creates a new revision. Your previous reviews stay with the current revision.</p>'
        : '') +
      '<div class="form-pair">' +
      field('Gene', '<input id="gene" required>') +
      field(
        'Category',
        '<select id="category">' +
          state.catalog.categories.map((c) => option(c, categories[c] || nice(c))).join('') +
          '</select>',
      ) +
      '</div>' +
      field('Ontology term', '<input id="term" required>') +
      field('Ontology ID (optional)', '<input id="ontology">') +
      field('Statement (generated if blank)', '<textarea id="statement" rows="3"></textarea>') +
      '<small id="edit-preview" role="status" hidden></small>' +
      '<div class="buttons"><button class="primary">Save annotation</button>' +
      (index !== undefined ? '<button type="button" id="remove-fact">Remove annotation</button>' : '') +
      '</div></form>',
  );
  $('gene').value = f.gene_name || '';
  $('category').value = f.category || state.catalog.categories[0];
  $('term').value = f.ontology_label || '';
  $('ontology').value = f.ontology_id || '';
  $('statement').value = f.statement || '';
  function draft() {
    const edited = {
      gene_name: $('gene').value.trim(),
      category: $('category').value,
      ontology_label: $('term').value.trim(),
      ontology_id: $('ontology').value.trim(),
      statement: $('statement').value.trim(),
    };
    const changed =
      index !== undefined &&
      ['gene_name', 'category', 'ontology_label', 'ontology_id'].some((k) => (f[k] || '') !== edited[k]);
    const notices = [];
    if (changed && edited.statement === f.statement) {
      edited.statement = '';
      if (f.statement) notices.push('Saving will regenerate the statement unless you edit it.');
    }
    if (changed && edited.ontology_label !== f.ontology_label && edited.ontology_id === f.ontology_id) {
      edited.ontology_id = '';
      if (f.ontology_id) notices.push('Enter the new term’s ID or the old ID will be cleared.');
    }
    if (changed && (f.source_refs?.length || f.evidence_codes?.length))
      notices.push('The original source and evidence metadata will stay with the previous revision.');
    return { fact: changed ? edited : { ...f, ...edited }, notices };
  }
  $('annotation-form').oninput = () => {
    const { notices } = draft();
    $('edit-preview').hidden = !notices.length;
    $('edit-preview').textContent = notices.join(' ');
  };
  form('annotation-form', () => {
    const updated = facts.slice();
    updated[index ?? updated.length] = draft().fact;
    return saveFacts(updated, state.view.annotation_status);
  });
  on('remove-fact', 'click', () => {
    modal(
      'Remove reference annotation',
      '<form id="remove-form">' +
        block('Reference to remove', f.statement || f.ontology_label) +
        '<p>The prior revision stays in the review history.</p><div><button class="primary">Remove from current revision</button></div></form>',
    );
    form('remove-form', () =>
      saveFacts(
        facts.filter((_, i) => i !== index),
        state.view.annotation_status,
      ),
    );
  });
}
function runView() {
  const d = state.detail,
    h = state.human;
  const dl = (entries) =>
    `<dl class="readout">${entries.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v ?? '—')}</dd>`).join('')}</dl>`;
  const fold = (title, contents) => `<details class="fold"><summary>${title}</summary>${contents}</details>`;
  const scores = (m) =>
    ['f1', 'precision', 'recall']
      .map(
        (k) =>
          `<div title="${esc(metricHelp[k])}"><span>${metricLabels[k]}</span><strong>${precisePct(m?.[k])}</strong></div>`,
      )
      .join('');
  let body = '<div class="tool-heading"><div><h2>Scores and run details</h2>';
  if (d) {
    const counts = h.counts,
      m = d.metrics,
      q = d.quality,
      f = d.fact_review;
    const reviewed = counts.matched + counts.no_match;
    const scored = m.TP != null;
    const step = stages[d.score_stage] || nice(d.score_stage);
    const aiCount = scored ? m.TP + m.FP : null;
    const unscored = q.unscored_prediction_count;
    const userNote = h.metrics
      ? ''
      : state.view.annotation_status !== 'complete'
        ? 'Complete the annotations to calculate review scores.'
        : q.content_evaluable === false
          ? 'There is no usable prediction to review.'
          : 'Scores appear after all eligible predictions have been reviewed.';
    const tokenSettings = d.run.settings || {};
    const source = d.paper.target_gene_source;
    const sourceLabel = { title_abstract: 'Title and abstract', ground_truth_fallback: 'Reference annotations (assisted)' };
    const hasJudge = d.run.has_review && d.score_stage !== 'deterministic_pre_judge';
    const judgeName = d.run.judge_model && modelName({model: d.run.judge_model});
    const before = hasJudge && scored && d.exact_metrics?.TP != null
      ? compactTable(['Scoring', 'Matched', 'Unmatched', 'Missed', 'Precision', 'Recall', 'F1'],
        [[d.exact_metrics, 'Exact'], [m, d.score_stage === 'judge_adjusted_partial' ? 'Partial review' : 'With judge']]
          .map(([s, name]) => [name, s.TP, s.FP, s.FN, precisePct(s.precision), precisePct(s.recall), precisePct(s.f1)]),
        'Before and after semantic review') : '';
    body += `<p class="small">${esc(modelName(d.run))} · ${esc(tracks[d.track])} · ${esc(limitText(d.run))} · ${esc(step)}</p></div>
      <button id="reevaluate" ${!d.sources.run_dir ? 'disabled' : ''}>Re-evaluate saved extraction</button></div>
      <div class="score-overview">
        <section><h3>System scores</h3>
          <div class="score-values">${scores(m)}</div>
          <p class="small">${scored ? `${m.TP} matches from ${aiCount} scored predictions and ${d.references.length} annotations.` : 'No score available for this reference set.'}</p>
        </section>
        <section class="fact-totals"><h3>Fact breakdown</h3>
          ${Object.keys(factCounts)
            .map(
              (k) =>
                `<div class="${k.toLowerCase()}"><span>${labels[k]}</span><strong>${m[k] ?? '—'}</strong></div>`,
            )
            .join('')}
        </section>
      </div>
      ${before}
      ${scoreGuide()}
      <div class="score-sub">
        <section><h3>Extraction and judge</h3>
          ${dl([
            ['AI predictions', d.predictions.length + (unscored ? ' (' + unscored + ' unscored)' : '')],
            [
              'Output validation',
              q.content_evaluable === false
                ? 'No usable output'
                : q.source_status === 'invalid'
                  ? 'Format issues · scored where possible'
                  : nice(q.source_status) || 'Unknown',
            ],
            [
              'Candidate pairs judged',
              f.requested ? f.reviewed + ' of ' + f.requested : 'No candidate pairs',
            ],
            [
              'Target genes',
              d.track === 'B' ? 'None supplied (blind)' : (d.paper.target_genes || []).join(', ') || '—',
            ],
            ...(d.track === 'B' ? [] : [['Gene list source', sourceLabel[source] || nice(source) || 'Not recorded']]),
            ...(hasJudge ? [[d.received ? 'Reported judge' : 'Judge model', judgeName || 'Not verified']] : []),
          ])}
        </section>
        <section><h3>Your review <small>Revision ${state.view.revision}</small></h3>
          <p class="small">${reviewed} of ${counts.scorable} eligible predictions reviewed</p>
          <progress value="${reviewed}" max="${counts.scorable || 1}" aria-label="Predictions reviewed"></progress>
          ${userNote ? `<p class="small">${esc(userNote)}</p>` : `<div class="score-values">${scores(h.metrics)}</div>`}
          ${h.references_changed ? '<p class="small">The reference set changed. System scores still use the saved run.</p>' : ''}
        </section>
      </div>`;
    if (d.received) {
      const peer = d.received;
      body += fold(
        'Shared review',
        dl([
          ['Shared by', peer.reviewer || 'Collaborator'],
          ['Exported', peer.exported_at],
          ['Shared verdicts', peer.decisions.length],
          ['Shared F1', pct(peer.metrics?.f1)],
        ]),
      );
    }
    const perGene = d.track === 'A2';
    const calls = perGene && d.calls?.length ? compactTable(
      ['Target gene', 'Input tokens', 'Output tokens', 'Limit hit', 'Format'],
      d.calls.map(c => [c.target_gene, tokenCount(c.input_tokens), tokenCount(c.output_tokens),
        yesNo(c.hit_output_token_limit), nice(c.status)]), 'Extraction calls by gene') : '';
    body += fold(
      'Token usage' + (perGene ? ' by gene' : '') + ' · ' + esc(limitText(d.run)),
      (perGene ? '<p class="small">Each gene gets the full limit. Paper totals add up all extraction calls.</p>' : '') +
      dl([
        ['Output limit per call', tokenCount(outputLimit(d.run))],
        ['Input tokens per paper', tokenCount(q.input_tokens)],
        ['Output tokens per paper', tokenCount(q.output_tokens)],
        [perGene ? 'Any call hit the limit' : 'Output limit reached', yesNo(q.hit_output_token_limit)],
        ...(q.elapsed_seconds != null && q.elapsed_seconds !== '' ? [['Generation time (s)', q.elapsed_seconds]] : []),
      ]) + calls,
    );
    body += fold(
      'Extraction settings and validation',
      '<p class="small">Recorded settings for this extraction. Provider defaults may apply.</p>' +
      dl(Object.entries(settingNames).filter(([key]) => tokenSettings[key] != null)
        .map(([key, label]) => [label, typeof tokenSettings[key] === 'boolean'
          ? yesNo(tokenSettings[key]) : nice(String(tokenSettings[key]))])) +
      dl([['Parse error', q.parse_error], ['Strict format passed', q.strict_valid],
        ['JSON valid', q.json_valid], ['Schema valid', q.schema_valid],
        ['Target genes valid', q.target_genes_valid], ['Statement templates valid', q.statement_templates_valid],
        ['Verbatim evidence valid', q.verbatim_evidence_valid], ['Prompt truncated', q.prompt_truncated]]
        .filter(([,v]) => typeof v === 'boolean').map(([k,v]) => [k,yesNo(v)])),
    );
    body += fold(
      'Run settings and saved files',
      dl([
        ['Model', d.model],
        ['Run ID', d.run.run_id],
        ['Matching policy', nice(d.policy)],
        ['Judge protocol', d.fact_judge_protocol],
        ['Evaluation status', nice(q.evaluation_status)],
        ['Run reference', d.paper.annotation_status],
        ['Prompt fingerprint', q.input_prompt_sha256],
        ['Evaluation fingerprint', d.fingerprint],
        ['Active paper fingerprint', state.view.paper_sha256],
        ...Object.entries(d.sources)
          .filter(([, v]) => v)
          .map(([k, v]) => [nice(k), v]),
      ]),
    );
    body += fold(
      'Raw model output',
      '<pre>' + esc(d.raw ?? 'Raw output is unavailable for this run.') + '</pre>',
    );
  } else body += '</div></div>' + empty('No extraction has been recorded for this paper.');
  body += `<details class="fold" ${state.job ? 'open' : ''}><summary id="job-heading">Workbench jobs</summary><div id="job-list">Loading…</div></details>`;
  $('content').innerHTML = '<section id="score-page" class="panel tool-panel">' + body + '</section>';
  on('reevaluate', 'click', () => jobForm(true));
  const selected = state.pmid,
    list = $('job-list');
  api('jobs')
    .then((jobs) => {
      if (!list.isConnected) return;
      const own = jobs.filter((j) => j.pmid === selected);
      $('job-heading').textContent = 'Workbench jobs (' + own.length + ')';
      list.innerHTML = own.length
        ? own
            .map(
              (j) =>
                `<p>${esc(j.track + ' · ' + modelName(j) + ' · ' + j.action + ' · ' + j.status)}${j.error ? ' · ' + esc(j.error) : ''}</p>`,
            )
            .join('')
        : '<small>No workbench jobs for this paper.</small>';
    })
    .catch((err) => {
      if (list.isConnected) list.textContent = err.message;
    });
}

// Import only on an explicit click. Reading the catalog can discover new completed
// evaluations, but never writes the inbox or submits model work.
async function syncLibrary() {
  if (!state.catalog?.can_sync) {
    modal(
      'Sync local files',
      '<p>Restart the local Python server to enable folder sync, then reload this page.</p>',
    );
    return;
  }
  modal('Sync local files', '<p>Checking data/inbox and saved evaluations…</p>');
  const previous = state.catalog;
  const report = await api('sync', {});
  state.catalog = report.catalog;
  if (state.view) controls();
  const oldRuns = new Map(previous.papers.flatMap((p) => p.runs.map((r) => [r.id, r.modified_ms])));
  const added = new Set(report.new_runs || []);
  const imported = new Set(report.imported);
  const results = [];
  for (const item of state.catalog.papers) {
    const fresh = item.runs.filter(
      (r) => added.has(r.id) || !oldRuns.has(r.id) || oldRuns.get(r.id) !== r.modified_ms,
    );
    if (imported.has(item.pmid)) results.push({ item });
    for (const run of fresh) results.push({ item, run });
  }
  const errors = report.errors.map(
    (issue) =>
      `<li><strong>${esc(issue.file)}${issue.line ? ' · line ' + esc(issue.line) : ''}</strong> — ${esc(issue.message)}</li>`,
  );
  const warnings = (state.catalog.warnings || []).map((text) => `<li>${esc(text)}</li>`);
  const overview = `${imported.size} papers imported · ${report.skipped.length} already in the library · ${results.filter((row) => row.run).length} updated paper results`;
  if (!$('modal').open || $('dialog-title').textContent !== 'Sync local files') return;
  modal(
    'Local files checked',
    `<p>${overview}</p>
    ${errors.length || warnings.length ? `<div class="notice error"><strong>Files to check</strong><ul class="sync-errors">${errors.join('')}${warnings.join('')}</ul></div>` : ''}
    ${results.length ? `<input type="search" id="sync-search" aria-label="Find updates" placeholder="Title, PMID or model" ${results.length <= pageSize ? 'hidden' : ''}>
      <ul class="paper-list" id="synced-papers"></ul>` : ''}
    <p class="small">Add <code>PMID.txt</code>, JSON or JSONL papers to <code>data/inbox/</code>. Saved results appear after evaluation in notebook 03 or the workbench. Sync does not run a model.</p>`,
  );
  if (!results.length) return;
  const entries = results.map((result) => ({
    item: result,
    title: result.item.title || 'Untitled paper',
    info: 'PMID ' + result.item.pmid + ' · ' + (result.run ? runLabel(result.run) + ' · ' + result.run.track : 'Imported paper'),
  }));
  choiceList($('synced-papers'), $('sync-search'), entries, async ({ item, run }) => {
    await selectPaper(item.pmid, run?.id);
    closeModal();
  });
}

async function paperLibrary() {
  await refreshCatalog();
  if (state.view) controls();
  const papers = state.catalog.papers;
  const mixed = papers.some((p) => p.runs.length) && papers.some((p) => !p.runs.length);
  const shared = papers.some((p) => p.runs.some((r) => r.received));
  modal(
    'Choose a paper',
    `<div class="library-search">
      ${field('Find a paper', '<input type="search" id="paper-search" placeholder="Article title or PMID">')}
      ${mixed ? '<select id="paper-status" aria-label="Saved results"><option value="all">All papers</option><option value="with">With results</option><option value="without">No results yet</option></select>' : ''}
    </div>
    ${shared ? '<label class="check"><input type="checkbox" id="shared-only">Shared reviews only</label>' : ''}
    <ul class="paper-list" id="papers"></ul>`,
  );
  const status = $('paper-status'), sharedOnly = $('shared-only');
  const entries = papers.map((p) => ({
    item: p,
    pmid: p.pmid,
    current: p.pmid === state.pmid,
    title: p.title || 'Untitled paper',
    info: 'PMID ' + p.pmid + ' · ' +
      (p.runs.length ? p.runs.length + (p.runs.length === 1 ? ' saved run' : ' saved runs') : 'No results yet') +
      (p.runs.some((r) => r.received) ? ' · Shared' : ''),
  }));
  function include(p) {
    if (sharedOnly?.checked) return p.runs.some((r) => r.received);
    if (status?.value === 'with') return p.runs.length > 0;
    if (status?.value === 'without') return !p.runs.length;
    return true;
  }
  const filter = choiceList($('papers'), $('paper-search'), entries, async (p) => {
    const run = sharedOnly?.checked ? p.runs.find((r) => r.received)?.id : state.run;
    await selectPaper(p.pmid, run);
    closeModal();
  }, include);
  if (status) status.onchange = filter;
  if (sharedOnly) sharedOnly.onchange = () => {
    if (status) {
      status.value = sharedOnly.checked ? 'with' : 'all';
      status.disabled = sharedOnly.checked;
    }
    filter();
  };
  $('paper-search').focus();
}
function importForm() {
  modal(
    'Import paper or review',
    '<form id="import-form">' +
      field(
        'Input format',
        '<select id="input-format">' +
          option('text', 'Paper text') +
          option('json', 'Review package, prepared paper or BioC JSON') +
          '</select>',
      ) +
      '<div id="text-input" class="stack">' +
      field(
        'PMID',
        '<input id="import-pmid" inputmode="numeric" pattern="[1-9][0-9]*" title="Enter a positive numeric PMID without leading zeros" required>',
      ) +
      field('Article title', '<input id="import-title" required>') +
      field('Paper text', '<textarea id="import-text" rows="6" required></textarea>') +
      field('Target genes for A1 / A2 (optional, comma-separated)', '<input id="import-genes">') +
      '</div><div id="json-input" hidden>' +
      field('One JSON file', '<input type="file" id="paper-file" accept=".json,.jsonl,application/json">') +
      field('Or paste one JSON record', '<textarea id="paper-json" rows="6"></textarea>') +
      '</div><div><button class="primary">Import paper</button></div></form>',
  );
  $('input-format').onchange = () => {
    const text = $('input-format').value === 'text';
    $('text-input').hidden = !text;
    $('json-input').hidden = text;
    $('text-input')
      .querySelectorAll('input,textarea')
      .forEach((input) => (input.disabled = !text));
    $('json-input')
      .querySelectorAll('input,textarea')
      .forEach((input) => (input.disabled = text));
  };
  $('input-format').onchange();
  form('import-form', async () => {
    let payload;
    if ($('input-format').value === 'text')
      payload = {
        pmid: $('import-pmid').value.trim(),
        title: $('import-title').value,
        text: $('import-text').value,
        target_genes: $('import-genes')
          .value.split(',')
          .map((x) => x.trim())
          .filter(Boolean),
      };
    else {
      const f = $('paper-file').files[0];
      if (f && f.size > 12 * 1024 * 1024) throw Error('Select one paper up to 12 MiB.');
      if (f && $('paper-json').value.trim())
        throw Error('Choose one file or paste JSON, then clear the other input.');
      if (f) {
        try {
          payload = new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer());
        } catch {
          throw Error('Choose a readable UTF-8 JSON file.');
        }
      } else payload = $('paper-json').value;
      if (!payload.trim()) throw Error('Choose a JSON file or paste a single paper or review.');
      // The server checks the unmodified text so it can identify duplicate keys and report locations.
    }
    if (typeof payload !== 'string') {
      if (!payload.title.trim()) throw Error('Enter the article title.');
      if (!payload.text.trim()) throw Error('Enter the article text.');
    }
    const result = await api('papers', payload);
    await refreshCatalog();
    await selectPaper(result.pmid, result.run_id);
    closeModal();
    message(
      result.received
        ? 'Review package opened. Your own verdicts are saved separately.'
        : 'Paper imported into the local library.',
    );
  });
}

function exportForm() {
  const snapshot = { ...ctx(), version: state.human?.version ?? '' };
  modal(
    'Export this review',
    `<div class="stack">${field('Reviewer name or initials (optional)', '<input id="reviewer" maxlength="100" autocomplete="off">')}
    <button class="export-choice" id="export-json"><span><strong>Review package · JSON</strong><small>Send the paper, predictions and verdicts to a collaborator for independent review.</small></span></button>
    <button class="export-choice" id="export-md"><span><strong>Readable report · Markdown</strong><small>Share scores, statements and judge explanations.</small></span></button>
    </div>`,
  );
  for (const format of ['json', 'md'])
    on('export-' + format, 'click', async () => {
      const response = await fetch(
        '/api/export?' + qs({ ...snapshot, reviewer: $('reviewer').value.trim(), format }),
      );
      if (!response.ok) throw Error((await response.json()).error);
      const filename = response.headers.get('content-disposition')?.match(/filename="([^"]+)"/)?.[1];
      const url = URL.createObjectURL(await response.blob());
      const a = document.createElement('a');
      a.href = url;
      a.download = filename || 'CurateBench.' + format;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    });
}
function jobForm(rescore = false) {
  const { view: v, detail: d, catalog } = state;
  const settings = catalog.job_options;
  if (!settings)
    return modal(
      'Model settings',
      '<p>Restart the local workbench and reload to use the updated model settings.</p>',
    );
  const { models, judge } = settings;
  const caps = settings.output_limits || [2048, 4096];
  if (!rescore && !models.length) {
    return modal(
      'Connect a model',
      '<p>' +
        esc(settings.error || 'No extraction model is configured on this computer.') +
        '</p>' +
        '<p class="partition">Add your model settings to the project’s <code>.env</code> using <code>.env.example</code>, then reload. See <code>docs/WORKBENCH.md</code> for setup.</p>',
    );
  }
  const names = models.map((m) => modelName({ model: m.id }));
  const entries = models.map((m, i) =>
    option(m.id, names.indexOf(names[i]) === names.lastIndexOf(names[i]) ? names[i] : m.id),
  );
  modal(
    rescore ? 'Re-evaluate saved extraction' : 'Run a model',
    '<form id="job-form">' +
      (rescore
        ? '<p>Score the saved ' + esc(d.track) + ' output against annotation revision ' + v.revision + '.</p>'
        : field('Model', '<select id="job-model">' + entries.join('') + '</select>') +
          field(
            'How should genes be selected?',
            '<select id="job-track">' +
              Object.keys(tracks)
                .map((k) => option(k, trackNames[k] + ' (' + k + ')'))
                .join('') +
              '</select>',
          ) +
          '<div id="budget">' + field('Maximum answer length per request', '<select id="job-cap">' +
            caps.map((n) => option(n, tokenCount(n) + ' tokens')).join('') + '</select>') + '</div>' +
          '<small id="call-count"></small>') +
      '<small id="job-note"></small>' +
      '<label class="check" id="judge-line"><input id="semantic" type="checkbox">Review matches and evidence with ' +
      esc(judge ? modelName({ model: judge }) : '') +
      '</label>' +
      '<label class="check" id="live-line"><input id="live" type="checkbox">Send paper data to the selected models for this run. Usage may incur charges.</label><div><button class="primary">' +
      (rescore ? 'Start evaluation' : 'Start extraction') +
      '</button></div></form>',
  );
  const selectedModel = () => !rescore && models.find((m) => m.id === $('job-model').value);
  const pending = v.annotation_status !== 'complete';
  $('judge-line').hidden = !judge || pending;
  $('semantic').disabled = !judge || pending;
  const sync = () => {
    const live = !rescore || $('semantic').checked;
    $('live-line').hidden = !live;
    $('live').required = live;
    $('live').checked = false;
    const notes = [];
    if (pending) notes.push('Complete the human annotations before scoring the extracted facts.');
    if (!live) notes.push('This will run locally and reuse saved predictions.');
    $('job-note').textContent = notes.join(' ');
    $('job-note').hidden = !notes.length;
    if (!rescore) {
      $('budget').hidden = !selectedModel().limit;
      const n = v.record.target_genes?.length || 0,
        t = $('job-track').value;
      const missing = t !== 'B' && !n;
      $('job-form').querySelector('button.primary').disabled = missing;
      $('call-count').textContent = missing
        ? 'This paper has no target genes listed. Choose “AI finds the genes (B)” to continue.'
        : t === 'A2' ? `The AI reads this paper once per gene (${n} ${n === 1 ? 'request' : 'requests'}).` +
          (selectedModel().limit ? ' Each answer has its own length limit.' : '')
        : t === 'A1' ? `The AI receives all ${n} supplied ${n === 1 ? 'gene' : 'genes'} in one request.`
        : 'The AI reads the paper once and identifies the genes itself.';
    }
  };
  if (!rescore) {
    const currentModel = d?.run?.model ?? d?.model;
    if (models.some((m) => m.id === currentModel)) $('job-model').value = currentModel;
    searchableSelect('job-model', 'Choose a model');
    $('job-track').value = d?.track || 'B';
    $('job-cap').value = String(caps.includes(outputLimit(d?.run)) ? outputLimit(d.run) : 2048);
    for (const id of ['job-model', 'job-track', 'job-cap']) $(id).onchange = sync;
  }
  $('semantic').onchange = sync;
  sync();
  form('job-form', async () => {
    const job = await api('jobs', {
      ...ctx(),
      action: rescore ? 'evaluate' : 'extract',
      track: rescore ? d.track : $('job-track').value,
      max_completion_tokens: selectedModel()?.limit ? Number($('job-cap').value) : undefined,
      connection_revision: settings.revision,
      model: rescore ? undefined : $('job-model').value,
      semantic: $('semantic').checked,
      confirm_live: $('live').checked,
    });
    closeModal();
    state.tab = 'details';
    render();
    watchJob(job);
  });
}
async function watchJob(job) {
  state.job = job.id;
  $('new-run').disabled = true;
  try {
    while (state.job === job.id) {
      message('Job for PMID ' + job.pmid + ' · ' + job.track + ' · ' + nice(job.phase));
      if (job.status === 'failed' && !job.evaluation_dir) {
        message(job.error || 'Job failed.', true);
        if (state.tab === 'details') render();
        return;
      }
      if (job.status === 'completed' || job.status === 'failed') {
        await refreshCatalog();
        if (state.pmid === job.pmid && !$('modal').open && !$('reader').open) {
          const options = runs().filter((r) => r.track === job.track);
          const selected = options.find((r) => r.job_id === job.id);
          if (!selected) throw Error('Job completed, but the evaluation is unavailable in the catalog.');
          await selectPaper(job.pmid, selected?.id);
        }
        if (job.status === 'failed')
          message('Exact evaluation saved. ' + (job.error || 'Semantic review failed.'), true);
        else message('Evaluation saved for PMID ' + job.pmid + ' · ' + job.track + '.');
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 1400));
      job = await api('jobs?' + qs({ id: job.id }));
    }
  } catch (err) {
    showError(err);
  } finally {
    state.job = null;
    $('new-run').disabled = !state.view;
    if (state.view) controls();
  }
}

on('library', 'click', paperLibrary);
on('article', 'click', () => readArticle());
on('sync', 'click', syncLibrary);
on('back', 'click', () => openView(state.detail ? 'facts' : 'annotations'));
on('close-modal', 'click', closeModal);
on('change-run', 'click', chooseResult);
on('import', 'click', importForm);
on('export', 'click', exportForm);
on('new-run', 'click', () => jobForm(false));
for (const id of ['annotations', 'details', 'compare']) on(id, 'click', () => openView(id));
document.addEventListener('click', (e) => {
  if (!e.target.closest('#more summary')) $('more').open = false;
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && $('more').open) {
    $('more').open = false;
    $('more').querySelector('summary').focus();
  }
});
async function openWorkspace() {
  await refreshCatalog();
  const params = new URLSearchParams(location.search),
    def = state.catalog.default;
  const requested = state.catalog.papers.find((p) => p.pmid === params.get('pmid'));
  const pmid = requested?.pmid || def?.pmid || state.catalog.papers[0]?.pmid;
  if (pmid) await selectPaper(pmid, requested ? params.get('run') : def?.run_id);
  else {
    $('content').innerHTML =
      '<section class="panel pad empty"><p>Open a review package or add your first paper.</p><button id="first-import" class="primary">Import paper or review</button></section>';
    on('first-import', 'click', importForm);
    $('content').setAttribute('aria-busy', 'false');
  }
  const jobs = await api('jobs');
  const active = jobs.find((j) => ['running', 'queued'].includes(j.status));
  if (active) watchJob(active);
}
openWorkspace().catch((e) => {
  showError(e);
  $('content').setAttribute('aria-busy', 'false');
});
