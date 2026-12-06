"""Collective2(C2) 신호 자동 기록 (개발팀 아이티, 2026-12)

엑셀이 봇에 보낸 신호를 회원에게 보낸 뒤, 같은 신호를 C2 전략에도 시장가 주문으로 보냅니다.
- C2_API_KEY, C2_STRATEGY_ID 가 없으면 아무것도 하지 않습니다 (꺼짐).
- C2 쪽이 실패해도 회원 신호는 이미 나간 뒤이고, Sean님께 텔레그램 경고만 갑니다.
- 처음에는 CME 종목만 보냅니다. 코스피200(K200)·항셍(HSI, HHI)은 C2에 보내지 않습니다.

신호 문장 → 목표 포지션 (엑셀 VBA SignalText 형식)
  "[NQ 나스닥] 매수 진입 21000 (22:31)"          → +1계약
  "[NQ 나스닥] 매수 청산  청산손익 $1,000 (23:10)" → 0
  "[NQ 나스닥] 매수 → 매도 전환 21000 (22:31)"    → -1계약
C2에서 지금 들고 있는 포지션을 먼저 읽고, 다르면 기존 포지션을 그 월물 그대로 청산한 뒤 새 포지션을 근월물로 엽니다.
(월물이 바뀌는 날에도 청산은 들고 있던 월물로 나가서 기록이 꼬이지 않음)

설정 (봇 .env, 배포가 GitHub Secrets 에서 넣음)
  C2_API_KEY      C2 계정의 API 키
  C2_STRATEGY_ID  C2 전략 번호 (전략 페이지 주소의 숫자)
  C2_QTY          계약 수. 숫자 하나(모든 종목) 또는 {"NQ":1,"GC":2} 형식 (기본 1)
  C2_SYMBOLS      종목 코드를 C2 심볼로 직접 지정할 때 {"NQ":"@NQH7"} (월물 자동 계산 대신)
  C2_CODES        보낼 종목 코드 (쉼표). 비우면 아래 CME 기본 목록
  C2_YEAR_DIGITS  C2 심볼의 연도 자릿수 1(@NQZ6) 또는 2(@NQZ26). 기본 1
"""
import asyncio, datetime as dt, json, logging, os, re

import aiohttp

log = logging.getLogger("foket.c2")

BASE_URL = os.environ.get("C2_BASE_URL", "https://api4-general.collective2.com")
MONTHS = "FGHJKMNQUVXZ"   # 1월 F … 12월 Z

# 종목 코드 → (C2 루트, 거래 월, 월물 바꾸는 방식)
#  quarterly: 만기 달의 둘째 금요일이 지나면 다음 분기물 (지수·통화: 셋째 주 만기 1주 전)
#  prev25   : 만기 달 전달 25일이 지나면 다음 월물 (금속·곡물·채권: 첫 통지일 전)
#  cl / ng  : 매달 상장. 원유는 전달 15일, 천연가스는 전달 20일이 지나면 그다음 달물
CONTRACTS = {
    "NQ": ("NQ", "HMUZ", "quarterly"), "ES": ("ES", "HMUZ", "quarterly"), "NKD": ("NKD", "HMUZ", "quarterly"),
    "6E": ("6E", "HMUZ", "quarterly"), "6J": ("6J", "HMUZ", "quarterly"), "6A": ("6A", "HMUZ", "quarterly"),
    "6B": ("6B", "HMUZ", "quarterly"), "6M": ("6M", "HMUZ", "quarterly"), "6N": ("6N", "HMUZ", "quarterly"),
    "UB": ("UB", "HMUZ", "prev25"),
    "GC": ("GC", "GJMQVZ", "prev25"), "SIL": ("SIL", "HKNUZ", "prev25"), "HG": ("HG", "HKNUZ", "prev25"),
    "ZS": ("ZS", "FHKNQUX", "prev25"), "ZC": ("ZC", "HKNUZ", "prev25"), "ZW": ("ZW", "HKNUZ", "prev25"),
    "CL": ("CL", MONTHS, "cl"), "NG": ("NG", MONTHS, "ng"),
}
NOT_ON_C2 = {"K200", "KOSPI", "HSI", "HHI"}


def _env_json(name, default):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        log.warning("%s 값이 JSON 이 아닙니다: 무시", name)
        return default


def api_key():
    return os.environ.get("C2_API_KEY", "").strip()


def strategy_id():
    s = os.environ.get("C2_STRATEGY_ID", "").strip()
    return int(s) if s.isdigit() else 0


def enabled():
    return bool(api_key() and strategy_id())


def codes():
    raw = os.environ.get("C2_CODES", "").strip()
    if raw:
        return {c.strip().upper() for c in raw.split(",") if c.strip()} - NOT_ON_C2
    return set(CONTRACTS)


def qty_of(code):
    q = _env_json("C2_QTY", 1)
    if isinstance(q, dict):
        q = q.get(code, q.get("*", 1))
    try:
        return max(1, int(q))
    except (TypeError, ValueError):
        return 1


# ---------------------------------------------------------------- 신호 문장 → 목표 포지션
SIDE = {"매수": 1, "매도": -1}


def target_of(text):
    """신호 문장에서 새 포지션 방향: +1 매수, -1 매도, 0 청산. 알 수 없으면 None."""
    body = re.sub(r"^\s*\[[^\]]*\]\s*", "", text or "")
    m = re.search(r"(매수|매도)\s*(→|->)\s*(매수|매도)\s*전환", body)
    if m:
        return SIDE[m.group(3)]
    if re.search(r"(매수|매도)?\s*청산", body):
        return 0
    m = re.search(r"(매수|매도)\s*진입", body)
    if m:
        return SIDE[m.group(1)]
    return None


# ---------------------------------------------------------------- 근월물 심볼
def _second_friday(y, m):
    d = dt.date(y, m, 1)
    first_fri = d + dt.timedelta(days=(4 - d.weekday()) % 7)
    return first_fri + dt.timedelta(days=7)


def front_month(code, today):
    """오늘 거래할 월물 (연도, 월). today = 시카고 날짜."""
    _, months, rule = CONTRACTS[code]
    allowed = [MONTHS.index(c) + 1 for c in months]
    y, m = today.year, today.month
    for i in range(0, 15):
        cy, cm = y + (m - 1 + i) // 12, (m - 1 + i) % 12 + 1
        if cm not in allowed:
            continue
        if rule == "quarterly":
            roll = _second_friday(cy, cm)
        else:
            py, pm = (cy, cm - 1) if cm > 1 else (cy - 1, 12)
            day = {"prev25": 25, "cl": 15, "ng": 20}[rule]
            roll = dt.date(py, pm, day)
        if today < roll:
            return cy, cm
    raise ValueError(code)


def c2_symbol(code, today=None):
    over = _env_json("C2_SYMBOLS", {})
    if isinstance(over, dict) and over.get(code):
        return str(over[code])
    if code not in CONTRACTS:
        return ""
    if today is None:
        from zoneinfo import ZoneInfo
        today = dt.datetime.now(ZoneInfo("America/Chicago")).date()
    y, m = front_month(code, today)
    digits = 2 if os.environ.get("C2_YEAR_DIGITS", "1").strip() == "2" else 1
    return f"@{CONTRACTS[code][0]}{MONTHS[m - 1]}{str(y)[-digits:]}"


def same_root(code, full_symbol):
    """C2 포지션 심볼(@NQZ6, NQZ26 …)이 이 종목인지. 사용자 지정 심볼도 같은 것으로 봄."""
    s = (full_symbol or "").upper()
    over = _env_json("C2_SYMBOLS", {})
    if isinstance(over, dict) and over.get(code) and s == str(over[code]).upper():
        return True
    root = CONTRACTS.get(code, (code,))[0]
    return bool(re.fullmatch(r"@?" + re.escape(root) + r"[FGHJKMNQUVXZ]\d{1,2}", s))


# ---------------------------------------------------------------- C2 API v4
class C2Error(Exception):
    pass


def _errors(js):
    st = (js or {}).get("ResponseStatus") or {}
    errs = "; ".join(f"{e.get('FieldName') or ''} {e.get('Message') or ''}".strip() for e in st.get("Errors") or [])
    return errs or st.get("Message") or ""


async def _call(method, path, params=None, body=None, timeout=15):
    headers = {"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
        async with s.request(method, f"{BASE_URL}/{path}", params=params, json=body, headers=headers) as r:
            txt = await r.text()
            try:
                js = json.loads(txt) if txt else {}
            except ValueError:
                js = {}
            if r.status >= 400:
                raise C2Error(f"HTTP {r.status} {_errors(js) or txt[:200]}")
            return js


async def open_positions():
    """[(심볼, 수량)] 매도는 음수."""
    last = None
    for attempt in range(2):          # 읽기는 한 번 더 시도해도 안전
        try:
            js = await _call("GET", "Strategies/GetStrategyOpenPositions", params={"StrategyIds": str(strategy_id())})
            out = []
            for p in js.get("Results") or []:
                sym = (p.get("C2Symbol") or {}).get("FullSymbol") or (p.get("ExchangeSymbol") or {}).get("Symbol") or ""
                q = float(p.get("Quantity") or 0)
                if sym and q:
                    out.append((sym, q))
            return out
        except Exception as e:
            last = e
            await asyncio.sleep(2)
    raise C2Error(f"포지션 조회 실패: {last}")


async def new_order(symbol, side, qty):
    """시장가 주문. side +1 매수, -1 매도. 돌려줌: SignalId"""
    order = {"StrategyId": strategy_id(), "OrderType": 1, "Side": 1 if side > 0 else 2,
             "OrderQuantity": int(qty), "TIF": 1,
             "C2Symbol": {"FullSymbol": symbol, "SymbolType": "future"}}
    js = await _call("POST", "Strategies/NewStrategyOrder", body={"Order": order})
    sid = next((r.get("SignalId") for r in js.get("Results") or [] if isinstance(r, dict) and r.get("SignalId")), None)
    if not sid:
        raise C2Error(_errors(js) or f"응답에 SignalId 없음: {str(js)[:200]}")
    return sid


async def strategy_details():
    return await _call("GET", "Strategies/GetStrategyDetails", params={"StrategyId": str(strategy_id())})


async def search_symbols(text):
    js = await _call("GET", "Strategies/GetSupportedSymbols", params={"SearchText": text})
    out = []
    for it in (js.get("Results") or [])[:15]:
        c = it.get("C2Symbol") or {}
        out.append(f"{c.get('FullSymbol') or c.get('Underlying') or '?'} ({c.get('SymbolType') or ''}) "
                   f"{it.get('Description') or it.get('Name') or ''}".strip())
    return out


async def verify_symbols():
    """주문 없이 확인: 보낼 종목마다 계산한 심볼이 C2 지원 심볼 검색에 나오는지. [(코드, 심볼, 결과)]"""
    out = []
    for code in sorted(codes()):
        sym = c2_symbol(code)
        try:
            js = await _call("GET", "Strategies/GetSupportedSymbols", params={"SearchText": sym.lstrip("@")})
            found = []
            for it in js.get("Results") or []:
                c = it.get("C2Symbol") or {}
                found += [str(c.get(k) or "").upper() for k in ("FullSymbol", "Underlying")]
            if sym.upper() in found:
                out.append((code, sym, "OK"))
            else:
                near = sorted({f for f in found if f})[:4]
                out.append((code, sym, "못 찾음" + (f" (검색 결과: {', '.join(near)})" if near else "")))
        except Exception as e:
            out.append((code, sym, f"조회 실패: {str(e)[:120]}"))
        await asyncio.sleep(0.3)
    return out


async def forward(code, text):
    """신호 하나를 C2에 반영. 돌려줌: (보냈는지, 설명). 보낼 필요 없으면 (None, 이유)."""
    code = (code or "").upper()
    if not enabled():
        return None, "꺼짐 (C2_API_KEY / C2_STRATEGY_ID 없음)"
    if code in NOT_ON_C2 or code not in codes():
        return None, f"{code}: C2에 보내지 않는 종목"
    target = target_of(text)
    if target is None:
        return False, "신호 문장에서 진입·청산·전환을 알아보지 못했습니다"
    want = target * qty_of(code)
    held = [(s, q) for s, q in await open_positions() if same_root(code, s)]
    have = sum(q for _, q in held)
    if have == want:
        return None, f"{code}: C2 포지션이 이미 {want:+g} (주문 없음)"
    done = []
    try:
        for sym, q in held:                   # 들고 있는 월물 그대로 청산
            sid = await new_order(sym, -1 if q > 0 else 1, abs(q))
            done.append(f"{sym} {'매도' if q > 0 else '매수'} {abs(q):g} 청산 #{sid}")
        if want:
            sym = c2_symbol(code)
            if not sym:
                raise C2Error(f"{code}의 C2 심볼을 모릅니다 (C2_SYMBOLS 로 지정 필요)")
            sid = await new_order(sym, 1 if want > 0 else -1, abs(want))
            done.append(f"{sym} {'매수' if want > 0 else '매도'} {abs(want):g} 진입 #{sid}")
    except Exception as e:
        raise C2Error(f"{e}" + (f" (먼저 처리된 주문: {', '.join(done)})" if done else ""))
    return True, ", ".join(done)
