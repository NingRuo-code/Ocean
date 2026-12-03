import assert from "node:assert/strict";
import {readFile, writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, specFile, destination] = process.argv.slice(2);
const spec = JSON.parse(await readFile(specFile, "utf8"));
const days = [...new Set([spec.target_days[0], spec.target_days.find(d => d.startsWith("2024-07")), spec.target_days.at(-1)])];
const browser = await launchBrowser(process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const c = browser.cdp;
const checks = [];
const detail = "document.getElementById('region-detail')";
async function change(name, value) {
  const ref = "document.getElementById('region-controls').elements." + name;
  await c.evaluate(ref + ".value=" + JSON.stringify(value));
  await c.evaluate(ref + ".dispatchEvent(new Event('change',{bubbles:true}))");
}
try {
  await c.send("Page.enable");
  for (const [width,height] of [[1440,900],[1366,768]]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
    await c.send("Page.navigate",{url:base + "/#region"});
    await waitFor(c,"document.getElementById('region-controls')?.elements.day.options.length===366",25000);
    for (const day of days) {
      await change("area","comparison");
      await change("day",day);
      await waitFor(c,detail + ".textContent.includes(" + JSON.stringify(day) + ") && " +
                       detail + ".textContent.includes('锋线适用 19 个水面像元')",25000);
      await c.evaluate(detail+".open=true");
      await c.evaluate("document.getElementById('region-locate').click()");
      assert.match(await c.evaluate("document.getElementById('region-result').textContent"),/3459/);
      assert.equal(await c.evaluate(detail + ".querySelectorAll('tr').length"),7);
      await change("area","main");
      await waitFor(c,"document.getElementById('region-result').textContent==='推荐格 " +
                       spec.days[day].main + "' && !" + detail + ".textContent.includes('陆地不适用')",25000);
    }
    await change("area","comparison");
    await change("day","2024-09-02");
    await waitFor(c,"document.getElementById('region-result').textContent==='推荐格 3331' && !" + detail + ".textContent.includes('陆地不适用')",25000);
    assert.equal(await c.evaluate("document.documentElement.scrollWidth<=innerWidth"),true);
    checks.push({width,height,days,unchanged_control:"2024-09-02"});
  }
  await writeFile(destination,JSON.stringify({utc:new Date().toISOString(),checks},null,2));
} finally {
  await browser.close();
}
