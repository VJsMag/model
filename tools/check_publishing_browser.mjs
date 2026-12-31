/* Exercise only synthetic local HTML using intercepted browser requests. */
import assert from "node:assert/strict";
import { lstatSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { withLocalChromium } from "./local_chromium.mjs";

const [fixture, mode] = process.argv.slice(2);
if (!fixture || (mode !== undefined && mode !== "--nested-sandbox")) {
  console.error("Usage: node tools/check_publishing_browser.mjs FIXTURE [--nested-sandbox]");
  process.exit(2);
}

function bytes(name) {
  assert(lstatSync(fixture).isDirectory());
  let path = fixture;
  for (const piece of name.split("/")) {
    path = join(path, piece);
    const stat = lstatSync(path);
    assert(!stat.isSymbolicLink() && (stat.isDirectory() || (stat.isFile() && stat.nlink === 1 && stat.size <= 100_000)));
  }
  return readFileSync(path);
}

const origin = "https://preview.example.invalid";
const manifest = JSON.parse(bytes("manifest.json").toString("utf8"));
assert(manifest.synthetic === true && manifest.origin === origin && /^[0-9a-f]{40}$/.test(manifest.sha));
const ndi = "/latest/ndi-handoff/";
const mutek = "/latest/mutek-chronology/";
const documents = new Map(
  ["/", ndi, "/latest/", mutek, "/write/", "/documentation/"].map((route) =>
    [route, ["text/html; charset=utf-8", bytes("site" + route + "index.html")]]),
);
documents.set("/images/fixture.svg", ["image/svg+xml", bytes("site/images/fixture.svg")]);
documents.set("/feed.xml", ["application/xml", bytes("site/feed.xml")]);
const slate = bytes("site/downloads/slate.txt");
assert.equal(slate.toString("utf8"), "VJs Mag fictional slate — source B, frame 217.\n");
documents.set("/downloads/slate.txt", ["text/plain; charset=utf-8", slate]);

let handleRequest;
let requestFailure;
const requests = new Map();
await withLocalChromium(async (send, version) => {
  handleRequest = async ({ sessionId, params: { requestId, request } }) => {
    const url = new URL(request.url);
    const data = documents.get(url.pathname);
    if (url.origin !== origin || request.method !== "GET" || data === undefined) {
      await send("Fetch.failRequest", { requestId, errorReason: "BlockedByClient" }, sessionId);
      assert(url.origin === origin && url.pathname === "/favicon.ico", "Unexpected preview request");
      return;
    }
    const [mime, body] = data;
    requests.set(url.pathname, (requests.get(url.pathname) ?? 0) + 1);
    await send("Fetch.fulfillRequest", {
      requestId, responseCode: 200, body: body.toString("base64"),
      responseHeaders: [
        { name: "Content-Type", value: mime },
        { name: "Cache-Control", value: "no-store" },
        { name: "Content-Security-Policy", value: "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'" },
      ],
    }, sessionId);
  };

  const viewports = [];
  for (const width of [320, 390, 768, 1440]) {
    for (const scripts of [true, false]) {
      const { targetId } = await send("Target.createTarget", { url: "about:blank" });
      try {
        const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
        const command = (method, params = {}) => send(method, params, sessionId);
        await command("Fetch.enable");
        await command("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: width < 768 });
        await command("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
        await command("Emulation.setScriptExecutionDisabled", { value: !scripts });

        async function evaluate(expression) {
          if (requestFailure) throw requestFailure;
          const probe = await command("Runtime.evaluate", { expression, returnByValue: true });
          assert(!probe.exceptionDetails, "Preview browser evaluation failed");
          return probe.result.value;
        }

        async function waitFor(expression) {
          for (let attempt = 0; attempt < 50; attempt++) {
            const result = await evaluate(expression);
            if (result) return result;
            await sleep(50);
          }
          throw new Error("Preview browser did not reach " + expression);
        }

        async function waitPage(path) {
          return waitFor(`location.pathname === ${JSON.stringify(path)} && document.readyState === "complete"`);
        }

        async function open(path) {
          await command("Page.navigate", { url: origin + path });
          await waitPage(path);
        }

        async function key(key) {
          for (const type of ["rawKeyDown", "keyUp"]) {
            await command("Input.dispatchKeyEvent", { type, key, code: key, windowsVirtualKeyCode: key === "Tab" ? 9 : 13 });
          }
        }

        async function activate(selector) {
          assert(await evaluate(`!!document.querySelector(${JSON.stringify(selector)})`));
          await evaluate(`document.querySelector(${JSON.stringify(selector)}).focus()`);
          await key("Enter");
        }

        async function layout() {
          const values = await evaluate(`({
            headings: document.querySelectorAll("h1").length,
            width: innerWidth, scroll: document.documentElement.scrollWidth,
            motion: getComputedStyle(document.documentElement).scrollBehavior,
            scripts: document.documentElement.dataset.fixtureScript === "executed"
          })`);
          assert.equal(values.headings, 1);
          assert.equal(values.width, width);
          assert(values.scroll <= width);
          assert.equal(values.motion, "auto");
          assert.equal(values.scripts, scripts);
        }

        await open("/");
        await layout();
        await key("Tab");
        assert(await evaluate('document.activeElement.id === "skip" && parseInt(getComputedStyle(document.activeElement).outlineWidth) >= 2'));
        await key("Enter");
        await waitFor('location.hash === "#main" && document.activeElement.id === "main"');
        assert(await evaluate('document.querySelector("#lead").textContent.includes("NDI")'));
        assert(await evaluate('document.querySelector("main p").textContent.includes("guest input")'));
        await activate("#lead");
        await waitPage(ndi);
        await layout();
        assert(await evaluate('document.images[0].naturalWidth === 240 && !!document.images[0].alt'));
        await activate("#jump");
        await waitFor('location.hash === "#slate" && document.activeElement.id === "slate"');
        const download = await evaluate(`({
          href: document.querySelector("#download").getAttribute("href"),
          text: document.querySelector("#download").textContent,
          download: document.querySelector("#download").hasAttribute("download")
        })`);
        assert.equal(download.href, "/downloads/slate.txt");
        assert.match(download.text, /line-check slate/i);
        assert(download.download);
        await open(download.href);
        assert(await evaluate('document.body.textContent.includes("source B, frame 217")'));

        await open("/latest/");
        await layout();
        await activate("#filter");
        await waitFor('location.search === "?type=event" && document.readyState === "complete"');
        await activate("#event");
        await waitPage(mutek);
        await layout();
        const dates = await evaluate(`({
          event: document.querySelector("#event-date").textContent,
          written: document.querySelector("#written-date time").dateTime
        })`);
        assert.match(dates.event, /2024/);
        assert.equal(dates.written, "2026-12-05");
        await activate("#written-jump");
        await waitFor('location.hash === "#written" && document.activeElement.id === "written"');
        const { entries } = await command("Page.getNavigationHistory");
        const eventEntry = entries.find((entry) => entry.url === origin + "/latest/?type=event");
        assert(eventEntry);
        await command("Page.navigateToHistoryEntry", { entryId: eventEntry.id });
        await waitFor('location.pathname === "/latest/" && location.search === "?type=event" && document.readyState === "complete"');
        const focusOnReturn = await evaluate('document.activeElement.id || document.activeElement.tagName');
        assert.equal(focusOnReturn, "event");
        await key("Tab");
        const nextOnReturn = await evaluate('document.activeElement.id || document.activeElement.tagName');

        await open("/write/");
        await layout();
        await activate("#reference");
        await waitPage("/documentation/");
        await layout();
        assert(await evaluate('document.querySelector(\'header a[href="/feed.xml"]\').textContent === "RSS"'));
        viewports.push({ width, scripts, ndiStepsFromHome: 3, mutekStepsFromEvents: 2, referenceStepsFromWrite: 1, focusOnReturn, nextOnReturn, dates });
      } finally {
        await send("Target.closeTarget", { targetId });
      }
    }
  }
  console.log(JSON.stringify({ sha: manifest.sha, synthetic: true, browser: version.product,
    localSlateReads: requests.get("/downloads/slate.txt"), viewports }, null, 2));
}, {
  nested: mode === "--nested-sandbox",
  onEvent: (message) => {
    if (message.method === "Fetch.requestPaused") handleRequest(message).catch((error) => { requestFailure = error; });
  },
});
