"""네이버 카페에 올릴 글을 만듭니다 (마케팅팀 덜룩이 · 12/3).

Claude 와 봇은 네이버 카페(kocana · rof114)에 직접 올릴 수 없으므로, 봇이 정해진 시각(기본 09:00)에 제목과 본문을
따로 크림슨님 텔레그램으로 보내고, 크림슨님이 복사해 카페 결과 게시판에 붙여 넣습니다.
운영 카페 (크림슨 12/13): kocana "포켓닷컴 공식카페" 하나, 게시판 "포켓 시그널 기록". 게시 확인은 매일 10:00. rof114 는 kocana 로 옮겼다는 안내만 남김.

- 거래일: 전 거래일 신호 결과 글 (손실도 그대로). 화·금은 노후·퇴직 위로 글, 목은 하락장 대응 글을 끝에 덧붙임
- 토요일: 금요일 결과 글 + 주간 결산 글 (따로 두 편, 크림슨 12/19). 그래서 월요일엔 결과 글 없음
- 평일 휴장일: 전날 결과 글 (크림슨 12/25). 결과 글은 늘 거래일 다음 날 아침 (일요일 제외)
- 숫자는 오픈채팅 글과 같은 기록(records.json, 승인된 실적)에서만 가져옴

표기 원칙: 1계약·신호 기준, 손실도 그대로 공개 (장중 최저는 싣지 않음: 텔레그램 결과 글과 같게, 크림슨 11-30), 수익 보장·'누구나 번다'·'안전하다' 금지, 위험 고지 유지.
카페 편집기에 붙이면 표·마크다운이 깨지므로 줄글로만 씁니다.
해시태그 (크림슨 12-11 "나가는 글에는 전부"): 카페 태그 칸 10개 + 본문 맨 끝 한 줄 (marketing/hashtag-rules.md).
결과 카드 이미지(1080×1080): Pillow 와 한글 글꼴이 있으면 만들어 본문 맨 위에 넣을 그림으로 함께 보냄 (없으면 글만).

  python3 cafe.py                 # 오늘 보낼 카페 글을 화면에 출력 (확인용)
  python3 cafe.py 2026-12-05      # 그날 기준으로 출력
"""
import datetime as dt, os

import kakao as k

# 카페 두 곳 (크림슨 12/3): 같은 글을 그대로 두 곳에 올리면 네이버가 유사 문서로 보고 노출을 낮출 수 있어
# 제목·도입부를 카페마다 다르게 만들고, 봇 링크의 유입 표시(start=)도 나눠 어느 카페에서 왔는지 셈.
CAFES = {
    "kocana": {"name": "포켓닷컴 공식카페 (kocana)", "url": "https://cafe.naver.com/kocana", "src": "kocana",
               "title": "[오늘의 신호 결과] {md} · {head}{k200}",
               "wtitle": "[주간 신호 결산] {a}~{b} · {n}거래일",
               "intro": ["안녕하세요, 포켓닷컴입니다.",
                         "{md} AI 자동 시스템이 낸 신호의 결과입니다. (신호 기준 1계약)",
                         "좋은 날만 고르지 않고, 손실 난 날까지 매일 똑같이 공개합니다."]},
    "rof114": {"name": "rof114 카페 (회원 380)", "url": "https://cafe.naver.com/rof114", "src": "cafe",
               "title": "[포켓 시그널] {md} 결과 · {head}{k200}",
               "wtitle": "[포켓 주간 결산] {a}~{b} · {n}거래일 종목별 합계",
               "intro": ["{md} 포켓 자동 시스템의 신호 결과를 공유드립니다. (신호 기준 1계약)",
                         "수익 난 날도 손실 난 날도 빠짐없이 기록합니다."]},
}
ORDER = [c for c in os.environ.get("CAFE_LIST", "kocana").split(",") if c in CAFES]   # 크림슨 12/13: kocana 하나만 운영 (rof114 는 이동 안내만). 다시 둘 다면 CAFE_LIST=kocana,rof114
BOARD = os.environ.get("CAFE_BOARD", "포켓 시그널 기록")   # 결과 글을 올리는 게시판 (크림슨 12/13 만듦)
TAGS = "해외선물, 주식, 주식선물, etf, 자동매매, 시스템트레이딩, 코스피200, 나스닥선물, 재테크, 포켓닷컴"   # 카페 태그 칸 10개
HASHTAGS = " ".join("#" + t.strip() for t in TAGS.split(","))                                      # 본문 맨 끝
DISCLAIMER = ("※ 신호 기준 1계약 결과이며, 과거 결과가 미래 수익을 보장하지 않고, "      # 크림슨 12/13 문구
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
            "▶ 포켓닷컴 홈페이지: https://www.foket.com",
            f"▶ 전체 실적 (날짜별): {k.RECORD_LINK}",
            f"▶ 텔레그램 채널: {k.CHANNEL_LINK}",
            f"▶ 카카오 오픈채팅: {k.OPENCHAT_LINK}",
            "",
            DISCLAIMER,
            "",
            HASHTAGS]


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


def daily_post(day, rows, today=None, cafe="kocana", past=False):
    """(제목, 본문). day: 결과 날짜(YYYY-MM-DD), rows: 그날 기록, today: 글 올리는 날, past: 지난 기록 올리기용 (요일 칼럼 없음)"""
    rows, _ = k.sort_rows(rows)
    d = dt.date.fromisoformat(day)
    today = today or d
    pnls = [float(r["pnl"]) for r in rows]
    head = k.head_of(pnls).replace(" ✅", "")
    k200 = next((r for r in rows if k.is_k200(r["sym"])), None)
    c = CAFES[cafe]
    title = (PAST_TITLE if past else c["title"]).format(md=_md(d), head=head, k200=f" · 코스피200 {k.money(k200['pnl'], 'KRW')}" if k200 else "")
    body = [LINE, f"\"{k.SLOGAN}\"", LINE, "", *[x.format(md=_md(d)) for x in c["intro"]], ""]
    for r in rows:
        cur = k.cur_of(r)
        body.append(f"■ {k.name_of(r)}: {k.money(r['pnl'], cur)}")
    body.append("")
    worst = min(rows, key=lambda r: float(r["pnl"]))
    if float(worst["pnl"]) < 0:
        body.append(f"· {'이날은' if past else '오늘은'} {k.name_of(worst)}에서 손실이 났습니다. 손실 난 날도 감추지 않고 그대로 올립니다.")
    body += ["· 포켓 시그널: 포켓이 고른 3종목의 진입·청산 신호를 회원 모두에게 보냅니다 (한국·해외선물 구분 없음)",
             "· 진입과 청산은 사전에 정해진 알고리즘의 신호를 따릅니다."]
    body += [] if past else _column(today, cafe)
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


# ---------------------------------------------------------------- 지난 기록 올리기 (크림슨 12/13)
# 신호 실적을 처음 공개한 날(실매매 기록 첫날 2026-11-19)부터, 봇이 매일 자동으로 보내기 전까지의 결과 글·주간 결산.
# 12/11 결과도 크림슨이 12/13에 직접 올렸으므로 일별은 12/11까지 (봇의 12/14 자동 글은 건너뜀), 주간은 12/12(토)까지.
PAST_FROM = os.environ.get("CAFE_PAST_FROM", "2026-11-19")
PAST_DAILY_TO = os.environ.get("CAFE_PAST_DAILY_TO", "2026-12-11")
PAST_WEEKLY_TO = os.environ.get("CAFE_PAST_WEEKLY_TO", "2026-12-12")
PAST_TITLE = "[신호 결과] {md} · {head}{k200}"


def past_items(records):
    """[(키, 종류, 날짜)] 날짜순. 종류: daily(그날 결과) / weekly(그 주 토요일 결산). 주간은 그 주 금요일 결과 다음에 둠"""
    recs = {d: v for d, v in records.items() if d >= PAST_FROM}
    out = [(f"d{d}", "daily", d) for d in sorted(recs) if d <= PAST_DAILY_TO]
    sat = dt.date.fromisoformat(PAST_FROM)
    sat += dt.timedelta(days=(5 - sat.weekday()) % 7)
    while sat.isoformat() <= PAST_WEEKLY_TO:
        if k.week_dates(sat - dt.timedelta(days=1), recs):
            out.append((f"w{sat}", "weekly", sat.isoformat()))
        sat += dt.timedelta(days=7)
    return sorted(out, key=lambda x: (x[2], x[1] == "weekly"))


def past_post(item, records, cafe="kocana", card_path=None):
    """지난 기록 한 편: (제목, 본문, 카드 경로 또는 None)"""
    _, kind, day = item
    recs = {d: v for d, v in records.items() if d >= PAST_FROM}
    if kind == "weekly":
        sat = dt.date.fromisoformat(day)
        t, b = weekly_post(sat, recs, cafe)
        return t, b, (weekly_card(sat, recs, card_path) if card_path else None)
    t, b = daily_post(day, recs[day], None, cafe, past=True)
    return t, b, (daily_card(day, recs[day], card_path) if card_path else None)


def build(today, records, day_rows=None, prev_day=None, cafe="kocana", kind="daily"):
    """그날 카페 글 (제목, 본문) 또는 None. day_rows/prev_day 는 봇이 승인된 실적을 넘길 때 씀.
    kind='weekly': 토요일 주간 결산. 토요일 kind='daily' 는 금요일 결과 (크림슨 12/19)"""
    if kind == "weekly":
        return weekly_post(today, records, cafe) if today.weekday() == 5 else None
    if today.weekday() == 6 or today.weekday() == 0 or prev_day is None:   # 일·월: 금요일 결과는 토요일에 보냄
        return None
    rows = day_rows if day_rows is not None else records.get(prev_day)
    return daily_post(prev_day, rows, today, cafe) if rows else None


# ---------------------------------------------------------------- 결과 카드 이미지 (본문 맨 위 · 카페 목록 썸네일)
FONT_DIRS = ["/usr/share/fonts/opentype/noto", "/usr/share/fonts/noto-cjk", "/usr/share/fonts/truetype/noto",
             "/usr/share/fonts/google-noto-cjk", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")]
LAST_CARD_ERROR = ""   # 마지막으로 카드를 못 만든 이유 (봇이 관리자에게 알림)


def _font(size, bold=False):
    from PIL import ImageFont
    name = "NotoSansCJK-Bold.ttc" if bold else "NotoSansCJK-Regular.ttc"
    for d in FONT_DIRS:
        f = os.path.join(d, name)
        if os.path.exists(f):
            return ImageFont.truetype(f, size, index=1)      # 1 = KR
    raise FileNotFoundError(name)


def _short_money(v, cur):
    """카드용: 원은 만원 단위 (+133.2만원), 달러는 그대로"""
    v = float(v)
    if cur != "KRW":
        return k.money(v, cur)
    sign = "+" if v > 0 else ("-" if v < 0 else "")
    m = abs(v) / 10000
    return f"{sign}{m:,.1f}만원".replace(".0만원", "만원")


def card_png(title, sub, items, path):
    """items: [(라벨, 금액문자열, 손익부호)] → 1080×1080 PNG 저장. 실패하면 None (글만 보냄)"""
    try:
        from PIL import Image, ImageDraw
        W = H = 1080
        img = Image.new("RGB", (W, H), (10, 14, 26))
        d = ImageDraw.Draw(img)
        for y in range(0, H, 48):                                   # 홈페이지 같은 옅은 격자
            d.line([(0, y), (W, y)], fill=(14, 24, 40))
        for x in range(0, W, 48):
            d.line([(x, 0), (x, H)], fill=(14, 24, 40))
        glow = Image.new("RGB", (W, H), (0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for i in range(40, 0, -1):                                  # 오른쪽 위 하늘색 빛
            gd.ellipse([W - 260 - i * 14, -320 - i * 14, W + 260 + i * 14, 200 + i * 14], fill=(0, int(3 + 1.6 * (40 - i)), int(5 + 2.1 * (40 - i))))
        img = Image.blend(img, glow, 0.35)
        d = ImageDraw.Draw(img)
        cyan, t1, t2, t3 = (0, 180, 216), (232, 237, 245), (143, 163, 192), (86, 106, 133)
        d.text((72, 70), "FOKET", font=_font(34, True), fill=t1)
        d.text((72 + 128, 78), "·  매일 공개 신호 기록", font=_font(26), fill=t2)
        d.text((72, 150), title, font=_font(68, True), fill=t1)
        d.text((72, 246), sub, font=_font(28), fill=t2)
        n = max(1, len(items))
        top, bottom = 320, 860
        gap = 16
        h = min(140, (bottom - top - gap * (n - 1)) // n)
        for i, (label, amount, sign) in enumerate(items):
            y = top + i * (h + gap)
            d.rounded_rectangle([72, y, W - 72, y + h], radius=22, fill=(19, 28, 49), outline=(30, 45, 74), width=2)
            d.text((110, y + h // 2), label, font=_font(32 if h >= 110 else 28), fill=t2, anchor="lm")
            col = (255, 90, 90) if sign > 0 else ((77, 158, 255) if sign < 0 else t2)
            d.text((W - 110, y + h // 2), amount, font=_font(52 if h >= 110 else 42, True), fill=col, anchor="rm")
        d.line([(72, 892), (W - 72, 892)], fill=(30, 45, 74), width=2)
        d.text((72, 916), f"\"{k.SLOGAN}\"", font=_font(27, True), fill=cyan)
        d.text((72, 968), "신호 기준 1계약 결과 · 과거 결과가 미래 수익을 보장하지 않으며, 선물·옵션은 원금 손실 위험이 큽니다.",
               font=_font(19), fill=t3)
        d.text((72, 998), "foket.com  ·  10거래일 무료 체험 t.me/foket_center_bot", font=_font(22), fill=t2)
        img.save(path, "PNG", optimize=True)
        return path
    except Exception as e:                                          # Pillow·글꼴이 없으면 글만
        global LAST_CARD_ERROR
        LAST_CARD_ERROR = f"{type(e).__name__}: {e}"
        print("cafe card:", e)
        return None


def daily_card(day, rows, path):
    rows, _ = k.sort_rows(rows)
    d = dt.date.fromisoformat(day)
    items = []
    for r in rows:
        p = float(r["pnl"])
        items.append((k.name_of(r), _short_money(p, k.cur_of(r)), (p > 0) - (p < 0)))
    head = k.head_of([float(r["pnl"]) for r in rows]).replace(" ✅", "")
    return card_png(f"{d.month}월 {d.day}일({k.WD[d.weekday()]})", f"AI 자동 시스템 신호 결과 · {head} · 손실일도 공개", items, path)


def weekly_card(sat, records, path):
    dates = k.week_dates(sat - dt.timedelta(days=1), records)
    if not dates:
        return None
    a, b = dt.date.fromisoformat(dates[0]), dt.date.fromisoformat(dates[-1])
    items = [(f"{name} (수익 {win}일·손실 {loss}일)", _short_money(s_, cur), (s_ > 0) - (s_ < 0))
             for _, name, cur, s_, win, loss in k.totals(records, dates)]
    return card_png(f"주간 결산 {a.month}/{a.day}~{b.month}/{b.day}", f"{len(dates)}거래일 · 종목별 신호 기준 1계약 합계", items, path)


# 증권사 체결 화면이 든 실적카드 (크림슨 12/29·12/31: 키움증권·LS증권 캡처를 반드시 첨부).
# 저장소 public/proof/cards/YYYY-MM-DD.png 가 있으면 그날 결과 카드로 이 그림을 그대로 씀 (예전 숫자 카드 대신).
PROOF_CARD_DIRS = [os.environ.get("PROOF_CARD_DIR", "/var/www/foket/public/proof/cards"),
                   os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "public", "proof", "cards")]


def proof_card(day, path):
    """그날 체결 화면 카드가 있으면 path 로 복사해 경로를, 없으면 None"""
    import shutil
    for d in PROOF_CARD_DIRS:
        f = os.path.join(d, f"{day}.png")
        if day and os.path.exists(f):
            shutil.copyfile(f, path)
            return path
    return None


def build_card(today, records, path, day_rows=None, prev_day=None):
    """그날 카페 글에 넣을 카드 (두 카페 공통 그림). 경로 또는 None. 토요일에 prev_day 없이 부르면 주간 결산 카드.
    체결 화면 카드(public/proof/cards)가 있는 날은 그 그림을 씀"""
    if today.weekday() == 5 and prev_day is None:
        return weekly_card(today, records, path)
    pc = proof_card(prev_day, path)
    if pc:
        return pc
    rows = day_rows if day_rows is not None else records.get(prev_day or "")
    return daily_card(prev_day, rows, path) if rows else None


if __name__ == "__main__":
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    recs = k.load_records(os.environ.get("RECORDS_PATH") or os.path.join(here, "..", "public", "records.json"))
    d = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    prev = max((x for x in recs if x < d.isoformat()), default=None)
    for cafe in ORDER:
        for kind in ("daily", "weekly") if d.weekday() == 5 else ("daily",):
            p = build(d, recs, prev_day=prev, cafe=cafe, kind=kind)
            print(f"\n########## {CAFES[cafe]['name']} · {'주간 결산' if kind == 'weekly' else '결과'} ##########")
            print("(올릴 글 없음)" if not p else f"===== 제목 =====\n{p[0]}\n\n===== 본문 =====\n{p[1]}\n\n===== 태그 =====\n{TAGS}")
    if "--past" in sys.argv:
        out = sys.argv[sys.argv.index("--past") + 1]
        os.makedirs(out, exist_ok=True)
        for it in past_items(recs):
            t, b, card = past_post(it, recs, "kocana", os.path.join(out, f"{it[2]}-{it[1]}.png"))
            with open(os.path.join(out, f"{it[2]}-{it[1]}.txt"), "w") as f:
                f.write(f"{t}\n\n{b}\n")
            print(it[2], it[1], t, card)
        raise SystemExit
    if "--card" in sys.argv:
        print("\n카드:", build_card(d, recs, sys.argv[sys.argv.index("--card") + 1], prev_day=prev))
