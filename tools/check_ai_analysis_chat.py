"""Exercise the actual packaged ASGI app. Model protocol tests use a named loopback fixture."""
import argparse
import json
import os
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from fastapi.testclient import TestClient


@contextmanager
def provider():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.calls.append(request)
            if self.server.quota:
                self.send_error(429)
                return
            routing = "schema" in request["messages"][0]["content"].lower()
            if self.server.fail_answer and not routing:
                self.send_error(503)
                return
            content = (json.dumps(dict(operation="compare",start="2024-09-02",areas=[
                dict(lon=119.125,lat=24.875,radius=50)])) if routing else "该推荐格实测位列第一，实测高于预计。")
            raw = json.dumps({"choices":[{"message":{"content":content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    server.calls, server.quota, server.fail_answer = [], False, False
    thread = Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        with patch.dict(os.environ, OCEAN_SELECTION_AI_ENDPOINT=f"http://127.0.0.1:{server.server_port}/chat",
                        OCEAN_SELECTION_AI_MODEL="protocol-fixture",OCEAN_SELECTION_AI_KEY=""):
            yield server
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def verify(root):
    sys.path[:0] = [str(root), str(root/"backend")]
    with patch.dict(os.environ, OCEAN_AI_LOCAL_PREVIEW="1"):
        import server
    from ai_chat import supported_numbers
    from ai_chat import evidence_events
    from ai_chat import Turn, choose
    from ai_activity import activity_result
    from ai_evidence import Area, Intent
    from datetime import date
    with patch("ai_chat.model", return_value=('{"operation":"clarify","clarification":"请给坐标"}', "online")):
        prior = Intent(operation="recommendation", start=date(2024,9,2), areas=[Area(lon=119.125,lat=24.875,radius=50)])
        follow, _ = choose(Turn(question="同一天换主圈，报格号和预计、实测差距",previous=prior), date(2024,1,1), date(2024,12,31))
        assert follow.operation == "recommendation" and follow.areas == [Area(lon=124,lat=30,radius=50)]
        missing, _ = choose(Turn(question="给我推荐一格"), date(2024,1,1), date(2024,12,31))
        assert missing.operation == "clarify"
    with patch("ai_chat.model", return_value=('{"operation":"docs","topics":["effort"]}', "online")):
        observed, _ = choose(Turn(question="2024年9月2日格0没有作业记录，可以说实测为零吗？"), date(2024,1,1), date(2024,12,31))
        assert observed.operation == "docs" and observed.cell == 0 and observed.start == date(2024,9,2)
    sample = [dict(text="海温 -0.5 °C。", rows=[], sources=[dict(href="/api/ai/sst/2024-01-01")])]
    assert supported_numbers("海温 −0.5 摄氏度。", sample)
    assert not supported_numbers("海温 0.5 °C。", sample)
    assert not supported_numbers("有 2024 个样本。", sample)
    with TestClient(server.app) as c:
        ai_button = 'class="ri" data-view="ai"'
        for path in ["/", "/index.html?preview=ai"]:
            assert ai_button in c.get(path, headers={"host":"127.0.0.1"}).text
            assert ai_button not in c.get(path, headers={"host":"public.example"}).text
        release = c.get("/api/release").json()["release_id"]
        window = Intent(operation="cell", start=date(2024,8,27), end=date(2024,9,2), cell=6168)
        item, = [v for k,v in evidence_events(server.public_readers,server.catalog,release,window) if k=="evidence"]
        assert len(item["rows"]) == 7 and item["rows"][0]==["2024-08-27","788.17"]
        assert item["rows"][-1]==["2024-09-02","305.53"] and window.start == window.end
        for subject, value in [
            (dict(cell=0, topics=["effort"]), "无实测记录"),
            (dict(areas=[Area(lon=124, lat=30, radius=50)], topics=["front"]), "6168"),
        ]:
            plan = Intent(operation="docs", start=date(2024, 9, 2), **subject)
            facts = [v["text"] for k,v in evidence_events(server.public_readers,server.catalog,release,plan) if k=="evidence"]
            assert len(facts)==2 and value in facts[0]
        def ask(question, context=None):
            r = c.post("/api/ai/chat",json=dict(question=question,previous=context))
            r.raise_for_status()
            events = [json.loads(x) for x in r.text.splitlines()]
            assert events[0]==dict(type="release",value=release) and events[-1]["type"]=="done", events
            return {k:[x["value"] for x in events if x["type"]==k] for k in ("evidence","context","answer","done","clarify")}
        def texts(events):
            return "\n".join(item["text"] for item in events["evidence"])
        selection = dict(day="2024-09-02", lon=119.125, lat=24.875, radius=50)
        def scoped(question, **extra):
            response = c.post("/api/ai/chat", json=dict(question=question, selection=selection, **extra))
            response.raise_for_status()
            events = [json.loads(line) for line in response.text.splitlines()]
            assert events[-1]["type"] == "done", events
            return {e["type"]: e["value"] for e in events}
        with patch.dict(os.environ,OCEAN_SELECTION_AI_ENDPOINT="",OCEAN_SELECTION_AI_MODEL=""):
            general = scoped("告知我当前位置历史的捕鱼情况，不用列出过多数据，为我分析这里是不是一个好的捕鱼区")
            assert general["context"]["start"] == "2024-08-04" and general["context"]["end"] == selection["day"]
            facts = general["evidence"]
            assert len(facts["rows"]) == 30 and facts["focused"] and not facts["show_table"]
            assert "渔船" in facts["summary"] and not any(ch.isdigit() for ch in facts["summary"])
            recent = scoped("这里最近的捕捞情况怎么样？")
            assert recent["context"]["start"] == "2024-08-27" and len(recent["evidence"]["rows"]) == 7
            pair = scoped("这里最近和主圈相比哪边作业更多？")
            assert len(pair["context"]["areas"]) == 2 and "共同可比 7 天" in pair["evidence"]["text"]
            assert scoped("最近和附近相比呢？")["clarify"]
            august = scoped("告知我当前位置在八月的捕鱼情况，相较附近的其他圈层适不适合作为主要捕鱼区")
            assert august["context"]["awaiting_comparison_area"] and "圈心" in august["evidence"]["summary"]
            matched = scoped("119.625, 24.875", previous=august["context"])
            assert matched["context"]["areas"] == [dict(lon=x, lat=24.875, radius=50) for x in (119.125,119.625)]
            assert not matched["context"]["awaiting_comparison_area"]
            explanation = scoped("那么请具体说明八月捕鱼的活跃", previous=august["context"])
            assert "后半段" in explanation["evidence"]["summary"]
            numbers = scoped("请列出具体数据来说明", previous=explanation["context"])
            assert numbers["context"]["start"] == "2024-08-01" and numbers["context"]["end"] == "2024-08-31"
            assert len(numbers["evidence"]["rows"]) == 31 and "日均" in numbers["evidence"]["summary"]
            by_day = scoped("请给出逐日明细", previous=numbers["context"])
            assert by_day["evidence"]["show_table"] and by_day["evidence"]["rows"] == numbers["evidence"]["rows"]
            peak = scoped("哪天最高？", previous=recent["context"])
            best = max(recent["evidence"]["rows"], key=lambda row: float(row[1].replace(",","")))
            assert best[0] in peak["evidence"]["summary"] and "船·小时" not in peak["evidence"]["summary"]
            grid = scoped("当前推荐格是哪一格？")
            assert grid["evidence"]["summary"] == "推荐格是 3331。"
            amount = scoped("当前圈内努力量合计是多少船·小时？")
            assert "3,981.64" in amount["evidence"]["summary"] and "24.875" not in amount["evidence"]["summary"]
            for question, start in [("今年这里的捕鱼情况怎么样？", "2024-01-01"),
                                    ("夏季这里的捕捞情况怎么样？", "2024-06-01")]:
                plan, _ = choose(Turn(question=question, selection=selection), date(2024,1,1), date(2024,12,31))
                assert str(plan.start) == start and plan.end <= date(2024,9,2)
            free = dict(selection, lon=123.125, lat=27.875, radius=100)
            free_plan, _ = choose(Turn(question="这里最近的捕捞情况怎么样？", selection=free), date(2024,1,1), date(2024,12,31))
            assert free_plan.areas == [Area(lon=free["lon"], lat=free["lat"], radius=100)]
            def incomplete(day, response, lon, lat, radius):
                hours = None if day.day % 2 == int(lon==124) else 0
                return {"evidence": {"reported_hours": hours, "estimated_hours": 4 if hours is None else None}}
            unmatched = activity_result({"replay": incomplete}, Intent.model_validate(pair["context"]), "比一比")
            assert "缺少同一天" in unmatched["summary"] and "共同可比 0 天" in unmatched["text"]
            assert "估算" in str(unmatched["rows"]) and "0.00" in str(unmatched["rows"])
            zero = activity_result({"replay": incomplete}, Intent.model_validate(recent["context"]), "请给具体数据")
            assert "0 天记录到捕捞作业" in zero["summary"] and "日均 0.00 船·小时" in zero["summary"]
            first = ask("9月2日对照圈50公里推荐准吗？")
            assert "3331" in texts(first) and "+354.23" in texts(first) and first["done"]==["unconfigured"]
            main = ask("主圈呢？",first["context"][0])
            assert "6168" in texts(main) and "-23.53" in texts(main)
            before = ask("前一天呢？",ask("9月1日主圈50公里推荐准吗")["context"][0])
            assert "2024-08-31" in texts(before)
            history = ask("看同格七天历史",first["context"][0])["evidence"][0]
            assert len(history["rows"])==7 and history["rows"][-1]==["2024-09-02","1,032.02"]
            month = ask("九月两个正式圈的首选格几天实测高于预计？")
            assert "13/30" in texts(month) and "6/20" in texts(month) and "共同可比 20" in texts(month)
            assert month["evidence"][0]["rows"][0]==["2024-09-19","+1,682.91"]
            assert "没有合格候选" in texts(ask("1月26日主圈50公里推荐如何？"))
            for cell, phrase in [(70,"实测 0.00"),(0,"覆盖未知"),(292,"估算 0.64")]:
                assert phrase in texts(ask(f"2024-09-02 格 {cell} 同格历史"))
            assert "300.05" in texts(ask("2024-08-22 主圈20公里圈内努力量"))
            span = texts(ask("2024-08-22 至 2024-08-23 主圈20公里圈内努力量"))
            replay = [c.get(f"/api/effort-replay/2024-08-{day}?lon=124&lat=30&radius_km=20").json()
                      for day in (22,23)]
            assert f"{sum(r['evidence']['reported_hours'] for r in replay):,.2f}" in span
            docs = ask("努力量单位是什么")["evidence"][0]
            article = c.get(docs["sources"][0]["href"]).json()
            assert article["release_id"]==release and article["repository"]["passage"] in docs["text"]
            assert c.get("/api/ai/sources/private").status_code==404
            assert ask("哪里作业最多？")["clarify"]
            pacific = ask("9月2日，西经150°、南纬20°的历史海温是多少？")
            assert "25.0 °C" in texts(pacific) and "全球图层格内平均" in texts(pacific)
            assert "经度 -150°，纬度 -20°" in texts(pacific) and "经度 -149.5°、纬度 -19.5°" in texts(pacific)
            point = c.get(pacific["evidence"][0]["sources"][0]["href"]).json()
            assert point["center"] == [-149.5,-19.5] and point["release_id"] == release
            assert point["source_file"].startswith("20240902") and point["resolution_deg"] == 1
            assert "2024-09-01" in texts(ask("前一天呢？", pacific["context"][0]))
            assert ask("这个位置的努力量呢？", pacific["context"][0])["clarify"]
            east = ask("9月2日 123.125°E, 27.875°N 的海温")
            assert "30.5 °C" in texts(east) and "0.05°" in texts(east)
            assert "全球图层格内平均" in texts(ask("换全球图层呢？", east["context"][0]))
            assert "6168" in texts(ask("同日主圈推荐呢？", east["context"][0]))
            assert "缺少有效水温" in texts(ask("9月2日 (85, 35) 海温"))
            assert "25.0 °C" in texts(ask("150°W, 20°S",ask("9月2日海温")["context"][0]))
            assert c.get("/api/ai/sst/2024-02-29?lon=-180&lat=90").json()["center"] == [-179.5,89.5]
            assert c.get("/api/ai/sst/2024-02-29?lon=180&lat=-90").json()["center"] == [-179.5,-89.5]
            assert c.get("/api/ai/sst/2024-09-02?lon=116&lat=22").json()["center"] == [116.025,22.025]
            assert c.get("/api/ai/sst/2024-09-02?lon=128&lat=34").json()["layer"] == "global"
            assert c.get("/api/ai/sst/2024-09-02?lon=181&lat=0").status_code == 422
            assert c.get("/api/ai/sst/2025-01-01?lon=123&lat=28").status_code == 404
        with provider() as fake:
            future = ask("明天主圈推荐哪个格？")
            assert future["done"] == ["scope"] and not future["evidence"] and not fake.calls
            catch = ask("这个圈的作业能换算成多少吨鱼？")
            assert catch["done"] == ["scope"] and "船·小时" in catch["clarify"][0] and not fake.calls
            online = ask("换个说法，这片海域推荐点后来表现怎样？")
            assert online["done"]==["online"] and online["answer"] and len(fake.calls)==2
            assert "3331" in texts(online) and "实测第 1 名" in texts(online)
            assert "354.23" in fake.calls[-1]["messages"][-1]["content"]
            fake.fail_answer = True
            disconnected = ask("9月2日对照圈推荐准吗？")
            assert disconnected["done"]==["unavailable"] and not disconnected["answer"] and "354.23" in texts(disconnected)
            fake.quota = True
            failed = ask("9月2日对照圈50公里推荐准吗？")
            assert failed["done"]==["quota"] and "3331" in texts(failed)
        return dict(release_id=release,comparison=3331,main=6168,month=["13/30","6/20"],
                    common_dates=20,history=7,missing_states=3,source_lookup=True,
                    model_transport="loopback protocol fixture",quota_fallback=True,
                    answer_stage_outage_retained_evidence=True,live_model_test=False,
                    global_sst_c=25.0,regional_sst_c=30.5,missing_sst=True,historical_only=True,
                    recent_days=7,history_days=30,comparison_common_days_only=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("release_dir",type=Path)
    print(json.dumps(verify(cli.parse_args().release_dir.resolve()),indent=2))
