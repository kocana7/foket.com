"""네이버 카페에 올릴 글을 만듭니다 (마케팅팀 덜룩이 · 12/3).

Claude 와 봇은 네이버 카페(kocana · rof114)에 직접 올릴 수 없으므로, 봇이 정해진 시각(기본 09:00)에 제목과 본문을
따로 Sean님 텔레그램으로 보내고, Sean님이 복사해 카페 두 곳(kocana · rof114)의 결과 게시판에 붙여 넣습니다.

- 거래일: 전 거래일 신호 결과 글 (손실도 그대로). 화·금은 노후·퇴직 위로 글, 목은 하락장 대응 글을 끝에 덧붙임
- 토요일: 주간 결산 글
- 숫자는 오픈채팅 글과 같은 기록(records.json, 승인된 실적)에서만 가져옴

표기 원칙: 1계약·신호 기준, 손실·장중 최저도 공개, 수익 보장·'누구나 번다'·'안전하다' 금지, 위험 고지 유지.
카페 편집기에 붙이면 표·마크다운이 깨지므로 줄글로만 씁니다.

  python3 cafe.py                 # 오늘 보낼 카페 글을 화면에 출력 (확인용)
  python3 cafe.py 2026-12-05      # 그날 기준으로 출력
"""
import datetime as dt, os

import kakao as k

# 카페 두 곳 (Sean 12/3): 같은 글을 그대로 두 곳에 올리면 네이버가 유사 문서로 보고 노출을 낮출 수 있어
# 제목·도입부를 카페마다 다르게 만들고, 봇 링크의 유입 표시(start=)도 나눠 어느 카페에서 왔는지 셈.
CAFES = {
    "kocana": {"name": "kocana 카페 (회원 1,916)", "url": "https://cafe.naver.com/kocana", "src": "kocana",
               "title": "[오늘의 신호 결과] {md} · {head}{k200}",
               "wtitle": "[주간 신호 결산] {a}~{b} · {n}거래일",
               "intro": ["안녕하세요, 포켓닷컴입니다.",
                         "{md} AI 자동 시스템이 낸 신호의 결과입니다. (신호 기준 1계약)",
                         "좋은 날만 고르지 않고, 손실과 장중 최저까지 매일 똑같이 공개합니다."]},
    "rof114": {"name": "rof114 카페 (회원 380)", "url": "https://cafe.naver.com/rof114", "src": "cafe",
               "title": "[포켓 시그널] {md} 결과 · {head}{k200}",
               "wtitle": "[포켓 주간 결산] {a}~{b} · {n}거래일 종목별 합계",
               "intro": ["{md} 포켓 자동 시스템의 신호 결과를 공유드립니다. (신호 기준 1계약)",
                         "청산 결과와 함께 장중 최저 평가까지 그대로 기록합니다."]},
}
ORDER = ["kocana", "rof114"]     # 회원이 많은 kocana 를 먼저 보냄
TAGS = "해외선물, 코스피200, 시스템트레이딩, 자동매매, 나스닥선물, 선물옵션, 포켓닷컴"
DISCLAIMER = ("※ 신호 기준 1계약 결과이며 실제 계좌 손익과 다를 수 있습니다. 과거 결과가 미래 수익을 보장하지 않으며, "
              "선물·옵션은 원금 이상의 손실이 날 수 있습니다. 투자 판단과 그 결과의 책임은 본인에게 있습니다.")
LINE = "━━━━━━━━━━━━━━━"


def _md(d):
    return f"{d.month}월 {d.day}일({k.WD[d.weekday()]})"


def _bot(cafe):
    return f"https://t.me/foket_center_bot?start={CAFES[cafe]['src']}"


def _tail(cafe):
    return ["",
            "수익 난 날도, 손실 난 날도 매일 그대로 공개합니다.",
            "차트 공부 없이 신호 받은 그대로만 따라 하시면 됩니다.",
            "10거래일 무료 체험으로 게시된 기록을 직접 확인해 보세요.",
            "",
            f"▶ 무료 체험·1:1 상담: {_bot(cafe)}",
            f"▶ 전체 실적 (날짜별): {k.RECORD_LINK}",
            f"▶ 텔레그램 채널: {k.CHANNEL_LINK}",
            f"▶ 카카오 오픈채팅: {k.OPENCHAT_LINK}",
            "",
            DISCLAIMER]


def _column(today, cafe):
    """화·금: 위로 글, 목: 하락장 대응 글 (오픈채팅·SNS 와 같은 글). 없으면 []"""
    t = None
    if today.weekday() in (1, 4):
        t = k.COMFORT[(k.week_no(today) * 2 + (today.weekday() == 4)) % len(k.COMFORT)]
    elif today.weekday() == 3:
        t = k.HEDGE[k.week_no(today) % len(k.HEDGE)]
    if not t:
        return []
    t = t.replace("?start=kakao", "?start=" + CAFES[cafe]["src"])
    return ["", LINE, "오늘의 한마디", LINE, "", t]


def daily_post(day, rows, today=None, cafe="kocana"):
    """(제목, 본문). day: 결과 날짜(YYYY-MM-DD), rows: 그날 기록, today: 글 올리는 날"""
    rows, dsym = k.sort_rows(rows)
    d = dt.date.fromisoformat(day)
    today = today or d
    pnls = [float(r["pnl"]) for r in rows]
    head = k.head_of(pnls).replace(" ✅", "")
    k200 = next((r for r in rows if k.is_k200(r["sym"])), None)
    c = CAFES[cafe]
    title = c["title"].format(md=_md(d), head=head, k200=f" · 코스피200 {k.money(k200['pnl'], 'KRW')}" if k200 else "")
    body = [LINE, f"\"{k.SLOGAN}\"", LINE, "", *[x.format(md=_md(d)) for x in c["intro"]], ""]
    for r in rows:
        tag = "데일리" if k.is_k200(r["sym"]) or r["sym"] == dsym else "셀렉트"
        cur = k.cur_of(r)
        line = f"■ [{tag}] {k.name_of(r)}: 청산 {k.money(r['pnl'], cur)}"
        if r.get("min_pnl") not in (None, "", 0, 0.0):
            line += f" / 장중 최저 {k.money(r['min_pnl'], cur)}"
        body.append(line)
    body.append("")
    worst = min(rows, key=lambda r: float(r["pnl"]))
    if float(worst["pnl"]) < 0:
        body.append(f"· 오늘은 {k.name_of(worst)}에서 손실이 났습니다. 손실 난 날도 감추지 않고 그대로 올립니다.")
    deep = [r for r in rows if float(r["pnl"]) > 0 and float(r.get("min_pnl") or 0) < -abs(float(r["pnl"])) * 0.8]
    if deep:
        r = deep[0]
        body.append(f"· {k.name_of(r)}: 장중 {k.money(r['min_pnl'], k.cur_of(r))}까지 밀렸지만 규칙대로 보유해 "
                    f"{k.money(r['pnl'], k.cur_of(r))}에 마감했습니다.")
    body += ["· 데일리 시그널: 매일 코스피200 선물 + 그날 엄격히 고른 해외선물 1종목",
             "· 셀렉트 시그널: 원하는 해외선물 1종목을 골라 받기",
             "· 진입과 청산은 사전에 정해진 알고리즘의 신호를 따릅니다."]
    body += _column(today, cafe)
    body += _tail(cafe)
    return title, "\n".join(body)


def weekly_post(sat, records, cafe="kocana"):
    """토요일: 막 끝난 주(월~금) 결산. (제목, 본문) 또는 None"""
    fri = sat - dt.timedelta(days=1)
    dates = k.week_dates(fri, records)
    if not dates:
        return None
    rows = k.totals(records, dates)
    a, b = dt.date.fromisoformat(dates[0]), dt.date.fromisoformat(dates[-1])
    title = CAFES[cafe]["wtitle"].format(a=f"{a.month}/{a.day}", b=f"{b.month}/{b.day}", n=len(dates))
    body = [LINE, f"\"{k.SLOGAN}\"", LINE, "",
            f"이번 주({a.month}/{a.day}~{b.month}/{b.day}, {len(dates)}거래일) 포켓 신호 결과를 종목별로 정리했습니다.",
            "(신호 기준 1계약 합계, 수익·손실 일수 포함)", ""]
    for _, name, cur, s, win, loss in rows:
        body.append(f"■ {name}: {k.money(s, cur)} (수익 {win}일 · 손실 {loss}일)")
    body += ["", "날짜별 상세 기록은 아래 전체 실적 페이지에서 확인하실 수 있습니다."]
    body += _tail(cafe)
    return title, "\n".join(body)


def build(today, records, day_rows=None, prev_day=None, cafe="kocana"):
    """그날 카페 글 (제목, 본문) 또는 None. day_rows/prev_day 는 봇이 승인된 실적을 넘길 때 씀."""
    if today.weekday() == 5:
        return weekly_post(today, records, cafe)
    if today.weekday() == 6 or prev_day is None:
        return None
    rows = day_rows if day_rows is not None else records.get(prev_day)
    return daily_post(prev_day, rows, today, cafe) if rows else None


if __name__ == "__main__":
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    recs = k.load_records(os.environ.get("RECORDS_PATH") or os.path.join(here, "..", "public", "records.json"))
    d = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    prev = max((x for x in recs if x < d.isoformat()), default=None)
    for cafe in ORDER:
        p = build(d, recs, prev_day=prev, cafe=cafe)
        print(f"\n########## {CAFES[cafe]['name']} ##########")
        print("(올릴 글 없음)" if not p else f"===== 제목 =====\n{p[0]}\n\n===== 본문 =====\n{p[1]}\n\n===== 태그 =====\n{TAGS}")
