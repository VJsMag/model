/* Run the optional browser measurement and UI check against local synthetic artifacts. */
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { withLocalChromium } from "./local_chromium.mjs";

const [pageFile, harnessFile, mode] = process.argv.slice(2);
if (!pageFile || !harnessFile || (mode !== undefined && mode !== "--nested-sandbox")) {
  console.error("Usage: node tools/check_discovery_browser.mjs SEARCH.html HARNESS.html [--nested-sandbox]");
  process.exit(2);
}
const page = readFileSync(pageFile, "utf8");
const harness = readFileSync(harnessFile, "utf8");
async function documentInViewport(send, html, dimensions, check) {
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

await withLocalChromium(async (send, version) => {
  const viewports = {};
  for (const [label, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]]) {
    const dimensions = { width, height, deviceScaleFactor: 1, mobile: label === "phone" };
    const reported = await documentInViewport(send, harness, dimensions, "document.getElementById('result')?.textContent");
    const interaction = await documentInViewport(send, page, dimensions, `(() => {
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
}, { nested: mode === "--nested-sandbox" });
