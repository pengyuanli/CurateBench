// Optional browser check with Node, Playwright and Chromium installed:
// node --test tests/workbench_picker_smoke.cjs
// Serve the real UI from disk and intercept every request. No server, credentials or API calls.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');

const range = (n, make) => Array.from({ length: n }, (_, i) => make(i + 1));
const models = range(22, (i) => ({ id: 'group/Model-' + i, limit: true }));
const run = { id: 'first', model: models[0].id, run_id: 'first', track: 'B', policy: 'top_one_v1',
  settings: { max_new_tokens: 2048, temperature: 0 } };
const runs = [
  ...models.map(({ id }) => ({ ...run, id, model: id })),
  ...range(20, (i) => ({ ...run, id: 'version-' + i, run_id: 'experiment_' + i })),
  { ...run, id: 'targeted', track: 'A1' },
  { ...run, id: 'long', run_id: 'experiment_long', settings: { max_new_tokens: 4096, temperature: 0 } },
  { ...run, id: 'unrecorded', run_id: 'legacy', settings: {}, has_review: true },
];
const papers = range(468, (i) => ({
  pmid: String(90000000 + i),
  title: 'Study ' + i + (i % 2 ? ' Alpha' : ' Beta'),
  runs: i <= 8 ? runs : [],
}));
const catalog = { papers, categories: ['molecular_functions'], job_options: { models, output_limits: [1536, 2048, 4096] } };
const assets = { '/': 'index.html', '/style.css': 'style.css', '/app.js': 'app.js', '/studies.js': 'studies.js' };
const origin = 'http://curatebench.invalid';

test('saved selections, output limits, study scores and job confirmation remain consistent', async (t) => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });
  t.after(() => browser.close());
  const page = await browser.newPage();
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin === origin && request.method() === 'GET') {
      const asset = assets[url.pathname];
      if (asset) return route.fulfill({ path: path.join(__dirname, '../curatebench/workbench_static', asset) });
      if (url.pathname === '/api/catalog') return route.fulfill({ json: catalog });
      if (url.pathname === '/api/jobs') return route.fulfill({ json: [] });
      if (url.pathname === '/api/comparison') {
        const rows = ['version-17', 'long', 'unrecorded'].map((id, i) => {
          const selected = runs.find(r => r.id === id);
          return {run: selected, mode: 'reviewed', policy: selected.policy, track: selected.track,
            hit_output_token_limit: i === 0, input_prompt_sha256: 'same',
            metrics: { TP: i, FP: 2-i, FN: 2-i, precision: i/2, recall: i/2, f1: i/2 },
            exact_metrics: { TP: 0, FP: 2, FN: 2, precision: 0, recall: 0, f1: 0 } };
        });
        return route.fulfill({ json: { rows, skipped: {} } });
      }
      if (url.pathname === '/api/studies') {
        const one = { model: 'Model-1', before: { exact: 0, reviewed: 0, parse_errors: 1, output_cap_papers: 1 },
          after: { exact: 0.25, reviewed: 0.5, parse_errors: 0, output_cap_papers: 0 } };
        const pair = { model: one.model, track: 'A2', stage: 'fact_reviewed', pmid: '90000007',
          before: { TP:0, FP:0, FN:2, hit:true, parse_error:true },
          after: { TP:1, FP:1, FN:1, hit:false, parse_error:false } };
        return route.fulfill({ json: { studies: [], limits: { papers: 1, low: 2048, high: 4096,
          by_track: { B:[one], A2:[one] }, paper_scores:[pair] } } });
      }
      if (url.pathname === '/api/paper') {
        const current = runs.find((r) => r.id === url.searchParams.get('run'));
        const record = papers.find((p) => p.pmid === url.searchParams.get('pmid'));
        const ref = { gene: 'pat-10', category: 'molecular_functions', status: 'TP', prediction_id: 'p1',
          ground_truth_id: 'r1', term: 'calcium ion binding', annotation: 'Full reference statement' };
        const pred = { ...ref, term: 'calcium binding', statement: 'Full prediction statement',
          review_status: 'semantic_match', match_method: 'llm_judge', candidates: [
            { ground_truth_id: 'r2', equivalent: false, ground_truth_term: 'Other term', reason: 'Different function' },
            { ground_truth_id: 'r1', equivalent: true, reason: 'Equivalent terms' },
          ] };
        const view = { record, history: [], annotation_status: 'complete', references: [ref] };
        const detail = current && { run: current, track: current.track, metrics: {}, predictions: [pred], references: [ref] };
        const counts = { matched: 0, no_match: 0, scorable: 1, unreviewed: 1 };
        return route.fulfill({ json: { view, detail, human: { counts, decisions: [] } } });
      }
    }
    errors.push(request.method() + ' ' + url.pathname);
    return route.abort();
  });
  const el = (id) => page.locator('#' + id);
  const click = (id) => el(id).click();
  const search = async (input, query) => {
    await el(input).fill(query);
    await el(input).press('Enter');
    await el('choice-dialog').waitFor({ state: 'hidden' });
  };
  await page.goto(origin);
  await click('library');
  await el('papers').waitFor();
  assert.equal(await el('papers button').count(), 10);
  await click('dialog-body .choice-pages button:last-child');
  assert.match(await el('dialog-body .choice-pages small').textContent(), /11–20 of 468/);
  await el('paper-status').selectOption('without');
  await search('paper-search', '468 bETa');
  await el('annotation-page').waitFor();
  assert.equal(await el('pmid').textContent(), 'PMID 90000468');
  await click('library');
  await el('papers').waitFor();
  assert.equal(await el('papers [aria-current]').getAttribute('data-pmid'), '90000468');
  await el('paper-status').selectOption('with');
  await search('paper-search', '90000002');
  await el('inspector').waitFor();
  assert.equal(await el('inspector .reference p').innerText(), 'calcium ion binding');
  assert.equal(await el('inspector .prediction p').innerText(), 'calcium binding');
  assert.match(await el('inspector .rationale').innerText(), /Equivalent terms/);
  assert.ok(await el('inspector .alternative').isHidden());
  await click('wording summary');
  assert.match(await el('wording').innerText(), /Full reference statement[\s\S]*Full prediction statement/);
  await click('inspector .other-comparisons summary');
  assert.match(await el('inspector .alternative').innerText(), /Different function/);
  assert.ok(await el('match').isVisible());
  await click('change-run');
  assert.ok(await el('run-summary').isHidden());
  await click('model-picker');
  await search('choice-dialog input', 'Model-22');
  assert.equal(await el('model').inputValue(), 'group/Model-22');
  await click('model-picker');
  await page.keyboard.press('Escape');
  assert.equal(await el('model').inputValue(), 'group/Model-22');
  await click('model-picker');
  await click('choice-dialog .choice-pages button:first-of-type');
  await click('choice-dialog .choice-pages button:first-of-type');
  await click('choice-dialog li:first-child button');
  await click('versions summary');
  await click('run-picker');
  await search('choice-dialog input', 'experiment_17');
  assert.match(await el('run-summary').innerText(), /experiment_17/);
  assert.equal(await el('result-limit').inputValue(), '2048');
  await el('result-limit').selectOption('4096');
  assert.equal(await el('run').inputValue(), 'long');
  await el('result-limit').selectOption('unknown');
  assert.equal(await el('run').inputValue(), 'unrecorded');
  assert.match(await el('version-note').innerText(), /review stage/);
  await el('track').selectOption('A1');
  assert.ok(await el('result-limit').isDisabled());
  assert.ok(await el('result-limit').isHidden());
  assert.match(await el('limit-field .fixed-value').innerText(), /2,048 tokens/);
  assert.ok(await el('run').isHidden());
  assert.ok(await el('version-note').isHidden());
  assert.match(await el('limit-note').innerText(), /unavailable/);
  assert.equal(await el('run').inputValue(), 'targeted');
  await el('track').selectOption('B');
  assert.ok(await el('result-limit').isVisible());
  assert.equal(await el('run').inputValue(), 'version-17');
  await click('result-form .primary');
  await el('modal').waitFor({ state: 'hidden' });
  assert.equal(new URL(page.url()).searchParams.get('run'), 'version-17');
  await page.setViewportSize({ width: 375, height: 650 });
  await click('library');
  await el('papers').waitFor();
  assert.ok(await el('modal').evaluate((dialog) => dialog.scrollWidth === dialog.clientWidth));
  await search('paper-search', '90000007');
  await el('modal').waitFor({ state: 'hidden' });
  assert.equal(await el('pmid').textContent(), 'PMID 90000007');
  assert.equal(new URL(page.url()).searchParams.get('run'), 'version-17');
  await click('more summary');
  await click('compare');
  await el('comparison-results tr').first().waitFor();
  assert.equal(await el('comparison-results tr').count(), 3);
  assert.ok(await page.locator('button[data-sort="limit"]').isVisible());
  await el('compare-limit').selectOption('2048');
  assert.match(await el('comparison-results').innerText(), /Limit hit/);
  await el('compare-limit').selectOption('4096');
  assert.equal(await el('comparison-results tr').count(), 1);
  assert.match(await el('comparison-results').innerText(), /50\.00%/);
  assert.ok(await el('compare-extra').isHidden());
  await el('score-group').selectOption({index:1});
  assert.equal(await el('compare-limit').inputValue(), '4096');
  assert.match(await el('comparison-results').innerText(), /0\.00%/);
  await click('study-reports');
  await el('study-table tbody').waitFor();
  assert.match(await el('study-table').innerText(), /\+50\.00 pp/);
  await el('study-stage').selectOption('exact');
  assert.match(await el('study-table').innerText(), /25\.00%/);
  await el('study-stage').selectOption('fact_reviewed');
  await el('study-method').selectOption('A2');
  await click('paper-scores summary');
  await el('paper-table tbody').waitFor();
  assert.match(await el('paper-table').innerText(), /90000007/);
  assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
  await click('back');
  await click('more summary');
  await click('new-run');
  await el('live').check();
  await el('job-cap').selectOption('1536');
  assert.equal(await el('live').isChecked(), false);
  await el('live').check();
  await click('job-model-picker');
  await search('choice-dialog input', 'model-22');
  assert.equal(await el('live').isChecked(), false);
  assert.deepEqual(errors, []);
});
