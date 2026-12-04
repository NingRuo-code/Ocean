"""Verify a real Ocean model conversation over the release's HTTP entry point."""
import argparse
import json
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
    for question, wanted in [
        ("2024年9月2日，以50公里对照圈作业小时最多的模型首选来看，它实际排在第几？",["3331","1,032.02"]),
        ("同一天换到主圈，这个首选格的预计和实测差多少？",["6168","23.53"]),
        ("比较这两个50公里圈在2024年9月每天首选格的实测和预计，各有几天实测更高？",["13/30","6/20"]),
    ]:
        data=json.dumps(dict(question=question,previous=context,recent_questions=questions)).encode()
        req=Request(base+"/api/ai/chat",headers={"Content-Type":"application/json"},data=data)
        with urlopen(req,timeout=110) as response:
            events=[json.loads(line) for line in response if line.strip()]
        grouped={typ:[e["value"] for e in events if e["type"]==typ] for typ in
                 ("release","done","model","context","answer","evidence","error","clarify")}
        evidence=" ".join(e["text"] for e in grouped["evidence"])
        passed=(grouped["release"]==[release] and grouped["done"]==["online"] and bool(grouped["model"])
                and bool(grouped["answer"]) and all(n in evidence for n in wanted))
        receipt["turns"].append(dict(question=question,status=grouped["done"],model=grouped["model"],
                                     answer=grouped["answer"],data_matches=all(n in evidence for n in wanted),
                                     evidence=grouped["evidence"],passed=passed))
        if not passed: return receipt
        context=grouped["context"][0]
        questions.append(question)
    receipt["completed"]=True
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
