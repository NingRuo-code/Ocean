import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, executable, output, screenshot] = process.argv.slice(2);
const browser = await launchBrowser(executable, 30000);
const c = browser.cdp;
const receipts = [];
try {
  await c.send("Page.enable");
  const run = expression => c.evaluate(expression);
  const ready = expression => waitFor(c, expression, 45000);
  async function submit(question) {
    await run(`document.querySelector('#ai-question').value=${JSON.stringify(question)};
      document.querySelector('#ai-compose').requestSubmit()`);
    await ready("document.querySelector('#ai-stop').hidden");
    return run("document.querySelector('#ai-thread article:last-child').innerText");
  }
  for (const [width,height] of [[1440,900],[1366,768]]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
    await c.send("Emulation.setEmulatedMedia",{features:[{name:"prefers-reduced-motion",value:width===1366?"reduce":"no-preference"}]});
    await c.send("Page.navigate",{url:base+"/#ai"});
    await ready("document.readyState==='complete' && location.hash==='#home'");
    assert.equal(await run(`document.querySelectorAll('.ri:is([data-view="ai"],[data-view="evidence"],[data-view="cases"],[data-view="status"])').length`),0);
    await c.send("Page.navigate",{url:base+"/?preview=ai#ai"});
    await ready("document.readyState==='complete' && document.querySelector('#ai-compose')?.offsetHeight>0");
    await run("document.querySelector('#ai-reset').click()");
    await ready("!document.querySelector('#ai-thread').children.length");
    const theme = width===1440?"dark":"light";
    await run(`if(document.documentElement.dataset.theme!==${JSON.stringify(theme)})document.querySelector('#themeBtn').click()`);
    assert.equal(await run("document.documentElement.dataset.theme"),theme);
    assert.equal(await run("document.querySelector('#ai-question').offsetWidth>200 && document.querySelector('#ai-submit').offsetHeight>0"),true);
    await run("document.querySelector('#ai-question').value='作'; document.querySelector('#ai-question').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true}))");
    assert.equal(await run("document.querySelector('#ai-thread').children.length"),0);
    assert.ok(await run("document.querySelector('#ctxDate').offsetWidth && document.querySelector('.scope-shortcut').offsetWidth"));
    assert.match(await submit("9 月 2 日对照圈 50 公里，推荐准吗？"),/3331/);
    await run("document.querySelector('#ai-thread summary').click()");
    assert.ok(await run("document.querySelector('#ai-thread details').open && document.querySelector('#ai-thread details a').href.includes('/recommendation?')"));
    if (screenshot && width===1440) {
      const frame=await c.send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
      await writeFile(screenshot,Buffer.from(frame.data,"base64"));
    }
    assert.match(await submit("主圈呢？"),/6168/);
    await c.send("Page.reload");
    await ready("document.querySelectorAll('#ai-thread article').length===2");
    assert.match(await submit("同格七天历史"),/2024-09-02/);
    assert.equal(await run("document.querySelectorAll('#ai-thread article:last-child tbody tr').length"),7);
    assert.match(await submit("9月1日主圈推荐准吗"),/2024-09-01/);
    assert.match(await submit("前一天呢"),/2024-08-31/);
    const period=await submit("2024年九月两个正式圈的首选格有多少天实测高于预计？");
    assert.match(period,/13\/30/);
    assert.match(period,/6\/20/);
    assert.match(await submit("9月2日，西经150°、南纬20°的海温"),/25\.0 °C/);
    const source=await run("document.querySelector('#ai-thread article:last-child details a').href");
    assert.equal(await run(`fetch(${JSON.stringify(source)}).then(r=>r.json()).then(r=>r.temperature_c)`),25);
    assert.match(await submit("明天这里会推荐哪一格？"),/已归档的历史预测/);
    await run("document.querySelector('#ai-question').value='9月2日对照圈推荐准吗';document.querySelector('#ai-compose').requestSubmit();document.querySelector('#ai-stop').click()");
    await ready("document.querySelector('#ai-thread article:last-child').innerText.includes('已停止')");
    await run("document.querySelector('#ai-thread article:last-child button').click()");
    await ready("document.querySelector('#ai-stop').hidden && document.querySelector('#ai-thread article:last-child').innerText.includes('3331')");
    assert.ok(await run("document.documentElement.scrollWidth<=innerWidth"));
    await run("document.querySelector('#ai-reset').click()");
    assert.equal(await run("document.querySelector('#ai-thread').children.length"),0);
    receipts.push({width,height,theme,reducedMotion:width===1366,monthly:["13/30","6/20"],refresh:true,
      reset:true,stopRetry:true,history:7,monthBoundary:true,ime:true,ordinaryRouteHidden:true,
      globalSst:25,sourceVerified:true,historicalOnly:true});
  }
  await writeFile(output,JSON.stringify(receipts,null,2)+"\n");
  console.log(JSON.stringify(receipts));
} finally {
  await browser.close();
}
