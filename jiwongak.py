#!/usr/bin/env python3
# 지원각: 공고(링크·글) → "나 지원 돼? 언제까지 뭘 내?"
# LLM은 원문에서 항목+근거 문장을 뽑기만 하고, 근거 확인·날짜·자격 판정은 아래 코드가 한다(같은 입력 → 같은 판정).
#   python jiwongak.py [--date YYYY-MM-DD] [--profile p.json] [--ics out.ics] <URL|파일.txt> [+ 같은 공고의 다른 페이지] ...
#   python jiwongak.py --self-test        (API 없이 판정 로직만 시험)
# 키는 환경변수 ANTHROPIC_API_KEY, 없으면 macOS 키체인 anthropic-api-key. 빌더 배포 때 이 파일의 함수들을 도구로 연결한다.
import html, json, os, re, subprocess, sys, urllib.parse, urllib.request
from datetime import date, datetime, timedelta

MODEL = "claude-opus-5-5"
KINDS = ["age_min", "age_max", "status", "year_min", "grad_by", "degree", "team_max", "region", "other"]
Q = {"type": "string"}  # 근거 문장: 원문 그대로


def obj(**props):
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


def arr(item):
    return {"type": "array", "items": item}


SCHEMA = obj(
    title={"type": "string"}, organizer={"type": "string"},
    original_url={"type": "string"},  # 이 글이 요약·모음 글이고 주최 측 원문 링크가 따로 있으면 그 주소, 아니면 ""
    deadline=obj(date={"type": "string"}, time={"type": "string"}, quote=Q),
    first_come=obj(value={"type": "boolean"}, quote=Q),
    conditions=arr(obj(kind={"type": "string", "enum": KINDS}, value={"type": "string"}, text={"type": "string"}, quote=Q)),
    submissions=arr(obj(item={"type": "string"}, quote=Q)),
    events=arr(obj(name={"type": "string"}, date={"type": "string"}, time={"type": "string"},
                   must_attend={"type": "boolean"}, quote=Q)),
    period=obj(start={"type": "string"}, end={"type": "string"}, quote=Q),
    watch=arr(obj(text={"type": "string"}, quote=Q)),
    conflicts=arr(obj(item={"type": "string"}, quotes=arr(Q))),
)

PROMPT = """아래는 공고 원문이다. 정해진 틀로 항목을 뽑아라. 판단은 하지 말고 원문에 적힌 것만 옮겨라.
- 모든 quote는 원문에서 그대로 복사한 한 문장(또는 표의 한 줄). 고쳐 쓰지 말 것. 원문에 없으면 그 항목을 넣지 말 것.
- 날짜는 YYYY-MM-DD, 시각은 HH:MM(없으면 ""). 연도가 생략되면 공고의 다른 날짜로 추론.
- deadline: 새로 지원하는 사람의 마감(신청 마감). 신청한 뒤 따로 내는 제출 마감은 events에 넣는다. 조기 마감 공지가 있으면 그 날짜. 없으면 date "".
- conditions(지원 자격), kind와 value:
  age_min/age_max: 만 나이 숫자 | status: 허용 신분을 쉼표로(재학,휴학,졸업,제한없음) | year_min: 최소 학년 숫자
  grad_by: "YYYY-MM까지 졸업(예정)"이면 YYYY-MM | degree: 학위를 이미 가져야 하면 "학사" 등 | team_max: 팀 최대 인원 숫자
  region: 거주·소속 지역 제한 | other: 위로 못 담는 조건(value는 "")
  "학사 졸업자 또는 YYYY-MM 이전 졸업 예정자"는 grad_by 하나로 담는다. text는 조건을 짧게 한국어로.
- events: 발표·면접·시험·시상식·오리엔테이션 등 날짜가 있는 일. 반드시 참석해야 한다고 적혔으면 must_attend true.
- period: 활동·근무·실습 기간(없으면 모두 "").
- watch: 지원자가 놓치기 쉬운 제한·주의(예: 신청만으로 접수 미완료, 중복 출품 금지, 병행 불가).
- conflicts: 같은 사실(날짜·나이·인원·기준일 등)이 원문의 두 곳에서 동시에 참일 수 없게 적힌 경우만(예: 나이 기준일이 두 곳에서 다름). 허용 규칙과 예외 규칙처럼 함께 성립하는 것은 넣지 말 것. quotes에 서로 다른 두 문장.
- original_url: 이 글이 모음·요약 글이고 아래 링크 중 주최 측 원문(공식 공고) 주소가 있으면 그 주소. 이 글 자체가 원문이면 "".

[링크]
{links}

[원문]
{text}"""


# ---------- 도구 1: 원문 가져오기 ----------
def fetch(src):
    """URL 또는 파일 → (본문 글, [(링크 글, 주소)])"""
    if not src.startswith("http"):
        return open(src, encoding="utf-8").read(), []
    req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0 (jiwongak)"})
    raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    links = [(re.sub(r"<[^>]+>|\s+", " ", t).strip(), urllib.parse.urljoin(src, h))
             for h, t in re.findall(r'(?is)<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', raw)]
    t = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", raw)
    t = re.sub(r"<(br|/p|/div|/li|/tr|/h\d)[^>]*>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", t)).strip()
    return t, [(a, h) for a, h in links if a and h.startswith("http")][:80]


# ---------- 도구 2: 항목 뽑기 (LLM) ----------
def key():
    return os.environ.get("ANTHROPIC_API_KEY") or subprocess.run(
        ["security", "find-generic-password", "-s", "anthropic-api-key", "-w"],
        capture_output=True, text=True, check=True).stdout.strip()


def extract(text, links):
    import anthropic
    r = anthropic.Anthropic(api_key=key()).messages.create(
        model=MODEL, max_tokens=16000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": PROMPT.format(
            links="\n".join(f"{a} → {h}" for a, h in links) or "(없음)", text=text[:60000])}])
    if r.stop_reason != "end_turn":
        raise RuntimeError(f"항목 뽑기 실패: stop_reason={r.stop_reason}")
    return json.loads(next(b.text for b in r.content if b.type == "text"))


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
    closed = re.findall(r"[^.\n]*(?:신청|접수|모집)[^.\n]*마감(?:되었|됐)[^.\n]*[.]?", text)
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
                f"- 마감: {d['date']} {d['time']} ({d['state']}){' · 선착순, 일찍 끝날 수 있음' if r['first_come'] else ''}"]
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
    return "\r\n".join(lines + ["END:VCALENDAR"]) + "\r\n"


# ---------- 에이전트: 원문 찾기 → 뽑기 → 판정 ----------
def check(srcs, profile, today):
    """srcs: 같은 공고의 페이지들(소개·규칙 탭 등). 여러 페이지면 합쳐서 한 공고로 본다 → 페이지끼리 다른 말도 잡는다."""
    pages = [fetch(s) for s in srcs]
    text = "\n\n".join(f"[페이지 {i + 1}: {s}]\n{t}" for i, (s, (t, _)) in enumerate(zip(srcs, pages)))
    links = [l for _, ls in pages for l in ls]
    x = extract(text, links)
    orig, src = x["original_url"], srcs[0]
    if len(srcs) == 1 and src.startswith("http") and orig.startswith("http") and orig != src:  # 모음 글이면 원문으로 한 번 따라간다
        try:
            text, links = fetch(orig)
            x = extract(text, links)
            src = orig
        except OSError:
            pass  # 원문을 못 읽으면 모음 글 기준으로 판정
    r = judge(x, text, profile, today)
    r["title"] += f" ({src})" if src.startswith("http") else ""
    return r


def main(argv):
    today, profile, out_ics, srcs = date.today(), {}, None, []
    it = iter(argv)
    for a in it:
        if a == "--date":
            today = date.fromisoformat(next(it))
        elif a == "--profile":
            profile = json.load(open(next(it), encoding="utf-8"))
        elif a == "--ics":
            out_ics = next(it)
        elif a == "+" and srcs:  # A + B: 같은 공고의 여러 페이지
            srcs[-1].append(next(it))
        else:
            srcs.append([a])
    results = []
    for s in srcs:
        try:
            results.append(check(s, profile, today))
        except OSError as e:
            print(f"## {' + '.join(s)}\n- 읽지 못했어요({e}). 공고 본문을 붙여 넣어 주세요. 읽지 못한 내용은 판정하지 않아요.\n")
    print(report(results, today))
    if out_ics:
        open(out_ics, "w", encoding="utf-8").write(ics(results))


def self_test():
    text = "지원 자격: 만 19세 이상\n2027년 8월 이전 졸업 예정자\n마감 12/11 (금) 15:00\n시상식 필수 참석\n(접수 시작일 기준)\n(참가 신청일 기준)"
    q = lambda s: s
    x = {"title": "T", "organizer": "O", "original_url": "",
         "deadline": {"date": "2026-12-11", "time": "15:00", "quote": q("마감 12/11 (금) 15:00")},
         "first_come": {"value": True, "quote": "없는 문장"},
         "conditions": [{"kind": "age_min", "value": "19", "text": "만 19세 이상", "quote": "만 19세 이상"},
                        {"kind": "grad_by", "value": "2027-08", "text": "2027-08 이전 졸업", "quote": "2027년 8월 이전 졸업 예정자"}],
         "submissions": [{"item": "기획서", "quote": "지어낸 문장"}],
         "events": [{"name": "시상식", "date": "2026-12-23", "time": "14:00", "must_attend": True, "quote": "시상식 필수 참석"}],
         "period": {"start": "", "end": "", "quote": ""}, "watch": [],
         "conflicts": [{"item": "나이 기준일", "quotes": ["(접수 시작일 기준)", "(참가 신청일 기준)"]}]}
    p3 = {"age": 22, "status": "재학", "year": 3, "grad": "2028-02", "region": "서울", "team": 1}
    r = judge(x, text, p3, date(2026, 12, 1))
    assert r["verdict"] == "지원 불가" and r["rows"][1]["state"] == NO, r  # 3학년은 졸업 기한 불충족
    assert r["deadline"]["state"] == "D-10" and not r["first_come"] and r["submissions"] == []  # 지어낸 근거는 버림
    assert len(r["conflicts"]) == 1
    p4 = {**p3, "grad": "2027-02"}
    assert judge(x, text, p4, date(2026, 12, 1))["verdict"] == "지원 가능(확인 필요 있음)"  # 충돌이 있어 확인 필요
    assert judge(x, text, p4, date(2026, 12, 16))["verdict"] == "마감 지남"
    assert judge(x, text, p4, date(2026, 12, 11))["deadline"]["state"] == "오늘 마감"
    x2 = {**x, "conditions": [{**x["conditions"][0], "quote": "만 20세 이상"}], "conflicts": []}
    assert judge(x2, text, p4, date(2026, 12, 1))["rows"][0]["state"] == CHECK  # 원문에 없는 근거 → 확인 필요
    assert judge_one({"kind": "age_min", "value": "19", "text": "", "quote": ""}, {})[0] == CHECK  # 카드에 나이 없음
    assert judge_one({"kind": "status", "value": "재학,휴학", "text": "", "quote": ""}, p3)[0] == OK
    a = {"title": "A", "verdict": "지원 가능", "period": {"start": "2027-01-11", "end": "2027-02-05"}}
    b = {"title": "B", "verdict": "지원 가능", "period": {"start": "2027-01-18", "end": "2027-02-12"}}
    c = {"title": "C", "verdict": "지원 가능", "period": {"start": "2027-02-06", "end": "2027-02-20"}}
    assert overlaps([a, b, c]) == [("A", "B"), ("B", "C")]
    cal = ics([judge(x, text, p4, date(2026, 12, 1))])
    assert "DTSTART;TZID=Asia/Seoul:20261211T150000" in cal and cal.count("BEGIN:VEVENT") == 2
    empty = {**x, "deadline": {"date": "", "time": "", "quote": ""}, "conditions": [], "conflicts": []}
    assert judge(empty, "로그인", p3, date(2026, 12, 1))["verdict"] == "읽지 못함"
    assert judge(x, text + "\n참가 신청이 마감되었습니다.", p4, date(2026, 12, 1))["verdict"] == "신청 마감됨(원문 공지)"
    print("self-test ok")


if __name__ == "__main__":
    self_test() if sys.argv[1:] == ["--self-test"] else main(sys.argv[1:])
