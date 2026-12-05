# 지원각 규칙 코드: 근거 확인·판정·결과표·.ics. 네트워크를 쓰지 않는다(MCP 서버 이미지에는 이 파일과 server.py만 들어간다).
import re
from datetime import date, datetime, timedelta

KINDS = ["age_min", "age_max", "status", "year_min", "grad_by", "degree", "team_max", "region", "other"]


# ---------- 도구 3: 근거 확인 ----------
def squash(s):
    return re.sub(r"\s+", "", s)


def found(quote, text):
    """근거 문장이 원문에 실제로 있는가(띄어쓰기 차이는 무시)"""
    return bool(quote.strip()) and squash(quote) in squash(text)


# ---------- 도구 4: 판정 (규칙) ----------
OK, NO, CHECK = "충족", "불충족", "확인 필요"


def judge_one(c, p):
    k, v = c["kind"], c["value"].strip()
    need = {"age_min": "age", "age_max": "age", "status": "status", "year_min": "year", "grad_by": "grad",
            "degree": "status", "team_max": "team", "region": "region"}.get(k)
    if k == "other" or not v:
        return CHECK, "직접 확인할 조건"
    if p.get(need) in (None, ""):
        return CHECK, f"내 조건 카드에 '{need}'가 없음"
    try:
        if k == "age_min":
            return (OK if p["age"] >= int(v) else NO), f"만 {v}세 이상"
        if k == "age_max":
            return (OK if p["age"] <= int(v) else NO), f"만 {v}세 이하"
        if k == "year_min":
            return (OK if p["year"] >= int(v) else NO), f"{v}학년 이상"
        if k == "team_max":
            return (OK if p["team"] <= int(v) else NO), f"최대 {v}명"
    except ValueError:
        return CHECK, f"값을 숫자로 읽지 못함: {v}"
    if k == "status":
        allow = [s.strip() for s in v.split(",")]
        return (OK if "제한없음" in allow or p["status"] in allow else NO), f"허용 신분: {v}"
    if k == "grad_by":
        if not re.fullmatch(r"\d{4}-\d{2}", v):
            return CHECK, f"졸업 기한을 읽지 못함: {v}"
        return (OK if p["grad"] <= v else NO), f"{v}까지 졸업(예정), 나는 {p['grad']}"
    if k == "degree":
        return (OK if p["status"] == "졸업" else NO), f"{v} 학위 필요"
    if k == "region":
        return (OK if v in p["region"] or p["region"] in v else NO), f"지역: {v}"
    return CHECK, "알 수 없는 조건"


def closed_notices(text):
    """원문의 '이미 마감됐다' 공지 문장들. 줄바꿈 없는 페이지 글도 있어 '마감되었' 앞 60자에서 문장 경계로 자른다."""
    out = []
    for m in re.finditer(r"마감(?:되었|됐)[^.\n]{0,6}[.]?", text):
        head = re.split(r"[.\n\]]|- ", text[max(0, m.start() - 60):m.start()])[-1]
        if re.search("신청|접수|모집", head):
            out.append((head + m.group()).strip())
    return out


def judge(x, text, profile, today):
    """뽑은 항목 → 판정 결과(dict). 근거 문장이 원문에 없으면 그 항목은 '확인 필요'로 내린다."""
    rows = []
    for c in x["conditions"]:
        st, why = judge_one(c, profile) if found(c["quote"], text) else (CHECK, "근거 문장이 원문에서 확인되지 않음")
        rows.append({"cond": c["text"], "state": st, "why": why, "quote": c["quote"]})
    d = x["deadline"]
    dl = {"date": d["date"], "time": d["time"], "quote": d["quote"], "ok": found(d["quote"], text)}
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d["date"]) or not dl["ok"]:
        dl["state"] = "마감 확인 필요"
    else:
        end = datetime.fromisoformat(d["date"] + "T" + (d["time"] or "23:59"))
        left = (date.fromisoformat(d["date"]) - today).days
        now = datetime.combine(today, datetime.min.time())
        dl["state"] = "마감 지남" if end < now else (f"D-{left}" if left else "오늘 마감")
        if not d["time"]:
            dl["state"] += " · 마감 시각 미표기"
    conflicts = [c for c in x["conflicts"] if len(c["quotes"]) >= 2 and all(found(q, text) for q in c["quotes"])]
    # 원문이 '이미 마감됐다'고 공지하면 날짜보다 그 문장이 우선(선착순 조기 마감 등)
    closed = closed_notices(text)
    if not d["date"] and not rows:  # 로그인 화면·빈 페이지 등: 공고 내용이 없음
        verdict = "읽지 못함"
    elif closed:
        verdict = "신청 마감됨(원문 공지)"
    elif dl["state"].startswith("마감 지남"):
        verdict = "마감 지남"
    elif any(r["state"] == NO for r in rows):
        verdict = "지원 불가"
    elif any(r["state"] == CHECK for r in rows) or conflicts or dl["state"].startswith("마감 확인"):
        verdict = "지원 가능(확인 필요 있음)"
    else:
        verdict = "지원 가능"
    keep = lambda items: [i for i in items if found(i["quote"], text)]
    return {"title": x["title"], "organizer": x["organizer"], "verdict": verdict, "deadline": dl,
            "first_come": x["first_come"]["value"] and found(x["first_come"]["quote"], text),
            "rows": rows, "submissions": keep(x["submissions"]), "events": keep(x["events"]),
            "period": x["period"] if found(x["period"]["quote"], text) else {"start": "", "end": "", "quote": ""},
            "watch": keep(x["watch"]), "conflicts": conflicts, "closed": [c.strip() for c in closed[:2]]}


def overlaps(results):
    """지원 가능한 공고끼리 활동 기간이 겹치는 쌍"""
    ok = [r for r in results if r["verdict"].startswith("지원 가능") and r["period"]["start"] and r["period"]["end"]]
    return [(a["title"], b["title"]) for i, a in enumerate(ok) for b in ok[i + 1:]
            if a["period"]["start"] <= b["period"]["end"] and b["period"]["start"] <= a["period"]["end"]]


# ---------- 도구 5: 결과 ----------
def report(results, today):
    order = sorted(results, key=lambda r: (not r["verdict"].startswith("지원 가능"), r["deadline"]["date"] or "9999"))
    out = [f"# 지원각 결과 (기준일 {today})"]
    for r in order:
        d = r["deadline"]
        out += ["", f"## {r['title']} — **{r['verdict']}**",
                ("- 마감: " + (f"{d['date']} {d['time']} ({d['state']})" if d["date"] else "날짜가 적혀 있지 않음(상시 모집·채용 시 마감일 수 있음, 원문 확인)")
                 + (" · 선착순·채용 시 마감이라 일찍 끝날 수 있음" if r["first_come"] else ""))]
        if r["verdict"] == "읽지 못함":
            out += ["- 공고 내용을 찾지 못했어요(로그인이 필요한 페이지일 수 있어요). 공고 본문을 붙여 넣어 주세요. 읽지 못한 내용은 판정하지 않아요."]
            continue
        if not r["verdict"].startswith("지원 가능"):
            why = [x for x in r["rows"] if x["state"] == NO]
            out += [f"- 이유: {w['cond']} — \"{w['quote']}\"" for w in why]
            out += [f"- 원문 공지: \"{c}\"" for c in r.get("closed", [])]
            if r.get("closed"):
                out += ["- 이미 신청한 사람의 이후 일정:"] + [f"  - {e['date']} {e['time']} {e['name']}".rstrip() for e in sorted(r["events"], key=lambda e: e["date"] + e["time"])]
            continue
        out += ["", "| 자격 | 판정 | 근거 |", "|---|---|---|"]
        out += [f"| {x['cond']} | {x['state']} ({x['why']}) | \"{x['quote']}\" |" for x in r["rows"]]
        if r["submissions"]:
            out += ["", "**제출 체크리스트**"] + [f"- [ ] {s['item']}" for s in r["submissions"]]
        if r["events"]:
            out += ["", "**일정**"] + [f"- {e['date']} {e['time']} {e['name']}{' (필수 참석)' if e['must_attend'] else ''}"
                                        for e in sorted(r["events"], key=lambda e: e["date"] + e["time"])]
        if r["period"]["start"]:
            out += [f"- 활동 기간: {r['period']['start']} ~ {r['period']['end']}"]
        if r["watch"]:
            out += ["", "**놓치기 쉬운 것**"] + [f"- {w['text']}" for w in r["watch"]]
        if r["conflicts"]:
            out += ["", "**원문 안에서 서로 다름 → 주최 측 확인 필요**"]
            out += [f"- {c['item']}: " + " / ".join(f"\"{q}\"" for q in c["quotes"]) for c in r["conflicts"]]
    for a, b in overlaps(results):
        out += ["", f"⚠ 활동 기간 겹침: {a} ↔ {b} (둘 다 붙으면 하나만)"]
    return "\n".join(out)


def ics(results):
    def ev(name, d, t):
        if t:
            s = datetime.fromisoformat(f"{d}T{t}")
            return [f"DTSTART;TZID=Asia/Seoul:{s:%Y%m%dT%H%M%S}", f"DTEND;TZID=Asia/Seoul:{s + timedelta(hours=1):%Y%m%dT%H%M%S}", f"SUMMARY:{name}"]
        return [f"DTSTART;VALUE=DATE:{d.replace('-', '')}", f"SUMMARY:{name}"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//jiwongak//KO"]
    for i, r in enumerate(results):
        if not r["verdict"].startswith("지원 가능"):
            continue
        items = [(f"{r['title']} 마감", r["deadline"]["date"], r["deadline"]["time"])] if r["deadline"]["date"] else []
        items += [(f"{r['title']} {e['name']}", e["date"], e["time"]) for e in r["events"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e["date"])]
        for j, (n, d, t) in enumerate(items):
            lines += ["BEGIN:VEVENT", f"UID:jiwongak-{i}-{j}@local"] + ev(n, d, t) + ["END:VEVENT"]
    if len(lines) == 3:  # 넣을 일정이 없으면 빈 캘린더 파일을 만들지 않는다
        return ""
    return "\r\n".join(lines + ["END:VCALENDAR"]) + "\r\n"
