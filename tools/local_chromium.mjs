/* Run trusted local preview fixtures in an ephemeral Chromium process. */
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

export async function withLocalChromium(action, { nested = false, onEvent = () => {} } = {}) {
  const profile = mkdtempSync(join(tmpdir(), "vjsmag-chromium-"));
  const browser = spawn(process.env.CHROMIUM_BIN || "chromium", [
    "--headless", "--disable-dev-shm-usage", "--disable-gpu",
    "--disable-background-networking", "--no-first-run",
    "--host-resolver-rules=MAP * ~NOTFOUND", "--remote-debugging-pipe",
    ...(nested ? ["--no-sandbox", "--no-zygote"] : []),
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
      if (message.method) onEvent(message);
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

  const exited = once(browser, "exit");
  try {
    const version = await Promise.race([send("Browser.getVersion"), exited.then(() => {
      throw new Error("Chromium exited before the local check");
    })]);
    return await action(send, version);
  } finally {
    browser.kill("SIGKILL");
    await Promise.race([exited.catch(() => null), sleep(500)]);
    rmSync(profile, { recursive: true, force: true });
  }
}
