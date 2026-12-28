"""포켓 상담·신호 텔레그램 봇 (개발팀 아이티)

하는 일
- 8개 언어 상담 (AI 응답, 어려운 문의·결제 문의는 운영자에게 전달)
- 무료체험 신청 → 운영자 승인 버튼 → 다음 거래일부터 10거래일 신호
- 8거래일째 종료·요금 안내 → 결제 안내 → 입금 확인 버튼 → 20거래일 유료 신호
- 만료 3거래일 전 갱신 안내, 만료 처리
- 포켓 로직(엑셀 VBA)이 보내는 신호를 받아 이용 중인 회원에게 전송 (POST /signal)
- 매일 아침 운영자에게 회원 현황 요약

실행: python3 bot.py   (설정은 같은 폴더의 .env 또는 환경변수)
"""
import asyncio, datetime as dt, json, logging, os, re, secrets, sqlite3, string
from zoneinfo import ZoneInfo

from aiohttp import web
from telegram import (InlineKeyboardButton as B, InlineKeyboardMarkup as KM, KeyboardButton,
                      ReplyKeyboardMarkup, ReplyKeyboardRemove, Update)
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

HERE = os.path.dirname(os.path.abspath(__file__))
KST = ZoneInfo("Asia/Seoul")
logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("foket")
logging.getLogger("httpx").setLevel(logging.WARNING)   # 요청 주소에 봇 토큰이 들어가므로 기록하지 않음


# ---------------------------------------------------------------- 설정
def load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


load_env()
TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_ID = int(os.environ.get("ADMIN_CHAT_ID", "0") or 0)       # Sean 텔레그램 번호
SIGNAL_KEY = os.environ.get("SIGNAL_KEY", "")                    # 엑셀이 신호 보낼 때 쓰는 비밀 키
PORT = int(os.environ.get("PORT", "8091"))
BIND = os.environ.get("BIND", "127.0.0.1")
NOTICE_CHANNEL = os.environ.get("NOTICE_CHANNEL", "")   # 비우면 운영자가 단체방에서 /setnotice 한 곳을 씀
PUBLIC_URL = os.environ.get("PUBLIC_URL", "https://foket.com/bot-api")
RESULT_CHANNEL = os.environ.get("RESULT_CHANNEL", "@foketcenter")   # 매일 결과 글을 올리는 공개 채널 (봇이 관리자여야 함)
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
AI_MODEL = os.environ.get("AI_MODEL", "claude-haiku-5-5")
BANK_INFO = os.environ.get("BANK_INFO", "(입금 계좌 미정)")
OVERSEAS_INFO = os.environ.get("OVERSEAS_INFO", "(해외 결제 방법 미정)")
PRICE_KRW = os.environ.get("PRICE_KRW", "500,000")
PRICE_USD = os.environ.get("PRICE_USD", "300")
TRIAL_DAYS = int(os.environ.get("TRIAL_DAYS", "10"))
EDU_DAYS = int(os.environ.get("EDU_DAYS", "120"))              # ROF 교육회원 신호 기간 (거래일)
EDU_PRICE_KRW = os.environ.get("EDU_PRICE_KRW", "3,000,000")
EDU_PRICE_USD = os.environ.get("EDU_PRICE_USD", "2,000")
PAID_DAYS = int(os.environ.get("PAID_DAYS", "20"))
TRIAL_NOTICE_DAY = int(os.environ.get("TRIAL_NOTICE_DAY", "8"))
RENEW_NOTICE_BEFORE = int(os.environ.get("RENEW_NOTICE_BEFORE", "3"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(HERE, "foket_bot.db"))
HOLIDAYS_PATH = os.path.join(HERE, "holidays.txt")
SERVICES = {"daily": "데일리(이전)", "select": "셀렉트(이전)", "picks": "포켓 시그널 3종목"}
DAILY_COL = int(os.environ.get("DAILY_COL", "7"))   # 0=A열 … 7=H열: Y 표시 = 예전 데일리 종목 (이전 데일리 회원 남은 기간용)
# 포켓 시그널 3종목 (크림슨 12/25): 한국·해외 구분 없이 3종목, 이용 중 회원 모두에게 3종목 신호를 보냄.
# 종목은 public/picks.json 한 곳에서 정함 (홈페이지 카드·실적·결과 글과 같은 파일). 파일이 바뀌면 다시 읽음.
PICKS_PATH = os.environ.get("PICKS_PATH", os.path.join(HERE, "..", "public", "picks.json"))
_PICKS = {"mtime": None, "codes": ["K200", "NQ", "GC"]}


def pick_codes():
    """지금 포켓 시그널 3종목의 봇 종목코드. picks.json 을 못 읽으면 마지막으로 읽은 값."""
    try:
        m = os.path.getmtime(PICKS_PATH)
        if m != _PICKS["mtime"]:
            with open(PICKS_PATH, encoding="utf-8") as f:
                codes = [str(x["code"]).strip().upper() for x in json.load(f)["picks"] if x.get("code")]
            if codes:
                _PICKS.update(mtime=m, codes=codes)
    except Exception as e:
        log.warning("picks.json 읽기 실패: %s", e)
    return list(_PICKS["codes"])

LANGS = {"ko": "한국어", "en": "English", "ja": "日本語", "zh": "中文",
         "ru": "Русский", "es": "Español", "de": "Deutsch", "fr": "Français"}


# ---------------------------------------------------------------- 거래일
def holidays():
    if not os.path.exists(HOLIDAYS_PATH):
        return set()
    return {l.strip()[:10] for l in open(HOLIDAYS_PATH, encoding="utf-8")
            if l.strip() and not l.startswith("#")}


def is_trading(d):
    return d.weekday() < 5 and d.isoformat() not in holidays()


def next_trading(d):
    d += dt.timedelta(days=1)
    while not is_trading(d):
        d += dt.timedelta(days=1)
    return d


def add_trading(start, n):
    """start(거래일)를 1일째로 쳐서 n거래일째 날짜."""
    d = start
    for _ in range(n - 1):
        d = next_trading(d)
    return d


def trading_index(start, today):
    """start부터 today까지 몇 번째 거래일인지 (start=1). today가 거래일이 아니면 None."""
    if not is_trading(today) or today < start:
        return None
    i, d = 1, start
    while d < today:
        d = next_trading(d)
        i += 1
    return i


def trading_left(today, end):
    """today 다음 거래일부터 end까지 남은 거래일 수."""
    n, d = 0, today
    while True:
        d = next_trading(d)
        if d > end:
            return n
        n += 1


def today_kst():
    return dt.datetime.now(KST).date()


# ---------------------------------------------------------------- DB
def db():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          tg_id INTEGER PRIMARY KEY, username TEXT, lang TEXT DEFAULT 'ko',
          name TEXT, phone TEXT, service TEXT, agreed_at TEXT,
          status TEXT DEFAULT 'new',      -- new, trial_pending, trial, trial_ended, pay_pending, paid, expired, rejected
          trial_used INTEGER DEFAULT 0,
          trial_start TEXT, trial_end TEXT, paid_start TEXT, paid_end TEXT,
          depositor TEXT, notified TEXT DEFAULT '', created_at TEXT, step TEXT,
          symbols TEXT DEFAULT '');      -- 셀렉트 회원이 고른 종목 코드 (쉼표 구분)
        CREATE TABLE IF NOT EXISTS signals(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT,
          service TEXT, text TEXT, sent INTEGER);
        CREATE TABLE IF NOT EXISTS i18n(lang TEXT, key TEXT, text TEXT, PRIMARY KEY(lang, key));
        CREATE TABLE IF NOT EXISTS positions(code TEXT PRIMARY KEY, data TEXT, daily INTEGER, at TEXT);
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS relay(admin_msg_id INTEGER PRIMARY KEY, tg_id INTEGER);
        CREATE TABLE IF NOT EXISTS pos_log(at TEXT, src TEXT, code TEXT, name TEXT, pos TEXT);
        CREATE TABLE IF NOT EXISTS pnl_day(day TEXT, code TEXT, name TEXT, daily INTEGER,
          pnl REAL, pnl_text TEXT, min_total REAL, min_sheet REAL, min_text TEXT, cur TEXT, last_at TEXT, src TEXT,
          PRIMARY KEY(day, code));        -- 거래일별 종목 청산손익(I열)과 장중 최저(J열, 없으면 I+G 최저로 계산). 실적 기록 자동화용
        """)


def migrate_db():
    with db() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(users)")]
        if "plan" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN plan TEXT DEFAULT ''")      # '' = 신호 이용권, 'edu' = ROF 교육회원
        if "edu_start_req" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN edu_start_req TEXT DEFAULT ''")
        if "src" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN src TEXT DEFAULT ''")       # 처음 들어온 경로 (/start 뒤 값, 예: kakao)
        if "legacy_until" not in cols:
            # 3종목 통합(12/25): 이용 중인 데일리·셀렉트 회원은 지금 기간이 끝날 때까지 예전 종목도 계속 받음
            c.execute("ALTER TABLE users ADD COLUMN legacy_until TEXT DEFAULT ''")
            c.execute("UPDATE users SET legacy_until = CASE WHEN status='trial' THEN COALESCE(trial_end,'') "
                      "ELSE COALESCE(paid_end,'') END WHERE status IN ('trial','paid') AND service IN ('daily','select')")
        if not c.execute("SELECT 1 FROM settings WHERE k='no_daily_v1'").fetchone():
            # 데일리·셀렉트 개념 완전히 없앰 (크림슨 12/25): 이전 회원도 남은 기간 예외 없이 바로 3종목만 받음
            c.execute("UPDATE users SET service='picks', legacy_until='' WHERE service IN ('daily','select')")
            c.execute("INSERT INTO settings VALUES('no_daily_v1','1')")
        pcols = [r[1] for r in c.execute("PRAGMA table_info(positions)")]
        if "src" not in pcols:
            c.execute("ALTER TABLE positions ADD COLUMN src TEXT DEFAULT ''")   # 보낸 엑셀 파일 이름
        if not c.execute("SELECT 1 FROM settings WHERE k='i18n_v2'").fetchone():   # 문구가 바뀐 번역은 다시 만들기
            c.execute("DELETE FROM i18n WHERE key IN ('price','trial_used')")
            c.execute("INSERT INTO settings VALUES('i18n_v2','1')")
        drop_placeholder_rows(c)


def get_user(uid):
    with db() as c:
        return c.execute("SELECT * FROM users WHERE tg_id=?", (uid,)).fetchone()


def upsert_user(uid, **kw):
    with db() as c:
        if not c.execute("SELECT 1 FROM users WHERE tg_id=?", (uid,)).fetchone():
            c.execute("INSERT INTO users(tg_id, created_at) VALUES(?,?)",
                      (uid, dt.datetime.now(KST).isoformat(timespec="seconds")))
        for k, v in kw.items():
            c.execute(f"UPDATE users SET {k}=? WHERE tg_id=?", (v, uid))


# ---------------------------------------------------------------- 문구 (ko/en 직접, 나머지는 AI 번역 후 저장)
T = {
 "choose_lang": ("언어를 선택해 주세요.", "Please choose your language."),
 "welcome": ("포켓닷컴입니다. 시스템 트레이딩 신호(해외선물 1종목 + 코스피200)를 텔레그램으로 보내 드립니다.\n"
             "궁금한 점은 편하게 글로 물어보세요.",
             "Welcome to Foket.com. We send system-trading signals (one overseas future + KOSPI200) via Telegram.\n"
             "Feel free to type any question."),
 "btn_trial": ("무료체험 신청 (10거래일)", "Free trial (10 trading days)"),
 "btn_price": ("요금 안내", "Pricing"),
 "btn_status": ("내 이용 현황", "My status"),
 "btn_pay": ("결제하기", "Pay"),
 "btn_lang": ("언어 변경", "Language"),
 "price": ("유료 이용권: 20거래일 {krw}원 (계좌이체) 또는 해외 ${usd}.\n무료체험: 10거래일, 1인(휴대폰 번호) 1회.",
           "Paid pass: 20 trading days for KRW {krw} (bank transfer) or USD {usd} overseas.\n"
           "Free trial: 10 trading days, once per person (phone number)."),
 "ask_name": ("이름을 입력해 주세요.", "Please enter your name."),
 "ask_phone": ("연락처를 보내 주세요. 아래 버튼을 누르거나 번호를 입력하시면 됩니다.",
               "Please share your phone number with the button below, or type it."),
 "btn_share_phone": ("연락처 보내기", "Share phone number"),
 "ask_phone_btn": ("본인 확인을 위해 아래 '연락처 보내기' 버튼을 눌러 주세요. 이 텔레그램 계정의 번호가 전달됩니다.",
                   "To verify, please tap the 'Share phone number' button below. It sends this Telegram account's number."),
 "phone_button_only": ("번호를 직접 입력하실 수 없습니다. 아래 '연락처 보내기' 버튼을 눌러 주세요.",
                       "Typing the number is not accepted. Please tap the 'Share phone number' button below."),
 "phone_not_own": ("본인 계정의 연락처만 받을 수 있습니다. 아래 버튼을 눌러 주세요.",
                   "Only your own account's number can be accepted. Please tap the button below."),
 "phone_used": ("이 휴대폰 번호로 이미 무료체험을 이용하셨습니다. 무료체험은 1인 1회입니다. 유료 이용을 원하시면 '결제하기'를 눌러 주세요.",
                "This phone number has already used the free trial (one per person). Tap 'Pay' to subscribe."),
 "svc_intro2": ("[포켓 시그널]\n포켓이 고른 3종목의 진입·청산 신호를 모두 보내 드립니다. 종목을 따로 고르실 필요가 없습니다.\n"
               "지금 3종목: {picks}\n(3종목은 성과에 따라 바뀔 수 있습니다. 지금 받는 종목은 메뉴의 '받는 종목 보기'에서 언제든 확인하실 수 있습니다.)",
               "[Foket Signal]\nYou receive entry and exit signals for all 3 products Foket has selected. No need to pick one.\n"
               "Current 3 products: {picks}\n(The 3 products may change based on performance. Tap 'My products' in the menu any time to see what you receive.)"),
 "my_picks": ("[받는 종목]\n포켓 시그널 3종목: {picks}\n3종목 모두 텔레그램으로 진입·청산 신호를 보내 드립니다.",
              "[Your products]\nFoket Signal 3 products: {picks}\nYou receive entry and exit signals for all 3 on Telegram."),
 "terms": ("[위험 고지 및 약관]\n"
           "1. 포켓 신호는 투자 판단을 돕는 참고 정보이며, 매매 여부와 결과의 책임은 이용자에게 있습니다.\n"
           "2. 선물 거래는 원금 이상의 손실이 날 수 있습니다. 과거 성과는 미래 수익을 보장하지 않습니다.\n"
           "3. 수익 보장이나 손실 보전은 하지 않습니다.\n"
           "4. 신호 내용을 다른 사람에게 전달하거나 공개하지 않습니다.\n"
           "5. 무료체험은 텔레그램 계정당 1회입니다.\n"
           "위 내용에 동의하십니까?",
           "[Risk disclosure & terms]\n"
           "1. Foket signals are reference information only; trading decisions and results are your own responsibility.\n"
           "2. Futures trading can lose more than your initial capital. Past performance does not guarantee future results.\n"
           "3. We do not guarantee profits or cover losses.\n"
           "4. Do not forward or publish the signals.\n"
           "5. The free trial is limited to once per Telegram account.\n"
           "Do you agree?"),
 "btn_agree": ("동의합니다", "I agree"),
 "btn_disagree": ("동의하지 않습니다", "I do not agree"),
 "trial_used": ("무료체험은 1인 1회만 가능합니다. 유료 이용을 원하시면 '결제하기'를 눌러 주세요.",
                "The free trial is available only once per person. Tap 'Pay' to subscribe."),
 "trial_requested": ("신청이 접수되었습니다. 승인되면 바로 알려 드립니다.",
                     "Your request has been received. We will notify you once it is approved."),
 "trial_approved": ("무료체험이 승인되었습니다. {start}부터 {end}까지 ({n}거래일) 신호를 보내 드립니다.",
                    "Your free trial is approved. Signals will be sent from {start} to {end} ({n} trading days)."),
 "trial_rejected": ("죄송합니다. 이번 신청은 승인되지 않았습니다. 문의는 글로 남겨 주세요.",
                    "Sorry, this request was not approved. Please leave a message if you have questions."),
 "trial_ending": ("무료체험이 {end}에 끝납니다 (남은 거래일 {left}일).\n계속 받으시려면 유료 이용권을 결제해 주세요.\n",
                  "Your free trial ends on {end} ({left} trading days left).\nTo keep receiving signals, please purchase a pass.\n"),
 "trial_over": ("무료체험이 끝났습니다. 이용해 주셔서 감사합니다. 계속 받으시려면 '결제하기'를 눌러 주세요.",
                "Your free trial has ended. Thank you. Tap 'Pay' to continue."),
 "pay_info": ("[결제 안내] 20거래일 이용권\n국내 계좌이체: {krw}원\n{bank}\n해외: ${usd}\n{overseas}\n\n"
              "입금하신 뒤 아래 버튼을 누르고 입금자명을 보내 주세요.",
              "[Payment] 20-trading-day pass\nKorean bank transfer: KRW {krw}\n{bank}\nOverseas: USD {usd}\n{overseas}\n\n"
              "After paying, tap the button below and send the payer's name."),
 "btn_paid": ("입금했습니다", "I have paid"),
 "ask_depositor": ("입금자명(해외는 결제자 이름)을 입력해 주세요.", "Please enter the payer's name."),
 "pay_requested": ("확인 요청이 접수되었습니다. 입금이 확인되면 바로 알려 드립니다.",
                   "Received. We will notify you as soon as the payment is confirmed."),
 "paid_ok": ("입금이 확인되었습니다. {start}부터 {end}까지 ({n}거래일) 신호를 보내 드립니다.",
             "Payment confirmed. Signals will be sent from {start} to {end} ({n} trading days)."),
 "renew": ("이용권이 {end}에 끝납니다 (남은 거래일 {left}일). 계속 받으시려면 미리 갱신해 주세요.\n",
           "Your pass ends on {end} ({left} trading days left). Please renew in advance.\n"),
 "paid_over": ("이용권이 끝났습니다. 이용해 주셔서 감사합니다. 갱신은 '결제하기'를 눌러 주세요.",
               "Your pass has ended. Thank you. Tap 'Pay' to renew."),
 "status_none": ("현재 이용 중인 서비스가 없습니다.", "You have no active service."),
 "status_trial": ("무료체험 중: {start} ~ {end}", "Free trial: {start} ~ {end}"),
 "status_paid": ("유료 이용 중: {start} ~ {end}", "Paid: {start} ~ {end}"),
 "status_pending": ("승인 대기 중입니다.", "Awaiting approval."),
 "forwarded": ("담당자에게 전달했습니다. 답변이 오면 이 대화창으로 보내 드립니다.",
               "Your message has been forwarded to our staff. The reply will come here."),
 "signal_head": ("[포켓 신호]", "[Foket signal]"),
 "btn_edu": ("ROF 교육 신청", "ROF course"),
 "edu_info3": ("[포켓 ROF 이론 교육]\n수강료: {krw}원 (해외 수강생 ${usd})\n"
              "수강생은 원하시는 날부터 {n}거래일 동안 포켓 시그널(3종목)을 받습니다.\n\n"
              "국내 계좌이체: {bank}\n해외: {overseas}\n\n입금하신 뒤 아래 버튼을 눌러 주세요.",
              "[Foket ROF course]\nFee: KRW {krw} (overseas students USD {usd})\n"
              "Students receive Foket Signal (3 products) for {n} trading days from the date they choose.\n\n"
              "Korean bank transfer: {bank}\nOverseas: {overseas}\n\nAfter paying, tap the button below."),
 "btn_edu_paid": ("교육비 입금했습니다", "I have paid the course fee"),
 "ask_edu_start": ("신호를 받기 시작할 날짜를 적어 주세요 (예: 2026-12-01). 바로 시작하려면 '바로'라고 적어 주세요.",
                   "Enter the date to start receiving signals (e.g. 2026-12-01), or type 'now'."),
 "bad_date": ("날짜를 2026-12-01 처럼 적어 주세요.", "Please enter a date like 2026-12-01."),
 "edu_ok3": ("교육비 입금이 확인되었습니다. ROF 교육회원으로 {start}부터 {end}까지 ({n}거래일) 포켓 시그널 3종목 신호를 보내 드립니다.",
             "Course payment confirmed. As an ROF student you will receive Foket Signal (3 products) from {start} to {end} ({n} trading days)."),
 "status_edu": ("ROF 교육회원: {start} ~ {end}", "ROF student: {start} ~ {end}"),
 "btn_position": ("현재 포지션 보기", "Current position"),
 "position_head": ("[현재 포지션] {at} 기준", "[Current position] as of {at}"),
 "position_none": ("아직 받은 포지션 정보가 없습니다. 잠시 뒤 다시 눌러 주세요.", "No position data yet. Please try again shortly."),
 "position_rest": ("(오늘은 신호를 쉬는 날입니다. 위 정보는 마지막 거래일 기준입니다)",
                   "(No signals today. The data above is from the last trading day)"),
 "position_stale": ("(엑셀 연결이 {min}분째 끊겨 있어 최신 정보가 아닐 수 있습니다)", "(Data may be outdated: no update for {min} min)"),
 "btn_picks": ("받는 종목 보기", "My products"),
 "my_symbols": ("받는 종목: {codes}", "Products: {codes}"),
 "members_only": ("체험 또는 유료 이용 중인 회원만 볼 수 있습니다.", "Available to trial or paid members only."),
}


def tr_ai(text, lang):
    if not ANTHROPIC_KEY:
        return None
    try:
        import anthropic
        r = anthropic.Anthropic(api_key=ANTHROPIC_KEY).messages.create(
            model=AI_MODEL, max_tokens=1500,
            system=f"Translate the user's text into {LANGS[lang]}. Keep placeholders like {{start}} and "
                   "line breaks unchanged. Output only the translation.",
            messages=[{"role": "user", "content": text}])
        return r.content[0].text.strip()
    except Exception as e:
        log.warning("translate failed: %s", e)
        return None


def t(lang, key, **kw):
    ko, en = T[key]
    if lang == "ko":
        s = ko
    elif lang == "en" or lang not in LANGS:
        s = en
    else:
        with db() as c:
            row = c.execute("SELECT text FROM i18n WHERE lang=? AND key=?", (lang, key)).fetchone()
        if row:
            s = row["text"]
        else:
            s = tr_ai(en, lang)
            if s:
                with db() as c:
                    c.execute("INSERT OR REPLACE INTO i18n VALUES(?,?,?)", (lang, key, s))
            else:
                s = en
    try:
        return s.format(**kw) if kw else s
    except (KeyError, IndexError):
        return en.format(**kw) if kw else en


def lang_of(uid):
    u = get_user(uid)
    return (u["lang"] if u and u["lang"] else "ko")


def menu(lang):
    return KM([[B(t(lang, "btn_position"), callback_data="position")],
               [B(t(lang, "btn_trial"), callback_data="trial")],
               [B(t(lang, "btn_price"), callback_data="price"), B(t(lang, "btn_pay"), callback_data="pay")],
               [B(t(lang, "btn_status"), callback_data="status"), B(t(lang, "btn_picks"), callback_data="symbols")],
               [B(t(lang, "btn_edu"), callback_data="edu"), B(t(lang, "btn_lang"), callback_data="lang")]])


def fmt_d(s):
    return s or "-"


# ---------------------------------------------------------------- 회원 화면
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    if update.effective_chat.type != "private":
        return
    first = get_user(u.id) is None
    upsert_user(u.id, username=u.username or "")
    src = re.sub(r"[^a-z0-9_]", "", (ctx.args[0] if ctx.args else "").lower())[:20]
    if src and (first or not (get_user(u.id)["src"] or "")):     # 처음 들어온 경로만 기록 (예: start=kakao → 오픈채팅)
        upsert_user(u.id, src=src)
    rows = [[B(v, callback_data=f"setlang:{k}") for k, v in list(LANGS.items())[i:i + 4]] for i in (0, 4)]
    await update.message.reply_text("언어를 선택해 주세요. / Please choose your language.", reply_markup=KM(rows))


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid, data = q.from_user.id, q.data
    if data.startswith("adm:"):
        return await admin_button(update, ctx)
    upsert_user(uid, username=q.from_user.username or "")
    lang = lang_of(uid)
    u = get_user(uid)

    if data.startswith("setlang:"):
        lang = data.split(":")[1]
        upsert_user(uid, lang=lang, step=None)
        return await q.message.reply_text(t(lang, "welcome"), reply_markup=menu(lang))
    if data == "lang":
        rows = [[B(v, callback_data=f"setlang:{k}") for k, v in list(LANGS.items())[i:i + 4]] for i in (0, 4)]
        return await q.message.reply_text(t(lang, "choose_lang"), reply_markup=KM(rows))
    if data == "price":
        return await q.message.reply_text(t(lang, "price", krw=PRICE_KRW, usd=PRICE_USD), reply_markup=menu(lang))
    if data == "status":
        return await q.message.reply_text(status_text(u, lang), reply_markup=menu(lang))
    if data == "position":
        return await q.message.reply_text(position_text(u, lang), reply_markup=menu(lang))
    if data == "trial":
        if u["trial_used"] or u["status"] in ("trial_pending", "trial", "paid", "pay_pending"):
            return await q.message.reply_text(t(lang, "trial_used"), reply_markup=menu(lang))
        upsert_user(uid, step="name")
        return await q.message.reply_text(t(lang, "ask_name"))
    # 메뉴 '받는 종목 보기'. svc:/sym: 은 예전 데일리·셀렉트 선택 버튼 (대화창에 남은 옛 버튼을 눌러도 3종목 안내)
    if data == "symbols" or data.startswith(("svc:", "sym:")):
        if u["step"] in ("service", "pick_signup"):     # 옛 가입 화면에서 누름 → 약관으로
            upsert_user(uid, service="picks", step="terms")
            return await send_terms(q.message, lang)
        if u["step"] in ("change", "pick"):
            upsert_user(uid, step=None)
        return await q.message.reply_text(my_picks_text(u, lang), reply_markup=menu(lang))
    if data == "disagree":
        upsert_user(uid, step=None)
        return await q.message.reply_text(t(lang, "welcome"), reply_markup=menu(lang))
    if data == "agree" and u["step"] == "terms":
        if u["trial_used"]:
            return await q.message.reply_text(t(lang, "trial_used"), reply_markup=menu(lang))
        upsert_user(uid, agreed_at=dt.datetime.now(KST).isoformat(timespec="seconds"),
                    status="trial_pending", step=None)
        await q.message.reply_text(t(lang, "trial_requested"))
        u = get_user(uid)
        await admin_send(ctx, f"[무료체험 신청]\n{who(u)}\n서비스: 포켓 시그널 3종목 ({', '.join(pick_codes())})\n"
                              f"연락처: {u['phone']}\n언어: {LANGS.get(u['lang'])}",
                         KM([[B("승인", callback_data=f"adm:trial_ok:{uid}"),
                              B("거절", callback_data=f"adm:trial_no:{uid}")]]))
        return
    if data == "pay":
        return await q.message.reply_text(
            t(lang, "pay_info", krw=PRICE_KRW, usd=PRICE_USD, bank=BANK_INFO, overseas=OVERSEAS_INFO),
            reply_markup=KM([[B(t(lang, "btn_paid"), callback_data="paid")]]))
    if data == "edu":
        return await q.message.reply_text(
            t(lang, "edu_info3", krw=EDU_PRICE_KRW, usd=EDU_PRICE_USD, n=EDU_DAYS, bank=BANK_INFO, overseas=OVERSEAS_INFO),
            reply_markup=KM([[B(t(lang, "btn_edu_paid"), callback_data="edu_paid")]]))
    if data == "edu_paid":
        upsert_user(uid, step="edu_start")
        return await q.message.reply_text(t(lang, "ask_edu_start"))
    if data == "paid":
        upsert_user(uid, step="depositor")
        return await q.message.reply_text(t(lang, "ask_depositor"))


async def send_terms(message, lang):
    await message.reply_text(t(lang, "terms"), reply_markup=KM([
        [B(t(lang, "btn_agree"), callback_data="agree")],
        [B(t(lang, "btn_disagree"), callback_data="disagree")]]))


def code_name(code):
    n = dict(all_codes()).get(code, "")
    return f"{code} {n}" if n and n != code else code


def picks_text():
    return " · ".join(code_name(c) for c in pick_codes())


def my_picks_text(u, lang):
    return t(lang, "my_picks", picks=picks_text())


def status_text(u, lang):
    if u["status"] == "trial":
        return t(lang, "status_trial", start=fmt_d(u["trial_start"]), end=fmt_d(u["trial_end"])) + \
            "\n" + t(lang, "my_symbols", codes=", ".join(member_codes(u)) or "-")
    if u["status"] == "paid" and (u["plan"] or "") == "edu":
        return t(lang, "status_edu", start=fmt_d(u["paid_start"]), end=fmt_d(u["paid_end"])) + \
            "\n" + t(lang, "my_symbols", codes=", ".join(member_codes(u)) or "-")
    if u["status"] == "paid":
        return t(lang, "status_paid", start=fmt_d(u["paid_start"]), end=fmt_d(u["paid_end"])) + \
            "\n" + t(lang, "my_symbols", codes=", ".join(member_codes(u)) or "-")
    if u["status"] in ("trial_pending", "pay_pending"):
        return t(lang, "status_pending")
    return t(lang, "status_none")


def who(u):
    return f"{u['name'] or '(이름 없음)'} @{u['username'] or '-'} (번호 {u['tg_id']})"


def phone_kb(lang):
    return ReplyKeyboardMarkup([[KeyboardButton(t(lang, "btn_share_phone"), request_contact=True)]],
                               resize_keyboard=True, one_time_keyboard=True)


def norm_phone(p):
    """번호 비교용: 숫자만, 한국 국가번호 82 는 0 으로 (+82 10-1234-5678 → 01012345678)."""
    d = "".join(ch for ch in str(p or "") if ch.isdigit())
    if d.startswith("82") and len(d) >= 11:
        d = "0" + d[2:].lstrip("0")
    return d


def phone_trial_used(uid, phone):
    """같은 번호로 다른 텔레그램 계정이 이미 체험을 받았거나 신청 중인지."""
    with db() as c:
        rows = c.execute("SELECT phone FROM users WHERE tg_id<>? AND phone IS NOT NULL AND phone<>'' AND "
                         "(trial_used=1 OR status IN ('trial_pending','trial','trial_ended'))", (uid,)).fetchall()
    return any(norm_phone(r["phone"]) == phone for r in rows)


async def on_contact(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    u = get_user(uid)
    if not (u and u["step"] == "phone"):
        return
    ct = update.message.contact
    if ct.user_id != uid:       # 다른 사람 연락처를 보낸 경우 (버튼은 항상 본인 번호를 보냄)
        lang = lang_of(uid)
        return await update.message.reply_text(t(lang, "phone_not_own"), reply_markup=phone_kb(lang))
    await got_phone(update, uid, ct.phone_number)


async def got_phone(update, uid, phone):
    lang = lang_of(uid)
    phone = norm_phone(phone)
    if phone_trial_used(uid, phone):
        upsert_user(uid, phone=phone, trial_used=1, step=None)
        await update.message.reply_text(t(lang, "phone_used"), reply_markup=ReplyKeyboardRemove())
        await update.message.reply_text(t(lang, "welcome"), reply_markup=menu(lang))
        return
    upsert_user(uid, phone=phone, service="picks", step="terms")
    await update.message.reply_text("✓", reply_markup=ReplyKeyboardRemove())
    await update.message.reply_text(t(lang, "svc_intro2", picks=picks_text()))
    await send_terms(update.message, lang)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    uid = update.effective_user.id
    # 운영자가 전달된 문의에 '답장'하면 회원에게 보냄
    if is_admin_id(uid) and msg.reply_to_message:
        with db() as c:
            r = c.execute("SELECT tg_id FROM relay WHERE admin_msg_id=?",
                          (msg.reply_to_message.message_id,)).fetchone()
        if r:
            await ctx.bot.send_message(r["tg_id"], msg.text)
            return await msg.reply_text("회원에게 보냈습니다.")
    if update.effective_chat.type != "private":
        return
    upsert_user(uid, username=update.effective_user.username or "")
    u = get_user(uid)
    lang = lang_of(uid)
    step = u["step"]
    if step == "name":
        upsert_user(uid, name=msg.text.strip()[:50], step="phone")
        return await msg.reply_text(t(lang, "ask_phone_btn"), reply_markup=phone_kb(lang))
    if step == "phone":     # 직접 입력한 번호는 본인 확인이 안 되므로 받지 않음
        return await msg.reply_text(t(lang, "phone_button_only"), reply_markup=phone_kb(lang))
    if step == "edu_start":
        txt = msg.text.strip()
        if txt.lower() in ("바로", "now", "지금", "today"):
            start = ""
        else:
            try:
                start = dt.date.fromisoformat(txt.replace(".", "-").replace("/", "-")).isoformat()
            except ValueError:
                return await msg.reply_text(t(lang, "bad_date"))
        upsert_user(uid, edu_start_req=start, step="edu_depositor")
        return await msg.reply_text(t(lang, "ask_depositor"))
    if step == "edu_depositor":
        upsert_user(uid, depositor=msg.text.strip()[:50], step=None)
        u = get_user(uid)
        await msg.reply_text(t(lang, "pay_requested"))
        return await admin_send(ctx, f"[ROF 교육비 입금 확인 요청]\n{who(u)}\n입금자명: {msg.text.strip()}\n"
                                     f"희망 시작일: {u['edu_start_req'] or '바로'}\n"
                                     f"수강료 {EDU_PRICE_KRW}원 / 해외 ${EDU_PRICE_USD}",
                                KM([[B("교육비 입금 확인", callback_data=f"adm:edu_ok:{uid}"),
                                     B("미확인", callback_data=f"adm:edu_no:{uid}")]]))
    if step == "depositor":
        upsert_user(uid, depositor=msg.text.strip()[:50], status="pay_pending" if u["status"] != "paid" else "paid",
                    step=None)
        await msg.reply_text(t(lang, "pay_requested"))
        return await admin_send(ctx, f"[입금 확인 요청]\n{who(u)}\n입금자명: {msg.text.strip()}\n"
                                     f"현재 상태: {u['status']}",
                                KM([[B("입금 확인", callback_data=f"adm:pay_ok:{uid}"),
                                     B("미확인", callback_data=f"adm:pay_no:{uid}")]]))
    if is_position_ask(msg.text):
        return await msg.reply_text(position_text(u, lang), reply_markup=menu(lang))
    await answer_question(update, ctx, u, lang)


# 회원이 이런 말을 쓰면 AI 없이 바로 현재 포지션을 보냄 (8개 언어)
POSITION_WORDS = ["포지션", "포지숀", "현재상태", "잔고", "평가손익", "지금상황",
                  "position", "pos", "현재가",
                  "ポジション", "建玉", "持仓", "仓位", "頭寸", "позиц", "posición", "posicion",
                  "stellung", "positionen"]


def is_position_ask(text):
    s = (text or "").lower().replace(" ", "")
    return len(s) <= 40 and any(w in s for w in POSITION_WORDS)


# ---------------------------------------------------------------- AI 상담
FAQ_TMPL = """You are the customer support assistant of Foket.com (포켓닷컴), a Korean system-trading signal service.
Facts:
- Service: one service, "Foket Signal" (포켓 시그널). Every member receives entry and exit signals for all 3 products
  Foket has selected, Korean and overseas futures alike, via this Telegram bot. Members do not pick products.
  Current 3 products: {picks}. Foket may change the 3 products at any time based on performance.
  If a member asks which products they receive, answer with exactly the current 3 products above.
  The old "Daily" (데일리) and "Select" (셀렉트) services no longer exist; every member, old or new, gets the same 3 products. Menu button 'My products' shows what they get.
- Free trial: {trial_days} trading days, starting the next trading day after approval, once per Telegram account.
  Apply with the 'Free trial' button (name, phone, agree to risk disclosure).
- Paid pass: {paid_days} trading days, KRW {price_krw} by Korean bank transfer or USD {price_usd} overseas. Use the 'Pay' button.
- ROF theory course (포켓 ROF 교육): KRW {edu_krw} (overseas USD {edu_usd}). Students get Foket Signal (3 products)
  for {edu_days} trading days from a start date they choose. Apply with the 'ROF course' menu button.
- Returns on the website are calculated on 3x the exchange margin as the invested capital (per 1 contract).
- Website: https://www.foket.com (track record). Results shown are the system's signal records, calculated per 1 contract. Never say they are 'not real-money', 'simulated' or 'not a real account'; if asked, just say they are signal results per 1 contract.
- Official Naver Cafe (Korean community: daily results, notices, ROF course): https://cafe.naver.com/kocana
- KakaoTalk open chat (Korean): https://open.kakao.com/o/gyTDkSne · Telegram channel (daily results): https://t.me/foketcenter
Rules:
- Reply in the user's language ({lang}), short and polite. Korean replies use the ~니다 style.
- Never promise or guarantee profits; never give personal investment advice.
- If the question is about a specific payment problem, refunds, complaints, partnerships, legal matters,
  or anything you cannot answer from the facts, reply with exactly: ESCALATE
"""


def faq_prompt(lang):
    return FAQ_TMPL.format(picks=picks_text(), trial_days=TRIAL_DAYS, paid_days=PAID_DAYS, price_krw=PRICE_KRW,
                           price_usd=PRICE_USD, edu_krw=EDU_PRICE_KRW, edu_usd=EDU_PRICE_USD, edu_days=EDU_DAYS,
                           lang=LANGS.get(lang, "Korean"))


async def answer_question(update, ctx, u, lang):
    text = update.message.text
    reply = None
    if ANTHROPIC_KEY:
        try:
            import anthropic
            client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_KEY)
            r = await client.messages.create(
                model=AI_MODEL, max_tokens=600, system=faq_prompt(lang),
                messages=[{"role": "user", "content": text}])
            reply = r.content[0].text.strip()
        except Exception as e:
            log.warning("AI failed: %s", e)
    if not reply or "ESCALATE" in reply:
        await admin_send(ctx, f"[문의 전달] {who(u)}\n{text}\n\n(이 메시지에 '답장'하면 회원에게 전달됩니다)", relay_uid=u["tg_id"])
        return await update.message.reply_text(t(lang, "forwarded"), reply_markup=menu(lang))
    await update.message.reply_text(reply, reply_markup=menu(lang))


# ---------------------------------------------------------------- 운영자 버튼
# 관리자(ADMIN_CHAT_ID) 말고도 모든 보고를 받고 버튼을 누를 수 있는 텔레그램 계정 (@아이디, 쉼표 구분).
# 그 계정이 봇에 /start 를 한 번 보내 두어야 봇이 번호를 압니다.
ADMIN_USERNAMES = [x.strip().lstrip("@").lower() for x in os.environ.get("ADMIN_USERNAMES", "kocana7").split(",") if x.strip()]


def admin_ids():
    """보고를 받는 텔레그램 번호: 관리자 + ADMIN_USERNAMES 계정"""
    ids = [ADMIN_ID] if ADMIN_ID else []
    if ADMIN_USERNAMES:
        try:
            with db() as c:
                for r in c.execute("SELECT tg_id, username FROM users WHERE username IS NOT NULL AND username != ''"):
                    if r["username"].lower() in ADMIN_USERNAMES and r["tg_id"] not in ids:
                        ids.append(r["tg_id"])
        except Exception as e:
            log.warning("admin_ids: %s", e)
    return ids


def is_admin_id(uid):
    return bool(uid) and uid in admin_ids()


async def send_admins(bot, text, relay_uid=None, **kw):
    """모든 관리자 계정에 같은 보고를 보냄. 버튼이 있으면 한 묶음으로 기록(한쪽에서 누르면 다른 쪽은 '처리됨').
    돌려주는 값: 첫 번째로 보낸 메시지(없으면 None)."""
    sent = []
    for uid in admin_ids():
        try:
            m = await bot.send_message(uid, text, **kw)
            sent.append(m)
        except Exception as e:
            log.warning("admin send failed %s: %s", uid, e)
    if not sent:
        if not ADMIN_ID:
            log.warning("ADMIN_CHAT_ID 없음: %s", text)
        return None
    with db() as c:
        if relay_uid:
            for m in sent:
                c.execute("INSERT OR REPLACE INTO relay VALUES(?,?)", (m.message_id, relay_uid))
        if kw.get("reply_markup") is not None and len(sent) > 1:
            g = f"{sent[0].chat_id}:{sent[0].message_id}"
            c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",
                      (f"grp:{g}", json.dumps([[m.chat_id, m.message_id] for m in sent])))
            for m in sent:
                c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (f"grpof:{m.chat_id}:{m.message_id}", g))
    return sent[0]


async def admin_send(ctx, text, markup=None, relay_uid=None):
    return await send_admins(ctx.bot, text, relay_uid=relay_uid, reply_markup=markup)


async def claim_button(q, ctx):
    """같은 보고를 여러 계정이 받았을 때 한 번만 처리. 이미 처리됐으면 False."""
    with db() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (f"grpof:{q.message.chat_id}:{q.message.message_id}",)).fetchone()
        if not r:
            return True
        g = r["v"]
        done = c.execute("SELECT v FROM settings WHERE k=?", (f"grpdone:{g}",)).fetchone()
        if done:
            await q.edit_message_text(q.message.text + f"\n\n(이미 처리됨: {done['v']})")
            return False
        who_ = "@" + q.from_user.username if q.from_user.username else "관리자"
        c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (f"grpdone:{g}", who_))
        msgs = json.loads((c.execute("SELECT v FROM settings WHERE k=?", (f"grp:{g}",)).fetchone() or {"v": "[]"})["v"])
    for chat_id, mid in msgs:
        if chat_id == q.message.chat_id and mid == q.message.message_id:
            continue
        try:
            await ctx.bot.edit_message_text(q.message.text + f"\n\n(다른 계정에서 처리: {who_})", chat_id=chat_id, message_id=mid)
        except Exception as e:
            log.info("group edit %s/%s: %s", chat_id, mid, e)
    return True


async def admin_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    _, act, uid = q.data.split(":")
    if act in ("rec_ok", "rec_no") and is_rec_approver(q.from_user.id):
        return await rec_button(q, ctx, act, uid)
    if not is_admin_id(q.from_user.id):
        return
    if act not in ("notice_go", "notice_no") and not await claim_button(q, ctx):
        return
    if act in ("notice_go", "notice_no"):
        return await notice_button(q, ctx, act, uid)
    if act == "kakao_ok":
        return await kakao_button(q, ctx, uid)
    if act in ("rec_ok", "rec_no"):
        return await rec_button(q, ctx, act, uid)
    uid = int(uid)
    u = get_user(uid)
    lang = lang_of(uid)
    today = today_kst()
    if act == "trial_ok":
        if u["status"] != "trial_pending":
            return await q.edit_message_text(q.message.text + f"\n\n(이미 처리됨: {u['status']})")
        s = next_trading(today)
        e = add_trading(s, TRIAL_DAYS)
        upsert_user(uid, status="trial", trial_used=1, trial_start=s.isoformat(), trial_end=e.isoformat())
        await ctx.bot.send_message(uid, t(lang, "trial_approved", start=s, end=e, n=TRIAL_DAYS), reply_markup=menu(lang))
        return await q.edit_message_text(q.message.text + f"\n\n✅ 승인 ({s} ~ {e})")
    if act == "trial_no":
        upsert_user(uid, status="rejected")
        await ctx.bot.send_message(uid, t(lang, "trial_rejected"))
        return await q.edit_message_text(q.message.text + "\n\n❌ 거절")
    if act == "pay_ok":
        # 이용 중이면 끝난 다음 거래일부터 이어서, 아니면 다음 거래일부터
        if u["status"] == "paid" and u["paid_end"] and dt.date.fromisoformat(u["paid_end"]) >= today:
            s = next_trading(dt.date.fromisoformat(u["paid_end"]))
            start_keep = u["paid_start"]
        else:
            s = next_trading(today)
            start_keep = s.isoformat()
        e = add_trading(s, PAID_DAYS)
        upsert_user(uid, status="paid", paid_start=start_keep, paid_end=e.isoformat(), notified="")
        await ctx.bot.send_message(uid, t(lang, "paid_ok", start=s, end=e, n=PAID_DAYS), reply_markup=menu(lang))
        return await q.edit_message_text(q.message.text + f"\n\n✅ 입금 확인 ({s} ~ {e})")
    if act == "edu_ok":
        s = next_trading(today)
        if u["edu_start_req"]:
            want = dt.date.fromisoformat(u["edu_start_req"])
            if want > today:
                s = want if is_trading(want) else next_trading(want)
        e = add_trading(s, EDU_DAYS)
        # 이용 중인 유료권이 더 늦게 끝나면 그 날짜를 유지
        if u["status"] == "paid" and u["paid_end"] and dt.date.fromisoformat(u["paid_end"]) > e:
            e = dt.date.fromisoformat(u["paid_end"])
        upsert_user(uid, status="paid", plan="edu", paid_start=s.isoformat(), paid_end=e.isoformat(), notified="",
                    service=u["service"] or "picks")
        await ctx.bot.send_message(uid, t(lang, "edu_ok3", start=s, end=e, n=EDU_DAYS), reply_markup=menu(lang))
        return await q.edit_message_text(q.message.text + f"\n\n✅ ROF 교육회원 ({s} ~ {e}, {EDU_DAYS}거래일)")
    if act == "edu_no":
        return await q.edit_message_text(q.message.text + "\n\n⏸ 미확인 (회원에게는 따로 알리지 않음)")
    if act == "pay_no":
        if u["status"] == "pay_pending":
            upsert_user(uid, status="trial_ended" if u["trial_used"] else "new")
        return await q.edit_message_text(q.message.text + "\n\n⏸ 미확인 (회원에게는 따로 알리지 않음)")


# ---------------------------------------------------------------- 종목·신호·포지션
# 엑셀 '봇' 표: 한 줄 = 한 종목. A열 종목코드, B열 종목명, C~G열 정보(포지션, 진입가, 현재가, 평가손익, 진입시간),
# H열에 Y = 오늘 데일리 시그널 종목 (해외 1 + 한국 1).
# 봇은 줄 위치가 아니라 A열 코드로 종목을 알아보므로 줄을 더하거나 순서를 바꿔도 됩니다.
def split_codes(s):
    return [c.strip().upper() for c in (s or "").split(",") if c.strip()]


def all_codes():
    """[(코드, 종목명)] 엑셀이 보낸 모든 종목."""
    with db() as c:
        rows = c.execute("SELECT code, data FROM positions ORDER BY rowid").fetchall()
    out = []
    for r in rows:
        d = json.loads(r["data"])
        out.append((r["code"], d[1] if len(d) > 1 else ""))
    return out


def daily_codes():
    with db() as c:
        return [r["code"] for r in c.execute("SELECT code FROM positions WHERE daily=1 ORDER BY rowid")]


def member_codes(u):
    """회원이 받는 종목 = 포켓 시그널 3종목(picks.json). 모든 회원 같음 (크림슨 12/25)"""
    return pick_codes()


def is_active(u):
    today = today_kst().isoformat()
    s, e = (u["trial_start"], u["trial_end"]) if u["status"] == "trial" else (u["paid_start"], u["paid_end"])
    return u["status"] in ("trial", "paid") and bool(s and e and s <= today <= e)


def active_members(code=None):
    """code 종목을 받는 이용 중 회원. code가 없거나 ALL이면 이용 중 회원 전체."""
    with db() as c:
        rows = c.execute("SELECT * FROM users WHERE status IN ('trial','paid')").fetchall()
    code = (code or "").upper()
    return [u for u in rows if is_active(u) and (code in ("", "ALL") or code in member_codes(u))]


# ---------------------------------------------------------------- 문제 감지 → Sean님께 바로 알림
KNOWN_CODES = {"K200", "NQ", "6E", "GC", "ES", "CL", "NG", "HHI", "ZW", "SIL", "ZS", "ZC", "6M", "6N",
               "6J", "NKD", "6A", "6B", "UB", "HG", "HSI"}
SRC_SEEN = {}            # 엑셀 파일 이름 → 마지막으로 표가 들어온 시각
SRC_DAILY = {}           # 엑셀 파일 이름 → 그 파일이 데일리로 표시한 종목 코드
LAST_POS = {}            # (파일, 종목) → 표에서 마지막으로 본 포지션
POS_WAIT = {}            # (파일, 종목) → (새 포지션, 바뀐 시각, 이름): 신호가 오는지 지켜보는 중
NO_SIGNAL_SEC = 90       # 표의 포지션이 바뀐 뒤 이 시간 안에 신호가 안 오면 알림
FLICKER_SEC = 20         # 표에서 이 시간(초) 안에 다시 바뀐 포지션은 깜빡임으로 봄 (표는 10초마다, 엑셀은 12초 넘게 유지돼야 신호)
SRC_DOWN = set()         # 끊김을 이미 알린 파일
ALERTED = {}             # 알림 내용 → 마지막으로 알린 시각 (같은 알림은 하루 한 번)
FEED_GAP_MIN = 5         # 거래 시간에 엑셀 표가 이만큼(분) 안 들어오면 알림


async def alert_admin(app, key, text, once_per_day=True):
    now = dt.datetime.now(KST)
    last = ALERTED.get(key)
    if once_per_day and last and (now - last).total_seconds() < 86400:
        return
    ALERTED[key] = now
    log.warning("alert: %s", text)
    await send_admins(app.bot, "[점검 알림] " + text)


def signal_problems(code, text):
    """신호 문장에서 회원이 보면 이상한 부분을 찾음."""
    p = []
    if not code:
        p.append("종목 코드가 비어 있습니다")
    elif code not in KNOWN_CODES:
        p.append(f"봇이 모르는 종목 코드입니다: {code}")
    if "#" in text and any(e in text.upper() for e in ("#N/A", "#VALUE", "#REF", "#DIV", "#NAME", "#NUM", "#NULL")):
        p.append("엑셀 오류값(#N/A 등)이 들어 있습니다")
    if "] " in text and text.split("] ", 1)[0].strip("[ ").strip() in ("", code):
        p.append("종목 이름이 비어 있습니다")
    # 빈 값은 매크로가 "-" 하나로 보냄. "-1,000" 같은 손실 금액은 빈 값이 아님
    if re.search(r" (진입|전환) -(\s|\(|$)", text):
        p.append("진입가가 비어 있습니다 (엑셀 F열)")
    if re.search(r"청산손익 -(\s|\(|$)", text):
        p.append("청산손익이 비어 있습니다 (엑셀 I열)")
    return p


# 감시 시간 = 우리가 거래하는 거래소 시간을 모두 덮는 구간 (KST)
#   CME(골드·S&P500·나스닥·원유·실버 등): 시카고 17:00 ~ 다음 날 16:00 → 겨울 08:00~07:00, 여름(미국 서머타임) 07:00~06:00
#   한국선물(코스피200): 주간 08:45~15:45, 야간 18:00~05:00 / 홍콩(HSI): 10:15~17:30, 야간 18:15~04:00
#   → CME 세션이 나머지를 모두 덮으므로 CME 개장~마감을 기준으로 씀. 미국 서머타임은 자동 반영.
CME_TZ = ZoneInfo("America/Chicago")
CME_OPEN = dt.time(17, 0)      # 시카고 시각, 전날
CME_CLOSE = dt.time(16, 0)     # 시카고 시각
FEED_REMIND_MIN = int(os.environ.get("FEED_REMIND_MIN", "60"))   # 끊김이 이어지면 이 간격(분)으로 다시 알림
FEED_FORGET_DAYS = 7           # 이 기간 표가 한 번도 안 온 엑셀 파일은 감시 목록에서 뺌 (주말 넘어 월요일 아침도 지켜보게)
FEED_LOADED = False            # 봇 재시작 뒤 DB에서 엑셀 상태를 한 번 불러옴
FEED_SAVED = {}                # 엑셀 파일 → DB에 마지막으로 저장한 시각 (1분에 한 번만 저장)
FEED_REMINDED = {}             # 엑셀 파일 → 마지막 끊김 알림 시각


def feed_session(now):
    """지금 속한 거래 세션 (시작, 끝) KST. 거래 시간이 아니면 None.
    세션 이름 = 시작하는 날(KST). 그날이 주말이거나 holidays.txt 에 있으면 감시 안 함."""
    for d in (now.date(), now.date() - dt.timedelta(days=1)):
        start = dt.datetime.combine(d - dt.timedelta(days=1), CME_OPEN, tzinfo=CME_TZ).astimezone(KST)
        end = dt.datetime.combine(d, CME_CLOSE, tzinfo=CME_TZ).astimezone(KST)
        if start <= now < end and is_trading(start.date()):
            return start, end
    return None


def in_feed_hours(now):
    return feed_session(now) is not None


def feed_window_start(now):
    """지금 거래 시간이 시작된 시각."""
    w = feed_session(now)
    return w[0] if w else now


def feed_load():
    """봇이 다시 켜져도(배포·재시작) 엑셀 파일 목록과 끊김 상태를 이어서 지켜보게 DB에서 불러옴."""
    global FEED_LOADED
    if FEED_LOADED:
        return
    FEED_LOADED = True
    try:
        seen = json.loads(kget("feed_seen", "{}") or "{}")
        for src, at in seen.items():
            if src not in SRC_SEEN:
                SRC_SEEN[src] = dt.datetime.fromisoformat(at)
        for src in json.loads(kget("feed_down", "[]") or "[]"):
            if src in SRC_SEEN:
                SRC_DOWN.add(src)
                FEED_REMINDED.setdefault(src, dt.datetime.now(KST))   # 재시작 직후 같은 끊김을 또 알리지 않게
    except Exception as e:
        log.warning("feed_load: %s", e)


def feed_save(force=False):
    now = dt.datetime.now(KST)
    if not force and FEED_SAVED.get("_") and (now - FEED_SAVED["_"]).total_seconds() < 60:
        return
    FEED_SAVED["_"] = now
    try:
        kset("feed_seen", json.dumps({k: v.isoformat(timespec="seconds") for k, v in SRC_SEEN.items()}, ensure_ascii=False))
        kset("feed_down", json.dumps(sorted(SRC_DOWN), ensure_ascii=False))
    except Exception as e:
        log.warning("feed_save: %s", e)


def src_family(src):
    """엑셀 파일 이름에서 숫자·확장자를 뺀 이름. '통합5.xlsm' 과 '통합6.xlsm' 은 같은 파일(이름만 바뀜)로 봄."""
    base = re.sub(r"\.xl\w*$", "", str(src or "").strip(), flags=re.I)
    return re.sub(r"[\d\s_\-().]+", "", base).lower()


def feed_forget_renamed(src, now_dt):
    """같은 엑셀 파일의 예전 이름(숫자만 다른 이름)은 감시 목록에서 뺌.
    예: '통합5' → '통합6', '키움8' → '키움9'. 새 이름이 봇 재시작 전부터 들어오고 있었어도 정리되게,
    새 이름이 처음인지와 관계없이 매번 확인함. 예전 이름이 아직 표를 보내는 중(2분 안)이면 두 파일을 함께 켠 것이므로 그대로 둠."""
    fam = src_family(src)
    if not fam:
        return []
    gone = [s for s, at in list(SRC_SEEN.items())
            if s != src and src_family(s) == fam and (now_dt - at).total_seconds() > 120]
    for s in gone:
        SRC_SEEN.pop(s, None)
        SRC_DOWN.discard(s)
        FEED_REMINDED.pop(s, None)
        SRC_DAILY.pop(s, None)
    return gone


# 더 이상 쓰지 않는 엑셀 파일 이름(확장자 빼고). 이 이름은 감시하지 않고 끊김 알림도 보내지 않음
# (2026-12-14 크림슨 지시: 통합5·키움8 / 2026-12-22: 통합6 은 봇을 끄고 값만 키움9 로 넘기므로 감시 안 함)
# 파일 이름 끝이 이 이름이면 같은 파일로 봄: '통합6' 은 'ROF 666 통합6.xlsb' 와도 맞고, '통합60' 과는 안 맞음
FEED_IGNORE = {x.strip().lower() for x in os.environ.get("FEED_IGNORE", "통합5,키움8,통합6").split(",") if x.strip()}


def feed_ignored(src):
    base = re.sub(r"\.xl\w*$", "", str(src or "").strip(), flags=re.I).strip().lower()
    return any(base == x or base.endswith(" " + x) for x in FEED_IGNORE)


def feed_forget_all_renamed(now_dt):
    """감시 목록 전체에서: 같은 계열의 더 최근 파일이 있으면 예전 이름은 뺌."""
    gone = [s for s in list(SRC_SEEN) if feed_ignored(s)]
    for s in gone:
        SRC_SEEN.pop(s, None)
        SRC_DOWN.discard(s)
        FEED_REMINDED.pop(s, None)
        SRC_DAILY.pop(s, None)
    for src, at in sorted(SRC_SEEN.items(), key=lambda x: x[1], reverse=True):
        if src in SRC_SEEN and (now_dt - at).total_seconds() <= 120:
            gone += feed_forget_renamed(src, now_dt)
    return gone


async def feed_mark_seen(app, src, now_dt):
    """엑셀 표가 들어올 때마다: 끊겼던 파일이면 복구 알림. 이름이 바뀐 파일이면 예전 이름은 감시에서 뺌."""
    feed_load()
    if feed_ignored(src):      # 쓰지 않는 예전 파일: 감시하지 않음
        return
    gone = feed_forget_renamed(src, now_dt)
    if gone:
        await alert_admin(app, f"rename:{src}", f"ℹ️ 엑셀 파일 이름이 바뀌었습니다: '{', '.join(gone)}' → '{src}'. "
                          "새 이름으로 계속 지켜봅니다 (예전 이름 끊김 알림은 이제 오지 않습니다).", once_per_day=False)
        feed_save(force=True)
    if src in SRC_DOWN:
        SRC_DOWN.discard(src)
        FEED_REMINDED.pop(src, None)
        last = SRC_SEEN.get(src)
        mins = int((now_dt - last).total_seconds() / 60) if last else 0
        ws = feed_window_start(now_dt)
        if last and last < ws:     # 장 시작 전부터 꺼져 있었음: 장 시작부터 센 시간
            mins = int((now_dt - ws).total_seconds() / 60)
            note = f" (장 시작 {ws:%H:%M} 뒤 {mins}분 만에 들어옴)."
        else:
            note = f" (마지막 {last:%H:%M:%S} → 지금 {now_dt:%H:%M:%S}, 약 {mins}분 끊김)." if last else "."
        await alert_admin(app, f"up:{src}:{now_dt:%H%M}", f"✅ 복구: 엑셀 '{src}' 표가 다시 들어옵니다" + note,
                          once_per_day=False)
        SRC_SEEN[src] = now_dt
        feed_save(force=True)
        return
    SRC_SEEN[src] = now_dt
    feed_save()


async def feed_watch_job(ctx: ContextTypes.DEFAULT_TYPE):
    """1분마다: 거래 시간에 엑셀 파일별로 표가 FEED_GAP_MIN분 넘게 안 들어오면 알림.
    끊김은 한 번 알리고, 이어지면 FEED_REMIND_MIN분마다 다시 알림. 다시 들어오면 복구 알림(http_position)."""
    feed_load()
    now = dt.datetime.now(KST)
    changed = bool(feed_forget_all_renamed(now))   # 이름이 바뀐 예전 엑셀 파일은 끊김 알림 없이 정리
    for src, at in list(SRC_SEEN.items()):
        if (now - at).days >= FEED_FORGET_DAYS:
            SRC_SEEN.pop(src, None)
            SRC_DOWN.discard(src)
            FEED_REMINDED.pop(src, None)
            changed = True
            continue
        if not in_feed_hours(now):
            continue
        since = max(at, feed_window_start(now))       # 장 시작 전 마지막 기록이면 장 시작부터 셈
        gap = (now - since).total_seconds() / 60
        if gap < FEED_GAP_MIN:
            continue
        last_alert = FEED_REMINDED.get(src)
        if src in SRC_DOWN and last_alert and (now - last_alert).total_seconds() < FEED_REMIND_MIN * 60:
            continue
        first = src not in SRC_DOWN
        SRC_DOWN.add(src)
        FEED_REMINDED[src] = now
        changed = True
        if at < feed_window_start(now):
            head = f"⚠️ 장이 열렸는데 엑셀 '{src}' 표가 아직 안 들어옵니다 (마지막 {at:%m-%d %H:%M})."
        else:
            head = f"⚠️ 엑셀 '{src}' 에서 {int((now - at).total_seconds() / 60)}분째 표가 들어오지 않습니다 (마지막 {at:%H:%M:%S})."
        await alert_admin(ctx.application, f"down:{src}:{now:%m%d%H%M}",
                          ("" if first else "[계속] ") + head +
                          " 이 파일의 신호와 포지션 조회가 멈춰 있습니다. 엑셀과 StartFoketBot 을 확인해 주세요."
                          + ("" if first else f" (복구될 때까지 {FEED_REMIND_MIN}분마다 알림)"),
                          once_per_day=False)
    if changed:
        feed_save(force=True)


def feed_status_text():
    feed_load()
    now = dt.datetime.now(KST)
    if not SRC_SEEN:
        return "엑셀 표가 아직 한 번도 들어오지 않았습니다. 엑셀에서 StartFoketBot 을 실행해 주세요."
    lines = [f"엑셀 표 수신 상태 ({now:%m-%d %H:%M}, 거래 시간 {'중' if in_feed_hours(now) else '아님'})"]
    for src, at in sorted(SRC_SEEN.items(), key=lambda x: x[1], reverse=True):
        mins = int((now - at).total_seconds() / 60)
        mark = "❌ 끊김" if src in SRC_DOWN else ("✅" if mins < FEED_GAP_MIN else "⏸")
        lines.append(f"{mark} {src}: 마지막 {at:%m-%d %H:%M:%S} ({mins}분 전)")
    w = feed_session(now)
    lines.append((f"이번 거래 시간 {w[0]:%m-%d %H:%M} ~ {w[1]:%m-%d %H:%M}. " if w else "") +
                 f"거래 시간(CME 개장~마감, 한국선물·홍콩 포함)에 {FEED_GAP_MIN}분 넘게 안 들어오면 알림, "
                 f"이어지면 {FEED_REMIND_MIN}분마다 다시, 들어오면 복구 알림.")
    return "\n".join(lines)


async def cmd_feed(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if is_admin_id(update.effective_user.id):
        await update.message.reply_text(feed_status_text())


async def broadcast_signal(app, code, text):
    sent = failed = 0
    for u in active_members(code):
        head = t(u["lang"], "signal_head")
        try:
            await app.bot.send_message(u["tg_id"], f"{head}\n{text}", protect_content=True)
            sent += 1
        except Exception as e:
            failed += 1
            log.warning("signal to %s failed: %s", u["tg_id"], e)
        await asyncio.sleep(0.05)  # 텔레그램 초당 전송 제한
    if failed:
        await alert_admin(app, f"fail:{code}:{text}", f"신호를 {failed}명에게 보내지 못했습니다 (성공 {sent}명). "
                          f"회원이 봇을 차단했거나 텔레그램 오류일 수 있습니다.\n{text}", once_per_day=False)
    with db() as c:
        c.execute("INSERT INTO signals(at, service, text, sent) VALUES(?,?,?,?)",
                  (dt.datetime.now(KST).isoformat(timespec="seconds"), code or "ALL", text, sent))
    if ADMIN_ID:   # Sean님께도 사본: 신호가 실제로 나갔는지 바로 확인
        try:
            await send_admins(app.bot, f"[신호 발송 · {code or 'ALL'} · {sent}명]\n{text}")
        except Exception as e:
            log.warning("signal copy to admin failed: %s", e)
    return sent


def position_text(u, lang):
    """회원이 받는 종목의 현재 정보(엑셀 표의 해당 줄)만 보여 줌. 운영자는 전체."""
    is_admin = is_admin_id(u["tg_id"])
    if not is_admin and not is_active(u):
        return t(lang, "members_only")
    codes = [c for c, _ in all_codes()] if is_admin else member_codes(u)
    with db() as c:
        rows = {r["code"]: r for r in c.execute("SELECT * FROM positions")}
    rows = [rows[c] for c in codes if c in rows]
    if not rows:
        return t(lang, "position_none")
    labels = json.loads(os.environ.get("POSITION_LABELS", "[]") or "[]")
    at = max(dt.datetime.fromisoformat(r["at"]) for r in rows)
    lines = [t(lang, "position_head", at=at.strftime("%m-%d %H:%M:%S"))]
    for r in rows:
        d = json.loads(r["data"])
        lines.append("")
        lines.append(f"■ {d[0]}" + (f" {d[1]}" if len(d) > 1 and d[1] else ""))
        for i in range(2, len(d)):
            if str(d[i]).strip() == "" or i >= DAILY_COL:   # 데일리 표시 열과 그 뒤(J열 장중 최저)는 회원에게 안 보임
                continue
            lab = labels[i] if i < len(labels) and labels[i] else ""
            lines.append(f"  {lab}: {d[i]}" if lab else f"  {d[i]}")
    age = (dt.datetime.now(KST) - at).total_seconds() / 60
    if not is_trading(dt.date.fromisoformat(trading_day_of(dt.datetime.now(KST)))):   # 휴장·신호 쉬는 날: 엑셀이 꺼져 있음
        lines.append("")
        lines.append(t(lang, "position_rest"))
    elif age > int(os.environ.get("POSITION_STALE_MIN", "5")):
        lines.append("")
        lines.append(t(lang, "position_stale", min=int(age)))
    return "\n".join(lines)


async def read_body(request):
    try:
        return await request.json()
    except Exception:
        return dict(await request.post())


def row_weight(cells):
    """2 = 포지션 있음, 1 = 포지션은 없지만 청산손익이 있음, 0 = 빈 줄"""
    if len(cells) > 2 and cells[2] in ("매수", "매도"):
        return 2
    pnl = cells[6] if len(cells) > 6 else ""
    return 1 if any(ch in "123456789" for ch in pnl) else 0     # "-", "0", "0원 ($0)" 은 빈 값


def watch_positions(src, rows, now_dt):
    """표에 들어온 포지션 변화를 기록하고, 신호가 따라오지 않으면 알릴 것을 돌려줌.
    엑셀 매크로가 신호를 못 보내도(시트 연결, 깜빡임 등) 표만으로 알아챌 수 있게."""
    alerts = []
    with db() as c:
        for r in rows[:200]:
            if not isinstance(r, list) or len(r) < 3 or not str(r[0]).strip():
                continue
            code, name, pos = str(r[0]).strip().upper(), str(r[1]).strip(), str(r[2]).strip() or "없음"
            if is_k200(code, name):
                code, name = "K200", "코스피200"
            if is_placeholder(name):
                continue
            key = (src, code)
            old = LAST_POS.get(key)
            LAST_POS[key] = pos
            if old is not None and old != pos:
                c.execute("INSERT INTO pos_log VALUES(?,?,?,?,?)", (now_dt.isoformat(timespec="seconds"), src, code, name, pos))
                prev = POS_WAIT.get(key)
                # 바로 앞 변화가 FLICKER_SEC 안에 다시 바뀌었으면 깜빡임: 깜빡이기 전 값을 기준으로 지켜봄
                # (예: 없음 → 매수 10초 → 없음 은 "매수 → 없음" 이 아니라 "없음 그대로". 엑셀도 12초 미만은 신호를 안 보냄)
                base = prev[3] if prev and (now_dt - prev[1]).total_seconds() < FLICKER_SEC else old
                POS_WAIT[key] = (pos, now_dt, name, base)
            w = POS_WAIT.get(key)
            if not w:
                continue
            if w[0] != pos:                    # 다시 바뀜(깜빡임): 새 값으로 다시 지켜봄
                POS_WAIT[key] = (pos, now_dt, name, w[3])
                continue
            if (now_dt - w[1]).total_seconds() < NO_SIGNAL_SEC:
                continue
            POS_WAIT.pop(key, None)
            if w[3] == pos:                    # 잠깐 깜빡였다가 원래대로: 신호 필요 없음
                continue
            got = c.execute("SELECT 1 FROM signals WHERE service=? AND at>=?",
                            (code, (w[1] - dt.timedelta(seconds=30)).isoformat(timespec="seconds"))).fetchone()
            if not got:
                alerts.append(f"엑셀 '{src}' 표에서 {name}({code}) 포지션이 {w[3]} → {pos}(으)로 바뀐 지 "
                              f"{NO_SIGNAL_SEC}초가 지났는데 신호가 오지 않았습니다 (바뀐 시각 {w[1]:%H:%M:%S}). "
                              "회원에게 신호가 나가지 않았을 수 있습니다.")
        c.execute("DELETE FROM pos_log WHERE at < ?", ((now_dt - dt.timedelta(days=14)).isoformat(timespec="seconds"),))
    return alerts


KRW_PER_USD = 1420   # 코스피200 손익 원화 환산 (엑셀 매크로와 같은 고정 환율)
K200_NAME_RE = re.compile(r"^F\s?\d{4,6}$")   # 키움 종목 이름 "F 2612" = 코스피200 선물 12월물


def is_k200(code, name=""):
    code = (code or "").strip().upper()
    name = (name or "").strip().upper()
    return code == "K200" or bool(K200_NAME_RE.match(code)) or bool(K200_NAME_RE.match(name)) or "코스피" in name


def k200_money(text):
    """달러로만 적힌 코스피200 손익을 '원 (달러)'로. 이미 원화가 있으면 그대로."""
    text = str(text)
    if "원" in text:
        return text

    def one(m):
        usd = float(m.group(2).replace(",", "")) * (-1 if m.group(1) else 1)
        won = round(usd * KRW_PER_USD / 1000) * 1000
        return f"{won:,.0f}원 ({m.group(0)})"
    return re.sub(r"(-)?\$([\d,]+(?:\.\d+)?)", one, text)


def fix_k200_row(cells):
    """엑셀 매크로가 코스피200을 다른 이름(F 2612 등)으로 보내도 K200으로 맞춤."""
    if len(cells) < 2 or cells[0] == "K200" or not is_k200(cells[0], cells[1]):
        return cells
    cells = list(cells)
    cells[0], cells[1] = "K200", "코스피200"
    for i in (4, 6, 8):                     # G 현재 평가손익, I 청산손익, J 장중 최저
        if len(cells) > i and cells[i]:
            cells[i] = k200_money(cells[i])
    return cells


def is_placeholder(name):
    """예비1~4, 안내 문구, 0만 보이는 빈 칸 같은 줄은 종목이 아님"""
    name = (name or "").strip()
    if name in ("", "0", "-", "#N/A"):   # 비어 있는 데일리 칸(수식이 0을 보여 줌)
        return True
    return name.startswith("예비") or "택1" in name.replace(" ", "").replace("\u00a0", "")


def drop_placeholder_rows(c):
    """예전에 저장된 안내 문구 줄도 표에서 지움 (회원 메뉴·데일리 종목에 보이지 않게)"""
    for r in c.execute("SELECT code, data FROM positions").fetchall():
        try:
            d = json.loads(r["data"])
            name = d[1] if len(d) > 1 else ""
        except Exception:
            name = ""
        if is_placeholder(name) or is_placeholder(r["code"]):
            c.execute("DELETE FROM positions WHERE code=?", (r["code"],))


def keep_other_file(c, cells, src, now_dt):
    """엑셀 1·2번이 같은 종목 줄을 함께 보낼 때: 한 종목은 한 파일에서만 거래하므로,
    다른 파일이 최근 60초 안에 보낸 줄이 더 많은 정보(포지션, 청산손익)를 담고 있으면 그 값을 지킴."""
    if not src:
        return False
    r = c.execute("SELECT data, src, at FROM positions WHERE code=?", (cells[0],)).fetchone()
    if not r or not r["src"] or r["src"] == src:
        return False
    try:
        old = json.loads(r["data"])
        age = (now_dt - dt.datetime.fromisoformat(r["at"])).total_seconds()
    except Exception:
        return False
    return age < 60 and row_weight(old) > row_weight(cells)


PNL_DAY_CUTOFF_H = int(os.environ.get("PNL_DAY_CUTOFF_H", "7"))   # KST 이 시각 전은 전날 거래일로 봄 (해외선물 아침 마감)


def trading_day_of(now_dt):
    """06:50 에 읽으면 전날 거래일. 실적 기록 날짜(records.json date)와 같은 기준."""
    return (now_dt - dt.timedelta(hours=PNL_DAY_CUTOFF_H)).date().isoformat()


def money_num(text, krw):
    """'1,560,000원 ($1,099)' → 1560000 (원), '-$1,110' → -1110 (달러). 숫자가 없으면 None."""
    text = str(text or "").strip()
    if krw:
        m = re.search(r"(-?)\s*([\d,]+(?:\.\d+)?)\s*원", text)
        if m:
            return float(m.group(2).replace(",", "")) * (-1 if m.group(1) else 1)
    m = re.search(r"(-?)\s*\$?\s*([\d,]+(?:\.\d+)?)", text)
    if not m or not any(ch.isdigit() for ch in m.group(2)):
        return None
    v = float(m.group(2).replace(",", "")) * (-1 if m.group(1) else 1)
    if krw and "$" in text:
        v = round(v * KRW_PER_USD / 1000) * 1000
    return v


def record_pnl(c, cells, daily, now_dt, src):
    """엑셀 표 한 줄로 그 거래일의 청산손익(I열)과 장중 최저(J열)를 갱신.
    J열이 없을 때를 위해 청산손익+평가손익의 최저(min_total)도 계산해 둠."""
    code = cells[0]
    krw = code == "K200"
    pnl = money_num(cells[6], krw) if len(cells) > 6 else None
    cur = money_num(cells[4], krw) if len(cells) > 4 else None
    total = (pnl or 0) + (cur or 0)
    jtext = cells[8] if len(cells) > 8 else ""      # J열 장중 최저 (데일리 표시 Y 다음 칸)
    jmin = money_num(jtext, krw)
    day = trading_day_of(now_dt)
    r = c.execute("SELECT min_total, pnl, min_sheet, src FROM pnl_day WHERE day=? AND code=?", (day, code)).fetchone()
    # 한 종목은 한 엑셀에서만 거래함. 그 엑셀이 잠시 멈춘 사이 다른 엑셀의 빈 줄($0)이 그날 값을 지우지 않게 (12/3 골드·S&P 0 사고)
    if r is not None and src and r["src"] and r["src"] != src and not pnl and not jmin and (r["pnl"] or r["min_sheet"]):
        return
    mn = total if r is None or r["min_total"] is None else min(r["min_total"], total)
    c.execute("INSERT OR REPLACE INTO pnl_day(day, code, name, daily, pnl, pnl_text, min_total, min_sheet, min_text, cur, last_at, src) "
              "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
              (day, code, cells[1] if len(cells) > 1 else "", daily, pnl, cells[6] if len(cells) > 6 else "",
               mn, jmin, jtext, "KRW" if krw else "USD", now_dt.isoformat(timespec="seconds"), src))
    c.execute("DELETE FROM pnl_day WHERE day < ?", ((now_dt - dt.timedelta(days=60)).date().isoformat(),))


async def http_position(request):
    """엑셀이 표 전체를 몇 초마다 보냄: {"key":..., "rows":[["NQ","미니나스닥","매수",...,"Y"], ...]}"""
    d = await read_body(request)
    if not SIGNAL_KEY or d.get("key") != SIGNAL_KEY:
        return web.json_response({"ok": False, "error": "bad key"}, status=403)
    rows = d.get("rows")
    if rows is None and isinstance(d.get("cells"), list):
        rows = [d["cells"]]
    if not isinstance(rows, list):
        return web.json_response({"ok": False, "error": "rows"}, status=400)
    now_dt = dt.datetime.now(KST)
    now = now_dt.isoformat(timespec="seconds")
    src = str(d.get("src", ""))[:100]
    app = request.app["tg"]
    if src:
        await feed_mark_seen(app, src, now_dt)
    unknown = []
    n = 0
    # 데일리 표시는 두 엑셀 파일을 합쳐서 봄: 데일리 종목이 2번 파일에만 있어도, 포지션은 1번 파일 줄이 지켜져도 데일리로 남게
    mine = set()
    for r in rows[:200]:
        if isinstance(r, list) and len(r) > DAILY_COL and str(r[0]).strip() and \
                str(r[DAILY_COL]).strip().upper() in ("Y", "O", "1", "데일리"):
            mine.add("K200" if is_k200(str(r[0]), str(r[1]) if len(r) > 1 else "") else str(r[0]).strip().upper())
    SRC_DAILY[src] = mine
    daily_codes = set()
    for s2, codes in SRC_DAILY.items():
        seen = SRC_SEEN.get(s2)
        if s2 == src or (seen and (now_dt - seen).total_seconds() < 60):
            daily_codes |= codes
    with db() as c:
        if d.get("full", True):
            c.execute("DELETE FROM positions")   # 표에서 지운 종목은 봇에서도 지움
        for r in rows[:200]:
            if not isinstance(r, list) or not r or not str(r[0]).strip():
                continue
            cells = [str(x)[:200] for x in r[:12]]
            cells[0] = cells[0].strip().upper()
            cells = fix_k200_row(cells)
            name = cells[1].strip() if len(cells) > 1 else ""
            if is_placeholder(name):   # 빈 자리·안내 문구 줄은 종목이 아님
                continue
            if cells[0] not in KNOWN_CODES:
                unknown.append(f"{name} → {cells[0]}")
            daily = 1 if cells[0] in daily_codes else 0
            if keep_other_file(c, cells, src, now_dt):
                continue
            c.execute("INSERT OR REPLACE INTO positions(code, data, daily, at, src) VALUES(?,?,?,?,?)",
                      (cells[0], json.dumps(cells, ensure_ascii=False), daily, now, src))
            try:
                record_pnl(c, cells, daily, now_dt, src)
            except Exception as e:
                log.warning("record_pnl failed: %s", e)
            n += 1
        # 엑셀에서 10분 넘게 다시 오지 않은 줄(지운 종목, 예전 이름)은 정리. 엑셀이 꺼져 있을 때는 이 요청 자체가 없으므로 지워지지 않음
        old = (now_dt - dt.timedelta(minutes=10)).isoformat(timespec="seconds")
        c.execute("DELETE FROM positions WHERE at IS NULL OR at = '' OR at < ?", (old,))
        drop_placeholder_rows(c)
        for r in c.execute("SELECT code, daily FROM positions").fetchall():   # 다른 파일 줄로 지켜진 종목도 데일리 표시 맞춤
            want = 1 if r["code"] in daily_codes else 0
            if r["daily"] != want:
                c.execute("UPDATE positions SET daily=? WHERE code=?", (want, r["code"]))
    try:
        for a in watch_positions(src, rows, now_dt):
            await alert_admin(app, f"nosig:{a}", a, once_per_day=False)
    except Exception as e:
        log.warning("watch_positions failed: %s", e)
    for u in unknown:
        await alert_admin(app, f"unknown:{u}", f"엑셀 봇 시트에 봇이 모르는 종목 이름이 있습니다: {u}"
                          + (f" (파일 '{src}')" if src else "") + "\n회원 메뉴와 신호에 이 이름 그대로 보입니다. "
                          "새 종목이면 알려 주세요. 매크로에 코드를 추가하겠습니다.")
    return web.json_response({"ok": True, "rows": n})


def signal_text(d):
    """엑셀이 보내는 값: text 하나 또는 sym/side/price/time/memo 항목."""
    if d.get("text"):
        return str(d["text"])[:1000]
    parts = [d.get("time", ""), d.get("sym", ""), d.get("side", ""),
             f"@ {d['price']}" if d.get("price") else "", d.get("memo", "")]
    return " ".join(str(p) for p in parts if p).strip()


async def http_signal(request):
    """{"key":..., "sym":"NQ", "text":"NQ 매수 진입 21000"} → NQ를 받는 회원에게만 보냄."""
    app = request.app["tg"]
    d = await read_body(request)
    if not SIGNAL_KEY or d.get("key") != SIGNAL_KEY:
        return web.json_response({"ok": False, "error": "bad key"}, status=403)
    text = signal_text(d)
    if not text:
        return web.json_response({"ok": False, "error": "empty"}, status=400)
    code = str(d.get("sym", "")).strip().upper()
    if code != "K200" and is_k200(code):     # "F2612" 등 → 코스피200
        m = re.match(r"^\[([^\]]*)\]", text)
        if m and code in m.group(1).replace(" ", "").upper():
            text = "[K200 코스피200]" + text[m.end():]
        code = "K200"
        text = k200_money(text)
    probs = signal_problems(code, text)
    if probs:
        await alert_admin(app, f"sig:{code}:{text}", "방금 나간 신호에 문제가 있습니다.\n- " + "\n- ".join(probs)
                          + f"\n\n신호 내용: {text}", once_per_day=False)
    n = await broadcast_signal(app, code, text)
    return web.json_response({"ok": True, "sent": n})


async def http_health(request):
    return web.json_response({"ok": True})


# ---------------------------------------------------------------- 매일 기간 관리 (KST 07:00)
async def daily_job(ctx: ContextTypes.DEFAULT_TYPE):
    today = today_kst()
    with db() as c:
        rows = c.execute("SELECT * FROM users WHERE status IN ('trial','paid')").fetchall()
    for u in rows:
        uid, lang, note = u["tg_id"], u["lang"] or "ko", u["notified"] or ""
        pay_btn = KM([[B(t(lang, "btn_pay"), callback_data="pay")]])
        try:
            if u["status"] == "trial":
                s, e = dt.date.fromisoformat(u["trial_start"]), dt.date.fromisoformat(u["trial_end"])
                if today > e:
                    upsert_user(uid, status="trial_ended")
                    await ctx.bot.send_message(uid, t(lang, "trial_over"), reply_markup=pay_btn)
                elif trading_index(s, today) == TRIAL_NOTICE_DAY and "trial_notice" not in note:
                    upsert_user(uid, notified=note + ",trial_notice")
                    await ctx.bot.send_message(
                        uid, t(lang, "trial_ending", end=e, left=trading_left(today, e)) +
                        t(lang, "price", krw=PRICE_KRW, usd=PRICE_USD), reply_markup=pay_btn)
            else:
                e = dt.date.fromisoformat(u["paid_end"])
                if today > e:
                    upsert_user(uid, status="expired")
                    await ctx.bot.send_message(uid, t(lang, "paid_over"), reply_markup=pay_btn)
                elif is_trading(today) and trading_left(today, e) < RENEW_NOTICE_BEFORE and \
                        f"renew:{u['paid_end']}" not in note:
                    upsert_user(uid, notified=note + f",renew:{u['paid_end']}")
                    await ctx.bot.send_message(uid, t(lang, "renew", end=e, left=trading_left(today, e)) +
                                               t(lang, "price", krw=PRICE_KRW, usd=PRICE_USD), reply_markup=pay_btn)
        except Exception as ex:
            log.warning("daily job %s: %s", uid, ex)
    await admin_send(ctx, summary())


def summary():
    with db() as c:
        cnt = dict(c.execute("SELECT status, COUNT(*) FROM users GROUP BY status").fetchall())
        edu = c.execute("SELECT COUNT(*) FROM users WHERE status='paid' AND plan='edu'").fetchone()[0]
        soon = c.execute("SELECT name, username, paid_end FROM users WHERE status='paid' ORDER BY paid_end LIMIT 5").fetchall()
    lines = [f"[포켓 봇 회원 현황 {today_kst()}]",
             f"체험 중 {cnt.get('trial', 0)} · 유료 {cnt.get('paid', 0)} (그중 ROF 교육회원 {edu}) · 체험 종료(미전환) {cnt.get('trial_ended', 0)}",
             f"승인 대기 {cnt.get('trial_pending', 0)} · 입금 확인 대기 {cnt.get('pay_pending', 0)} · 만료 {cnt.get('expired', 0)}"]
    if soon:
        lines.append("만료 가까운 유료 회원: " + ", ".join(f"{r['name'] or r['username']}({r['paid_end']})" for r in soon))
    return "\n".join(lines)


async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if is_admin_id(update.effective_user.id):
        await update.message.reply_text(summary())


async def cmd_excel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자에게만: 엑셀 VBA에 넣을 주소와 키."""
    if is_admin_id(update.effective_user.id):
        await update.message.reply_text(f"엑셀 FoketBot 모듈에 넣을 값\nBOT_URL = {PUBLIC_URL}\nBOT_KEY = {SIGNAL_KEY}",
                                        protect_content=True)


async def cmd_newkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자에게만: 엑셀 키를 새로 만들어 바로 적용 (이전 키는 즉시 무효)."""
    global SIGNAL_KEY
    if not is_admin_id(update.effective_user.id):
        return
    key = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32))
    old = os.umask(0o077)
    try:
        with open(os.path.join(HERE, "signal_key"), "w") as f:          # 다음 배포 때도 이 키를 유지
            f.write(key)
        envp = os.path.join(HERE, ".env")
        if os.path.exists(envp):                 # 봇이 다시 켜져도 이 키를 사용
            lines = open(envp, encoding="utf-8").read().splitlines()
            lines = [f"SIGNAL_KEY={key}" if l.startswith("SIGNAL_KEY=") else l for l in lines]
            open(envp, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    finally:
        os.umask(old)
    SIGNAL_KEY = key
    log.info("엑셀 키 교체됨")
    await update.message.reply_text(
        "엑셀 키를 새로 만들었습니다. 이전 키는 지금부터 쓸 수 없습니다.\n"
        "엑셀 FoketBot 모듈의 BOT_KEY 를 아래 값으로 바꾸고 저장해 주세요.\n\n"
        f"BOT_KEY = {key}", protect_content=True)


async def cmd_signals(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자에게만: 최근 발송 신호 20건."""
    if not is_admin_id(update.effective_user.id):
        return
    with db() as c:
        rows = c.execute("SELECT at, service, text, sent FROM signals ORDER BY id DESC LIMIT 20").fetchall()
    if not rows:
        return await update.message.reply_text("아직 발송된 신호가 없습니다.")
    lines = [f"{r['at'][5:16].replace('T', ' ')} {r['service']} ({r['sent']}명) {r['text'][:80]}" for r in rows]
    await update.message.reply_text("최근 발송 신호\n" + "\n".join(lines))


async def cmd_myid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"내 텔레그램 번호: {update.effective_user.id}")


# ---------------------------------------------------------------- 전체 공지
def notice_targets():
    """공지를 같이 올릴 단체방·채널 목록: 환경설정 + /setnotice 로 등록한 곳."""
    out = [c.strip() for c in NOTICE_CHANNEL.split(",") if c.strip()]
    with db() as c:
        r = c.execute("SELECT v FROM settings WHERE k='notice_chats'").fetchone()
    for x in (r["v"].split(",") if r and r["v"] else []):
        if x and x not in out:
            out.append(x)
    return out


async def cmd_setnotice(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자가 단체방(또는 채널)에서 /setnotice → 그 방을 공지 게시 대상으로 등록. /unsetnotice 로 해제."""
    if update.effective_user is None or not is_admin_id(update.effective_user.id):
        return
    chat = update.effective_chat
    if chat.type == "private":
        return await update.message.reply_text("공지를 올릴 단체방에 봇을 넣은 뒤, 그 단체방에서 /setnotice 를 보내 주세요.")
    cur = [x for x in notice_targets() if x not in NOTICE_CHANNEL.split(",")]
    cid = str(chat.id)
    unset = update.message.text.startswith("/unsetnotice")
    cur = [x for x in cur if x != cid] + ([] if unset else [cid])
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES('notice_chats', ?)", (",".join(cur),))
    await send_admins(ctx.bot, f"공지 게시 대상 {'해제' if unset else '등록'}: {chat.title}")
    try:
        await update.message.delete()
    except Exception:
        pass


async def cmd_notice(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자: /notice 공지 내용 → 미리보기 + [보내기][취소] → 봇을 쓴 모든 사람 + 공지 채널"""
    if not is_admin_id(update.effective_user.id):
        return
    text = update.message.text.partition(" ")[2].strip()
    if not text:
        return await update.message.reply_text("사용법: /notice 공지 내용 (여러 줄 가능)")
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, text TEXT, sent INTEGER)")
        nid = c.execute("INSERT INTO notices(at, text, sent) VALUES(?,?,NULL)",
                        (dt.datetime.now(KST).isoformat(timespec="seconds"), text)).lastrowid
        n = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    await update.message.reply_text(
        f"[공지 미리보기] 받는 사람: 봇 이용자 {n}명" + (f" + 단체방·채널 {len(notice_targets())}곳" if notice_targets() else "") +
        f"\n\n{text}", reply_markup=KM([[B("보내기", callback_data=f"adm:notice_go:{nid}"),
                                          B("취소", callback_data=f"adm:notice_no:{nid}")]]))


async def notice_button(q, ctx, act, nid):
    with db() as c:
        r = c.execute("SELECT text, sent FROM notices WHERE id=?", (int(nid),)).fetchone()
    if not r or r["sent"] is not None:
        return await q.edit_message_text(q.message.text + "\n\n(이미 처리됨)")
    if act == "notice_no":
        with db() as c:
            c.execute("UPDATE notices SET sent=-1 WHERE id=?", (int(nid),))
        return await q.edit_message_text(q.message.text + "\n\n❌ 취소")
    with db() as c:
        c.execute("UPDATE notices SET sent=0 WHERE id=?", (int(nid),))
    await q.edit_message_text(q.message.text + "\n\n⏳ 보내는 중...")
    await send_notice(ctx.bot, int(nid), r["text"], "all", "Sean님")


def has_hangul(text):
    return bool(re.search(r"[\uac00-\ud7a3]", text))


def bilingual(ko, en):
    """단체방·채널 글: 한국어 아래에 영어. 이미 영어가 들어 있거나 번역이 없으면 그대로."""
    if not has_hangul(ko) or not en or en == ko or "English" in ko:
        return ko
    return f"{ko}\n\n━━━━━━ English ━━━━━━\n{en}"


async def send_notice(bot, nid, text, audience="all", by=""):
    """공지 발송. audience: all(봇 이용자 전원+단체방) / members(체험·유료 이용 중만) / group(단체방만)"""
    if audience == "group":
        users = []
    else:
        with db() as c:
            rows = c.execute("SELECT * FROM users").fetchall()
        users = [u["tg_id"] for u in rows if audience == "all" or is_active(u)]
    sent = 0
    tr = {"ko": text}                     # 언어별 번역 (한 번만 만듦)
    def in_lang(lang):
        lang = lang if lang in LANGS else "en"
        if lang not in tr:
            tr[lang] = (tr_ai(text, lang) if has_hangul(text) else None) or text
        return tr[lang]
    for uid in users:
        lang = lang_of(uid)
        try:
            await bot.send_message(uid, ("[포켓 공지]\n" if lang == "ko" else "[Foket Notice]\n") + in_lang(lang))
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    ch = ""
    group_text = bilingual(text, in_lang("en"))[:4096]   # 단체방·채널은 한국어 + 영어
    for target in ([] if audience == "members" else notice_targets()):
        try:
            await bot.send_message(int(target) if target.lstrip("-").isdigit() else target, group_text)
            ch += ", 단체방 게시"
        except Exception as e:
            ch += f", 단체방 게시 실패({e})"
    with db() as c:
        c.execute("UPDATE notices SET sent=? WHERE id=?", (sent, nid))
    if ADMIN_ID:
        await send_admins(bot, f"[공지 완료{' · ' + by if by else ''}] {sent}명{ch}\n\n{text[:300]}")
    return sent


async def http_notice(request):
    """자동 공지: {"key":..., "text":"...", "audience":"all|members|group"}. 키는 서버 안에만 있음."""
    d = await read_body(request)
    key = request.headers.get("X-Key") or d.get("key")
    if not SIGNAL_KEY or key != SIGNAL_KEY:
        return web.json_response({"ok": False, "error": "bad key"}, status=403)
    text = str(d.get("text", "")).strip()[:3500]
    audience = d.get("audience", "all")
    if not text or audience not in ("all", "members", "group"):
        return web.json_response({"ok": False, "error": "text/audience"}, status=400)
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, text TEXT, sent INTEGER)")
        nid = c.execute("INSERT INTO notices(at, text, sent) VALUES(?,?,0)",
                        (dt.datetime.now(KST).isoformat(timespec="seconds"), text)).lastrowid
    n = await send_notice(request.app["tg"].bot, nid, text, audience, str(d.get("by", "자동"))[:40])
    return web.json_response({"ok": True, "sent": n})


# ---------------------------------------------------------------- 공개 채널 결과 자동 게시
CHANNEL_HELP = ("봇을 채널 관리자로 넣어 주세요: 텔레그램에서 채널 {ch} 열기 → 채널 이름 누르기 → 관리자 → "
                "관리자 추가 → foket_center_bot 검색 → '메시지 게시' 켜고 저장. 그다음 봇에 /channeltest 를 보내면 확인됩니다.")


def channel_posted():
    with db() as c:
        r = c.execute("SELECT v FROM settings WHERE k='channel_posted'").fetchone()
    return set(r["v"].split(",")) if r and r["v"] else set()


def mark_channel_posted(date):
    done = sorted(channel_posted() | {date})[-60:]
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES('channel_posted', ?)", (",".join(done),))


async def http_channel(request):
    """매일 결과 글을 공개 채널에 올림 (GitHub Actions 'Channel results'가 보냄).
    {"posts":[{"date":"2026-11-27","text":"<HTML>"}], "mode":"post|preview"}. 같은 날짜는 한 번만 올림.
    preview = 채널 대신 Sean님께만 미리보기."""
    d = await read_body(request)
    key = request.headers.get("X-Key") or d.get("key")
    if not SIGNAL_KEY or key != SIGNAL_KEY:
        return web.json_response({"ok": False, "error": "bad key"}, status=403)
    bot = request.app["tg"].bot
    mode = d.get("mode", "post")
    out = []
    for p in d.get("posts") or []:
        date, text = str(p.get("date", ""))[:10], str(p.get("text", "")).strip()[:4000]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) or not text:
            out.append({"date": date, "result": "bad"})
            continue
        if mode == "preview":
            if ADMIN_ID:
                await send_admins(bot, f"[채널 글 미리보기 · {date}]")
                await send_admins(bot, text, parse_mode="HTML", disable_web_page_preview=True)
            out.append({"date": date, "result": "preview"})
            continue
        if mode == "edit":   # 이미 올린 글 고치기: {"mode":"edit","message_id":3}
            try:
                await bot.edit_message_text(text, chat_id=RESULT_CHANNEL, message_id=int(d.get("message_id")),
                                            parse_mode="HTML", disable_web_page_preview=True)
                out.append({"date": date, "result": "edited"})
            except Exception as e:
                out.append({"date": date, "result": f"fail: {e}"})
            continue
        if date in channel_posted():
            out.append({"date": date, "result": "already"})
            continue
        try:
            m = await bot.send_message(RESULT_CHANNEL, text, parse_mode="HTML", disable_web_page_preview=True)
        except Exception as e:
            log.warning("channel post failed: %s", e)
            if ADMIN_ID:
                await send_admins(bot, f"[채널 결과 게시 실패 · {date}] {e}\n\n" + CHANNEL_HELP.format(ch=RESULT_CHANNEL))
            out.append({"date": date, "result": f"fail: {e}"})
            continue
        mark_channel_posted(date)
        link = f"https://t.me/{RESULT_CHANNEL.lstrip('@')}/{m.message_id}" if RESULT_CHANNEL.startswith("@") else ""
        if ADMIN_ID:
            await send_admins(bot, f"[채널 결과 게시 완료 · {date}] {RESULT_CHANNEL} {link}".strip())
        out.append({"date": date, "result": "posted", "link": link})
    ok = all(not str(x["result"]).startswith(("fail", "bad")) for x in out)
    return web.json_response({"ok": ok, "posts": out})


async def cmd_channeltest(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자: 봇이 결과 채널에 글을 올릴 수 있는지 확인."""
    if update.effective_user is None or not is_admin_id(update.effective_user.id):
        return
    try:
        me = await ctx.bot.get_me()
        cm = await ctx.bot.get_chat_member(RESULT_CHANNEL, me.id)
        can = cm.status == "creator" or (cm.status == "administrator" and getattr(cm, "can_post_messages", False))
    except Exception as e:
        return await update.message.reply_text(f"채널 {RESULT_CHANNEL} 확인 실패: {e}\n\n" + CHANNEL_HELP.format(ch=RESULT_CHANNEL))
    if can:
        done = sorted(channel_posted())
        return await update.message.reply_text(
            f"✅ 봇이 {RESULT_CHANNEL} 에 글을 올릴 수 있습니다. 실적 기록이 홈페이지에 올라가면 그날 결과 글이 자동으로 게시됩니다."
            + (f"\n최근 게시: {done[-1]}" if done else ""))
    await update.message.reply_text(f"봇이 {RESULT_CHANNEL} 관리자이지만 '메시지 게시' 권한이 없습니다 (상태: {cm.status}).\n\n"
                                    + CHANNEL_HELP.format(ch=RESULT_CHANNEL))


async def cmd_signal(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자가 직접 신호 보내기: /signal NQ 매수 21000 (첫 단어가 종목코드면 그 종목 회원에게만)"""
    if not is_admin_id(update.effective_user.id):
        return
    text = update.message.text.partition(" ")[2].strip()
    code = text.split(" ")[0].upper() if text else ""
    if code not in [c for c, _ in all_codes()]:
        code = "ALL"
    if text:
        n = await broadcast_signal(ctx.application, code, text)
        await update.message.reply_text(f"{n}명에게 보냈습니다.")


async def cmd_testsignal(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자에게만: 회원이 받는 모양 그대로 가상 신호를 Sean님께만 보냄. 회원·기록에는 남지 않음.
    /testsignal  또는  /testsignal NQ 매수 진입 21000"""
    if not is_admin_id(update.effective_user.id):
        return
    text = update.message.text.partition(" ")[2].strip() or "코스피200 매수 진입 (가상 신호)"
    lang = lang_of(update.effective_user.id)
    await ctx.bot.send_message(update.effective_user.id, f"[테스트 · 회원에게는 가지 않습니다]\n{t(lang, 'signal_head')}\n{text}",
                               protect_content=True)


async def cmd_memberview(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자: 회원이 '현재 포지션 보기'를 누를 때 보이는 화면(포켓 시그널 3종목) 미리보기."""
    if update.effective_user is None or not is_admin_id(update.effective_user.id):
        return
    today = today_kst()
    base = {"tg_id": 0, "status": "paid", "paid_start": (today - dt.timedelta(days=1)).isoformat(),
            "paid_end": (today + dt.timedelta(days=10)).isoformat(), "trial_start": None, "trial_end": None}
    main = position_text(dict(base, service="picks", symbols=""), "ko")
    await update.message.reply_text(f"[미리보기 · 회원 화면 (3종목 {', '.join(pick_codes())})]\n\n" + main)


async def cmd_position(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = get_user(update.effective_user.id)
    if u:
        await update.message.reply_text(position_text(u, u["lang"] or "ko"))


# ---------------------------------------------------------------- 실적 확인 (화~토 06:57)
# 봇이 엑셀 표로 쌓은 그날 실적(pnl_day)을 Sean님께 보내 확인을 받고, [승인]을 누르면 GitHub 워크플로
# Records auto 가 몇 분 안에 가져가 public/records.json 에 넣고 홈페이지·채널에 올림 (python bot.py export-approved).
REC_TIME = os.environ.get("REC_TIME", "06:57")   # 마지막 청산(~06:50) 뒤, 거래일이 바뀌는 07:00 전


def rec_approvers():
    return admin_ids()


def is_rec_approver(uid):
    return is_admin_id(uid)


def rec_state(day):
    with db() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (f"rec:{day}",)).fetchone()
    return r["v"] if r else ""


def set_rec_state(day, v):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (f"rec:{day}", v))


def rec_fixes(c, day):
    """Sean님이 /rec 로 고친 값: {code: (pnl, low)}"""
    out = {}
    for r in c.execute("SELECT k, v FROM settings WHERE k LIKE ?", (f"recfix:{day}:%",)):
        try:
            out[r["k"].split(":")[2]] = tuple(json.loads(r["v"]))
        except Exception:
            pass
    return out


def rec_rows(day):
    """그 거래일에 거래한 종목만: [{code, name, daily, pnl, low, cur, fixed}]"""
    d0 = dt.datetime.fromisoformat(day).replace(hour=PNL_DAY_CUTOFF_H, tzinfo=KST)
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM pnl_day WHERE day=? ORDER BY daily DESC, code", (day,))]
        traded = {r[0] for r in c.execute("SELECT code FROM pos_log WHERE at>=? AND at<?",
                                          (d0.isoformat(timespec="seconds"), (d0 + dt.timedelta(days=1)).isoformat(timespec="seconds")))}
        fixes = {k: v for k, v in rec_fixes(c, day).items() if k in KNOWN_CODES}   # 모르는 코드(예: GO)는 빼기
    out = []
    for r in rows:
        low = r.get("min_sheet")
        if low is None:
            low = r.get("min_total")
        pnl, fixed = r.get("pnl"), r["code"] in fixes
        if fixed:
            pnl, low = fixes[r["code"]]
        if pnl is None or (pnl == 0 and r["code"] not in traded and not fixed):
            continue
        out.append({"code": r["code"], "name": "코스피200" if r["code"] == "K200" else (r.get("name") or r["code"]),
                    "daily": r.get("daily") or 0, "pnl": pnl, "low": min(low, 0) if low is not None else None,
                    "cur": r.get("cur") or "USD", "fixed": fixed})
    for code, (pnl, low) in fixes.items():              # 표에 없던 종목을 /rec 로 더한 경우
        if not any(o["code"] == code for o in out):
            out.append({"code": code, "name": code, "daily": 0, "pnl": pnl, "low": min(low, 0), "cur": "KRW" if code == "K200" else "USD", "fixed": True})
    return out


def money_fmt(v, cur):
    if v is None:
        return "-"
    return f"{v:,.0f}원" if cur == "KRW" else ("-$" if v < 0 else "$") + f"{abs(v):,.0f}"


def rec_text(day, rows):
    d = dt.date.fromisoformat(day)
    wd = "월화수목금토일"[d.weekday()]
    lines = [f"📊 {d:%m/%d}({wd}) 실적 확인", "엑셀 봇 시트 값입니다. 청산손익 / 장중 최저(J열)", ""]
    picks = pick_codes()
    for kind, flag in (("포켓 시그널 3종목", 1), ("그 밖의 종목 (홈페이지 실적 기록에만 남음)", 0)):
        part = [r for r in rows if (r["code"] in picks) == bool(flag)]
        if not part:
            continue
        lines.append(f"[{kind}]")
        for r in part:
            lines.append(f"• {r['name']}({r['code']}): {money_fmt(r['pnl'], r['cur'])} / {money_fmt(r['low'], r['cur'])}"
                         + (" ✏️" if r["fixed"] else ""))
        lines.append("")
    zero = [r["code"] for r in rows if not r["pnl"] and not r["low"] and not r["fixed"]]
    if zero:
        lines.append("⚠️ 거래했는데 0으로 잡힌 종목: " + ", ".join(zero) + " (엑셀이 멈췄던 시간이 있었을 수 있음. 엑셀 값 확인 후 /rec 로 고쳐 주세요)")
        lines.append("")
    with db() as c:
        open_pos = [(r["code"], json.loads(r["data"])) for r in c.execute("SELECT code, data FROM positions")]
    held = [f"{code} {d[2]}" for code, d in open_pos if len(d) > 2 and d[2] in ("매수", "매도")]
    if held:
        lines.append("⚠️ 아직 보유 중: " + ", ".join(held) + " (청산손익에 안 들어감)")
        lines.append("")
    lines.append("맞으면 [승인 · 올리기]를 눌러 주세요. 몇 분 안에 홈페이지와 채널에 올라갑니다.")
    lines.append("고칠 값: /rec 종목코드 청산손익 장중최저  (예: /rec NQ -7450 -8470)")
    return "\n".join(lines)


def rec_kb(day):
    k = day.replace("-", "")
    return KM([[B("승인 · 올리기", callback_data=f"adm:rec_ok:{k}"), B("보류", callback_data=f"adm:rec_no:{k}")]])


async def send_rec(bot, day):
    rows = rec_rows(day)
    to = rec_approvers()
    if not rows:
        for uid in to:
            try:
                await bot.send_message(uid, f"📊 {day} 실적: 엑셀 봇 시트에 그날 거래 기록이 없습니다. 거래가 있었다면 엑셀이 켜져 있었는지 확인해 주세요.\n"
                                            f"직접 넣기: /rec {day} 종목코드 청산손익 장중최저")
            except Exception as e:
                log.warning("rec send failed %s: %s", uid, e)
        return
    if rec_state(day) not in ("ok", "done"):
        set_rec_state(day, "wait")
    text, sent = rec_text(day, rows), []
    for uid in to:                                   # 관리자와 개인 계정 모두에게. 어느 쪽에서든 승인하면 됨
        try:
            m = await bot.send_message(uid, text, reply_markup=rec_kb(day))
            sent.append([uid, m.message_id])
        except Exception as e:
            log.warning("rec send failed %s: %s", uid, e)
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (f"recmsg:{day}", json.dumps(sent)))


async def rec_job(ctx: ContextTypes.DEFAULT_TYPE):
    now = dt.datetime.now(KST)
    if now.weekday() not in (1, 2, 3, 4, 5):           # 화~토 아침만 (전날 월~금 거래)
        return
    day = trading_day_of(now)
    if not is_trading(dt.date.fromisoformat(day)) or rec_state(day) == "done" or not ADMIN_ID:
        return
    await send_rec(ctx.bot, day)


# ---------------------------------------------------------------- 보고 봇 버튼 즉시 응답 (덜룩이 12/14)
# Claude 루틴이 보고 봇(foket_manager_bot)으로 카페·오픈채팅 초안과 [올렸어요 ✅] 버튼을 보낸다.
# 그 봇은 상시 서버가 없어 버튼이 바로 반응하지 않으므로, 여기서 몇 초마다 눌림을 읽어 바로 답한다.
# offset 을 넘기지 않아 눌림 기록은 텔레그램에 24시간 남고, Claude 루틴(confirm.py)이 10시에 다시 읽어 기록한다.
# allowed_updates 는 봇에 저장되므로 크림슨 답장(message)도 함께 받도록 둔다 (안 그러면 답장이 버려짐).
MANAGER_BOT_TOKEN = os.environ.get("MANAGER_BOT_TOKEN", "")
MANAGER_SEEN = set()


async def manager_buttons_job(ctx: ContextTypes.DEFAULT_TYPE):
    import aiohttp
    api = f"https://api.telegram.org/bot{MANAGER_BOT_TOKEN}/"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
            async with s.post(api + "getUpdates", json={"timeout": 0, "allowed_updates": ["callback_query", "message", "my_chat_member"]}) as r:
                res = (await r.json()).get("result", [])
            for u in res:
                q = u.get("callback_query") or {}
                data, qid = q.get("data") or "", q.get("id")
                if not qid or qid in MANAGER_SEEN or not data.startswith(("mb:", "mt:")):
                    continue
                MANAGER_SEEN.add(qid)
                kind, pick = data.split(":")[:2]
                if kind == "mb" and pick == "done":
                    await s.post(api + "answerCallbackQuery", json={"callback_query_id": qid, "text": "이미 확인됐습니다 ✅"})
                    continue
                if kind == "mb":
                    note, label = "기록했습니다. 감사합니다 ✅", "✅ 확인 완료"
                    parts = data.split(":")
                    if pick in KAKAO_PRE_KEYS and len(parts) >= 3:   # 오픈채팅 시황·뉴스·이야기를 올림 → 실적 결과 글 차례 (크림슨 12/18)
                        kset(f"kakao_pre:{parts[2].replace('-', '')}", pick)
                        ctx.job_queue.run_once(kakao_job, 5, data="morning", name="kakao:morning:after")
                else:
                    note = "주제 확인했습니다 ✅"
                    label = "✅ 직접 답장으로 보내 주세요" if pick == "0" else f"✅ {pick}번 주제로 작성합니다"
                await s.post(api + "answerCallbackQuery", json={"callback_query_id": qid, "text": note})
                m = q.get("message") or {}
                targets = [(m["chat"]["id"], m["message_id"])] if m else []
                # 같은 글을 여러 계정에 보냈으면 버튼 4번째 칸에 다른 사본이 'chat.msg,chat.msg'로 들어 있다.
                # 한 곳에서 누르면 다른 계정 사본도 함께 '확인 완료'로 바꾼다 (크림슨 12/23).
                parts = data.split(":")
                if len(parts) >= 4:
                    for x in parts[3].split(","):
                        c_, _, mid_ = x.partition(".")
                        if c_.lstrip("-").isdigit() and mid_.isdigit() and (int(c_), int(mid_)) not in targets:
                            targets.append((int(c_), int(mid_)))
                for cid_, mid_ in targets:
                    await s.post(api + "editMessageReplyMarkup", json={
                        "chat_id": cid_, "message_id": mid_,
                        "reply_markup": {"inline_keyboard": [[{"text": label, "callback_data": "mb:done:0"}]]}})
    except Exception as e:
        log.debug("manager buttons: %s", e)


GH_DISPATCH_TOKEN = os.environ.get("GH_DISPATCH_TOKEN", "")
GH_REPO = os.environ.get("GH_REPO", "kocana7/foket.com")


async def kick_records_auto():
    """승인 즉시 GitHub 'Records auto' 워크플로 실행 (토큰이 있을 때). 없으면 5분 예약 실행이 가져감."""
    if not GH_DISPATCH_TOKEN:
        return False
    import aiohttp
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(f"https://api.github.com/repos/{GH_REPO}/actions/workflows/records-auto.yml/dispatches",
                              json={"ref": "main"}, timeout=aiohttp.ClientTimeout(total=15),
                              headers={"Authorization": f"Bearer {GH_DISPATCH_TOKEN}", "Accept": "application/vnd.github+json"}) as r:
                if r.status == 204:
                    return True
                log.warning("records-auto dispatch %s: %s", r.status, (await r.text())[:200])
    except Exception as e:
        log.warning("records-auto dispatch failed: %s", e)
    return False


async def rec_mark_all(bot, day, q, note):
    """같은 표를 받은 모든 계정의 메시지에 처리 결과를 붙이고 버튼을 없앰."""
    with db() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (f"recmsg:{day}",)).fetchone()
    msgs = json.loads(r["v"]) if r else []
    if [q.message.chat_id, q.message.message_id] not in msgs:
        msgs.append([q.message.chat_id, q.message.message_id])
    for chat_id, mid in msgs:
        try:
            await bot.edit_message_text(q.message.text + note, chat_id=chat_id, message_id=mid)
        except Exception as e:
            log.info("rec edit %s/%s: %s", chat_id, mid, e)


async def rec_button(q, ctx, act, k):
    day = f"{k[:4]}-{k[4:6]}-{k[6:]}"
    st = rec_state(day)
    who_ = "@" + q.from_user.username if q.from_user.username else "관리자"
    if st == "done":
        return await q.edit_message_text(q.message.text + "\n\n(이미 올라갔습니다)")
    if act == "rec_ok":
        if st == "ok":
            return await q.edit_message_text(q.message.text + "\n\n(이미 승인됨, 올리는 중)")
        with db() as c:                              # 승인한 표 그대로 올리도록 그 순간 값을 저장
            c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (f"recsnap:{day}", json.dumps(rec_rows(day), ensure_ascii=False)))
        set_rec_state(day, "ok")
        await kick_records_auto()
        return await rec_mark_all(ctx.bot, day, q, f"\n\n✅ 승인 ({who_}). 몇 분 안에 홈페이지·채널에 올라가고 완료 알림을 드립니다.")
    set_rec_state(day, "hold")
    await rec_mark_all(ctx.bot, day, q, f"\n\n⏸ 보류 ({who_}). /rec 로 값을 고치면 표를 다시 보내 드립니다. /rec 만 보내면 표를 다시 받습니다.")


async def cmd_rec(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """운영자·승인 계정: /rec → 직전 거래일 표 다시 받기, /rec NQ -7450 -8470 → 값 고치기, /rec 2026-12-01 NQ ... → 날짜 지정"""
    if update.effective_user is None or not is_rec_approver(update.effective_user.id):
        return
    a = list(ctx.args or [])
    day = trading_day_of(dt.datetime.now(KST))
    if a and re.match(r"^\d{4}-\d{2}-\d{2}$", a[0]):
        day = a.pop(0)
    if a:
        try:
            code = a[0].upper()
            code = "K200" if is_k200(code) or code in ("KOSPI", "K200") else code
            pnl = float(a[1].replace(",", ""))
            low = float(a[2].replace(",", "")) if len(a) > 2 else 0.0
        except Exception:
            return await update.message.reply_text("예: /rec NQ -7450 -8470  (종목코드 청산손익 장중최저, 코스피200은 원 단위)")
        if code not in KNOWN_CODES:                  # 오타(예: GO) 가 실적에 새 종목으로 올라가지 않게
            return await update.message.reply_text(f"모르는 종목코드입니다: {code}\n쓸 수 있는 코드: " + ", ".join(sorted(KNOWN_CODES)))
        with db() as c:
            c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (f"recfix:{day}:{code}", json.dumps([pnl, low])))
        if rec_state(day) in ("ok", "done"):        # 승인 뒤 고치면 다시 승인받음
            set_rec_state(day, "wait")
        with db() as c:
            c.execute("DELETE FROM settings WHERE k=?", (f"recsnap:{day}",))
    await send_rec(ctx.bot, day)


def export_approved():
    """GitHub 워크플로용: 승인됐지만 아직 안 올린 가장 이른 거래일 실적을 DAILY_JSON 으로 출력."""
    with db() as c:
        days = sorted(r["k"][4:] for r in c.execute("SELECT k FROM settings WHERE k LIKE 'rec:%' AND v='ok'"))
    if not days:
        print("NO_APPROVED")
        return
    day = days[0]
    with db() as c:
        snap = c.execute("SELECT v FROM settings WHERE k=?", (f"recsnap:{day}",)).fetchone()
    src_rows = json.loads(snap["v"]) if snap else rec_rows(day)
    rows = [{"day": day, "code": r["code"], "name": r["name"], "daily": r["daily"], "pnl": r["pnl"],
             "min_sheet": r["low"], "cur": r["cur"]} for r in src_rows]
    print("===DAILY_JSON===")
    print(json.dumps({"day": day, "rows": rows, "traded": [r["code"] for r in rows], "approved": True}, ensure_ascii=False))


def extend_rest(day):
    """GitHub 워크플로 Bot extend 용: day(holidays.txt 에 넣은 신호 쉬는 날)를 이용 기간에 걸친 체험·유료 회원의
    종료일을 다음 거래일로 하루 늘림. 그날 시작하는 회원은 시작일도 다음 거래일로. 같은 날은 한 번만 (settings extended:day)."""
    d = dt.date.fromisoformat(day)
    if is_trading(d):
        print(f"FAIL {day} 이 holidays.txt 에 없습니다 (배포 전이면 배포 뒤 다시 실행)")
        return
    if kget(f"extended:{day}"):
        print(f"ALREADY {kget(f'extended:{day}')}")
        return
    done = []
    with db() as c:
        rows = c.execute("SELECT * FROM users WHERE status IN ('trial','paid')").fetchall()
    for u in rows:
        sk, ek = ("trial_start", "trial_end") if u["status"] == "trial" else ("paid_start", "paid_end")
        if not (u[sk] and u[ek]) or u[ek] < day:
            continue
        kw = {ek: next_trading(dt.date.fromisoformat(u[ek])).isoformat()}
        if u[sk] == day:
            kw[sk] = next_trading(d).isoformat()
        elif u[sk] > day:
            continue
        upsert_user(u["tg_id"], **kw)
        done.append(f"{u['tg_id']}:{u['status']}:{u[ek]}->{kw[ek]}")
    kset(f"extended:{day}", f"{dt.datetime.now(KST):%m-%d %H:%M} {len(done)}명")
    print(f"OK {len(done)}명 연장")
    for x in done:
        print(x.split(":", 1)[1])       # 회원 id 는 로그에 남기지 않음


def mark_done(day, note=""):
    """GitHub 워크플로용: 올린 날짜를 완료로 표시하고 Sean님께 알림."""
    set_rec_state(day, "done")
    if TOKEN:
        import urllib.parse, urllib.request
        text = f"✅ {day} 실적을 홈페이지에 올렸습니다. 텔레그램 채널 결과 글도 이어서 자동 게시됩니다." + (f"\n{note}" if note else "")
        for uid in rec_approvers():
            try:
                data = urllib.parse.urlencode({"chat_id": uid, "text": text}).encode()
                urllib.request.urlopen(f"https://api.telegram.org/bot{TOKEN}/sendMessage", data, timeout=10)
            except Exception as e:
                print("notify failed", uid, e)


# ---------------------------------------------------------------- 오픈채팅 알림 (마케팅팀 덜룩이, 12/2)
# 봇은 카카오톡에 올릴 수 없으므로, 정해진 시각에 오픈채팅방에 올릴 글을 관리자 계정들로 보냄.
# Sean님이 본문을 길게 눌러 복사 → 오픈채팅방에 붙여 넣고 [올렸어요 ✅]. 30분 안에 안 누르면 한 번 더 알림.
# 글 내용은 kakao.py (홈페이지 실적 기록 records.json 으로 만듦). 명령: /kakao
import kakao  # noqa: E402

KAKAO_TIMES = dict(x.split("=", 1) for x in os.environ.get(
    "KAKAO_TIMES", "morning=08:20,noon=12:30,evening=09:20,weekly=10:00,monthly=10:00").split(",") if "=" in x)
KAKAO_CHANNEL_SLOTS = [x for x in os.environ.get("KAKAO_CHANNEL_SLOTS", "noon,evening,weekly,monthly").split(",") if x]
KAKAO_NO_CONFIRM = [x for x in os.environ.get("KAKAO_NO_CONFIRM", "").split(",") if x]
# 오픈채팅에 올릴 글을 며칠(거래일)에 한 번만 보낼지. 텔레그램 채널 자동 게시는 매일 그대로 (크림슨 12/15: 오전 안내 3일에 한 번)
KAKAO_EVERY = {k: int(v) for k, v in (x.split("=", 1) for x in os.environ.get(
    "KAKAO_EVERY", "evening=3").split(",") if "=" in x)}
KAKAO_REMIND_MIN = int(os.environ.get("KAKAO_REMIND_MIN", "30"))
KAKAO_PRE_KEYS = ("kakao", "news_k", "story_k", "think_k")   # 보고 봇 [올렸어요 ✅] 중 오픈채팅 글 (시황·출근길 뉴스·이야기·생각)
KAKAO_AFTER_UNTIL = os.environ.get("KAKAO_AFTER_UNTIL", "10:00")  # 아침 결과: 위 글을 올린 뒤 보냄. 이 시각까지 안 올리면 그냥 보냄
KAKAO_RETRY_UNTIL = os.environ.get("KAKAO_RETRY_UNTIL", "11:00")    # 아침 결과: 실적 승인 전이면 이 시각까지 15분마다 다시 확인
RECORDS_PATH = os.environ.get("RECORDS_PATH", "/var/www/foket/public/records.json")
KAKAO_LABEL = {"morning": "☀️ 아침 결과", "noon": "💡 낮 한마디", "evening": "☀️ 오전 안내",
               "weekly": "📊 주간 리포트", "monthly": "📅 월간 리포트", "setup": "📌 방 세팅"}


def kset(k, v):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))


def kget(k, default=""):
    with db() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def kakao_records():
    for p in (RECORDS_PATH, os.path.join(HERE, "..", "public", "records.json")):
        try:
            return kakao.load_records(p)
        except Exception as e:
            log.info("kakao records %s: %s", p, e)
    return {}


def prev_trading(d):
    d -= dt.timedelta(days=1)
    while not is_trading(d):
        d -= dt.timedelta(days=1)
    return d


def result_day(today, force=False):
    """그날 아침 결과 글(오픈채팅·카페)이 다루는 거래일, 없으면 None.
    거래일 결과는 바로 다음 날 아침에 보냄 (일요일만 쉼): 평일 → 전날, 토요일 → 금요일 (크림슨 12/19),
    평일 휴장일 → 전날 결과 (크림슨 12/25: 성탄절에 12/24 결과). 전날이 거래일이 아니면 이미 보낸 결과라 없음
    (월요일, 휴장 다음 날, 금요일 휴장 뒤 토요일). force 면 언제든 전 거래일."""
    if force:
        return prev_trading(today)
    day = today - dt.timedelta(days=1)
    return day if is_trading(day) and today.weekday() != 6 else None


def kakao_day_rows(day, recs):
    """그 거래일 결과: 홈페이지 기록에 있으면 그것, 아직 반영 전이면 승인된 실적 표(recsnap) 값."""
    if recs.get(day):
        return recs[day]
    if rec_state(day) in ("ok", "done"):
        snap = kget(f"recsnap:{day}")
        src = json.loads(snap) if snap else rec_rows(day)
        return [{"date": day, "sym": "K200" if is_k200(r["code"]) else r["code"], "name": r["name"], "pnl": r["pnl"],
                 "cur": r["cur"], "kind": "live" if r.get("daily") and not is_k200(r["code"]) else "system"} for r in src]
    return None


def kakao_build(slot, today, force=False):
    """(글, 사유). 글이 None 이면 사유: 'skip' (보낼 날 아님) / 'pending' (실적 승인 전) / 'empty'."""
    recs = kakao_records()
    trading = is_trading(today)
    if slot == "morning":
        day = result_day(today, force)
        if day is None:
            return None, "skip"
        day = day.isoformat()
        rows = kakao_day_rows(day, recs)
        return (kakao.morning_text(day, rows), day) if rows else (None, "pending")
    if slot == "noon":
        if not (trading or force):
            return None, "skip"
        d = today if today.weekday() < 5 else today - dt.timedelta(days=today.weekday() - 4)
        return kakao.noon_text(d, recs), "empty"
    if slot == "evening":
        return (kakao.evening_text(today), "") if (trading or force) else (None, "skip")
    if slot == "weekly":
        if today.weekday() != 5 and not force:
            return None, "skip"
        sat = today - dt.timedelta(days=(today.weekday() - 5) % 7)
        return kakao.weekly_text(sat, recs), "empty"
    if slot == "monthly":
        if today.day != 1 and not force:
            return None, "skip"
        return kakao.monthly_text(today, recs), "empty"
    return None, "skip"


def kakao_due(slot, today):
    """오픈채팅에 올릴 차례인가: 마지막으로 보낸 날부터 KAKAO_EVERY 거래일이 지났으면 True."""
    n = KAKAO_EVERY.get(slot, 1)
    if n <= 1:
        return True
    d, k = today, 0
    while k < n - 1:                     # 직전 n-1 거래일 안에 보낸 적이 있으면 아직 아님
        d = prev_trading(d)
        k += 1
        if kget(f"kakao:{d:%Y%m%d}{slot}") in ("sent", "posted", "info"):
            return False
    return True


def kakao_group(sent):
    """여러 관리자 계정에 보낸 같은 글: 한쪽에서 버튼을 누르면 다른 쪽도 처리됨 (claim_button)"""
    if len(sent) < 2:
        return
    g = f"{sent[0][0]}:{sent[0][1]}"
    kset(f"grp:{g}", json.dumps(sent))
    for chat_id, mid in sent:
        kset(f"grpof:{chat_id}:{mid}", g)


async def kakao_send(bot, slot, text, kid, button=True, title=None):
    """머리 알림 + 복사할 본문(따로 한 메시지)을 관리자 계정 모두에게."""
    text = kakao.with_home(text)      # 모든 홍보 글에 홈페이지 (크림슨 12/13)
    head = (f"🔔 {title or KAKAO_LABEL.get(slot, slot)} · 오픈채팅에 올릴 글\n"
            "바로 아래 글을 길게 눌러 복사 → 오픈채팅방에 붙여 넣기" + (" → [올렸어요 ✅]" if button else ""))
    markup = KM([[B("올렸어요 ✅", callback_data=f"adm:kakao_ok:{kid}")]]) if button else None
    card = kakao_card(slot) if slot in ("morning", "weekly") else None   # 결과 카드 그림도 함께 (크림슨 12/17)
    if card:
        head += "\n같은 결과 카드 그림도 저장해 함께 올려 주세요."
    sent = []
    for uid in admin_ids():
        try:
            await bot.send_message(uid, head)
            if card:
                with open(card, "rb") as f:
                    await bot.send_photo(uid, f)
            m = await bot.send_message(uid, text, reply_markup=markup, disable_web_page_preview=True)
            sent.append([m.chat_id, m.message_id])
        except Exception as e:
            log.warning("kakao send %s: %s", uid, e)
    if button and sent:
        kset(f"kakaomsg:{kid}", json.dumps(sent))
        kset(f"kakao:{kid}", "sent")
        kakao_group(sent)
    return sent


def kakao_card(slot):
    """오픈채팅 아침 결과·주간 결산에 붙일 카드 그림 (카페 글과 같은 그림). 경로 또는 None"""
    try:
        today = today_kst()
        recs = kakao_records()
        if slot == "weekly":
            return cafe.build_card(today, recs, cafe_card_path(today, "w"))
        day = result_day(today, force=True).isoformat()
        rows = kakao_day_rows(day, recs)
        return cafe.build_card(today, recs, cafe_card_path(today), day_rows=rows, prev_day=day) if rows else None
    except Exception as e:
        log.warning("kakao card: %s", e)
        return None


async def kakao_job(ctx: ContextTypes.DEFAULT_TYPE):
    slot = ctx.job.data
    if kget("kakao_pause") == "1":
        return
    today = today_kst()
    kid = f"{today:%Y%m%d}{slot}"
    if kget(f"kakao:{kid}"):
        return
    if slot == "morning" and not kget(f"kakao_pre:{today:%Y%m%d}"):
        # 오픈채팅에 출근길 뉴스·재미있는 이야기(또는 시황)를 먼저 올린 뒤에 실적 결과 글 (크림슨 12/18)
        until = _hm(KAKAO_AFTER_UNTIL)
        now = dt.datetime.now(KST)
        if now.time() < until:
            wait = (dt.datetime.combine(today, until, tzinfo=KST) - now).total_seconds()
            if not ctx.job_queue.get_jobs_by_name("kakao:morning:until"):
                ctx.job_queue.run_once(kakao_job, max(5, wait), data="morning", name="kakao:morning:until")
            return
    text, why = kakao_build(slot, today)
    if text is None:
        if why == "pending":
            now = dt.datetime.now(KST)
            h, m = (int(x) for x in KAKAO_RETRY_UNTIL.split(":"))
            if now.time() < dt.time(h, m):
                if not kget(f"kakaowait:{kid}"):
                    kset(f"kakaowait:{kid}", "1")
                    await send_admins(ctx.bot, "🔔 오픈채팅 아침 결과: 전 거래일 실적이 아직 승인 전입니다. "
                                               "06:57 실적 표에서 [승인 · 올리기]를 누르시면 15분 안에 올릴 글을 보내 드립니다.")
                ctx.job_queue.run_once(kakao_job, 15 * 60, data=slot, name=f"kakao:{slot}:retry")
            else:
                kset(f"kakao:{kid}", "skipped")
                await send_admins(ctx.bot, "오픈채팅 아침 결과: 실적 승인이 없어 오늘은 건너뜁니다. 승인 뒤 /kakao morning 으로 받으실 수 있습니다.")
        return
    if slot in KAKAO_CHANNEL_SLOTS and RESULT_CHANNEL and not kget(f"kakaoch:{kid}"):
        # 같은 글을 공개 텔레그램 채널에도 자동 게시 (아침 결과는 Channel results 가 이미 올리므로 제외)
        try:
            m = await ctx.bot.send_message(RESULT_CHANNEL, kakao.adapt(text, "channel"), disable_web_page_preview=True)
            kset(f"kakaoch:{kid}", "1")
            if slot in ("weekly", "monthly"):      # 주간·월간은 게시 완료도 알림 (매일 결과는 Channel results 가 알림)
                link = f"https://t.me/{RESULT_CHANNEL.lstrip('@')}/{m.message_id}" if RESULT_CHANNEL.startswith("@") else ""
                await send_admins(ctx.bot, f"[텔레그램 채널 게시 완료 · {KAKAO_LABEL.get(slot, slot)}] {RESULT_CHANNEL} {link}".strip())
        except Exception as e:
            log.warning("kakao channel post: %s", e)
            await send_admins(ctx.bot, f"텔레그램 채널 자동 게시 실패({KAKAO_LABEL.get(slot, slot)}): {e}")
    if not kakao_due(slot, today):   # 채널에는 올렸고, 오픈채팅은 이번 차례가 아님 (KAKAO_EVERY)
        kset(f"kakao:{kid}", "rest")
        return
    if slot in KAKAO_NO_CONFIRM:     # 오픈채팅에 올리지 않는 글: 확인 버튼·다시 알림 없음 (기본 없음. 저녁 안내는 12/4에 09:20 오전 안내로 바뀜)
        kset(f"kakao:{kid}", "info")
        await kakao_send(ctx.bot, slot, text, kid, button=False)
        return
    if await kakao_send(ctx.bot, slot, text, kid):
        ctx.job_queue.run_once(kakao_remind, KAKAO_REMIND_MIN * 60, data=kid, name=f"kakao:remind:{kid}")
        if slot == "weekly":
            await send_admins(ctx.bot, kakao_stats())


async def kakao_remind(ctx: ContextTypes.DEFAULT_TYPE):
    kid = ctx.job.data
    if kget(f"kakao:{kid}") != "sent":
        return
    for chat_id, mid in json.loads(kget(f"kakaomsg:{kid}", "[]")):
        try:
            await ctx.bot.send_message(chat_id, "⏰ 아직 안 올리셨다면 위 글을 오픈채팅방에 올려 주세요. 올리셨으면 [올렸어요 ✅]를 눌러 주세요.",
                                       reply_to_message_id=mid)
        except Exception as e:
            log.info("kakao remind %s: %s", chat_id, e)


async def kakao_button(q, ctx, kid):
    kset(f"kakao:{kid}", "posted")
    who_ = "@" + q.from_user.username if q.from_user.username else "관리자"
    await q.edit_message_text(q.message.text + f"\n\n✅ 올림 ({who_}, {dt.datetime.now(KST):%H:%M})", disable_web_page_preview=True)
    if kid.startswith("past"):          # 카페 지난 기록: 하나 올리면 다음 편을 바로 보냄
        await cafe_past_send(ctx.bot, 1)


def kakao_stats():
    with db() as c:
        r = c.execute("SELECT COUNT(*) n, SUM(trial_used) t, SUM(status='paid') p, SUM(status='trial') tn "
                      "FROM users WHERE src='kakao'").fetchone()
        m = c.execute("SELECT k, v FROM settings WHERE k LIKE 'kakao_members:%' ORDER BY k DESC LIMIT 4").fetchall()
    lines = ["📈 오픈채팅 성과 (이 글은 올리지 마세요)",
             f"오픈채팅 링크로 봇에 온 분 {r['n'] or 0}명 · 무료 체험 신청 {r['t'] or 0}명 (지금 체험 중 {r['tn'] or 0}) · 유료 {r['p'] or 0}명"]
    if m:
        lines.append("방 인원: " + " → ".join(f"{x['k'][14:]} {x['v']}명" for x in reversed(m)))
    lines.append("방 인원 기록: /kakao 인원수 (예: /kakao 52)")
    return "\n".join(lines)


async def kakao_first_setup(ctx: ContextTypes.DEFAULT_TYPE):
    if kget("kakao_setup_sent") or not admin_ids():
        return
    kset("kakao_setup_sent", today_kst().isoformat())
    await send_admins(ctx.bot, "📌 오픈채팅방 알림을 시작합니다. 첫 인사말과 방 세팅 문구를 보내 드립니다.\n"
                               "앞으로 거래일 08:20 · 09:20 · 12:30, 토요일 10:00, 매월 1일 10:00에 올릴 글이 옵니다. 명령: /kakao")
    for title, text in kakao.setup_texts():
        await kakao_send(ctx.bot, "setup", text, "", button=False, title=f"방 세팅 · {title}")


KAKAO_HELP = ("오픈채팅 알림 명령\n"
              "/kakao setup — 첫 인사말·방 소개·공지·환영 메시지 문구\n"
              "/kakao morning | noon | evening | weekly | monthly — 그 글을 지금 받기\n"
              "/kakao 52 — 오늘 방 인원 기록\n"
              "/kakao stats — 오픈채팅 성과\n"
              "/kakao off | on — 정기 알림 멈추기·다시 켜기")


async def cmd_kakao(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is None or not is_admin_id(update.effective_user.id):
        return
    a = (ctx.args[0].lower() if ctx.args else "")
    today = today_kst()
    if not a:
        times = " · ".join(f"{KAKAO_LABEL[k]} {v}" for k, v in KAKAO_TIMES.items() if k in KAKAO_LABEL)
        state = "멈춤" if kget("kakao_pause") == "1" else "켜짐"
        return await update.message.reply_text(f"{KAKAO_HELP}\n\n정기 알림: {state}\n{times}\n(주간은 토요일, 월간은 매월 1일, 나머지는 거래일)")
    if a == "setup":
        for title, text in kakao.setup_texts():
            await kakao_send(ctx.bot, "setup", text, "", button=False, title=f"방 세팅 · {title}")
        return
    if a in ("off", "on"):
        kset("kakao_pause", "1" if a == "off" else "0")
        return await update.message.reply_text("오픈채팅 정기 알림을 멈췄습니다. /kakao on 으로 다시 켭니다." if a == "off" else "오픈채팅 정기 알림을 다시 켰습니다.")
    if a == "stats":
        return await update.message.reply_text(kakao_stats())
    if a.isdigit():
        kset(f"kakao_members:{today}", a)
        return await update.message.reply_text(kakao_stats())
    if a in ("morning", "noon", "evening", "weekly", "monthly"):
        text, why = kakao_build(a, today, force=True)
        if text is None:
            return await update.message.reply_text("전 거래일 실적이 아직 승인 전입니다." if why == "pending" else "보낼 기록이 없습니다.")
        kid = f"{today:%Y%m%d}{a}x{dt.datetime.now(KST):%H%M}"
        return await kakao_send(ctx.bot, a, text, kid)
    await update.message.reply_text(KAKAO_HELP)


# ---------------------------------------------------------------- 네이버 카페 알림 (마케팅팀 덜룩이, 12/3)
# 봇은 네이버 카페에 올릴 수 없으므로, 카페(기본 kocana, CAFE_LIST)에 올릴 글을 관리자 계정으로 보냄.
# 카페마다 [제목] [본문] 두 메시지 → 각각 길게 눌러 복사 → 카페 글쓰기에 붙여 넣고 [올렸어요 ✅].
# 거래일: 전 거래일 결과 (+화·금 위로 글, 목 하락장 글), 토: 금요일 결과 + 주간 결산 (따로 두 편, 크림슨 12/19). 글 내용은 cafe.py. 명령: /cafe
import cafe  # noqa: E402

CAFE_TIME = os.environ.get("CAFE_TIME", "09:00")
CAFE_CHECK_TIME = os.environ.get("CAFE_CHECK_TIME", "10:00")   # 게시 확인 (크림슨 12/13)


CAFE_WEEKLY = "w"   # 토요일 주간 결산 글의 키 꼬리 (금요일 결과 글과 따로 확인)


def cafe_build(today, force=False, kind="daily"):
    """({카페: (제목, 본문)}, 사유). 사유: 'skip' / 'pending' / 'empty' / 'done'.
    kind='daily': 전 거래일 결과 (토요일엔 금요일 결과), kind='weekly': 토요일 주간 결산"""
    recs = kakao_records()
    if kind == "weekly":
        if today.weekday() != 5 and not force:
            return None, "skip"
        sat = today - dt.timedelta(days=(today.weekday() - 5) % 7)
        out = {c: cafe.weekly_post(sat, recs, c) for c in cafe.ORDER}
        posts = {c: p for c, p in out.items() if p} or None
        if posts:
            posts["_card"] = cafe.build_card(sat, recs, cafe_card_path(today, CAFE_WEEKLY))
        return posts, "empty"
    day = result_day(today, force)
    if day is None:
        return None, "skip"
    day = day.isoformat()
    if day <= cafe.PAST_DAILY_TO and not force:     # 지난 기록으로 이미 올린 날 (12/11)
        return None, "done"
    rows = kakao_day_rows(day, recs)
    if not rows:
        return None, "pending"
    posts = {c: cafe.daily_post(day, rows, today, c) for c in cafe.ORDER}
    posts["_card"] = cafe.build_card(today, recs, cafe_card_path(today), day_rows=rows, prev_day=day)
    return posts, day


def cafe_card_path(today, tail=""):
    d = os.path.join(HERE, "cafe_cards")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{today:%Y%m%d}{tail}.png")


async def cafe_send(bot, posts, kid):
    card = posts.get("_card")
    if not card:   # 그림을 못 만들면 조용히 글만 가던 것을 알림으로 (크림슨 12/17)
        await send_admins(bot, f"⚠️ 카페 결과 카드 그림을 만들지 못했습니다: {cafe.LAST_CARD_ERROR or '기록 없음'}")
    for c in cafe.ORDER:
        if c not in posts:
            continue
        title, body = posts[c]
        info = cafe.CAFES[c]
        await send_admins(bot, f"🔔 네이버 카페 · {info['name']}에 올릴 글\n{info['url']}\n"
                               + ("아래 그림을 저장해 본문 맨 위에 넣고, " if card else "아래 ")
                               + f"[제목] [본문]을 각각 길게 눌러 복사 → '{cafe.BOARD}' 게시판 글쓰기에 붙여 넣기 → [올렸어요 ✅]\n"
                               f"태그 칸(10개): {cafe.TAGS}\n{CAFE_CHECK_TIME}에 올렸는지 확인해 드립니다.")
        sent = []
        markup = KM([[B("올렸어요 ✅", callback_data=f"adm:kakao_ok:{kid}{c}")]])
        for uid in admin_ids():
            try:
                if card:
                    with open(card, "rb") as f:
                        await bot.send_document(uid, f, filename=f"foket-{c}-{os.path.basename(card)}")   # 원본 화질로 저장되게 파일로
                await bot.send_message(uid, title)
                m = await bot.send_message(uid, body, reply_markup=markup, disable_web_page_preview=True)
                sent.append([m.chat_id, m.message_id])
            except Exception as e:
                log.warning("cafe send %s: %s", uid, e)
        if sent:
            kset(f"kakao:{kid}{c}", "sent")
            kset(f"kakaomsg:{kid}{c}", json.dumps(sent))
            kakao_group(sent)
            bot_jq = CAFE_JQ.get("jq")
            if bot_jq and dt.datetime.now(KST).time() >= _hm(CAFE_CHECK_TIME):   # 확인 시각 전에 보낸 글은 그 시각 점검(cafe_check)이 챙김
                bot_jq.run_once(cafe_remind, KAKAO_REMIND_MIN * 60, data=f"{kid}{c}", name=f"cafe:remind:{kid}{c}")


CAFE_JQ = {}   # main() 에서 job_queue 를 넣어 둠 (/cafe now 로 보낸 글도 확인 알림)


def _hm(s):
    h, m = (int(x) for x in s.split(":"))
    return dt.time(h, m)


async def cafe_nudge(bot, kid):
    """[올렸어요 ✅]를 아직 안 눌렀으면 그 글에 답장으로 한 번 더. 보냈으면 True"""
    if kget(f"kakao:{kid}") != "sent":
        return False
    name = next((v["name"] for c, v in cafe.CAFES.items() if kid.endswith(c)), "네이버 카페")
    for chat_id, mid in json.loads(kget(f"kakaomsg:{kid}", "[]")):
        try:
            await bot.send_message(chat_id, f"⏰ {CAFE_CHECK_TIME} 카페 확인: 아직 안 올리셨다면 위 글을 {name} '{cafe.BOARD}' 게시판에 올려 주세요. "
                                            "올리셨으면 [올렸어요 ✅]를 눌러 주세요.", reply_to_message_id=mid)
        except Exception as e:
            log.info("cafe remind %s: %s", chat_id, e)
    return True


async def cafe_remind(ctx: ContextTypes.DEFAULT_TYPE):
    """확인 시각이 지난 뒤 보낸 글: KAKAO_REMIND_MIN분 안에 [올렸어요 ✅]를 안 누르면 한 번 더"""
    await cafe_nudge(ctx.bot, ctx.job.data)


async def cafe_check(ctx: ContextTypes.DEFAULT_TYPE):
    """매일 CAFE_CHECK_TIME (크림슨 12/13: 오전 10시) 카페 게시 확인. 안 올린 글은 다시 알리고, 글이 아직 없으면 사유를 알림"""
    if kget("cafe_pause") == "1":
        return
    today = today_kst()
    if not (result_day(today) or today.weekday() == 5):   # 결과 글이 가는 날(휴장일 포함)과 토요일 주간 결산
        return
    kid = f"{today:%Y%m%d}cafe"
    if today.weekday() == 5:                      # 토요일 주간 결산 글 (금요일 결과 글과 따로)
        for c in cafe.ORDER:
            await cafe_nudge(ctx.bot, f"{kid}{CAFE_WEEKLY}{c}")
    state = kget(f"cafe:{kid}")
    if not state:
        await send_admins(ctx.bot, f"⏰ {CAFE_CHECK_TIME} 카페 확인: 오늘 카페에 올릴 결과 글이 아직 준비되지 않았습니다 "
                                   "(전 거래일 실적 승인 전). 승인되면 바로 보내 드립니다.")
    elif state != "skipped":
        for c in cafe.ORDER:
            await cafe_nudge(ctx.bot, f"{kid}{c}")
    items, done, todo, _ = cafe_past_state()
    if todo:
        await send_admins(ctx.bot, cafe_past_report())


async def cafe_first_notice(ctx: ContextTypes.DEFAULT_TYPE):
    if kget("cafe_setup_sent") or not admin_ids():
        return
    kset("cafe_setup_sent", today_kst().isoformat())
    await send_admins(ctx.bot, f"📌 네이버 카페 알림을 시작합니다. 거래일과 토요일 {CAFE_TIME}에 포켓닷컴 공식카페(kocana)에 올릴 글이 "
                               "결과 카드 그림과 [제목] [본문]으로 옵니다. 올리신 뒤 [올렸어요 ✅]를 눌러 주세요. 매일 {CAFE_CHECK_TIME}에 올렸는지 확인해 드립니다. 명령: /cafe")


async def cafe_job(ctx: ContextTypes.DEFAULT_TYPE):
    if kget("cafe_pause") == "1":
        return
    today = today_kst()
    kid = f"{today:%Y%m%d}cafe"
    wid = f"{kid}{CAFE_WEEKLY}"
    if today.weekday() == 5 and not kget(f"cafe:{wid}"):   # 토요일: 주간 결산은 금요일 결과 승인과 상관없이 따로
        wposts, _ = cafe_build(today, kind="weekly")
        kset(f"cafe:{wid}", "sent" if wposts else "skipped")
        if wposts:
            await cafe_send(ctx.bot, wposts, wid)
    if kget(f"cafe:{kid}"):
        return
    posts, why = cafe_build(today)
    if posts is None:
        if why in ("done", "skip"):
            kset(f"cafe:{kid}", "skipped")
            return
        if why == "pending":
            h, m = (int(x) for x in KAKAO_RETRY_UNTIL.split(":"))
            if dt.datetime.now(KST).time() < dt.time(h, m):
                ctx.job_queue.run_once(cafe_job, 15 * 60, name="cafe:retry")
            else:
                kset(f"cafe:{kid}", "skipped")
                await send_admins(ctx.bot, "네이버 카페: 전 거래일 실적 승인이 없어 오늘 글은 건너뜁니다. 승인 뒤 /cafe now 로 받으실 수 있습니다.")
        return
    kset(f"cafe:{kid}", "sent")
    await cafe_send(ctx.bot, posts, kid)


# 지난 기록 올리기 (크림슨 12/13): 실적 첫 공개일(11/19)부터 자동 알림 전까지의 일별 결과·주간 결산을 한 편씩 보내고
# [올렸어요 ✅]를 누르면 다음 편을 보냄. 진행 상황은 매일 10:00 카페 확인 때 함께 알림.
def cafe_past_state():
    items = cafe.past_items(kakao_records())
    c = cafe.ORDER[0] if cafe.ORDER else "kocana"
    done = [it for it in items if kget(f"kakao:past{it[0]}{c}") == "posted"]
    todo = [it for it in items if it not in done]
    return items, done, todo, c


def cafe_past_mark_all():
    """크림슨이 12/13 지난 기록 21편(11/19~12/11 일별 + 주간 4편)을 모두 직접 올림: 한 번만 전부 올림으로 표시"""
    if kget("cafe_past_marked_1213"):
        return
    items, done, todo, c = cafe_past_state()
    for key, _, _ in todo:
        kset(f"kakao:past{key}{c}", "posted")
    kset("cafe_past_marked_1213", today_kst().isoformat())


async def cafe_past_send(bot, n=1):
    """아직 안 올린 지난 기록을 날짜순으로 n편 보냄. 보낸 편 수"""
    items, done, todo, c = cafe_past_state()
    if not todo:
        if items:
            await send_admins(bot, f"🎉 카페 지난 기록 {len(items)}편을 모두 올렸습니다. 이제 매일 결과 글만 올리시면 됩니다.")
        return 0
    recs = kakao_records()
    sent_n = 0
    for it in todo[:n]:
        key, kind, day = it
        card = os.path.join(HERE, "cafe_cards", f"past-{day}-{kind}.png")
        os.makedirs(os.path.dirname(card), exist_ok=True)
        title, body, card = cafe.past_post(it, recs, c, card)
        kid = f"past{key}"
        no = items.index(it) + 1
        await send_admins(bot, f"🗂 카페 지난 기록 {no}/{len(items)} · {'주간 결산' if kind == 'weekly' else '일별 결과'} {day}\n"
                               f"{cafe.CAFES[c]['url']} '{cafe.BOARD}' 게시판\n"
                               + ("아래 그림을 저장해 본문 맨 위에 넣고, " if card else "")
                               + f"[제목] [본문]을 복사해 올린 뒤 [올렸어요 ✅]를 누르면 다음 편이 옵니다.\n태그 칸(10개): {cafe.TAGS}")
        sent = []
        markup = KM([[B("올렸어요 ✅", callback_data=f"adm:kakao_ok:{kid}{c}")]])
        for uid in admin_ids():
            try:
                if card:
                    with open(card, "rb") as f:
                        await bot.send_document(uid, f, filename=f"foket-{c}-{day}-{kind}.png")
                await bot.send_message(uid, title)
                m = await bot.send_message(uid, body, reply_markup=markup, disable_web_page_preview=True)
                sent.append([m.chat_id, m.message_id])
            except Exception as e:
                log.warning("cafe past %s: %s", uid, e)
        if sent:
            kset(f"kakao:{kid}{c}", "sent")
            kset(f"kakaomsg:{kid}{c}", json.dumps(sent))
            kakao_group(sent)
            sent_n += 1
    return sent_n


def cafe_past_report():
    items, done, todo, c = cafe_past_state()
    if not items:
        return "지난 기록이 없습니다."
    lines = [f"🗂 카페 지난 기록: {len(done)}/{len(items)}편 올림"]
    if todo:
        lines.append("남은 것: " + ", ".join(f"{d[5:].replace('-', '/')}{'(주간)' if k_ == 'weekly' else ''}" for _, k_, d in todo[:12])
                     + (" …" if len(todo) > 12 else ""))
        lines.append("/cafe past 로 다음 편 받기 (예: /cafe past 3)")
    return "\n".join(lines)


def cafe_stats():
    with db() as c:
        rows = c.execute("SELECT src, COUNT(*) n, SUM(trial_used) t, SUM(status='paid') p FROM users "
                         "WHERE src IN ('kocana','cafe') GROUP BY src").fetchall()
    by = {r["src"]: r for r in rows}
    lines = ["📈 네이버 카페 성과 (이 글은 올리지 마세요)"]
    for c in cafe.ORDER:
        r = by.get(cafe.CAFES[c]["src"])
        lines.append(f"{cafe.CAFES[c]['name']}: 봇에 온 분 {r['n'] if r else 0}명 · 무료 체험 {(r['t'] or 0) if r else 0}명 · 유료 {(r['p'] or 0) if r else 0}명")
    return "\n".join(lines)


async def cmd_cafe(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is None or not is_admin_id(update.effective_user.id):
        return
    a = (ctx.args[0].lower() if ctx.args else "")
    if a in ("off", "on"):
        kset("cafe_pause", "1" if a == "off" else "0")
        return await update.message.reply_text("카페 정기 알림을 멈췄습니다. /cafe on 으로 다시 켭니다." if a == "off" else "카페 정기 알림을 다시 켰습니다.")
    if a == "stats":
        return await update.message.reply_text(cafe_stats())
    if a == "past":
        b = ctx.args[1].lower() if len(ctx.args) > 1 else ""
        if b in ("list", "목록"):
            return await update.message.reply_text(cafe_past_report())
        n = max(1, min(int(b), 10)) if b.isdigit() else 1
        if not await cafe_past_send(ctx.bot, n):
            return await update.message.reply_text(cafe_past_report())
        return
    if a in ("now", "weekly"):
        today = today_kst()
        posts, why = cafe_build(today, force=True, kind="weekly" if a == "weekly" else "daily")
        if posts is None:
            return await update.message.reply_text("전 거래일 실적이 아직 승인 전입니다." if why == "pending" else "보낼 기록이 없습니다.")
        return await cafe_send(ctx.bot, posts, f"{today:%Y%m%d}cafex{a[0]}{dt.datetime.now(KST):%H%M}")
    state = "멈춤" if kget("cafe_pause") == "1" else "켜짐"
    await update.message.reply_text("네이버 카페 알림 명령\n/cafe now — 전 거래일 결과 글을 지금 받기\n/cafe weekly — 주간 결산 글을 지금 받기\n/cafe stats — 카페별 유입·체험·유료\n"
                                    "/cafe past [n] — 지난 기록(11/19~) 다음 편 받기 · /cafe past list — 진행 상황\n"
                                    f"/cafe off | on — 정기 알림 멈추기·다시 켜기\n\n정기 알림: {state} · 거래일·토요일 {CAFE_TIME} (토요일은 금요일 결과·주간 결산 두 편) · 게시 확인 {CAFE_CHECK_TIME}")


# ---------------------------------------------------------------- 실행
async def main():
    if not TOKEN:
        raise SystemExit("BOT_TOKEN이 없습니다. .env 파일을 확인해 주세요.")
    init_db()
    migrate_db()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("myid", cmd_myid))
    app.add_handler(CommandHandler("excel", cmd_excel))
    app.add_handler(CommandHandler("newkey", cmd_newkey))
    app.add_handler(CommandHandler("signals", cmd_signals))
    app.add_handler(CommandHandler("testsignal", cmd_testsignal))
    app.add_handler(CommandHandler("notice", cmd_notice))
    app.add_handler(CommandHandler(["setnotice", "unsetnotice"], cmd_setnotice))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("channeltest", cmd_channeltest))
    app.add_handler(CommandHandler("signal", cmd_signal))
    app.add_handler(CommandHandler("position", cmd_position))
    app.add_handler(CommandHandler("rec", cmd_rec))
    app.add_handler(CommandHandler("memberview", cmd_memberview))
    app.add_handler(CommandHandler("kakao", cmd_kakao))
    app.add_handler(CommandHandler("feed", cmd_feed))
    app.add_handler(CommandHandler("cafe", cmd_cafe))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.CONTACT, on_contact))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.job_queue.run_daily(daily_job, time=dt.time(7, 0, tzinfo=KST))
    rh, rm = (int(x) for x in REC_TIME.split(":"))
    app.job_queue.run_daily(rec_job, time=dt.time(rh, rm, tzinfo=KST))
    app.job_queue.run_repeating(feed_watch_job, interval=60, first=120)
    if MANAGER_BOT_TOKEN:
        app.job_queue.run_repeating(manager_buttons_job, interval=3, first=10)
    for slot, hm in KAKAO_TIMES.items():           # 오픈채팅에 올릴 글을 Sean님께 (08:20 아침 결과 · 09:20 오전 안내 · 12:30 낮 · 토 주간 · 1일 월간)
        h, m = (int(x) for x in hm.split(":"))
        app.job_queue.run_daily(kakao_job, time=dt.time(h, m, tzinfo=KST), data=slot, name=f"kakao:{slot}")
    CAFE_JQ["jq"] = app.job_queue
    app.job_queue.run_once(cafe_first_notice, 90)
    try:
        cafe_past_mark_all()
    except Exception as e:
        log.warning("cafe past mark: %s", e)
    ch, cm = (int(x) for x in CAFE_TIME.split(":"))
    app.job_queue.run_daily(cafe_job, time=dt.time(ch, cm, tzinfo=KST), name="cafe")   # 카페에 올릴 글 (거래일 결과 · 토 금요일 결과 + 주간)
    app.job_queue.run_daily(cafe_check, time=_hm(CAFE_CHECK_TIME).replace(tzinfo=KST), name="cafe:check")   # 게시 확인 (매일 10:00)
    app.job_queue.run_once(kakao_first_setup, 60)   # 처음 배포 때 한 번: 첫 인사말·방 세팅 문구

    web_app = web.Application()
    web_app["tg"] = app
    web_app.add_routes([web.post("/signal", http_signal), web.post("/position", http_position), web.post("/notice", http_notice), web.post("/channel", http_channel), web.get("/health", http_health)])
    runner = web.AppRunner(web_app)

    async with app:
        await app.start()
        await app.bot.delete_webhook()   # 예전에 다른 곳에 연결돼 있던 봇이어도 이 서버가 받도록
        await app.updater.start_polling()
        await runner.setup()
        await web.TCPSite(runner, BIND, PORT).start()
        log.info("포켓 봇 시작 (신호 받는 주소 포트 %s)", PORT)
        await asyncio.Event().wait()


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "export-approved":      # GitHub 워크플로 Records auto
        export_approved()
    elif len(sys.argv) > 1 and sys.argv[1] == "send-rec":            # GitHub 워크플로 Bot rec resend: 실적 표 다시 보내기
        from telegram import Bot

        async def _resend():
            async with Bot(TOKEN) as b:
                await send_rec(b, sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else trading_day_of(dt.datetime.now(KST)))
        asyncio.run(_resend())
    elif len(sys.argv) > 2 and sys.argv[1] == "extend-rest":           # GitHub 워크플로 Bot extend: 신호 쉬는 날만큼 기간 연장
        extend_rest(sys.argv[2])
    elif len(sys.argv) > 2 and sys.argv[1] == "mark-done":
        mark_done(sys.argv[2], " ".join(sys.argv[3:]))
    else:
        asyncio.run(main())
