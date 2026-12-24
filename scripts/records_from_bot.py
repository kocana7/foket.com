"""엑셀 '봇' 시트 실적(워크플로 Bot daily results 출력)을 public/records.json 실적 기록으로 바꿉니다.

사용:
  python3 scripts/records_from_bot.py daily.json            # 후보 기록만 보여 줌 (확인용)
  python3 scripts/records_from_bot.py daily.json --apply    # records.json 에 그 날짜 기록을 넣음 (같은 날짜는 교체)
daily.json = 워크플로 로그의 ===DAILY_JSON=== 다음 줄 (또는 그 줄이 들어 있는 로그 전체)
"""
import datetime as dt, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDS = os.path.join(HERE, "..", "public", "records.json")
PICKS = os.path.join(HERE, "..", "public", "picks.json")


def pick_codes():
    """포켓 시그널 3종목(봇 종목코드). 실적 기록에서 kind=live 로 표시 (홈페이지·결과 글이 이 종목을 씀)"""
    try:
        return {str(p["code"]).upper() for p in json.load(open(PICKS, encoding="utf-8"))["picks"]}
    except Exception:
        return None

# 봇 종목코드 → 홈페이지 기록의 sym, 이름, 통화
NAMES = {
    "K200": ("KOSPI", "코스피200 선물", "KRW"), "GC": ("GC", "골드", "USD"), "NQ": ("NQ", "나스닥100 (E-mini)", "USD"),
    "ES": ("ES", "S&P500 (E-mini)", "USD"), "CL": ("CL", "크루드오일", "USD"), "NG": ("NG", "천연가스", "USD"),
    "6A": ("6A", "호주 달러", "USD"), "6B": ("6B", "영국 파운드", "USD"), "6E": ("6E", "유로 FX", "USD"),
    "6J": ("6J", "엔", "USD"), "6M": ("6M", "멕시코 페소", "USD"), "6N": ("6N", "뉴질랜드 달러", "USD"),
    "NKD": ("NKD", "닛케이225 (달러)", "USD"), "SIL": ("SIL", "마이크로 은", "USD"), "UB": ("UB", "울트라 미국채", "USD"),
    "ZW": ("ZW", "밀", "USD"), "ZS": ("ZS", "대두", "USD"), "ZC": ("ZC", "옥수수", "USD"), "HG": ("HG", "구리", "USD"),
    "HSI": ("HSI", "항셍", "USD"), "HHI": ("HHI", "H-Share", "USD"),
}


def load_daily(path):
    text = open(path, encoding="utf-8").read()
    if "===DAILY_JSON===" in text:
        text = text.split("===DAILY_JSON===", 1)[1]
    for line in text.splitlines():
        line = line.strip()
        i = line.find('{"day"')
        if i >= 0:
            return json.loads(line[i:])
    raise SystemExit("DAILY_JSON 을 찾지 못했습니다")


def candidates(d):
    traded = set(d.get("traded") or [])
    picks = pick_codes()
    out = []
    for r in d.get("rows") or []:
        pnl = r.get("pnl")
        if pnl is None or (pnl == 0 and r["code"] not in traded):
            continue                              # 거래가 없던 종목은 기록하지 않음
        if r["code"] not in NAMES:                # 모르는 종목코드(예: /rec 오타 GO)는 실적에 넣지 않음
            print(f"경고: 모르는 종목코드 {r['code']} 는 건너뜁니다", file=sys.stderr)
            continue
        sym, name, cur = NAMES[r["code"]]
        mn = r.get("min_sheet")                   # 시트 J열 장중 최저
        if mn is None:
            mn = r.get("min_total")               # J열이 안 왔으면 청산+평가손익 최저로 대신
        mn = min(mn, 0.0) if mn is not None else None
        if pnl == 0 and not mn:                   # 손익·장중 최저가 모두 0이면 실제 거래가 없던 줄 (Sean 12-08)
            continue
        if cur == "KRW":                          # 원화는 천 원 단위 (기존 기록과 같게)
            pnl = round(pnl / 1000) * 1000
            mn = round(mn / 1000) * 1000 if mn is not None else None
        out.append({"date": d["day"], "sym": sym, "name": name, "side": "", "entry": None, "exit": None,
                    "pnl": float(pnl), "min_pnl": float(mn) if mn is not None else None, "cur": cur,
                    "kind": "live" if (r["code"] in picks if picks is not None else r.get("daily")) else "system"})
    return sorted(out, key=lambda x: x["sym"])


def main():
    d = load_daily(sys.argv[1])
    recs = candidates(d)
    print(json.dumps({"day": d["day"], "records": recs}, ensure_ascii=False, indent=1))
    if "--apply" in sys.argv:
        if not recs:
            raise SystemExit("넣을 기록이 없습니다")
        data = json.load(open(RECORDS, encoding="utf-8"))
        data["records"] = [r for r in data["records"] if r["date"] != d["day"]] + recs
        data["records"].sort(key=lambda x: (x["date"], x["sym"]))
        data["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(RECORDS, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        print(f"records.json: {d['day']} {len(recs)}건 반영")
    if "--title" in sys.argv:
        live = [r["name"] for r in recs if r["kind"] == "live"]
        sysn = [r["name"] for r in recs if r["kind"] == "system"]
        dd = dt.date.fromisoformat(d["day"])
        parts = ([f"3종목: {'·'.join(live)}"] if live else []) + ([f"그 밖: {'·'.join(sysn)}"] if sysn else [])
        with open(os.environ.get("TITLE_FILE", "title.txt"), "w", encoding="utf-8") as f:
            f.write(f"{dd.month}/{dd.day} 실적 기록 추가 ({', '.join(parts)})")


if __name__ == "__main__":
    main()
