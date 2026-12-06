"""Verify a real Ocean model conversation over the release's HTTP entry point."""
import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def check(base):
    origin = urlsplit(base)
    if origin.scheme != "https" and (origin.scheme,origin.hostname) != ("http","127.0.0.1"):
        raise ValueError("Use a public HTTPS site or a loopback candidate")
    with urlopen(base+"/api/release", timeout=12) as response:
        release = json.load(response)["release_id"]
    receipt = dict(release_id=release,completed=False,turns=[])
    context = None
    questions = []
    for question, wanted, patterns in [
        ("2024年9月2日50公里对照圈首选格是几号、实测多少船·小时、实际排第几？",
         ["3331","1,032.02"], [r"(?<!\d)3331(?!\d)",r"(?<!\d)1032\.02(?!\d)",r"第\s*(?:一|1(?!\d))|排名\s*1(?!\d)"]),
        ("同一天换主圈，报格号，告诉我实测比预计多或少多少船·小时。",
         ["6168","-23.53"], [r"6168",r"(?:少|低|低于).{0,15}23\.53|[-−]23\.53"]),
        ("比较这两个50公里圈在2024年9月每天首选格的实测和预计，各有几天实测更高？用“天数/可比日”分别回答。",
         ["13/30","6/20"], [r"对照圈.{0,45}13\s*/\s*30",r"主圈.{0,45}6\s*/\s*20"]),
        ("2024年9月2日，西经150°南纬20°的历史海温多少？用摄氏度回答，说明海格分辨率。",
         ["25.0 °C","1° 海格"], [r"25(?:\.0)?\s*(?:°\s*C|摄氏度|℃)",r"1\s*(?:°|度)"]),
    ]:
        data=json.dumps(dict(question=question,previous=context,recent_questions=questions)).encode()
        req=Request(base+"/api/ai/chat",headers={"Content-Type":"application/json"},data=data)
        with urlopen(req,timeout=110) as response:
            events=[json.loads(line) for line in response if line.strip()]
        grouped={typ:[e["value"] for e in events if e["type"]==typ] for typ in
                 ("release","done","model","context","answer","evidence","error","clarify")}
        evidence=" ".join(e["text"] for e in grouped["evidence"])
        answer = " ".join(grouped["answer"]).replace(",", "").replace("**", "").replace("`", "")
        answer_matches = all(re.search(pattern, answer, re.S) for pattern in patterns)
        data_matches = all(n in evidence for n in wanted)
        passed=(grouped["release"]==[release] and grouped["done"]==["online"] and bool(grouped["model"])
                and answer_matches and data_matches)
        receipt["turns"].append(dict(question=question,status=grouped["done"],model=grouped["model"],
                                     answer=grouped["answer"],data_matches=data_matches,answer_matches=answer_matches,
                                     evidence=grouped["evidence"],passed=passed))
        if grouped["done"] != ["online"] or not grouped["context"]:
            return receipt
        context=grouped["context"][0]
        questions.append(question)
    receipt["completed"]=all(turn["passed"] for turn in receipt["turns"])
    return receipt


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    report=check(args.base.rstrip("/"))
    raw=json.dumps(report,indent=2,ensure_ascii=False)
    if args.output: args.output.write_text(raw+"\n",encoding="utf8")
    else: print(raw)
    raise SystemExit(0 if report["completed"] else 2)
