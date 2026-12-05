# 지원각 MCP 서버 (Streamable HTTP, 포트 8000, 경로 /mcp)
# 빌더의 에이전트 카드가 부르는 도구. 페이지 읽기는 빌더 URL 도구, 항목 뽑기는 빌더 모델이 하고, 원문 보관·근거 확인·판정은 여기 코드가 한다.
# 외부 네트워크 요청을 하지 않는다.
import json, re, uuid
from datetime import date, datetime, timedelta, timezone
from typing import Annotated
from pydantic import BaseModel, Field
from mcp.server.fastmcp import FastMCP
import rules as J

mcp = FastMCP("jiwongak", host="0.0.0.0", port=8000, stateless_http=True, json_response=True)
TEXTS = {}  # shortcut: 컨테이너 메모리에 원문 보관(재시작하면 사라짐), 자원 수 1개일 때만 맞음. 여러 개로 늘리면 외부 저장소로


def keep(text):
    nid = uuid.uuid4().hex[:12]
    TEXTS[nid] = text
    if len(TEXTS) > 500:
        TEXTS.pop(next(iter(TEXTS)))
    return {"notice_id": nid, "chars": len(text)}


@mcp.tool()
def save_notice_text(text: Annotated[str, Field(description="공고 원문 전체. URL 도구로 읽은 페이지 본문이나 사용자가 붙여 넣은 본문을 고치지 말고 그대로. 한 공고의 여러 페이지는 이어 붙여 한 번에")]) -> dict:
    """공고 원문을 보관하고 notice_id를 돌려준다. 근거 문장 확인은 이 원문을 기준으로 한다.
    이 서버는 외부로 요청을 보내지 않는다(페이지 읽기는 빌더의 URL 도구가 한다)."""
    return keep(text)


Q = Annotated[str, Field(description="원문에서 그대로 복사한 한 문장(또는 표의 한 줄). 고쳐 쓰지 말 것")]


class Deadline(BaseModel):
    date: Annotated[str, Field(description="새로 지원하는 사람의 마감(신청 마감) YYYY-MM-DD. 신청 뒤 따로 있는 제출 마감은 events로. 조기 마감 공지가 있으면 그 날짜. 없으면 \"\"")]
    time: Annotated[str, Field(description="HH:MM, 없으면 \"\"")]
    quote: Q


class FirstCome(BaseModel):
    value: bool
    quote: Q


class Condition(BaseModel):
    kind: Annotated[str, Field(description="age_min/age_max: 만 나이 숫자 | status: 허용 신분 쉼표로(재학,휴학,졸업,제한없음) | year_min: 최소 학년 | grad_by: 'YYYY-MM까지 졸업(예정)'이면 YYYY-MM | degree: 이미 가져야 할 학위 | team_max: 팀 최대 인원 | region: 지역 제한 | other: 그 밖(value는 \"\")",
                                json_schema_extra={"enum": J.KINDS})]
    value: str
    text: Annotated[str, Field(description="조건을 짧게 한국어로")]
    quote: Q


class Item(BaseModel):
    item: str
    quote: Q


class Event(BaseModel):
    name: str
    date: Annotated[str, Field(description="YYYY-MM-DD")]
    time: Annotated[str, Field(description="HH:MM 또는 \"\"")]
    must_attend: Annotated[bool, Field(description="반드시 참석이라고 적혔으면 true")]
    quote: Q


class Period(BaseModel):
    start: str
    end: str
    quote: Q


class Watch(BaseModel):
    text: Annotated[str, Field(description="지원자가 놓치기 쉬운 제한·주의(신청만으로 접수 미완료, 중복 출품 금지 등)")]
    quote: Q


class Conflict(BaseModel):
    item: str
    quotes: Annotated[list[str], Field(description="같은 사실이 동시에 참일 수 없게 적힌 서로 다른 두 문장(원문 그대로)")]


class Extraction(BaseModel):
    notice_id: Annotated[str, Field(description="save_notice_text가 준 notice_id")]
    title: str
    organizer: str
    original_url: Annotated[str, Field(description="모음·요약 글이면 주최 측 원문 주소, 원문 자체면 \"\"")]
    deadline: Deadline
    first_come: FirstCome
    conditions: list[Condition]
    submissions: list[Item]
    events: list[Event]
    period: Period
    watch: list[Watch]
    conflicts: list[Conflict]


class Profile(BaseModel):
    age: int | None = Field(None, description="만 나이")
    status: str | None = Field(None, description="재학/휴학/졸업")
    year: int | None = Field(None, description="학년")
    grad: str | None = Field(None, description="졸업(예정) YYYY-MM")
    region: str | None = None
    team: int | None = Field(None, description="팀 인원(개인이면 1)")


@mcp.tool()
def judge_notices(
        notices: Annotated[list[Extraction], Field(description="공고마다 원문에서 뽑은 항목. 판단하지 말고 원문에 적힌 것만, 근거 문장은 원문 그대로")],
        profile: Annotated[Profile, Field(description="사용자의 조건 카드. 모르는 칸은 비운다(추측 금지)")],
        today: Annotated[str, Field(description="기준일 YYYY-MM-DD. 사용자가 말하지 않으면 \"\"(서버가 한국 시간 오늘로 채움)")] = "") -> dict:
    """뽑은 항목을 보관된 원문과 맞춰 본 뒤 규칙으로 판정한다(같은 입력이면 같은 판정).
    근거 문장이 원문에 없으면 그 항목은 '확인 필요'로 내린다. report(마크다운)를 그대로 사용자에게 보여 준다."""
    day = date.fromisoformat(today) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", today) else datetime.now(timezone(timedelta(hours=9))).date()
    prof = {k: v for k, v in profile.model_dump().items() if v not in (None, "")}
    results, missing = [], []
    for n in notices:
        x = n.model_dump()
        text = TEXTS.get(x.pop("notice_id"))
        if text is None:
            missing.append(x["title"])
            continue
        results.append(J.judge(x, text, prof, day))
    rep = J.report(results, day)
    if missing:
        rep += "\n\n⚠ 원문을 찾지 못해 판정하지 않은 공고: " + ", ".join(missing) + " (save_notice_text부터 다시)"
    return {"report": rep, "ics": J.ics(results) if results else "", "today": str(day)}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
