import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, output] = process.argv.slice(2);
assert.equal(new URL(base).hostname, "127.0.0.1");
const browser = await launchBrowser(process.env.EDGE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", 30000);
const c = browser.cdp;
const receipts = [];
try {
  await c.send("Page.enable");
  await c.send("Runtime.enable");
  await c.send("Page.navigate", {url: base + "/?day=2024-09-02&lon=119.125&lat=24.875&radius_km=50&advice=real#ai"});
  await waitFor(c, "document.querySelector('#ai-question')?.offsetWidth");
  const cases = [
    ["告知我当前位置历史的捕鱼情况，不用列出过多数据，为我分析这里是不是一个好的捕鱼区", 30],
    ["这里最近的作业情况怎么样？", 7],
    ["哪天最高？", 7],
    ["这里最近和主圈相比哪边作业更多？", 7],
    ["当前推荐格是哪一格？", 0],
  ];
  for (const [question, days] of cases) {
    await c.evaluate(`document.querySelector("#ai-question").value=${JSON.stringify(question)};document.querySelector("#ai-compose").requestSubmit()`);
    const article = "document.querySelector('#ai-thread article:last-child')";
    await waitFor(c, `document.querySelectorAll('#ai-thread article').length===${receipts.length+1} && document.querySelector('#ai-stop').hidden`, 105000);
    const read = await c.evaluate(`(()=>{const a=${article},s=JSON.parse(sessionStorage.getItem("ocean-ai-conversations-v2")),
      t=s.sessions.find(item=>item.id===s.currentId).turns.at(-1);return {answer:t.answer,notice:t.notice,release:t.release,
      question:t.question,context:t.context,evidence:t.evidence[0]?.text,rows:t.evidence[0]?.rows.length,
      open:a.querySelector("details")?.open,body:a.querySelector(":scope > p")?.innerText};})()`);
    assert.equal(read.notice, undefined, JSON.stringify(read));
    assert.equal(read.rows, days);
    assert.ok(read.answer && read.answer === read.body);
    assert.equal(read.open, false);
    if (question.includes("哪天")) assert.match(read.answer, /\d/);
    else if (days) assert.doesNotMatch(read.answer, /\d|船·小时|经纬度|渔获|产量/);
    else assert.match(read.answer, /3331/);
    if (days) {
      await c.evaluate(article + ".querySelector('summary').click()");
      assert.ok(await c.evaluate(article + ".querySelector('details tbody tr')?.getClientRects().length"));
    }
    receipts.push(read);
  }
  await writeFile(output, JSON.stringify(receipts, null, 2));
  console.log(JSON.stringify(receipts.map(({answer,rows})=>({answer,rows}))));
} finally {
  await browser.close();
}
