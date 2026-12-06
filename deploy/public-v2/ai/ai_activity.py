"""Describe recorded fishing activity in the user's circle over calendar dates."""
import re
from datetime import date, timedelta
from decimal import Decimal

from fastapi import Response

from ai_evidence import CENTERS, Area, Intent, citation, daily_route, result


def history_plan(turn, first, last, parse_scope):
    q = turn.question
    prior = turn.previous
    follow = prior is not None and prior.operation == "activity_history"
    temporal = r"历史|最近|近期|过去|这一周|这周|上周|上个?星期|这段时间|一向|平时|经常|长期|历来|稳定|活跃|活不活跃|常来|[春夏秋冬本]季|季节|季度|今年|去年|全年"
    suitability = r"好.{0,5}(?:捕鱼区|渔区|渔场|作业区)|适合.{0,6}(?:捕鱼|捕捞|作业)|值不值得.{0,4}捕"
    if re.search(r"海温|水温|锋面|锋线|同格|单格|推荐|首选|预测|数据来源|怎么算|水质|风浪|海流|格\s*\d+", q):
        return None
    if not follow and not re.search(r"捕鱼|渔场|捕捞|努力量|作业|渔船|渔区|打鱼|海域|这里|这儿|这片|圈|这边|活跃|(?:近|最近|近期)(?:怎么样|如何)", q):
        return None
    if not (re.search(temporal + "|" + suitability, q) or
            follow and re.search(r"哪天|最高|合计|总共|多少|明细|对比|相比|主圈|对照圈|上月|本月", q)):
        return None
    if not prior or not prior.start:
        return None
    if re.search(r"附近|周边|别处|其他海域", q) and re.search(r"相比|对比|比较|比起来", q) and not any(n in q for n in CENTERS):
        return Intent(operation="clarify", clarification="想和哪片海域比？给我一个圈心或海域名称，我会用相同半径和同一段记录来比较。")
    scope = parse_scope(turn.model_copy(update={"question": q + " 圈内作业量"}), first, last)
    if scope.operation == "clarify" and not scope.areas and scope.clarification.startswith(("这个坐标", "请在问题中给出")):
        return scope
    areas = scope.areas or prior.areas
    if not areas:
        return None
    named = [n for n in CENTERS if n in q]
    if re.search(r"两[个片]?(?:正式|预设)?圈|两片海域", q):
        named = list(CENTERS)
    if named:
        radius = re.search(r"(\d+)\s*(?:km|公里|千米)", q, re.I)
        radius = int(radius[1]) if radius else areas[0].radius
        areas = [Area(lon=CENTERS[n][0], lat=CENTERS[n][1], radius=radius) for n in named]
    compare = re.search(r"相比|对比|比较|哪个|哪边|哪片|比起来", q)
    if len(named) == 1 and compare and prior.areas:
        areas = [prior.areas[0], *[a for a in areas if (a.lon, a.lat) != (prior.areas[0].lon, prior.areas[0].lat)]]
        if len(areas) == 1:
            return Intent(operation="clarify", clarification="当前就在这个圈内。你想和哪片海域比较？")
    if len(areas) > 1 and not compare and not named and re.search(r"这里|这儿|当前位置", q):
        areas = areas[:1]
    if len(areas) > 1:
        areas = [a.model_copy(update={"radius": areas[-1].radius}) for a in areas]
    end = prior.end or prior.start
    start = max(first, end - timedelta(days=29))
    explicit = re.search(r"\d{1,2}(?:月|[-/])\d{1,2}|(?:\d+|[一二三四五六七八九十]+)月", q)
    if explicit and scope.start and scope.end:
        start, end = scope.start, min(scope.end, end)
    elif re.search(r"今年|全年|本年|年初|去年|\d{4}年", q):
        year = re.search(r"(\d{4})年", q)
        year = int(year[1]) if year else end.year - int("去年" in q)
        start, end = date(year, 1, 1), min(end, date(year, 12, 31))
    elif re.search(r"季度|本季|春季|夏季|秋季|冬季", q):
        quarter = re.search(r"第?([一二三四1-4])季度", q)
        month = (end.month-1)//3*3+1
        if quarter:
            index = quarter[1]
            month = 1+3*(int(index)-1 if index.isdigit() else "一二三四".index(index))
        for season, beginning in (("春季",3),("夏季",6),("秋季",9),("冬季",12)):
            if season in q:
                month = beginning
        year = end.year - int("冬季" in q and end.month <= 2)
        start = date(year, month, 1)
        stop = date(year + (month+2)//12, (month+2)%12+1, 1)
        end = min(end, stop-timedelta(days=1))
    elif "上月" in q or "上个月" in q:
        end = end.replace(day=1)-timedelta(days=1)
        start = end.replace(day=1)
    elif "本月" in q or "这个月" in q:
        start = end.replace(day=1)
    elif re.search(r"上周|上星期|上个星期", q):
        end -= timedelta(days=end.weekday()+1)
        start = end-timedelta(days=6)
    elif re.search(r"最近|近期|一周|这周|七天|七日|过去|近\d", q):
        count = re.search(r"(\d+)\s*[天日]", q)
        length = int(count[1]) if count else 30 if re.search(r"一个月|一月|三十天", q) else 7
        if not 1 <= length <= 366:
            return Intent(operation="clarify", clarification="请选择公开年历中的一段日期。")
        start = max(first, end-timedelta(days=length-1))
    elif follow and not re.search(r"历史|一向|平时|长期", q):
        start = prior.start
    return Intent(operation="activity_history", start=start, end=end, areas=areas)


def activity_result(reader, plan, question):
    days = [plan.start + timedelta(days=n) for n in range((plan.end-plan.start).days+1)]
    series, links, labels = [], [], []
    rows = [[str(d)] for d in days]
    for area in plan.areas:
        label = next((n for n, xy in CENTERS.items() if xy == (area.lon, area.lat)), "所选海域")
        labels.append(label)
        values = {}
        for day, row in zip(days, rows):
            evidence = reader["replay"](day, Response(), area.lon, area.lat, area.radius)["evidence"]
            actual = evidence["reported_hours"]
            if actual is not None:
                values[day] = Decimal(str(actual))
            display = "无实测记录" if actual is None else f"{actual:,.2f}"
            estimate = evidence.get("estimated_hours")
            if estimate is not None:
                display += f"（另有估算 {estimate:,.2f}）"
            row.append(display)
        series.append(values)
        for d in dict.fromkeys([days[0], days[-1]]):
            links.append(citation(f"{label} · {d} 作业记录", daily_route(d, area, "effort")))
    common = sorted(set.intersection(*(set(v) for v in series)))
    comparable = [sum((v[d] for d in common), Decimal(0)) for v in series]
    scope = "、".join(a.label() for a in plan.areas)
    details = [f"{days[0]} 至 {days[-1]}，{scope}。来源为 Global Fishing Watch 的 AIS 表观捕捞努力量。"]
    for label, values in zip(labels, series):
        details.append(f"{label}有实测 {len(values)} 天，记录作业 {sum(v > 0 for v in values.values())} 天。")
    if len(series) == 2:
        details.append(f"两圈共同可比 {len(common)} 天。")
    amount = re.search(r"多少(?:船.{0,1})?小时|多少(?:船.{0,1}小时|努力量|作业量)|合计|总共|总量|具体(?:数值|小时)|报数", question)
    count_days = re.search(r"(?:多少|几)天", question) and re.search(r"作业|有船|渔船|捕捞|活动|有记录|有实测", question)
    mean = re.search(r"日均|平均.{0,4}(?:多少|小时|作业量|努力量)|平均每(?:天|日)", question)
    peak = re.search(r"哪(?:一)?天|哪(?:个)?日子|峰值|最高.{0,4}日期", question)
    table = bool(re.search(r"逐日|每天.{0,5}(?:多少|数值)|明细|列表|列出.{0,3}(?:每天|每日)|表格", question))
    if not common:
        summary = ("这两片海域缺少同一天的实测记录，暂时无法比较。" if len(series)==2 else
                   "这段时间缺少实测记录，还看不出渔船是否常来。")
    elif count_days:
        parts = []
        for label, values in zip(labels, series):
            prefix = label if len(series)>1 else ""
            if re.search(r"有记录|有实测", question):
                parts.append(f"{prefix}有实测记录的共有 {len(common)} 天。")
            else:
                parts.append(f"{prefix}有 {sum(values[d] > 0 for d in common)} 天记录到了捕捞作业。")
        summary = "\n".join(parts)
    elif peak or amount or mean:
        parts = []
        for label, values, total in zip(labels, series, comparable):
            prefix = label if len(series)>1 else ""
            if peak:
                high = max(values[d] for d in common)
                dates = "、".join(str(d) for d in common if values[d] == high)
                parts.append(f"{prefix}作业量最高的是 {dates}" + (f"，记录了 {high:,.2f} 船·小时" if amount else "") + "。")
            elif mean:
                parts.append(f"{prefix}有实测的日子平均每天记录到 {total/len(common):,.2f} 船·小时。")
            else:
                parts.append(f"{prefix}有实测的日子合计 {total:,.2f} 船·小时。")
        summary = "\n".join(parts)
    elif len(series)==2:
        if comparable[0] == comparable[1]:
            summary = "在都有记录的日子里，两片海域记录到的作业量相同。"
        else:
            leader = labels[int(comparable[1] > comparable[0])]
            summary = f"在都有记录的日子里，{leader}累计的捕捞作业时间更长。"
        if len(common) < len(days)/2:
            summary += "能直接比较的日子偏少。"
    elif re.search(r"趋势|变多|变少|更频繁|变化|忙起来|增加|减少", question):
        middle = days[len(days)//2]
        halves = [[v for d, v in series[0].items() if (d < middle) == early] for early in (True, False)]
        if min(map(len, halves)) < 2 or len(common) < len(days)*0.75:
            summary = "这段时间可比较的记录偏少，作业量的变化还看不清。"
        else:
            before, after = [sum(part)/len(part) for part in halves]
            change = "更长" if after > before else "更短" if after < before else "相同"
            summary = f"把这段时间分成前后两段看，后半段平均每天记录到的作业时间{change}。"
    else:
        positive = sum(v > 0 for v in series[0].values())
        if positive and len(days) >= 7 and positive >= len(days)*0.75:
            summary = "这段时间，渔船经常在这里作业。"
            if re.search(r"好|适合|渔场|值不值得", question):
                summary += "如果想找渔船常去的地方，这里值得留意。"
        elif positive:
            summary = "这里有过渔船作业，但现有记录还看不出它们是否经常来。"
        else:
            summary = "有实测的日子里，没有记录到捕捞作业。"
    if re.search(r"渔获|鱼获|产量|收成|能捕多少鱼", question):
        summary += "作业记录能说明渔船来过，判断收获还需要渔获记录。"
    if table:
        summary += "逐日记录见下表。"
    item = result("".join(details), links, columns=["日期", *[s+"实测（船·小时）" for s in labels]], rows=rows)
    item.update(summary=summary, show_table=table, focused=True)
    return item
