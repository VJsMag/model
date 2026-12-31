/* Run the optional browser measurement and UI check against local synthetic artifacts. */
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const [pageFile, harnessFile, mode] = process.argv.slice(2);
if (!pageFile || !harnessFile || (mode !== undefined && mode !== "--nested-sandbox")) {
  console.error("Usage: node tools/check_discovery_browser.mjs SEARCH.html HARNESS.html [--nested-sandbox]");
  process.exit(2);
}
const page = readFileSync(pageFile, "utf8");
const harness = readFileSync(harnessFile, "utf8");
const profile = mkdtempSync(join(tmpdir(), "vjsmag-chromium-"));
const browser = spawn(process.env.CHROMIUM_BIN || "chromium", [
  "--headless", "--disable-dev-shm-usage", "--disable-gpu",
  "--disable-background-networking", "--no-first-run",
  "--host-resolver-rules=MAP * ~NOTFOUND", "--remote-debugging-pipe",
  ...(mode === "--nested-sandbox" ? ["--no-sandbox", "--no-zygote"] : []),
  "--user-data-dir=" + profile,
], {
  stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"],
  env: { ...process.env, XDG_CACHE_HOME: profile, XDG_CONFIG_HOME: profile },
});
let counter = 0;
const pending = new Map();
let buffer = "";
browser.stdio[4].setEncoding("utf8").on("data", (chunk) => {
  buffer += chunk;
  for (let end = buffer.indexOf("\0"); end !== -1; end = buffer.indexOf("\0")) {
    const message = JSON.parse(buffer.slice(0, end));
    buffer = buffer.slice(end + 1);
    pending.get(message.id)?.(message);
  }
});
function send(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++counter;
    const timeout = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`Chromium did not answer ${method}`));
    }, 8000);
    pending.set(id, (message) => {
      pending.delete(id);
      clearTimeout(timeout);
      if (message.error) reject(new Error(`${method}: ${message.error.message}`));
      else resolve(message.result);
    });
    browser.stdio[3].write(JSON.stringify({ id, method, params, sessionId }) + "\0");
  });
}

async function documentInViewport(html, dimensions, check) {
  const { targetId } = await send("Target.createTarget", { url: "about:blank" });
  try {
    const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
    await send("Emulation.setDeviceMetricsOverride", dimensions, sessionId);
    const { frameTree } = await send("Page.getFrameTree", {}, sessionId);
    await send("Page.setDocumentContent", { frameId: frameTree.frame.id, html }, sessionId);
    for (let attempt = 0; attempt < 30; attempt++) {
      const probe = await send("Runtime.evaluate", { expression: check, returnByValue: true }, sessionId);
      if (probe.exceptionDetails) throw new Error("Browser check script failed");
      if (probe.result?.value) return probe.result.value;
      await sleep(100);
    }
    throw new Error("Chromium did not render the discovery fixture");
  } finally {
    await send("Target.closeTarget", { targetId });
  }
}

const exited = once(browser, "exit");
try {
  const version = await Promise.race([send("Browser.getVersion"), exited.then(() => {
    throw new Error("Chromium exited before benchmarking");
  })]);
  const viewports = {};
  for (const [label, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]]) {
    const dimensions = { width, height, deviceScaleFactor: 1, mobile: label === "phone" };
    const reported = await documentInViewport(harness, dimensions, "document.getElementById('result')?.textContent");
    const interaction = await documentInViewport(page, dimensions, `(() => {
      if (!document.getElementById("summary")?.textContent.includes("articles in")) return null;
      document.getElementById("query").value = "line-check slate";
      document.getElementById("search").requestSubmit();
      return { width: innerWidth, scroll: document.documentElement.scrollWidth,
        result: document.querySelector("#results h2")?.textContent,
        marks: [...document.querySelectorAll("mark")].map((node) => node.textContent) };
    })()`);
    if (interaction.width !== width || interaction.scroll > width || interaction.result !== "NDI Guest VJ Handoff"
        || !interaction.marks.includes("slate")) throw new Error(`Unexpected ${label} search result`);
    viewports[label] = { benchmark: JSON.parse(reported), interaction };
  }
  console.log(JSON.stringify({ browser: version.product, emulated: true, viewports }, null, 2));
} finally {
  browser.kill("SIGKILL");
  await Promise.race([exited.catch(() => null), sleep(500)]);
  rmSync(profile, { recursive: true, force: true });
}
