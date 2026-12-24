"""카카오 오픈채팅방에 올릴 글을 만듭니다 (마케팅팀 덜룩이 · 플랜 승인 12/2).

Claude 와 봇은 카카오톡에 직접 올릴 수 없으므로, 봇이 정해진 시각에 이 글을 크림슨님 텔레그램으로 보내고
크림슨님이 복사해 오픈채팅방에 붙여 넣습니다.

- 08:20 (거래일) 아침 결과: 전 거래일 신호 결과 요약 (손실도 그대로)
- 12:30 (거래일) 낮 한마디: 요일별로 바뀌는 짧은 글
- 09:20 (거래일) 오전 안내: 무료 체험·1:1 상담 안내 (크림슨 12/4: 저녁 20:30 → 오전 09:20, 슬롯 이름은 evening 그대로)
- 토 10:00 주간 리포트, 매월 1일 10:00 월간 리포트

표기 원칙: 1계약·신호 기준, 손실도 공개, 수익 보장·'누구나 번다' 표현 금지, 실시간 신호·포지션은 싣지 않음
(오픈채팅은 양방향 방이라 신호는 텔레그램 봇에서만), ROF 교육 문구 없음 (보류 기간).

  python3 kakao.py                 # 오늘 보낼 글 전부 화면에 출력 (확인용)
  python3 kakao.py 2026-12-05      # 그날 기준으로 출력
"""
import re
import datetime as dt, json, os

BOT_LINK = "https://t.me/foket_center_bot?start=kakao"   # start=kakao: 오픈채팅에서 온 분을 따로 셈
RECORD_LINK = "https://www.foket.com/performance.html"
CHANNEL_LINK = "https://t.me/foketcenter"
HOME_LINK = "https://www.foket.com"
# 네이버 카페 (크림슨 12-13: 모든 홍보 글에 카페 안내 추가, kocana 하나로)
CAFE_LINE = "네이버 카페 👉 https://cafe.naver.com/kocana"
OPENCHAT_LINK = "https://open.kakao.com/o/gyTDkSne"
# 텔레그램 채널 (크림슨 12-18: 모든 홍보 글에 텔레그램 채널 안내 추가)
CHANNEL_LINE = f"📢 텔레그램 채널 (매일 결과) 👉 {CHANNEL_LINK}"
SLOGAN = "어떤 천재의 트레이딩 로직도 AI의 무한 학습 실적결과를 이길 수 없습니다."
DISCLAIMER = "※ 신호 기준 1계약 결과 · 투자 참고용 정보이며 과거 결과가 미래 수익을 보장하지 않습니다."

NAMES = {"KOSPI": "코스피200", "K200": "코스피200", "GC": "골드", "NQ": "나스닥", "ES": "S&P500", "YM": "다우",
         "RTY": "러셀", "CL": "크루드오일", "NG": "천연가스", "6B": "영국 파운드", "6E": "유로", "6J": "일본 엔",
         "SI": "실버", "SIL": "실버", "HG": "구리", "ZW": "소맥", "ZS": "대두", "ZC": "옥수수", "HHI": "항셍"}
ORDER = ["KOSPI", "K200", "GC", "NQ", "ES", "YM", "RTY", "CL", "NG", "6B", "6E", "6J"]
WD = "월화수목금토일"


# ---------------------------------------------------------------- 기록
# 포켓 시그널 3종목 (크림슨 12/25): 결과 글은 public/picks.json 의 3종목만 싣는다 (홈페이지 카드·봇 신호와 같은 파일).
# 원본 기록(records.json)은 그대로 두고 글을 만들 때만 고른다.
def pick_syms():
    """3종목의 실적 기록 sym 목록 (순서 유지). picks.json 을 못 읽으면 None (그때는 모든 종목)"""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.environ.get("PICKS_PATH") or "", os.path.join(here, "..", "public", "picks.json"),
              "/var/www/foket/public/picks.json"):
        if p and os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    return ["KOSPI" if str(x["sym"]).upper() in ("K200", "KOSPI") else str(x["sym"]).upper()
                            for x in json.load(f)["picks"]]
            except Exception:
                pass
    return None


def load_records(path):
    """records.json → {날짜: [행]} (홈페이지 '결과'와 같은 기준: kind system/live, 손익 있는 행, 3종목만)"""
    picks = pick_syms()
    by = {}
    with open(path, encoding="utf-8") as f:
        for r in json.load(f)["records"]:
            sym = "KOSPI" if r.get("sym") in ("K200", "KOSPI") else r.get("sym")
            if picks is not None and sym not in picks:
                continue
            if r.get("kind") in ("live", "system") and r.get("pnl") not in (None, ""):
                by.setdefault(r["date"], []).append(r)
    return by


def is_k200(sym):
    return sym in ("KOSPI", "K200")


def name_of(r):
    return NAMES.get(r["sym"], r.get("name") or r["sym"])


def cur_of(r):
    return r.get("cur") or ("KRW" if is_k200(r["sym"]) else "USD")


def money(v, cur):
    v = float(v)
    sign = "+" if v > 0 else ("-" if v < 0 else "")
    return f"{sign}{abs(v):,.0f}원" if cur == "KRW" else f"{sign}${abs(v):,.0f}"


def sort_rows(rows):
    """3종목 순서(picks.json)대로. 두 번째 값은 예전 데일리 해외 종목 자리 (이제 안 씀, 호출부 호환용 None)"""
    picks = pick_syms() or []
    key = lambda r: "KOSPI" if is_k200(r["sym"]) else r["sym"]
    rows = sorted(rows, key=lambda r: (picks.index(key(r)) if key(r) in picks else 50 + (ORDER.index(r["sym"]) if r["sym"] in ORDER else 49), r["sym"]))
    return rows, None


def head_of(pnls):
    n, win, loss = len(pnls), sum(1 for p in pnls if p > 0), sum(1 for p in pnls if p < 0)
    if win == n:
        return f"{n}종목 모두 수익 ✅"
    flat = n - win - loss
    return f"수익 {win} · 손실 {loss}" + (f" · 보합 {flat}" if flat else "")


def footer():
    return ["",
            "수익도 손실도 매일 그대로 공개합니다.",
            "10거래일 무료 체험으로 직접 확인해 보세요.",
            f"무료 체험·1:1 상담 👉 {BOT_LINK}",
            f"홈페이지 👉 {HOME_LINK}",
            f"전체 기록 👉 {RECORD_LINK}",
            CAFE_LINE,
            DISCLAIMER]


# ---------------------------------------------------------------- 아침 결과 (거래일 08:20)
def morning_text(date, rows):
    rows, _ = sort_rows(rows)
    d = dt.date.fromisoformat(date)
    out = [f"☀️ [포켓 시그널 {d.month}/{d.day}({WD[d.weekday()]}) 결과] {head_of([float(r['pnl']) for r in rows])}", ""]
    for r in rows:
        out.append(f"■ {name_of(r)} {money(r['pnl'], cur_of(r))}")
    out.append("(신호 기준 1계약)")
    return "\n".join(out + footer())


# ---------------------------------------------------------------- 낮 한마디 (거래일 12:30, 요일·주차별로 바뀜)
NOON = {
    0: [  # 월: 시스템 트레이딩
        "💡 시스템 트레이딩이란?\n\n사람의 감이 아니라 정해진 규칙(로직)이 매수·매도를 판단하는 방식입니다. "
        "포켓은 수년치 데이터를 학습한 자동 시스템이 신호를 냅니다.\n같은 상황에서는 늘 같은 판단을 하기 때문에, "
        "공포나 욕심에 흔들리지 않는 것이 가장 큰 장점입니다.",
        "💡 감으로 하는 매매 vs 시스템 매매\n\n감으로 하는 매매는 어제와 오늘의 판단이 다를 수 있습니다. "
        "시스템 매매는 규칙이 같으니 결과를 기록하고 검증할 수 있습니다.\n그래서 포켓은 매일 결과를 손실까지 그대로 공개합니다.",
        f"💡 포켓의 생각\n\n\"{SLOGAN}\"\n\n사람은 하루에 몇 개의 차트를 보지만, 시스템은 수년치 데이터를 쉬지 않고 학습합니다.",
    ],
    1: [  # 화: 신호 받는 법
        "📲 포켓 신호는 어떻게 받나요?\n\n1. 텔레그램에서 포켓 봇을 엽니다\n2. 무료체험 신청 (이름·연락처)\n"
        "3. 위험 고지·약관 동의 (종목은 고르지 않아도 됩니다)\n4. 승인되면 다음 거래일부터 10거래일 동안 신호가 옵니다\n\n"
        f"👉 {BOT_LINK}",
        "📲 어떤 종목의 신호가 오나요?\n\n포켓 시그널은 포켓이 고른 3종목의 진입·청산 신호를 모두 보내 드립니다. "
        "한국선물·해외선물 구분 없이 성과로 고른 3종목이라, 오늘 어떤 종목이 올지 고민하실 필요가 없습니다.\n"
        "지금 3종목은 홈페이지 첫 화면 카드에서 언제든 확인하실 수 있습니다.",
        "📲 신호가 오면 어떻게 하나요?\n\n신호는 매수·매도 시점을 알려 드리는 참고 정보입니다. "
        "실제 거래 여부와 수량은 본인이 판단합니다.\n봇에서 '현재 포지션'을 누르면 지금 상태도 언제든 볼 수 있습니다.",
    ],
    2: [  # 수: 손실 관리
        "🛡 손실 관리 원칙\n\n시스템도 매일 이기지는 않습니다. 중요한 것은 손실 난 날을 감추지 않고, "
        "길게 보았을 때의 결과를 확인하는 것입니다.\n포켓이 손실 난 날도 그대로 올리는 이유입니다.",
        "🛡 선물 거래 전에 꼭 기억할 것\n\n• 선물은 원금 이상 손실이 날 수 있습니다\n• 감당할 수 있는 금액으로만\n"
        "• 한 번의 결과보다 긴 기간의 기록을 보세요\n\n무료 체험으로 먼저 충분히 지켜보시길 권합니다.",
        "🛡 왜 1계약 기준으로 공개하나요?\n\n계좌 크기는 사람마다 다르기 때문에, 누구나 같은 기준으로 비교할 수 있도록 "
        "신호 기준 1계약 손익으로 공개합니다. 수수료·슬리피지에 따라 실제 계좌와는 차이가 날 수 있습니다.",
    ],
    3: [  # 목: Q&A
        "❓ 자주 묻는 질문\n\nQ. 신호는 하루에 몇 번 오나요?\nA. 정해져 있지 않습니다. 시장 상황에 따라 시스템이 판단할 때만 옵니다.\n\n"
        "궁금한 점은 이 방에 편하게 남겨 주세요.",
        "❓ 자주 묻는 질문\n\nQ. 무료 체험이 끝나면 자동으로 결제되나요?\nA. 아닙니다. 체험이 끝날 즈음 안내만 드리고, "
        "원하시는 분만 신청하시면 됩니다.\n\n궁금한 점은 이 방에 편하게 남겨 주세요.",
        "❓ 자주 묻는 질문\n\nQ. 해외에서도 받을 수 있나요?\nA. 네. 봇은 8개 언어로 상담하고, 해외 결제도 안내해 드립니다.\n\n"
        "궁금한 점은 이 방에 편하게 남겨 주세요.",
    ],
}
EVENING = [
    f"☀️ 좋은 아침입니다. 오늘 하루도 힘차게 시작하세요.\n\n포켓 신호가 궁금하셨다면 10거래일 무료로 먼저 받아 보세요. 카드 등록 없이, 텔레그램 봇에서 바로 신청됩니다.\n👉 {BOT_LINK}",
    f"☀️ 1:1로 물어보고 싶은 게 있으신가요?\n\n포켓 봇에 글로 남기시면 바로 답을 드립니다. 어려운 내용은 담당자가 직접 답합니다.\n👉 {BOT_LINK}",
    f"☀️ 매일 결과를 텔레그램으로도 받아 보세요.\n\n포켓 텔레그램 채널에 매일 아침 전날 결과가 올라옵니다.\n👉 {CHANNEL_LINK}\n무료 체험 👉 {BOT_LINK}",
    f"☀️ 오늘 장도 포켓 시스템이 정해진 규칙대로 지켜봅니다.\n\n결과는 내일 아침 이 방에 손실까지 그대로 올라옵니다.\n무료 체험 10거래일 👉 {BOT_LINK}",
]


# 노후·정년·퇴직을 고민하는 분들께 건네는 위로 글 (크림슨 12/3). 화·금 오전 안내 글을 대신함 (오픈채팅·텔레그램 채널·SNS 공통)
# 원칙: '안정적 수익'처럼 수익을 약속하는 말 금지. 경쟁 창업만 고민하지 말고 기록을 직접 확인해 보시라는 권유.
COMFORT_DISC = "※ 신호 기준 1계약 결과이며, 과거 결과가 미래 수익을 보장하지 않고, 선물·옵션은 원금 손실 위험이 큽니다. 투자 판단과 그 결과의 책임은 본인에게 있습니다."
COMFORT = [
    f"🌿 정년이 다가오면서, 혹은 퇴직 후 무엇을 해야 할지 막막하신가요?\n\n치킨집·편의점·카페처럼 경쟁이 끝없는 창업을 서두르기 전에, 잠시 숨을 고르고 다른 길도 살펴보세요.\n\n포켓은 자동 시스템의 신호 결과를 손실일까지 매일 그대로 공개합니다. 결정은 기록을 직접 확인하신 다음에 하셔도 늦지 않습니다.\n\n👉 10거래일 무료 체험 {BOT_LINK}",
    f"🌿 평생 열심히 일해 오신 당신, 이제는 조금 덜 고단한 방법을 찾아도 괜찮습니다.\n\n큰돈과 긴 시간이 드는 가게 창업만이 답은 아닙니다. 규칙대로 움직이는 자동 시스템, 포켓의 매일 기록을 먼저 지켜봐 주세요. 서두르지 않으셔도 됩니다.\n\n👉 전체 실적 {RECORD_LINK}",
    f"🌿 노후 준비, 혼자 고민이 많으셨죠.\n\n'남들 다 하는 창업'보다, 숫자로 검증할 수 있는 길을 먼저 살펴보시면 어떨까요. 포켓은 수익일도 손실일도 매일 공개합니다.\n\n10거래일 동안 무료로, 직접 확인해 보세요.\n👉 {BOT_LINK}",
    f"🌿 퇴직금으로 가게를 차리기 전에, 한 번만 더 생각해 보세요.\n\n임대료와 끝없는 경쟁 대신, 휴대폰으로 받아 보는 자동 시스템 신호도 있습니다. 차트 공부 없이 신호 받은 그대로만 따라 하시면 됩니다. 좋은 날만 보여 드리지 않습니다. 손실일까지 담긴 포켓의 기록을 천천히 살펴봐 주세요.\n\n👉 10거래일 무료 체험 {BOT_LINK}",
]


def comfort_text(d):
    """화·금이면 위로 글, 아니면 None"""
    if d.weekday() not in (1, 4):
        return None
    return COMFORT[(week_no(d) * 2 + (d.weekday() == 4)) % len(COMFORT)] + "\n\n" + COMFORT_DISC


# '주식만이 답일까?' 하락장 대응·헤지 관점 글 (크림슨 12/3). 목 오전 안내 글을 대신함 (오픈채팅·텔레그램 채널·SNS 공통)
# 원칙: '선물이 더 안전하다' 금지. 하락장에서도 대응 수단이 있다·헤지에 쓰인다·알면 선택지가 넓어진다 수준. 위험 고지 필수.
HEDGE = [
    f"📉 주식만이 과연 답일까요?\n\n글로벌 증시가 함께 내려앉는 날, 주식만 들고 있으면 기다리는 것 말고는 할 수 있는 게 많지 않습니다.\n\n선물은 하락에도 대응할 수 있고, 보유 자산의 하락 위험을 줄이는 헤지 수단으로도 쓰입니다. 제대로 알면 자산 관리의 선택지가 넓어집니다.\n\n포켓은 자동 시스템의 신호 결과를 손실일까지 매일 공개합니다.\n👉 전체 실적 {RECORD_LINK}",
    f"📉 '선물옵션은 위험하다'는 말, 반은 맞고 반은 다릅니다.\n\n레버리지가 커서 손실 위험이 큰 것은 사실입니다. 하지만 원래는 가격 하락에 대비하는 헤지 수단으로 만들어진 상품이기도 합니다.\n\n막연히 피하기보다 정확히 알고 판단해 보세요. 포켓의 매일 기록이 그 시작이 될 수 있습니다.\n\n👉 10거래일 무료 체험 {BOT_LINK}",
    f"📉 하락장에서 주식 계좌만 바라보며 버티고 계신가요?\n\n오를 때만 기회가 있는 건 아닙니다. 선물은 상승과 하락 양쪽으로 대응할 수 있는 도구입니다. 물론 규칙 없이 쓰면 손실도 빠르게 커집니다.\n\n포켓은 정해진 규칙대로만 움직이고, 좋은 날도 나쁜 날도 그대로 공개합니다. 복잡한 분석 없이 신호 받은 그대로만 따라 하시면 됩니다.\n\n👉 10거래일 무료 체험 {BOT_LINK}",
]


def hedge_text(d):
    """목요일이면 하락장 대응 글, 아니면 None"""
    if d.weekday() != 3:
        return None
    return HEDGE[week_no(d) % len(HEDGE)] + "\n\n" + COMFORT_DISC


def week_no(d):
    return d.isocalendar()[1]


def noon_text(d, records):
    """d: 오늘 날짜. 금요일은 이번 주 중간 요약."""
    if d.weekday() == 4:
        return week_summary_text(d, records, mid=True)
    if d.weekday() > 4:
        return None
    pool = NOON[d.weekday()]
    return pool[week_no(d) % len(pool)] + "\n" + CAFE_LINE


def evening_text(d):
    c = comfort_text(d) or hedge_text(d) or EVENING[(week_no(d) * 5 + d.weekday()) % len(EVENING)]
    return c + "\n" + CAFE_LINE


# ---------------------------------------------------------------- 주간·월간
def totals(records, dates):
    """종목별 합계와 수익·손실 일수: [(sym, name, cur, sum, win, loss)]"""
    acc = {}
    for d in dates:
        for r in records.get(d, []):
            k = "K200" if is_k200(r["sym"]) else r["sym"]
            a = acc.setdefault(k, [name_of(r), cur_of(r), 0.0, 0, 0])
            p = float(r["pnl"])
            a[2] += p
            a[3] += p > 0
            a[4] += p < 0
    keys = sorted(acc, key=lambda k: (ORDER.index(k) if k in ORDER else 99, k))
    keys.sort(key=lambda k: 0 if is_k200(k) else 1)
    return [(k, *acc[k]) for k in keys]


def total_lines(rows):
    out = []
    for _, name, cur, s, win, loss in rows:
        out.append(f"• {name} {money(s, cur)} (수익 {win}일 · 손실 {loss}일)")
    return out


def week_dates(d, records):
    """d 가 속한 주(월~금)의 기록 날짜"""
    mon = d - dt.timedelta(days=d.weekday())
    return [x for x in sorted(records) if mon.isoformat() <= x <= (mon + dt.timedelta(days=4)).isoformat()]


def week_summary_text(d, records, mid=False):
    dates = week_dates(d, records)
    if not dates:
        return None
    rows = totals(records, dates)
    a, b = dt.date.fromisoformat(dates[0]), dt.date.fromisoformat(dates[-1])
    title = "📊 이번 주 지금까지" if mid else "📊 [포켓 주간 리포트]"
    out = [f"{title} ({a.month}/{a.day}~{b.month}/{b.day}, {len(dates)}거래일)", "", *total_lines(rows), "(신호 기준 1계약 합계)"]
    if not mid:
        out += ["", f"\"{SLOGAN}\""]
    return "\n".join(out + footer())


def weekly_text(d, records):
    """토요일: 막 끝난 주(월~금)"""
    return week_summary_text(d - dt.timedelta(days=1), records)


def monthly_text(d, records):
    """매월 1일: 지난달"""
    last = d.replace(day=1) - dt.timedelta(days=1)
    pre = last.strftime("%Y-%m")
    dates = [x for x in sorted(records) if x.startswith(pre)]
    if not dates:
        return None
    rows = totals(records, dates)
    days = {"win": 0, "loss": 0}
    for x in dates:                       # 그날 전체 합(원은 달러로 환산하지 않고 종목 수 기준으로 셈)
        ps = [float(r["pnl"]) for r in records[x]]
        days["win"] += sum(1 for p in ps if p > 0)
        days["loss"] += sum(1 for p in ps if p < 0)
    out = [f"📅 [포켓 {last.month}월 리포트] {len(dates)}거래일", "", *total_lines(rows),
           f"종목·일 기준 수익 {days['win']}번 · 손실 {days['loss']}번", "(신호 기준 1계약 합계)", "", f"\"{SLOGAN}\""]
    return "\n".join(out + footer())


# ---------------------------------------------------------------- 해시태그 (Sean 12-11: 나가는 글에 전부)
# 오픈채팅·텔레그램 채널·SNS(스레드·페이스북) 글 끝에 붙임. 종목이 있으면 종목 태그도 넣음.
# project-files marketing/sns/hashtags.py 의 한국어 페이스북 세트와 같은 기준 (8개 이내).
TAGS = ["#해외선물", "#주식", "#주식선물", "#etf"]
TAG_BRAND = ["#포켓닷컴", "#foket"]
SYM_TAGS = {"NQ": "#나스닥선물", "ES": "#SP500선물", "GC": "#금선물", "CL": "#원유선물", "SI": "#은선물", "SIL": "#은선물",
            "KOSPI": "#코스피200", "K200": "#코스피200", "6E": "#유로선물", "6B": "#파운드선물", "6J": "#엔선물",
            "YM": "#다우선물", "RTY": "#러셀선물", "NG": "#천연가스선물", "HG": "#구리선물"}


def tag_line(syms=()):
    spec = []
    for s in syms or ():
        t = SYM_TAGS.get(s)
        if t and t not in spec:
            spec.append(t)
    return " ".join(TAGS + (spec[:2] or ["#자동매매", "#시스템트레이딩"]) + TAG_BRAND)


def with_tags(text, syms=()):
    if not text or TAGS[0] in text:
        return text
    return text.rstrip() + "\n\n" + tag_line(syms)


def _tagged(fn, syms_of=None):
    def wrap(*a, **k):
        return with_tags(fn(*a, **k), syms_of(*a) if syms_of else ())
    wrap.__name__, wrap.__doc__ = fn.__name__, fn.__doc__
    return wrap


morning_text = _tagged(morning_text, lambda date, rows: [r.get("sym") for r in sort_rows(rows)[0]])
noon_text = _tagged(noon_text)
evening_text = _tagged(evening_text)
weekly_text = _tagged(weekly_text)
monthly_text = _tagged(monthly_text)


# ---------------------------------------------------------------- 홈페이지 링크 (크림슨 12/13 "모든 홍보 문구에 홈페이지")
_HOME_RE = re.compile(r"https://www\.foket\.com(?![/\w.])")


def with_home(text, channel=True):
    """링크가 있는 홍보 글에 홈페이지·네이버 카페·텔레그램 채널 주소가 따로 없으면, 마지막 링크 줄 다음에 한 줄씩 넣음
    (크림슨 12/13: 모든 홍보 문구에 홈페이지, 이어서 카페 안내 · 12/18: 텔레그램 채널 안내도)
    channel=False: 텔레그램 채널 자신에 올리는 글이라 채널 안내를 넣지 않음"""
    if not text or "http" not in text:
        return text
    add = []
    if not _HOME_RE.search(text):
        add.append(f"🏠 홈페이지 👉 {HOME_LINK}")
    if "cafe.naver.com/kocana" not in text:
        add.append(CAFE_LINE)
    if channel and "t.me/foketcenter" not in text:
        add.append(CHANNEL_LINE)
    if not add:
        return text
    lines = text.split("\n")
    i = max(n for n, x in enumerate(lines) if "http" in x)
    return "\n".join(lines[:i + 1] + add + lines[i + 1:])


# ---------------------------------------------------------------- 다른 곳에 올릴 때 (텔레그램 채널 · SNS)
def adapt(text, where):
    """오픈채팅용 글을 텔레그램 채널(where='channel')·SNS(where='sns')용으로 바꿈.
    '이 방' 표현을 고치고, 봇 링크의 유입 표시(start=)를 바꾸고, 채널 안내 글은 오픈채팅 안내로 바꿈."""
    if not text:
        return text
    t = text.replace("?start=kakao", f"?start={where}")
    t = t.replace("궁금한 점은 이 방에 편하게 남겨 주세요.", "궁금한 점은 포켓 봇에 편하게 물어보세요 👉 " + BOT_LINK.replace("kakao", where))
    t = t.replace("결과는 내일 아침 이 방에 손실까지 그대로 올라옵니다.", "결과는 내일 아침 손실까지 그대로 공개합니다.")
    if CHANNEL_LINK in t and where == "channel":
        t = t.replace("☀️ 매일 결과를 텔레그램으로도 받아 보세요.\n\n포켓 텔레그램 채널에 매일 아침 전날 결과가 올라옵니다.\n👉 " + CHANNEL_LINK,
                      "☀️ 카카오 오픈채팅방에서도 매일 결과를 나눕니다.\n\n편하게 들어와 질문도 남겨 주세요.\n👉 " + OPENCHAT_LINK)
    return with_home(t, channel=(where != "channel"))


# ---------------------------------------------------------------- 방 세팅 (처음 1회)
GREETING = """안녕하세요, 포켓닷컴 크림슨입니다 😊

그동안 조용했던 방에 오랜만에 인사드립니다.
말없이 오래 기다려 주신 여러분, 정말 감사합니다 🙏

오늘부터 이 방을 본격적으로 시작합니다!

📌 포켓닷컴은?
수년치 데이터를 학습한 AI 자동 시스템이 해외선물과 코스피200의 매수·매도 신호를 내는 시스템 트레이딩 서비스입니다.

"{slogan}"

📌 이 방에서는 이렇게 합니다
☀️ 매일 아침: 전날 신호 결과를 손실까지 그대로 공개
💡 점심: 시스템 트레이딩 이야기, 자주 묻는 질문
📊 토요일: 한 주 결과 정리

실시간 신호는 텔레그램 포켓 봇에서 받으실 수 있고,
지금 10거래일 무료 체험을 신청하실 수 있습니다.
궁금한 건 이 방에 편하게 물어보시거나 봇에 1:1로 남겨 주세요.

무료 체험·1:1 상담 👉 {bot}
전체 기록 👉 {record}
{cafe}

앞으로 매일 찾아뵙겠습니다. 잘 부탁드립니다! 🙌

※ 투자 참고용 정보이며 과거 결과가 미래 수익을 보장하지 않습니다.""".format(slogan=SLOGAN, bot=BOT_LINK, record=RECORD_LINK, cafe=CAFE_LINE)


def setup_texts():
    return [
        ("첫 인사말 (크림슨 12/2 요청)", GREETING),
        ("방 이름", "포켓 시그널 | 해외선물·코스피200 매일 손익 공개"),
        ("해시태그 (방 설정, 최대 5개)", "해외선물, 주식, 주식선물, etf, 코스피200"),
        ("방 소개", f"\"{SLOGAN}\"\n포켓 자동 시스템의 신호 결과를 매일 아침 손실까지 그대로 공개합니다.\n"
                   f"무료 체험 10거래일 · 1:1 상담: 텔레그램 포켓 봇\n공식 카페: cafe.naver.com/kocana\n텔레그램 채널: t.me/foketcenter"),
        ("공지 (고정)", "📌 포켓 시그널 오픈채팅방 안내\n\n"
                      "• 매일 아침 전 거래일 신호 결과(1계약 기준)를 손실까지 그대로 올립니다\n"
                      "• 실시간 매수·매도 신호는 이 방이 아니라 텔레그램 포켓 봇에서만 보내 드립니다\n"
                      "• 광고·도배·다른 리딩방 홍보는 안내 없이 내보냅니다\n"
                      "• 서로 존중해 주세요\n\n"
                      f"무료 체험 10거래일·1:1 상담 👉 {BOT_LINK}\n"
                      f"전체 기록 👉 {RECORD_LINK}\n"
                      f"텔레그램 채널 👉 {CHANNEL_LINK}\n"
                      f"{CAFE_LINE}\n"
                      f"홈페이지 👉 {HOME_LINK}\n\n"
                      "※ 투자 참고용 정보이며 과거 결과가 미래 수익을 보장하지 않습니다. 거래 판단과 책임은 본인에게 있습니다."),
        ("입장 환영 메시지 (방장봇)", "반갑습니다! 포켓 시그널 방입니다 👋\n매일 아침 전날 결과가 올라옵니다.\n"
                               f"무료 체험·1:1 상담은 여기서 👉 {BOT_LINK}\n"
                               f"실적·공지·ROF 교육은 공식 카페에서 👉 https://cafe.naver.com/kocana\n"
                               f"매일 결과는 텔레그램 채널에서도 👉 {CHANNEL_LINK}"),
        ("키워드 자동응답: 체험", f"무료 체험은 10거래일, 텔레그램 포켓 봇에서 바로 신청됩니다 👉 {BOT_LINK}"),
        ("키워드 자동응답: 가격", f"유료 이용권은 20거래일 50만원입니다. 먼저 10거래일 무료 체험으로 확인해 보세요 👉 {BOT_LINK}"),
        ("키워드 자동응답: 실적", f"전체 기록은 홈페이지에서 날짜별로 볼 수 있습니다 👉 {RECORD_LINK}"),
        ("키워드 자동응답: 카페", "포켓닷컴 공식 카페에서 매일 실적·공지·ROF 교육을 보실 수 있습니다 👉 https://cafe.naver.com/kocana"),
    ]


if __name__ == "__main__":
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    recs = load_records(os.environ.get("RECORDS_PATH") or os.path.join(here, "..", "public", "records.json"))
    d = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    prev = max((x for x in recs if x < d.isoformat()), default=None)
    print("===== 아침 =====\n" + (morning_text(prev, recs[prev]) if prev else "(기록 없음)"))
    print("\n===== 낮 =====\n" + str(noon_text(d, recs)))
    print("\n===== 오전 안내 (evening 슬롯) =====\n" + evening_text(d))
    print("\n===== 주간 (토) =====\n" + str(weekly_text(d + dt.timedelta(days=(5 - d.weekday()) % 7), recs)))
    print("\n===== 월간 (1일) =====\n" + str(monthly_text(d.replace(day=1), recs)))
