# 포켓 상담·신호 텔레그램 봇 (개발팀 아이티)

## 구성
- `bot.py`: 봇 본체 (상담, 무료체험, 승인·입금 확인 버튼, 기간 관리, 신호 전송, 현재 포지션 조회)
- `vba/FoketBot.bas`: Sean님 엑셀에 넣는 모듈 (CP949 저장, VBA 편집기에서 파일 가져오기). '봇' 시트 표를 10초마다 봇에 보내고, 포지션(C열)이 바뀌면 그 종목 회원에게 신호 전송
- `env.example`: 설정 예시 (서버에서 `.env`로 복사)
- `holidays.txt`: 신호 쉬는 날 (거래일 계산용)

## 흐름
1. 회원 /start → 언어 선택(8개) → 메뉴: 현재 포지션 보기, 무료체험, 요금, 결제, 내 현황
2. 무료체험: 이름 → 연락처 → 서비스(데일리/셀렉트) → 위험고지·약관 동의 → Sean님께 [승인][거절]
3. 승인 → 다음 거래일부터 10거래일. 8거래일째 종료·요금 안내, 끝나면 결제 안내
4. 결제: 계좌/해외 안내 → 회원이 "입금했습니다"+입금자명 → Sean님께 [입금 확인][미확인]
5. 입금 확인 → 다음 거래일부터 20거래일 (이용 중이면 끝난 다음 날부터 이어 붙임). 만료 3거래일 전 갱신 안내
6. 엑셀 '봇' 시트 (Sean님 표): D 종목명, E 포지션, F 진입가, G 현재 평가손익, H 진입시간, I 청산손익
   - 3행 코스피200(데일리 고정), 4행 D4 = 오늘 데일리 해외 종목 이름, 6행~ 셀렉트 종목
   - VBA가 종목명을 코드(NQ, GC, K200 …)로 바꿔 봇에 보냄. 데일리 회원 = 코스피200 + D4 종목, 셀렉트 회원 = 고른 1종목
7. 신호: E열 포지션이 바뀌면 엑셀 → `POST /signal` (sym=종목코드) → 그 종목을 받는 이용 중 회원에게만 (전달·저장 제한)
8. 현재 포지션: 엑셀 → `POST /position` (표 전체) → 회원이 버튼이나 "포지션" 글을 보내면 자기 종목 줄만 보여 줌. 5분 넘게 갱신 없으면 경고
9. 일반 질문은 AI가 회원 언어로 답변. 결제 문제·환불·제휴 등은 Sean님께 전달, Sean님이 그 메시지에 '답장'하면 회원에게 전달
10. ROF 교육회원: 메뉴 "ROF 교육 신청" → 수강료 안내(300만원 / 해외 $2,000) → 희망 시작일·입금자명 → Sean님 [교육비 입금 확인] → 시작일부터 120거래일 데일리/셀렉트 신호 (EDU_DAYS, EDU_PRICE_KRW, EDU_PRICE_USD)
11. 매일 07:00(KST) 기간 처리 + Sean님께 회원 현황 요약. Sean님 명령: /stats, /signal 내용, /signals(최근 발송 신호), /testsignal(Sean님께만 가상 신호), /position, /feed(엑셀 표 수신 상태), /excel, /newkey, /notice 공지(미리보기 후 보내기 → 봇 이용자 전원 + /setnotice 로 등록한 단체방)
12. 공개 채널 결과 자동 게시: 실적 기록(public/records.json)이 main에 반영되면 워크플로 **Channel results** 가 그날 결과 글(`scripts/channel_post.py`)을 만들어 봇 `POST /channel` 로 넘기고, 봇이 공개 채널 @foketcenter(RESULT_CHANNEL)에 올립니다. 같은 날짜는 한 번만. 봇이 채널 관리자('메시지 게시' 권한)여야 하며, Sean님이 봇에 `/channeltest` 를 보내면 확인됩니다. 수동 실행은 Actions → Channel results → Run workflow (preview = Sean님께만 미리보기)

13. **오픈채팅 알림** (`kakao.py`): 봇은 카카오톡에 올릴 수 없으므로, 오픈채팅방에 올릴 글을 정해진 시각에 관리자 계정(기존 관리자 + @kocana7)으로 보냅니다. 머리 알림 다음에 본문만 따로 오니 본문을 길게 눌러 복사 → 오픈채팅방에 붙여 넣고 [올렸어요 ✅]. 30분 안에 안 누르면 한 번 더 알림.
   - 거래일 08:20 아침 결과(전 거래일, 홈페이지 기록 → 아직 반영 전이면 승인된 실적 표), 12:30 낮 한마디(요일별, 금요일은 이번 주 중간 요약), 20:30 저녁 체험 안내 · 토 10:00 주간 리포트(+ 오픈채팅 성과는 Sean님께만) · 매월 1일 10:00 월간 리포트
   - 아침 결과는 실적 승인 전이면 11:00까지 15분마다 다시 확인. 시각은 `KAKAO_TIMES`, 기록 위치는 `RECORDS_PATH`(기본 /var/www/foket/public/records.json)
   - 글의 봇 링크는 `?start=kakao` → 오픈채팅에서 온 분을 따로 셈 (users.src)
   - 낮 한마디·저녁 안내·주간·월간은 공개 채널 @foketcenter 에도 자동 게시 (`KAKAO_CHANNEL_SLOTS`, 링크 start=channel). 아침 결과는 Channel results 가 이미 올림
   - 스레드·페이스북 페이지 글 게시는 project-files `marketing/sns/text_post.py` (예약 작업 12:31·20:31)가 이 파일의 글을 가져다 씀
   - 처음 배포 때 한 번 첫 인사말·방 이름·소개·공지·환영 메시지 문구를 보냄
   - 명령: /kakao (도움말), /kakao setup, /kakao morning|noon|evening|weekly|monthly (지금 받기), /kakao 52 (방 인원 기록), /kakao stats, /kakao off|on
   - 미리 보기: `python3 bot/kakao.py 2026-12-05`

## 설치 (홈페이지 배포가 자동으로 설치)
- GitHub 저장소 Settings → Secrets and variables → Actions 에 아래 값을 넣으면, main 배포 때마다 봇이 설치·갱신됩니다. AWS 로그인 필요 없음.
  - `BOT_TOKEN` (BotFather 토큰, 필수), `BOT_ADMIN_CHAT_ID` (Sean님 텔레그램 Id 숫자, 필수)
  - `ANTHROPIC_API_KEY` (AI 상담, 선택), `BOT_BANK_INFO` (입금 계좌), `BOT_OVERSEAS_INFO` (해외 결제, 선택)
  - `C2_API_KEY`, `C2_STRATEGY_ID` (Collective2 기록, 선택)
- 봇은 서버 안 `127.0.0.1:8091` 에서만 열리고, 엑셀은 `https://foket.com/bot-api/` (nginx) 로 보냅니다. 포트를 따로 열 필요 없음.
- 엑셀 키(SIGNAL_KEY)는 서버에서 한 번 만들어 유지합니다. Sean님이 봇에 `/excel` 을 보내면 주소와 키가 Sean님께만 보입니다. 키가 노출되면 `/newkey` 를 보내면 새 키로 바로 바뀌고 이전 키는 무효가 됩니다(엑셀 BOT_KEY 도 새 값으로 바꿔야 함).
- 수동 설치도 가능: 서버에서 `cd /var/www/foket/bot && sudo bash install.sh`
- 상태 확인: `sudo systemctl status foket-bot`, 기록: `sudo journalctl -u foket-bot -n 50`
14. **Collective2 기록** (`c2.py`): 엑셀 신호를 회원에게 보낸 뒤 같은 신호를 C2 전략에도 시장가 주문으로 보냅니다(제3자 실적 기록). GitHub Secrets 에 `C2_API_KEY`, `C2_STRATEGY_ID` 가 있을 때만 켜지고, 없으면 아무것도 안 합니다.
   - 처음엔 CME 종목만 (코스피200·항셍 제외). 신호 문장 "매수 진입 / 매도 진입 / 청산 / → 전환" 으로 목표 포지션(±1계약, 0)을 정하고, C2에서 지금 들고 있는 포지션과 다를 때만 주문. 청산은 들고 있던 월물로, 진입은 근월물(자동 계산, `C2_SYMBOLS` 로 직접 지정 가능)
   - C2 쪽이 실패해도 회원 신호에는 영향 없고 Sean님께 [점검 알림]. 매일 07:00 현황에 24시간 성공·실패 건수
   - 명령: /c2 (상태·C2 보유 포지션·최근 기록), /c2 check (키 확인), /c2 sym NQ (C2 심볼 찾기), /c2 off|on
15. 엑셀 데이터 끊김 알림: 거래 시간(CME 개장~마감 = 겨울 08:00~다음 날 07:00, 미국 서머타임 07:00~06:00 KST. 한국선물 주·야간, 홍콩 HSI 주·야간 포함)에 엑셀 파일별로 표가 5분 넘게 안 들어오면 Sean님께 텔레그램 알림. 끊김이 이어지면 60분마다(FEED_REMIND_MIN) 다시, 다시 들어오면 복구 알림. 장이 열렸는데 엑셀이 아직 안 켜졌을 때도 알림. 주말과 holidays.txt 날짜는 감시 안 함. 봇이 재시작돼도 상태를 DB에서 이어 감. `/feed` 로 현재 상태 확인
