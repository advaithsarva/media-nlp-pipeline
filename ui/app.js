/* media-nlp-pipeline — ZERO UI client (XSS-safe DOM rendering) */
(function () {
  'use strict';

  function initTheme() {
    const html = document.documentElement;
    html.setAttribute('data-theme', localStorage.getItem('zero-theme') || 'light');
    const btn = document.getElementById('themeToggle');
    if (btn) {
      btn.addEventListener('click', () => {
        const next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
        html.setAttribute('data-theme', next);
        try { localStorage.setItem('zero-theme', next); } catch (e) {}
      });
    }
  }

  function makeTag(cls, text) {
    const s = document.createElement('span');
    s.className = `tag ${cls}`;
    s.textContent = text;
    return s;
  }

  function familyClass(fam) {
    if (fam === 'propaganda') return 'bad';
    if (fam === 'fallacy') return 'vio';
    if (fam === 'bias') return 'amb';
    return 'acc';
  }

  function renderAnnotatedText(text, findings) {
    const box = document.getElementById('annotatedView');
    box.innerHTML = '';
    if (!findings || !findings.length) {
      box.textContent = text;
      return;
    }

    // Non-overlapping greedy highlight pass sorted by start_char
    const sorted = [...findings].sort((a, b) => a.start_char - b.start_char || (b.end_char - b.start_char) - (a.end_char - a.start_char));
    let cursor = 0;
    sorted.forEach(f => {
      if (f.start_char < cursor || f.end_char <= f.start_char || f.end_char > text.length) return;
      if (f.start_char > cursor) {
        box.appendChild(document.createTextNode(text.slice(cursor, f.start_char)));
      }
      const mark = document.createElement('mark');
      mark.className = `ev-span ev-${f.family || 'style'}`;
      mark.title = `${f.category_name || f.category} [${f.start_char}:${f.end_char}] (conf ${f.confidence})`;
      mark.textContent = text.slice(f.start_char, f.end_char);
      box.appendChild(mark);
      cursor = f.end_char;
    });
    if (cursor < text.length) {
      box.appendChild(document.createTextNode(text.slice(cursor)));
    }
  }

  function renderAnalysis(data) {
    const rec = data.record || {};
    const findings = rec.findings || [];
    const catScores = rec.category_scores || {};
    const stats = rec.stats || {};

    document.getElementById('statFindings').textContent = String(findings.length);
    document.getElementById('statCategories').textContent = `${Object.keys(catScores).length} active categories`;
    document.getElementById('statVerbatim').textContent = data.verbatim_ok ? `${data.verbatim_verified}/${data.verbatim_total} EXACT` : 'DRIFT';
    document.getElementById('statWords').textContent = `${stats.word_count ?? 0} words`;
    document.getElementById('statSentences').textContent = `${stats.sentence_count ?? 0} sentences · ${stats.char_count ?? 0} chars`;
    document.getElementById('statLatency').textContent = `${data.elapsed_ms} ms`;
    document.getElementById('statModeSub').textContent = data.mode_note || data.mode;
    document.getElementById('engineModeNote').textContent = String(data.mode || '').toUpperCase();
    document.getElementById('navEngineMode').textContent = String(data.mode || '').toUpperCase();
    document.getElementById('findingsMeta').textContent = `${findings.length} VERBATIM SPANS`;

    renderAnnotatedText(data.source_text || '', findings);

    // Findings table
    const fBody = document.getElementById('findingsTableBody');
    fBody.innerHTML = '';
    if (!findings.length) {
      const tr = document.createElement('tr');
      const td = document.createElement('td');
      td.colSpan = 7;
      td.className = 'mono mute';
      td.textContent = '0 findings triggered (neutral / below confidence threshold).';
      tr.appendChild(td);
      fBody.appendChild(tr);
    } else {
      findings.forEach((f, i) => {
        const tr = document.createElement('tr');
        const td1 = document.createElement('td'); td1.textContent = String(i + 1);
        const td2 = document.createElement('td'); td2.textContent = f.category_name || f.category;
        const td3 = document.createElement('td'); td3.appendChild(makeTag(familyClass(f.family), f.family || 'other'));
        const td4 = document.createElement('td'); td4.style.fontFamily = '"Geist Mono", monospace'; td4.textContent = `"${f.text}"`;
        const td5 = document.createElement('td'); td5.style.fontFamily = '"Geist Mono", monospace'; td5.textContent = `[${f.start_char}, ${f.end_char})`;
        const td6 = document.createElement('td'); td6.style.fontFamily = '"Geist Mono", monospace'; td6.textContent = String(f.confidence);
        const td7 = document.createElement('td'); td7.appendChild(makeTag(f.in_quotation ? 'amb' : 'mute', f.in_quotation ? 'QUOTED' : 'AUTHOR'));
        tr.append(td1, td2, td3, td4, td5, td6, td7);
        fBody.appendChild(tr);
      });
    }

    // Category scores table
    const sBody = document.getElementById('scoresTableBody');
    sBody.innerHTML = '';
    const cats = Object.entries(catScores);
    if (!cats.length) {
      const tr = document.createElement('tr');
      const td = document.createElement('td');
      td.colSpan = 5;
      td.className = 'mono mute';
      td.textContent = 'No non-zero category scores.';
      tr.appendChild(td);
      sBody.appendChild(tr);
    } else {
      cats.forEach(([cat, cs]) => {
        const tr = document.createElement('tr');
        const td1 = document.createElement('td'); td1.textContent = cat;
        const td2 = document.createElement('td'); td2.textContent = String(cs.count);
        const td3 = document.createElement('td'); td3.textContent = String(cs.raw);
        const td4 = document.createElement('td'); td4.textContent = String(cs.score);
        const td5 = document.createElement('td');
        const bg = document.createElement('span'); bg.className = 'score-bar-bg';
        const fill = document.createElement('span'); fill.className = 'score-bar-fill';
        fill.style.display = 'block';
        fill.style.width = `${Math.min(100, Math.round((cs.score || 0) * 100))}%`;
        bg.appendChild(fill);
        td5.appendChild(bg);
        tr.append(td1, td2, td3, td4, td5);
        sBody.appendChild(tr);
      });
    }

    document.getElementById('compositesView').textContent = JSON.stringify(
      { composite: rec.composite, severity: rec.severity, composites: rec.composites, notes: rec.notes },
      null,
      2
    );
    document.getElementById('rawJsonView').textContent = JSON.stringify(rec, null, 2);
  }

  async function runAnalyze() {
    const text = document.getElementById('articleInput').value;
    if (!text.trim()) return;
    const btn = document.getElementById('analyzeBtn');
    btn.disabled = true;
    btn.textContent = 'ANALYZING...';
    try {
      const res = await fetch('/api/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text })
      });
      const data = await res.json();
      if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
      renderAnalysis(data);
    } catch (err) {
      document.getElementById('annotatedView').textContent = `Error: ${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = 'ANALYZE TEXT →';
    }
  }

  async function loadSampleAndRun() {
    const res = await fetch('/api/sample');
    const data = await res.json();
    document.getElementById('articleInput').value = data.text || '';
    await runAnalyze();
  }

  document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    fetch('/api/status').then(r => r.json()).then(st => {
      if (st.mode) {
        document.getElementById('navEngineMode').textContent = st.mode.toUpperCase();
        document.getElementById('engineModeNote').textContent = st.mode_note || st.mode;
      }
    }).catch(() => {});

    document.getElementById('analyzeBtn').addEventListener('click', runAnalyze);
    document.getElementById('loadSampleBtn').addEventListener('click', loadSampleAndRun);
    document.getElementById('loadSampleNavBtn').addEventListener('click', loadSampleAndRun);
    document.getElementById('clearBtn').addEventListener('click', () => {
      document.getElementById('articleInput').value = '';
      document.getElementById('annotatedView').textContent = 'Cleared. Paste text or load SAMPLE_ARTICLE.TXT.';
    });

    loadSampleAndRun();
  });
})();
