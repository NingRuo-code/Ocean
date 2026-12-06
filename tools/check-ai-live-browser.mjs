import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, executable, output] = process.argv.slice(2);
assert.equal(new URL(base).hostname, "127.0.0.1");
const browser = await launchBrowser(executable, 30000);
try {
  const c = browser.cdp;
  await c.send("Page.enable");
  await c.send("Emulation.setDeviceMetricsOverride", {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
  await c.send("Page.navigate", {url: base + "/"});
  await waitFor(c, "document.readyState==='complete' && location.hash==='#home'");
  await c.evaluate("document.querySelector('#navTop [data-view=ai]').click()");
  await waitFor(c, "document.querySelector('#ai-question')?.offsetHeight>0");
  await c.evaluate(`document.querySelector('#ai-question').value='2024年9月2日，50公里对照圈的首选格编号、实测作业小时和实测名次分别是什么？';
    document.querySelector('#ai-compose').requestSubmit()`);
  await waitFor(c, "document.querySelector('#ai-thread article details') && document.querySelector('#ai-stop').hidden", 100000);
  const answer = await c.evaluate("document.querySelector('#ai-thread article > .ai-text').textContent");
  assert.match(answer, /3331/);
  assert.match(answer.replaceAll(",", ""), /1032\.02/);
  assert.match(answer, /第\s*[1一]|排名\s*1/);
  // Only a model-written answer renders the measured evidence as a second paragraph in "查看依据".
  await c.evaluate("document.querySelector('#ai-thread summary').click()");
  const evidence = await c.evaluate("document.querySelector('#ai-thread details p.ai-text')?.textContent");
  assert.match(evidence, /实测第 1 名/);
  const href = await c.evaluate("document.querySelector('#ai-thread details a').href");
  assert.equal(new URL(href).origin, new URL(base).origin);
  assert.match(new URL(href).pathname, /\/2024-09-02\/recommendation$/);
  const status = await c.evaluate(`fetch(${JSON.stringify(href)}).then(r=>r.status)`);
  assert.equal(status, 200);
  await writeFile(output, JSON.stringify({localNavigation: true, width: 1440, height: 900,
    answer, evidence, source: href, sourceStatus: status}, null, 2));
} finally {
  await browser.close();
}
