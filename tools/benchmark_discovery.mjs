/* Offline benchmark. The optional harness runs the same measurement in a browser. */
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { gzipSync } from "node:zlib";

const require = createRequire(import.meta.url);
const enginePath = "../src/vjsmag/discovery_static/engine.js";
require(enginePath);

export function measure(engine, data, judgments, iterations = 24) {
  function quantile(values, q) {
    const ordered = values.slice().sort((a, b) => a - b);
    return Number(ordered[Math.max(0, Math.ceil(ordered.length * q) - 1)].toFixed(4));
  }
  function dcg(grades) {
    return grades.reduce((sum, grade, i) => sum + (2 ** grade - 1) / Math.log2(i + 2), 0);
  }
  const packed = JSON.stringify(data);
  const baseline = JSON.stringify(data.documents.map((row) => ({
    id: row.id, t: row.title, d: row.description, g: row.topics, l: row.label, date: row.date,
  })));
  const index = engine.makeIndex(data);
  const cases = judgments.judgments;
  const output = {};
  const algorithms = {
    metadata: {
      init: () => JSON.parse(baseline),
      query: (query) => ({ ids: engine.baseline(data.documents, query.query, query.topic), rows: [] }),
    },
    lexical: {
      init: () => engine.makeIndex(JSON.parse(packed)),
      query: (query) => {
        const rows = engine.search(index, query.query, { mode: "lexical", topic: query.topic });
        return { ids: rows.map((row) => row.id), rows };
      },
    },
    expanded: {
      init: () => engine.makeIndex(JSON.parse(packed)),
      query: (query) => {
        const rows = engine.search(index, query.query, { topic: query.topic });
        return { ids: rows.map((row) => row.id), rows };
      },
    },
  };
  for (const [mode, algorithm] of Object.entries(algorithms)) {
    const samples = [], cold = [];
    let hit = 0, recall = 0, ndcg = 0, answered = 0, noAnswer = 0, falseHits = 0, topChecks = 0, regressions = 0;
    let faithful = 0, snippets = 0;
    const perQuery = [];
    for (let i = 0; i < 15; i++) {
      const start = performance.now();
      algorithm.init();
      cold.push(performance.now() - start);
    }
    for (const item of cases) algorithm.query(item);
    for (const item of cases) {
      const { ids, rows } = algorithm.query(item);
      const positives = Object.values(item.relevant).filter((grade) => grade > 0).sort((a, b) => b - a);
      const grades = positives.slice(0, 10);
      let score = null;
      if (grades.length) {
        answered++;
        const relevantAt5 = ids.slice(0, 5).filter((id) => (item.relevant[id] || 0) > 0).length;
        hit += relevantAt5 > 0 ? 1 : 0;
        recall += relevantAt5 / positives.length;
        score = dcg(ids.slice(0, 10).map((id) => item.relevant[id] || 0)) / dcg(grades);
        ndcg += score;
      } else {
        noAnswer++;
        if (ids.length) falseHits++;
      }
      if (item.top.length) {
        topChecks++;
        if (!item.top.every((id) => ids.slice(0, item.top.length).includes(id))) regressions++;
      }
      for (const row of rows) {
        snippets++;
        const source = index.docs.find((doc) => doc.row.id === row.id).source.find(
          (entry) => entry.field === row.snippet.field && entry.ordinal === row.snippet.ordinal
        );
        const { offset, text, highlights } = row.snippet;
        if (source && source.value.slice(offset, offset + text.length) === text && highlights.length &&
            highlights.every(([start, end]) => start >= 0 && end <= text.length && start < end &&
              engine.tokens(text.slice(start, end)).some((token) => row.matchedTerms.includes(token.key)))) faithful++;
      }
      const start = performance.now();
      for (let rep = 0; rep < iterations; rep++) algorithm.query(item);
      samples.push((performance.now() - start) / iterations);
      perQuery.push({ query: item.query, topic: item.topic, group: item.group, ids: ids.slice(0, 10), ndcg_at_10: score });
    }
    output[mode] = {
      answerable: answered, no_answer_cases: noAnswer, no_answer_false_hits: falseHits,
      hit_at_5: Number((hit / (answered || 1)).toFixed(4)),
      recall_at_5: Number((recall / (answered || 1)).toFixed(4)),
      ndcg_at_10: Number((ndcg / (answered || 1)).toFixed(4)),
      expected_top_checks: topChecks, exact_match_regressions: regressions,
      snippet_fidelity: snippets ? Number((faithful / snippets).toFixed(4)) : null, snippet_count: snippets,
      cold_p50_ms: quantile(cold, 0.5), cold_p95_ms: quantile(cold, 0.95),
      query_p50_ms: quantile(samples, 0.5), query_p95_ms: quantile(samples, 0.95),
      per_query: perQuery,
    };
  }
  const bytes = (value) => new TextEncoder().encode(value).length;
  return {
    documents: data.documents.length, queries: cases.length, iterations_per_query: iterations,
    data_bytes: { metadata: bytes(baseline), lexical: bytes(packed),
      postings_json: bytes(JSON.stringify([...index.posts].map(([key, entries]) => [key, [...entries]]))) },
    outcomes: output,
  };
}

function script(value) {
  return JSON.stringify(value).replaceAll("<", "\\u003c");
}

const [dataPath, judgmentsPath, option, optionalValue] = process.argv.slice(2);
if (dataPath && judgmentsPath) {
  const data = JSON.parse(readFileSync(dataPath, "utf8"));
  const cases = JSON.parse(readFileSync(judgmentsPath, "utf8"));
  if (option === "--browser-harness") {
    const js = readFileSync(new URL(enginePath, import.meta.url), "utf8");
    writeFileSync(optionalValue, `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><pre id="result"></pre>
<script>${js}</script><script>
const measure = ${measure.toString()};
const report = measure(VJsDiscovery, ${script(data)}, ${script(cases)});
report.viewport = {width: innerWidth, height: innerHeight};
document.getElementById("result").textContent = JSON.stringify(report);
</script>`, { flag: "wx" });
  } else {
    const report = measure(globalThis.VJsDiscovery, data, cases);
    report.runtime = `Node ${process.version} on ${process.platform} ${process.arch}`;
    report.gzip_data_bytes = {
      metadata: gzipSync(JSON.stringify(data.documents.map((row) => ({
        id: row.id, t: row.title, d: row.description, g: row.topics, l: row.label, date: row.date,
      }))), { level: 9 }).length,
      lexical: gzipSync(JSON.stringify(data), { level: 9 }).length,
    };
    if (option === "--html") {
      const page = readFileSync(optionalValue);
      report.static_page_bytes = page.length;
      report.static_page_gzip_bytes = gzipSync(page, { level: 9 }).length;
    }
    console.log(JSON.stringify(report, null, 2));
  }
}
