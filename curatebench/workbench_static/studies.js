'use strict';

// All data here comes from saved score tables. Reading a report never starts a model.
function reportTable(headings, rows, caption, table = $('study-table'), download = $('download-table')) {
  let column = headings.indexOf('F1'), descending = true;
  const draw = () => {
    if (!rows.length) {
      table.innerHTML = empty('No rows for these filters.');
      return;
    }
    if (column >= 0) rows.sort((a, b) => {
      const x = a[column], y = b[column];
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      const diff = typeof x === 'number' ? x - y : String(x).localeCompare(String(y), 'en', {numeric: true});
      return (descending ? -diff : diff) || a[0].localeCompare(b[0]);
    });
    const value = (v, i) => v == null ? '—' :
      (['Precision','Recall','F1'].includes(headings[i]) || headings[i].startsWith('F1 · ')) ? precisePct(v) :
      headings[i] === 'Change' ? (v > 0 ? '+' : '') + v.toFixed(2) + ' pp' :
      typeof v === 'number' ? tokenCount(v) : v;
    table.innerHTML = compactTable(headings, rows.map(row => row.map(value)), caption);
    table.querySelectorAll('th').forEach((th, i) => {
      th.setAttribute('aria-sort', i !== column ? 'none' : descending ? 'descending' : 'ascending');
      th.innerHTML = '<button type="button">' + esc(headings[i]) +
        '<span aria-hidden="true"> ' + (i !== column ? '↕' : descending ? '↓' : '↑') + '</span></button>';
      th.firstElementChild.onclick = () => {
        descending = i === column ? !descending : typeof rows[0][i] === 'number';
        column = i;
        draw();
        table.querySelectorAll('th button')[i].focus();
      };
    });
  };
  draw();
  download.disabled = !rows.length;
  download.onclick = () => {
    // Keep the study and filters attached to each row in a standalone export.
    const cell = v => '"' + (typeof v === 'number' ? String(v) : String(v ?? '').replace(/^(?=\s*[=+@-])/, "'")).replaceAll('"', '""') + '"';
    const lines = [['Selection', ...headings], ...rows.map(row => [caption, ...row])];
    const link = document.createElement('a');
    link.download = 'CurateBench-' + caption.replace(/[^a-z0-9]+/gi, '-').slice(0,110) + '.csv';
    link.href = URL.createObjectURL(new Blob([lines.map(line => line.map(cell).join(',')).join('\r\n')], {type:'text/csv'}));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  };
}

function paperScores(limits, method, stage, context) {
  const group = $('paper-scores'), model = $('paper-model');
  const previous = model.value;
  const models = limits.by_track[method].map(row => row.model);
  model.innerHTML = models.map(name => option(name, name)).join('');
  if (models.includes(previous)) model.value = previous;
  const f1 = ({TP, FP, FN}) => TP ? (2 * TP) / (2 * TP + FP + FN) : 0;
  const draw = () => {
    const rows = limits.paper_scores.filter(r => r.track === method && r.stage === stage && r.model === model.value)
      .map(({pmid, before, after}) => {
        const pair = (x, y) => x + ' → ' + y;
        const flags = k => pair(yesNo(before[k]), yesNo(after[k]));
        return [pmid, f1(before), f1(after), 100 * (f1(after) - f1(before)),
          pair(before.TP, after.TP), flags('parse_error'), flags('hit')];
      });
    reportTable(['PMID','F1 · ' + tokenCount(limits.low),'F1 · ' + tokenCount(limits.high),
      'Change','Matched','Parse error','Limit hit'], rows, context + ' · ' + model.value,
      $('paper-table'), $('download-papers'));
  };
  model.onchange = draw;
  group.ontoggle = () => { if (group.open) draw(); };
  if (group.open) draw();
}

async function studyView() {
  $('content').innerHTML = `<section class="panel tool-panel" id="study-page">
    <div class="tool-heading"><div><h2>Compare results</h2>${compareTabs(true)}</div>
      <button id="download-table" type="button" disabled>Download CSV</button></div>
    ${scoreGuide()}
    <div id="study-tools" class="toolbar"></div>
    <div id="study-title" role="status">Reading completed reports…</div>
    <div id="study-table"></div><p class="small" id="study-note"></p>
    <div id="study-papers"></div>
    <p class="small" id="study-warnings"></p></section>`;
  const page = $('study-page');
  on('single-paper','click',() => openView('compare'));
  let data;
  try {
    data = await api('studies');
  } catch (err) {
    if (page.isConnected) $('study-title').textContent =
      err.message + ' If the workbench was updated, restart its local server and reload.';
    return;
  }
  if (!page.isConnected) return;
  const { studies, limits } = data;
  if (data.skipped) $('study-warnings').textContent = 'Some incomplete or inconsistent reports were excluded.';
  if (!limits && !studies.length) {
    $('study-title').textContent = 'No verified report yet. Run notebook 04 or restore a study and reopen this view.';
    return;
  }
  const tools = $('study-tools');
  tools.innerHTML = field('Report', '<select id="study-select">' +
    (limits ? option('limits', 'Output limits · ' + limits.papers + ' matched papers') : '') +
    studies.map(s => option(s.id, s.title)).join('') + '</select>') +
    '<div id="study-filters"></div>';
  const choice = $('study-select');
  searchableSelect('study-select', 'Choose a report', id => {
    const s = studies.find(item => item.id === id);
    return s ? [s.models + ' models', s.policy, nice(s.source)].filter(Boolean).join(' · ') :
      Object.keys(limits.by_track || {B: limits.rows}).join(' / ') + ' · ' + tokenCount(limits.low) + ' vs ' + tokenCount(limits.high);
  });
  const pick = (key, name, values) => field(name, '<select id="study-' + key + '">' +
    values.map(([k,v]) => option(k, v)).join('') + '</select>');
  const stages = [['fact_reviewed', 'Judge-reviewed'], ['exact', 'Exact matches']];
  const renderReport = () => {
    const filters = $('study-filters'), title = $('study-title'), note = $('study-note');
    $('study-papers').replaceChildren();
    if (choice.value === 'limits') {
      const byTrack = limits.by_track || {B: limits.rows};
      const methods = Object.entries(tracks).filter(([key]) => byTrack[key]?.length);
      if (limits.paper_scores?.length) {
        $('study-papers').innerHTML = `<details class="fold" id="paper-scores"><summary>Per-paper scores</summary>
          <div class="toolbar">${field('Model', '<select id="paper-model"></select>')}
            <button id="download-papers" type="button">Download paper CSV</button></div>
          <p class="small">The summary pools counts across papers. Each row here scores one paper separately.</p>
          <div id="paper-table"></div></details>`;
      }
      filters.innerHTML = pick('stage','Scoring',stages) +
        (methods.length > 1 ? pick('method', 'Method', methods) : '');
      const drawLimits = () => {
        const method = $('study-method')?.value || methods[0][0];
        const reviewed = $('study-stage').value === 'fact_reviewed';
        const field = reviewed ? 'reviewed' : 'exact';
        const low = tokenCount(limits.low), high = tokenCount(limits.high);
        const context = limits.papers + ' matched papers · ' + tracks[method] + ' · ' +
          (reviewed ? 'Judge-reviewed' : 'Exact') + ' F1 · ' + low + ' → ' + high + ' tokens per call';
        title.innerHTML = '<h3>Does a higher output limit help?</h3><p class="small">' + esc(context) + '</p>';
        const pair = (a,b) => a == null || b == null ? '—' : a + ' → ' + b;
        const rows = byTrack[method].map(({model,before,after}) => {
          const a = before[field], b = after[field];
          return [model, a, b, a == null || b == null ? null : (b-a)*100,
            pair(before.parse_errors, after.parse_errors), pair(before.output_cap_papers, after.output_cap_papers)];
        });
        reportTable(['Model', 'F1 · '+low, 'F1 · '+high, 'Change', 'Parse errors', 'Limit hits'], rows, context);
        if ($('paper-scores')) paperScores(limits, method, $('study-stage').value, context);
        note.textContent = 'Read each pair from ' + low + ' to ' + high + ' tokens. Change is in percentage points. ' +
          'Parse errors count papers with unreadable answers. Limit hits count papers where an answer reached the length limit. ' +
          (method === 'A2' ? 'Each gene has its own limit. A paper counts once if any call hits the limit. ' : '') +
          'The paper set, prompts and scoring policy match. ' +
          'Sampling and the serving date can also affect scores.';
      };
      $('study-stage').onchange = drawLimits;
      if ($('study-method')) $('study-method').onchange = drawLimits;
      drawLimits();
      return;
    }
    const s = studies.find(item => item.id === choice.value);
    const views = [['all','All reference facts']];
    if (s.scores.some(r => r.scope === 'target')) views.push(['target','Supplied genes only']);
    if (s.genes.length) views.push(['genes','Gene discovery · B']);
    if (s.categories.length) views.push(['categories','By category']);
    if (s.evidence?.length) views.push(['evidence','Evidence review · A1']);
    views.push(['quality','Output quality']);
    if (s.scores.some(r => r.input_tokens != null || r.output_tokens != null || r.generation_seconds != null))
      views.push(['usage','Token usage and time']);
    filters.innerHTML = pick('view','Measure', views) + '<div id="measure-filters"></div>';
    const chooseMeasure = () => {
      const view = $('study-view').value, quality = view === 'quality', genes = view === 'genes', usage = view === 'usage';
      if (view === 'evidence') {
        $('measure-filters').replaceChildren();
        title.innerHTML = '<h3>Evidence review · A1</h3><p class="small">Historical review of cited sentences on the supplied gene list.</p>';
        reportTable(['Model','Sentences','Direct evidence','Flagged','Faithfulness / 10'],
          s.evidence.map(r => [r.model, r.reviewed_evidence_sentences, r.direct_experimental,
            r.judge_flagged_hallucination, r.mean_faithfulness_1_to_10]), s.title + ' · A1 citations');
        note.textContent = 'Flagged counts sentences the judge marked as possible hallucinations. Fact equivalence and evidence support are separate assessments.';
        return;
      }
      const source = genes ? s.genes : view === 'categories' ? s.categories :
        s.scores.filter(row => row.scope === (view === 'target' ? 'target' : 'all'));
      const controls = $('measure-filters');
      const available = stages.filter(([v]) => source.some(row => row.stage === v));
      const byCategory = [...new Set(source.map(row => row.category).filter(Boolean))];
      const methods = Object.entries(tracks).filter(([k]) => source.some(row => row.track === k));
      controls.innerHTML = (quality || genes || usage ? '' : pick('stage','Scoring',available)) +
        (byCategory.length ? pick('category','Category',byCategory.map(k=>[k,categories[k] || nice(k)])) : '') +
        (methods.length > 1 ? pick('method','Method',[['all','All methods'],...methods]) : '');
      const redraw = () => {
        const stage = $('study-stage')?.value || 'exact';
        const method = $('study-method')?.value || 'all';
        const category = $('study-category')?.value;
        const rows = source.filter(r => r.stage === stage && (method === 'all' || r.track === method) &&
          (!category || r.category === category));
        const context = [s.title, $('study-view').selectedOptions[0].textContent,
          categories[category], $('study-stage')?.selectedOptions[0].textContent, s.policy,
          stage === 'fact_reviewed' && s.judge_model].filter(Boolean).join(' · ');
        title.innerHTML = '<h3>' + esc(s.papers + ' papers · ' + s.models + ' models') + '</h3><p class="small">' +
          esc([stage === 'fact_reviewed' && ('Judge · '+(s.judge_model || 'Not recorded')), s.policy && 'Matching rules '+s.policy,
            usage ? 'Extraction totals across papers' : quality ? 'Counts are papers' : 'Scores pool counts across papers'].filter(Boolean).join(' · ')) + '</p>';
        const heads = ['Model','Method','Limit / call', ...(usage ? ['Input tokens','Output tokens','Generation (s)'] : quality ?
          ['Usable','Strictly valid','Parse errors','Limit hits'] :
          ['Matched','Unmatched','Missed','Precision','Recall','F1'])];
        reportTable(heads,rows.map(r=>[r.model,tracks[r.track],r.completion_cap, ...(usage ?
          [r.input_tokens, r.output_tokens, r.generation_seconds] : quality ?
          [r.content_evaluable,r.strict_valid,r.parse_errors,r.output_cap_papers] :
          [r.TP,r.FP,r.FN,r.precision,r.recall,r.f1])]), context);
        note.textContent = ({
          genes: 'Gene discovery checks gene names, independently of the extracted fact statements.',
          target: 'Only supplied genes contribute reference facts. Outside predictions count as false positives.',
          quality: 'A paper can have usable facts even when a call hits its limit or fails strict validation.',
          usage: 'A2 adds all per-gene calls. Times sum generation durations and exclude the judge. Parallel calls can overlap.',
          categories: 'Counts refer to the selected category across all reference genes.',
          all: 'The reference set includes every annotated gene, even if the model received a shorter gene list.',
        })[view] + ' A dash means the value was not recorded.';
      };
      controls.onchange = redraw;
      redraw();
    };
    $('study-view').onchange = chooseMeasure;
    chooseMeasure();
  };
  choice.onchange = renderReport;
  renderReport();
}
