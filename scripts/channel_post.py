#!/usr/bin/env python3
"""공개 텔레그램 채널(@foketcenter)에 올릴 매일 결과 글을 public/records.json 에서 만듭니다.

GitHub Actions 'Channel results' 가 실행하고, 출력 JSON 을 서버의 봇(/channel)에 넘깁니다.
봇은 같은 날짜를 두 번 올리지 않으므로, 이 스크립트는 최근 날짜를 넉넉히 넘겨도 됩니다.

  python3 scripts/channel_post.py                 # START 이후, 최근 MAX_AGE 일 안의 모든 날짜
  python3 scripts/channel_post.py --date 2026-11-27
  python3 scripts/channel_post.py --print         # 글만 화면에 출력 (확인용)

표기 원칙 (marketing/daily-results 초안과 같음): 1계약·신호 기준, 손실·장중 최저도 공개,
수익 보장·'실거래' 표현 없음, 교육 관련 문구 없음.
"""
import argparse, datetime as dt, html, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDS = os.path.join(HERE, "..", "public", "records.json")
START = os.environ.get("CHANNEL_START", "2026-11-27")    # 이 날짜부터 자동 게시 (이전은 Sean님이 손으로 올림)
MAX_AGE = int(os.environ.get("CHANNEL_MAX_AGE", "7"))    # 오늘(KST)보다 이만큼 넘게 지난 날짜는 올리지 않음
KRW_PER_USD = 1420                                         # 홈페이지·초안과 같은 고정 환산
KST = dt.timezone(dt.timedelta(hours=9))

# 종목 코드 → (채널 글 이름, 이모지)
SYMS = {
    "KOSPI": ("코스피200 선물", "🇰🇷"), "K200": ("코스피200 선물", "🇰🇷"),
    "GC": ("골드 GC", "🥇"), "NQ": ("나스닥 NQ", "💻"), "ES": ("S&P500 ES", "🇺🇸"),
    "CL": ("크루드오일 CL", "🛢"), "NG": ("천연가스 NG", "🔥"), "6B": ("영국 파운드 6B", "💷"),
    "6E": ("유로 6E", "💶"), "6J": ("일본 엔 6J", "💴"), "SIL": ("실버 SIL", "🥈"), "SI": ("실버 SI", "🥈"),
    "HG": ("구리 HG", "🟠"), "ZW": ("소맥 ZW", "🌾"), "ZS": ("대두 ZS", "🌱"), "ZC": ("옥수수 ZC", "🌽"),
    "YM": ("다우 YM", "🇺🇸"), "RTY": ("러셀 RTY", "🇺🇸"), "HHI": ("항셍 HHI", "🇭🇰"),
}
ORDER = ["KOSPI", "K200", "GC", "NQ", "ES", "YM", "RTY", "CL", "NG", "6B", "6E", "6J"]   # 초안과 같은 순서

SLOGAN = "어떤 천재의 트레이딩 로직도 AI의 무한 학습 실적결과를 이길 수 없습니다."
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


def daily_overseas(rows):
    """그날 데일리 해외 종목: 'live' 로 표시된 해외 종목, 없으면 골드."""
    live = [r["sym"] for r in rows if not is_k200(r) and r.get("kind") == "live"]
    if live:
        return live[0]
    return "GC" if any(r["sym"] == "GC" for r in rows) else None


def build(date, rows):
    rows = sorted(rows, key=lambda r: (ORDER.index(r["sym"]) if r["sym"] in ORDER else 99, r["sym"]))
    dsym = daily_overseas(rows)
    if dsym:   # 데일리 해외 종목을 코스피200 바로 다음에
        rows.sort(key=lambda r: 0 if is_k200(r) else (1 if r["sym"] == dsym else 2))
    n = len(rows)
    win = sum(1 for r in rows if float(r["pnl"]) > 0)
    loss = sum(1 for r in rows if float(r["pnl"]) < 0)
    if win == n:
        head = f"{n}종목 모두 수익"
    else:
        head = f"수익 {win} · 손실 {loss}" + (f" · 보합 {n - win - loss}" if n - win - loss else "")

    d = dt.date.fromisoformat(date)
    e = html.escape
    out = [f"<b>{LINE}</b>", f"<b>\"{e(SLOGAN)}\"</b>", f"<b>{LINE}</b>", "",
           f"📊 <b>{d.month}월 {d.day}일 포켓 시그널 결과</b> (1계약 기준) · {e(head)}", ""]
    for r in rows:
        name, emo = SYMS.get(r["sym"], (r.get("name") or r["sym"], "📈"))
        if is_k200(r):
            tag = "데일리"
        elif r["sym"] == dsym:
            tag = "데일리 해외 종목"
        else:
            tag = "셀렉트"
        cur = r.get("cur") or ("KRW" if is_k200(r) else "USD")
        res = money(r["pnl"], cur)
        if cur == "KRW":
            res += f" ({usd_of_krw(r['pnl'])})"
        line = f"{emo} {e(name)} ({tag}): <b>{e(res)}</b>"
        if r.get("min_pnl") not in (None, ""):
            line += f" (장중 최저 {e(money(r['min_pnl'], cur))})"
        out.append(line)
    out += ["",
            "수익도 장중 최저도 매일 그대로 공개합니다.",
            "<b>10일 무료 체험으로 게시된 실적을 검증하십시오.</b>",
            "👉 무료 체험·1:1 상담 (봇): https://t.me/foket_center_bot",
            "👉 전체 기록: https://www.foket.com/performance.html",
            "💬 오픈채팅: https://open.kakao.com/o/gyTDkSne",
            "",
            "※ 신호 기준 1계약 결과이며 투자 참고용 정보입니다. 과거 결과가 미래 수익을 보장하지 않으며, 거래 책임은 이용자 본인에게 있습니다."]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--records", default=RECORDS)
    ap.add_argument("--print", action="store_true")
    a = ap.parse_args()
    recs = json.load(open(a.records, encoding="utf-8"))["records"]
    by = {}
    for r in recs:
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
