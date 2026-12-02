import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser,waitFor} from "./lib/browser-driver.mjs";

const [base,output]=process.argv.slice(2);
if(!output)throw Error("Expected viewer URL and receipt file");
const release=await (await fetch(base+"/api/release")).json();
assert.equal(release.profile,"public-ocean-v2");
const denied=[];
for(const [method,path] of [
  ["GET","/api/query/monthly-analysis/owner-runs"],["GET","/api/query/monthly-analysis/cases"],
  ["POST","/api/query/monthly-analysis/owner-runs"],["POST","/api/data/index/rebuild"],
  ["POST","/api/ai/analyze"],["POST","/api/historical-hotspots"],["GET","/backend/app/config.py"],
  ["GET","/release.json"],["GET","/docs"],["GET","/openapi.json"],
]){
  const response=await fetch(base+path,{method});
  assert([403,404,405].includes(response.status),method+" "+path+" "+response.status);
  denied.push({method,path,status:response.status});
}
const browser=await launchBrowser(process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const {cdp}=browser,doc="document.querySelector('section.view:not([hidden]) iframe')?.contentDocument";
const el=id=>doc+"?.getElementById("+JSON.stringify(id)+")";
const ui={};
try{
  await cdp.send("Page.navigate",{url:base+"/?day=2024-08-22&lon=124&lat=30&radius_km=20&advice=real#cases"});
  const link="document.querySelector('section[data-view=cases] header a')";
  await waitFor(cdp,link+"?.textContent==='查看登记海域案例'");
  await cdp.evaluate(link+".click()");
  await waitFor(cdp,el("caseSearch")+"?.getBoundingClientRect().width>0 && "+doc+".defaultView.OceanEmbedded?.context().lon===124.5");
  await cdp.evaluate(el("caseSearch")+".click()");
  await waitFor(cdp,el("caseCandidates")+"?.children.length>0");
  ui.cases=await cdp.evaluate(el("caseStatus")+".textContent");
  await cdp.evaluate(el("caseCandidates")+".querySelector('button').click()");
  await waitFor(cdp,el("caseDayTable")+"?.tBodies[0].rows.length>0 && "+el("evidencePanel")+".getBoundingClientRect().width>0");
  ui.hours=await cdp.evaluate(el("caseHours")+".textContent");
  await cdp.evaluate("document.querySelector('.ri[data-view=status]').click()");
  await waitFor(cdp,el("statusRefresh")+"?.getBoundingClientRect().width>0");
  await cdp.evaluate(el("statusRefresh")+".click()");
  await waitFor(cdp,el("operationalStatus")+"?.dataset.state==='ready'");
  ui.status=await cdp.evaluate(el("statusSummary")+".textContent");
  await cdp.evaluate("document.querySelector('.ri[data-view=user]').click()");
  await waitFor(cdp,el("activityPrediction")+"?.classList.contains('embedded-module')");
  assert(await cdp.evaluate(el("activityPredictionToken")+".disabled && "+el("activityPredictionToken")+".getClientRects().length===0"));
  await writeFile(output,JSON.stringify({release,denied,ui},null,2));
  console.log("PASS",browser.version.Browser,ui);
}finally{await browser.close()}
