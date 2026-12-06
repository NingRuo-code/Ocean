import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, output, screenshot] = process.argv.slice(2);
const origin = new URL(base);
assert.ok(origin.protocol === "https:" || (origin.protocol === "http:" && origin.hostname === "127.0.0.1"));
const browser = await launchBrowser(process.env.EDGE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", 30000);
const c = browser.cdp;
const results = [], errors = [];
const read = expr => c.evaluate(expr);
c.onEvent(e => {
  if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.exception?.description || e.params.exceptionDetails.text);
});
const rec = "当前海域的推荐格是哪一格？请列出预计和实测努力量。";
const effort = "这个选区当天的圈内努力量合计是多少船·小时？";
const both = "当前推荐格的编号、预计和实测各是多少？再给出圈内努力量合计。";

async function change(day, lon, lat, radius) {
  assert.ok(await read('document.querySelector(".scope-shortcut").getClientRects().length && document.querySelector("#ctxDate").getClientRects().length'),
    "Date and area controls must be visible to the presenter");
  await read(`(()=>{const dateInput = document.querySelector("#ctxDate"); dateInput.value=${JSON.stringify(day)};
    dateInput.dispatchEvent(new Event("change")); document.querySelector(".scope-shortcut").click();})()`);
  await waitFor(c, "document.querySelector('#scopeDialog').open");
  await read(`(()=>{const form=document.querySelector("#scopeForm"), f=form.elements;
    f.area.value="free"; f.area.dispatchEvent(new Event("change")); f.lon.value=${lon}; f.lat.value=${lat};
    f.radius.value=${radius}; form.requestSubmit();})()`);
}

async function ask(question, day, lon, lat, radius) {
  const expected={day,lon,lat,radius};
  if (!results.length) {
    const quick = "document.querySelector('#ai-questions button')";
    assert.equal(await read(quick+".dataset.question"), question);
    assert.ok(await read(quick+".offsetWidth"));
    await read(quick+".click()");
  } else {
    await read(`document.querySelector("#ai-question").value=${JSON.stringify(question)};
      document.querySelector("#ai-compose").requestSubmit()`);
  }
  await waitFor(c, `document.querySelectorAll("#ai-thread article").length===${results.length+1} &&
    document.querySelector("#ai-stop").hidden`, 110000);
  const turn = await read(`(()=>{const state=JSON.parse(sessionStorage.getItem("ocean-ai-conversations-v2"));
    return state.sessions.find(s=>s.id===state.currentId).turns.at(-1);})()`);
  assert.deepEqual(turn.selection, expected);
  assert.equal(turn.context?.start, day);
  assert.equal(turn.context?.end, day);
  assert.deepEqual(turn.context?.areas, [{lon,lat,radius}]);
  assert.ok(turn.answer && !turn.notice, JSON.stringify({answer:turn.answer, notice:turn.notice, evidence:turn.evidence}));
  const kind = question === effort ? "effort" : "recommendation";
  assert.equal(turn.context.operation, kind);
  const label=await read("document.querySelector('#ai-thread article:last-child .ai-scope')?.textContent");
  const last=results.at(-1);
  if (last && last.day===day && last.lon===lon && last.lat===lat && last.radius===radius) {
    assert.equal(label,undefined);
  } else {
    assert.ok(label?.includes(day) && label.includes(radius+" km"),label);
    const area=lon===119.125 && lat===24.875 ? "对照圈" : lon===124 && lat===30 ? "主圈" : lon+"°E、"+lat+"°N";
    assert.ok(label.includes(area),label);
  }
  const href = turn.evidence[0].sources[0].href;
  const url = new URL(href, base);
  assert.equal(url.pathname, kind==="effort" ? "/api/effort-replay/"+day : "/api/classroom/dates/"+day+"/recommendation");
  for (const [key,val] of Object.entries({lon,lat,radius_km:radius})) assert.equal(Number(url.searchParams.get(key)),val);
  const response = await fetch(url);
  assert.equal(response.status, 200);
  const raw = await response.json();
  const numbers = kind === "recommendation" ? [raw.recommendation.cell, raw.recommendation.hours.toFixed(2), raw.observed_hours.toFixed(2)] :
    [raw.evidence.reported_hours.toFixed(2)];
  const sources = [href];
  if (question === both) {
    const replay = turn.evidence[1].sources[0].href;
    const replayUrl = new URL(replay, base);
    assert.equal(replayUrl.pathname, "/api/effort-replay/"+day);
    assert.equal(replayUrl.search, url.search);
    const total = await (await fetch(replayUrl)).json();
    numbers.push(total.evidence.reported_hours.toFixed(2));
    sources.push(replay);
  }
  for (const n of numbers) assert.ok(turn.answer.replaceAll(",","").includes(String(n)), JSON.stringify({numbers,answer:turn.answer}));
  results.push({...expected,kind,numbers,answer:turn.answer,sources,release:turn.release});
}

try {
  for (const domain of ["Page","Runtime"]) await c.send(domain+".enable");
  await c.send("Emulation.setDeviceMetricsOverride",{width:1440,height:900,deviceScaleFactor:1,mobile:false});
  await c.send("Page.navigate",{url:base+"/?day=2024-09-02&lon=119.125&lat=24.875&radius_km=50"});
  await waitFor(c,"location.hash==='#home' && document.readyState==='complete'");
  assert.deepEqual(await read("[...document.querySelectorAll('#navTop button')].map(b=>b.dataset.view)"),
    ["home","map","region","forecast","ai"]);
  await read("document.querySelector('#navTop [data-view=ai]').click()");
  await waitFor(c,"document.querySelector('#ai-question')?.offsetHeight>0 && document.querySelector('#ctxDate').value==='2024-09-02'");
  if (screenshot) {
    const frame = await c.send("Page.captureScreenshot",{format:"png"});
    await writeFile(screenshot,Buffer.from(frame.data,"base64"));
  }
  await ask(rec,"2024-09-02",119.125,24.875,50);
  await ask(effort,"2024-09-02",119.125,24.875,50);
  await read("document.querySelector('#navTop [data-view=forecast]').click()");
  await waitFor(c,"location.hash==='#forecast'");
  await read("document.querySelector('#navTop [data-view=ai]').click()");
  await waitFor(c,"document.querySelector('#navTop [data-view=ai][aria-current=page]')");
  assert.equal(await read("document.querySelectorAll('#ai-thread article').length"),2);
  await ask(both,"2024-09-02",119.125,24.875,50);
  for (const [day,lon,lat,radius,question] of [
    ["2024-09-02",124,30,50,rec], ["2024-09-02",124,30,20,effort],
    ["2024-08-22",124,30,20,effort], ["2024-08-22",123.125,27.875,100,effort]
  ]) {
    await change(day,lon,lat,radius);
    await ask(question,day,lon,lat,radius);
  }
  assert.deepEqual(errors,[]);
  await c.send("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await read("document.querySelector('#navTop [data-view=home]').click()");
  await waitFor(c,"location.hash==='#home'");
  await read("document.querySelector('#moreBtn').click()");
  const mobileButton = "[...document.querySelectorAll('#extraNav button')].find(b=>b.textContent==='AI 分析')";
  assert.ok(await read(mobileButton+"?.offsetWidth"));
  await read(mobileButton+".click()");
  await waitFor(c,"location.hash==='#ai' && !document.querySelector('#moreDialog').open");
} finally {
  await writeFile(output,JSON.stringify({localNavigation:results.length>0,results,errors},null,2));
  await browser.close();
}
