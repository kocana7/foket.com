#!/usr/bin/env python3
"""공개 텔레그램 채널(@foketcenter)에 올릴 매일 결과 글을 public/records.json 에서 만듭니다.

GitHub Actions 'Channel results' 가 실행하고, 출력 JSON 을 서버의 봇(/channel)에 넘깁니다.
봇은 같은 날짜를 두 번 올리지 않으므로, 이 스크립트는 최근 날짜를 넉넉히 넘겨도 됩니다.

  python3 scripts/channel_post.py                 # START 이후, 최근 MAX_AGE 일 안의 모든 날짜
  python3 scripts/channel_post.py --date 2026-11-27
  python3 scripts/channel_post.py --print         # 글만 화면에 출력 (확인용)

표기 원칙 (marketing/daily-results 초안과 같음): 1계약·신호 기준, 손실도 공개,
수익 보장·'실거래' 표현 없음, 장중 최저(drawdown)는 싣지 않음 (Sean 11-30), 교육 관련 문구 없음.
"""
import argparse, datetime as dt, html, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDS = os.path.join(HERE, "..", "public", "records.json")
PICKS = os.path.join(HERE, "..", "public", "picks.json")   # 포켓 시그널 3종목: 결과 글은 이 3종목만 (크림슨 12/25)
START = os.environ.get("CHANNEL_START", "2026-11-27")    # 이 날짜부터 자동 게시 (이전은 Sean님이 손으로 올림)
MAX_AGE = int(os.environ.get("CHANNEL_MAX_AGE", "7"))    # 오늘(KST)보다 이만큼 넘게 지난 날짜는 올리지 않음
KRW_PER_USD = 1420                                         # 홈페이지·초안과 같은 고정 환산
KST = dt.timezone(dt.timedelta(hours=9))

# 종목 코드 → (한국어 이름, 영어 이름, 이모지)
SYMS = {
    "KOSPI": ("코스피200 선물", "KOSPI200 Futures", "🇰🇷"), "K200": ("코스피200 선물", "KOSPI200 Futures", "🇰🇷"),
    "GC": ("골드", "Gold GC", "🥇"), "NQ": ("나스닥", "Nasdaq NQ", "💻"), "ES": ("S&P500", "S&P500 ES", "🇺🇸"),
    "CL": ("크루드오일", "Crude Oil CL", "🛢"), "NG": ("천연가스", "Natural Gas NG", "🔥"), "6B": ("영국 파운드", "British Pound 6B", "💷"),
    "6E": ("유로", "Euro 6E", "💶"), "6J": ("일본 엔", "Japanese Yen 6J", "💴"), "SIL": ("실버", "Silver SIL", "🥈"), "SI": ("실버", "Silver SI", "🥈"),
    "HG": ("구리", "Copper HG", "🟠"), "ZW": ("소맥", "Wheat ZW", "🌾"), "ZS": ("대두", "Soybeans ZS", "🌱"), "ZC": ("옥수수", "Corn ZC", "🌽"),
    "YM": ("다우", "Dow YM", "🇺🇸"), "RTY": ("러셀", "Russell RTY", "🇺🇸"), "HHI": ("항셍", "Hang Seng HHI", "🇭🇰"),
}
ORDER = ["KOSPI", "K200", "GC", "NQ", "ES", "YM", "RTY", "CL", "NG", "6B", "6E", "6J"]   # 초안과 같은 순서

SLOGAN = "어떤 천재의 트레이딩 로직도 AI의 무한 학습 실적결과를 이길 수 없습니다."
SLOGAN_EN = "No genius’s trading logic can beat the results of AI’s endless learning."
LINE = "━━━━━━━━━━━━━━━"


def money(v, cur):
    v = float(v)
    sign = "+" if v > 0 else ("-" if v < 0 else "")
    if cur == "KRW":
        return f"{sign}{abs(v):,.0f}원"
    a = abs(v)
    return f"{sign}${a:,.0f}" if a == int(a) else f"{sign}${a:,.2f}".rstrip("0").rstrip(".")


def usd_of_krw(v):
    return money(round(float(v) / KRW_PER_USD), "USD")


def is_k200(r):
    return r["sym"] in ("KOSPI", "K200")


def pick_syms():
    try:
        return ["KOSPI" if str(p["sym"]).upper() in ("K200", "KOSPI") else str(p["sym"]).upper()
                for p in json.load(open(PICKS, encoding="utf-8"))["picks"]]
    except Exception:
        return None


def sym_key(r):
    return "KOSPI" if is_k200(r) else r["sym"]


def build(date, rows):
    picks = pick_syms() or []
    rows = sorted(rows, key=lambda r: (picks.index(sym_key(r)) if sym_key(r) in picks else 50 + (ORDER.index(r["sym"]) if r["sym"] in ORDER else 49), r["sym"]))
    n = len(rows)
    win = sum(1 for r in rows if float(r["pnl"]) > 0)
    loss = sum(1 for r in rows if float(r["pnl"]) < 0)
    if win == n:
        head, head_en = f"{n}종목 모두 수익", f"All {n} in profit"
    else:
        flat = n - win - loss
        head = f"수익 {win} · 손실 {loss}" + (f" · 보합 {flat}" if flat else "")
        head_en = f"{win} wins · {loss} losses" + (f" · {flat} flat" if flat else "")

    d = dt.date.fromisoformat(date)
    e = html.escape
    out = [f"<b>{LINE}</b>", f"<b>\"{e(SLOGAN)}\"</b>", f"<i>\"{e(SLOGAN_EN)}\"</i>", f"<b>{LINE}</b>", "",
           f"📊 <b>{d.month}월 {d.day}일 포켓 시그널 결과</b> · {e(head)}",
           f"📊 <b>Foket Signal Results, {d.strftime('%b')} {d.day}</b> · {e(head_en)}",
           "(1계약 기준 · per 1 contract)", ""]
    for r in rows:
        ko, en, emo = SYMS.get(r["sym"], (r.get("name") or r["sym"], r["sym"], "📈"))
        cur = r.get("cur") or ("KRW" if is_k200(r) else "USD")
        res = money(r["pnl"], cur)
        if cur == "KRW":
            res += f" ({usd_of_krw(r['pnl'])})"
        name = ko if ko == en else f"{ko} {en}"
        line = f"{emo} {e(name)}: <b>{e(res)}</b>"
        out.append(line)
    out += ["",
            "수익도 손실도 매일 그대로 공개합니다.",
            "Every win and every loss, published daily.",
            "<b>10일 무료 체험으로 게시된 실적을 검증하십시오.</b>",
            "<b>Verify these results with a 10-day free trial.</b>",
            "👉 무료 체험·1:1 상담 Free trial & chat: https://t.me/foket_center_bot",
            "🏠 홈페이지 Website: https://www.foket.com",
            "👉 전체 기록 Full record: https://www.foket.com/performance.html",
            "💬 오픈채팅 Open chat (KR): https://open.kakao.com/o/gyTDkSne",
            "☕ 네이버 카페 Naver Cafe (KR): https://cafe.naver.com/kocana",
            "",
            "※ 신호 기준 1계약 결과이며 투자 참고용 정보입니다. 과거 결과가 미래 수익을 보장하지 않으며, 거래 책임은 이용자 본인에게 있습니다.",
            "※ Signal-based results per 1 contract, for reference only. Past results do not guarantee future returns; trading decisions are your own responsibility."]
    out += ["", tags(rows)]   # 해시태그 (Sean 12-11: 나가는 글에 전부)
    return "\n".join(out)


TAG_KO = {"NQ": "#나스닥선물", "ES": "#SP500선물", "GC": "#금선물", "CL": "#원유선물", "SI": "#은선물",
          "KOSPI": "#코스피200", "K200": "#코스피200", "6E": "#유로선물", "6B": "#파운드선물", "6J": "#엔선물"}
TAG_EN = {"NQ": "#nasdaq", "ES": "#sp500", "GC": "#gold", "CL": "#crudeoil", "SI": "#silver", "6E": "#forex", "6B": "#forex", "6J": "#forex"}


def tags(rows):
    syms = [r["sym"] for r in rows]
    ko = list(dict.fromkeys(TAG_KO[s] for s in syms if s in TAG_KO))[:2]
    en = list(dict.fromkeys(TAG_EN[s] for s in syms if s in TAG_EN))[:2]
    return " ".join(["#해외선물", "#주식", "#주식선물", "#etf", *ko, "#futures", "#tradingsignals", *en, "#포켓닷컴", "#foket"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--records", default=RECORDS)
    ap.add_argument("--print", action="store_true")
    a = ap.parse_args()
    recs = json.load(open(a.records, encoding="utf-8"))["records"]
    picks = pick_syms()
    by = {}
    for r in recs:
        if picks is not None and sym_key(r) not in picks:
            continue
        if r.get("kind") in ("live", "system") and r.get("pnl") not in (None, ""):
            by.setdefault(r["date"], []).append(r)
    if a.date:
        dates = [a.date] if a.date in by else []
    else:
        today = dt.datetime.now(KST).date()
        oldest = max(START, (today - dt.timedelta(days=MAX_AGE)).isoformat())
        dates = sorted(x for x in by if oldest <= x <= today.isoformat())
    posts = [{"date": x, "text": build(x, by[x])} for x in dates]
    if a.print:
        for p in posts:
            print(f"===== {p['date']} =====\n{p['text']}\n")
        return
    json.dump({"posts": posts}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
