/* Standalone lexical ranking, shared by the browser prototype and the offline benchmark. */
((root) => {
  "use strict";

  const weights = {
    title: 9, heading: 6, description: 3, body: 1.4, topic: 4, author: 5, artist: 6,
    festival: 5, venue: 4, software: 8, version: 12, model: 12, protocol: 10,
    codec: 9, asset: 5, entity: 4, alias: 2, label: 1.5,
  };
  const identifiers = new Set(["version", "model", "protocol", "codec"]);
  const identifierWeight = 8;
  const tiers = { typo: 0, synonym: 1, alias: 2, literal: 3, identifier: 4 };
  const word = /[\p{L}\p{N}][\p{L}\p{N}\p{M}]*(?:[.\/_-][\p{L}\p{N}][\p{L}\p{N}\p{M}]*)*/gu;
  const letters = "abcdefghijklmnopqrstuvwxyz";

  function fold(value) {
    return value.normalize("NFKD").toLowerCase().replace(/\p{M}/gu, "");
  }

  function tokens(value) {
    const found = [];
    for (const match of value.matchAll(word)) {
      // Split ordinary hyphenated prose without splitting model codes or dotted versions.
      const piece = match[0];
      if (/^[\p{L}\p{M}]+(?:-[\p{L}\p{M}]+)+$/u.test(piece)) {
        let start = match.index;
        for (const part of piece.split("-")) {
          found.push({ key: fold(part), start, end: start + part.length });
          start += part.length + 1;
        }
      } else {
        found.push({ key: fold(piece), start: match.index, end: match.index + piece.length });
      }
    }
    return found;
  }

  const keys = (value) => tokens(value).map((token) => token.key);
  const phrase = (parts, query) => query.length > 0 && parts.some(
    (_, index) => query.every((value, offset) => parts[index + offset] === value)
  );
  const order = (a, b) => a < b ? -1 : a > b ? 1 : 0;

  function fields(row) {
    const groups = {
      title: [row.title], heading: row.headings, description: [row.description], body: row.body,
      topic: row.topics, author: row.authors, artist: row.artists, festival: row.festivals,
      venue: row.venues, software: row.software, version: row.versions, model: row.models,
      protocol: row.protocols, codec: row.codecs,
      asset: row.media.flatMap((asset) => [asset.title, asset.label, asset.file_type]),
      entity: row.entities.map((entity) => entity.label),
      alias: row.entities.flatMap((entity) => entity.aliases), label: [row.label],
    };
    return Object.entries(groups).flatMap(([field, values]) => values.map((value, ordinal) => {
      const occurrences = tokens(value);
      return { field, ordinal, value, occurrences, keys: occurrences.map((token) => token.key) };
    }));
  }

  function makeIndex(data) {
    const posts = new Map();
    const counts = {};
    const docs = data.documents.map((row, id) => {
      const source = fields(row);
      const lengths = {};
      for (const part of source) {
        lengths[part.field] = (lengths[part.field] || 0) + part.keys.length;
        for (const key of part.keys) {
          if (!posts.has(key)) posts.set(key, new Map());
          const posting = posts.get(key);
          if (!posting.has(id)) posting.set(id, {});
          const hits = posting.get(id);
          hits[part.field] = (hits[part.field] || 0) + 1;
        }
      }
      for (const [field, length] of Object.entries(lengths)) counts[field] = (counts[field] || 0) + length;
      return { row, source, lengths };
    });
    const averages = Object.fromEntries(Object.entries(counts).map(([field, size]) => [field, size / docs.length]));
    return { data, docs, posts, averages, synonyms: data.synonyms.map((group) => group.map(keys)) };
  }

  function alternatives(query, groups) {
    const options = new Map();
    for (const group of groups) {
      for (const term of group) {
        for (let at = 0; at <= query.length - term.length; at++) {
          if (!term.every((part, offset) => query[at + offset] === part)) continue;
          for (const alternative of group) {
            if (alternative.join(" ") === term.join(" ")) continue;
            const candidate = [...query.slice(0, at), ...alternative, ...query.slice(at + term.length)];
            options.set(candidate.join(" "), candidate);
            if (options.size >= 24) return [...options.values()];
          }
        }
      }
    }
    return [...options.values()];
  }

  function variants(term, posts) {
    const matches = new Set();
    function add(candidate) {
      if (candidate !== term && posts.has(candidate)) matches.add(candidate);
    }
    for (let i = 0; i <= term.length; i++) {
      const left = term.slice(0, i);
      const right = term.slice(i);
      if (right.length) add(left + right.slice(1));
      if (right.length > 1) add(left + right[1] + right[0] + right.slice(2));
      for (const ch of letters) {
        add(left + ch + right);
        if (right.length) add(left + ch + right.slice(1));
      }
    }
    return [...matches].sort(order).slice(0, 8);
  }

  function scoped(doc, topic) {
    return !topic || doc.row.topics.some((tag) => fold(tag) === fold(topic));
  }

  function rank(index, parts, topic, via) {
    const query = [...new Set(parts)];
    if (!query.length || query.some((key) => !index.posts.has(key))) return [];
    const postings = query.map((key) => index.posts.get(key)).sort((a, b) => a.size - b.size);
    const results = [];
    for (const id of postings[0].keys()) {
      if (!postings.every((posting) => posting.has(id))) continue;
      const doc = index.docs[id];
      if (!scoped(doc, topic)) continue;
      const scores = {};
      for (const posting of postings) {
        const idf = Math.log1p((index.docs.length - posting.size + 0.5) / (posting.size + 0.5));
        for (const [field, frequency] of Object.entries(posting.get(id))) {
          const norm = 0.55 + 0.45 * doc.lengths[field] / index.averages[field];
          scores[field] = (scores[field] || 0) + weights[field] * idf * (frequency * 2.2 / (frequency + 1.2 * norm));
        }
      }
      const exact = via === "literal" && doc.source.some(
        (field) => identifiers.has(field.field) && field.keys.join(" ") === parts.join(" ")
      );
      const direct = via === "literal" && parts.every((key) => doc.source.some(
        (field) => field.field !== "alias" && field.keys.includes(key)
      ));
      const tier = exact ? "identifier" : via === "literal" && !direct ? "alias" : via;
      const orderedMatch = doc.source.reduce(
        (best, field) => phrase(field.keys, parts) ? Math.max(weights[field.field], best) : best, 0
      );
      const score = Object.values(scores).reduce((a, b) => a + b, 0) + orderedMatch + (exact ? identifierWeight : 0);
      results.push({ id, tier, score, parts, scores });
    }
    return results;
  }

  function snippet(doc, result) {
    let best;
    let bestScore = -1;
    const terms = new Set(result.parts);
    for (const part of doc.source) {
      const hits = part.occurrences.filter((token) => terms.has(token.key));
      if (!hits.length) continue;
      const overlap = new Set(hits.map((hit) => hit.key)).size;
      const local = overlap * 16 + (phrase(part.keys, result.parts) ? 9 : 0) + weights[part.field];
      if (local > bestScore) {
        bestScore = local;
        best = { part, hits };
      }
    }
    const { part, hits } = best;
    let offset = Math.max(0, hits[0].start - 52);
    let end = Math.min(part.value.length, offset + 160);
    // Do not truncate a surrogate pair or cut off the first highlighted word.
    if (/[\uDC00-\uDFFF]/u.test(part.value[offset] || "")) offset--;
    end = Math.max(end, hits[0].end);
    if (/[\uDC00-\uDFFF]/u.test(part.value[end] || "")) end++;
    return {
      field: part.field, ordinal: part.ordinal, offset, text: part.value.slice(offset, end),
      leading: offset > 0, trailing: end < part.value.length,
      highlights: hits.filter((hit) => hit.start >= offset && hit.end <= end)
        .map((hit) => [hit.start - offset, hit.end - offset]),
    };
  }

  function search(index, query, options = {}) {
    if (typeof query !== "string" || query.length > 160) return [];
    const parts = keys(query);
    if (!parts.length || parts.length > 16) return [];
    const mode = options.mode || "expanded";
    const results = new Map();
    function add(items) {
      for (const item of items) {
        const prior = results.get(item.id);
        if (!prior || tiers[item.tier] > tiers[prior.tier] ||
            (item.tier === prior.tier && item.score > prior.score)) results.set(item.id, item);
      }
    }
    add(rank(index, parts, options.topic, "literal"));
    if (mode === "expanded") {
      for (const alternate of alternatives(parts, index.synonyms)) add(rank(index, alternate, options.topic, "synonym"));
      if (!results.size && !/\b[A-Z]{2,}\b/.test(query)) {
        for (let i = 0; i < parts.length; i++) {
          if (!/^[a-z]{5,24}$/.test(parts[i])) continue;
          for (const alternate of variants(parts[i], index.posts)) {
            add(rank(index, parts.with(i, alternate), options.topic, "typo"));
          }
        }
      }
    }
    const sorted = [...results.values()].sort((a, b) => {
      const x = index.docs[a.id].row, y = index.docs[b.id].row;
      return (options.sort === "newest" ? order(y.date, x.date) : 0)
        || tiers[b.tier] - tiers[a.tier] || b.score - a.score
        || order(y.date, x.date) || order(x.id, y.id);
    });
    return sorted.slice(0, Math.min(50, Math.max(1, options.limit || 10))).map((result) => {
      const doc = index.docs[result.id];
      return {
        id: doc.row.id, title: doc.row.title, path: doc.row.path, date: doc.row.date, topics: doc.row.topics,
        authors: doc.row.authors, match: result.tier, score: Number(result.score.toFixed(5)),
        matchedTerms: result.parts,
        fields: Object.keys(result.scores).sort((a, b) => result.scores[b] - result.scores[a] || order(a, b)),
        snippet: snippet(doc, result),
      };
    });
  }

  // Behavior of wordMatcher at the pinned website revision, on the four public metadata fields.
  function baseline(documents, query, topic = "") {
    const parts = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const matchers = parts.map((value) => new RegExp(
      `(^|[^\\p{L}\\p{N}])${value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`, "iu"
    ));
    return documents.filter((row) => {
      const metadata = [row.title, row.description, row.topics.join(" "), row.label].join(" ");
      return (!topic || row.topics.includes(topic)) && matchers.every((re) => re.test(metadata));
    }).sort((a, b) => order(b.date, a.date) || order(a.id, b.id)).map((row) => row.id);
  }

  root.VJsDiscovery = { makeIndex, search, baseline, fold, tokens };
})(globalThis);
