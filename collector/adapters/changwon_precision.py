import re
from .base import BaseAdapter
from .public_court import PublicCourtAdapter

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

TIME_RE = re.compile(r"(\d{1,2}:\d{2})(?:\s*[~\-]\s*\d{1,2}:\d{2})?")
OPEN_RE = re.compile(r"(예약\s*가능|신청\s*가능|접수\s*중|가능|잔여)")
CLOSED_RE = re.compile(r"(예약\s*마감|예약\s*완료|접수\s*마감|마감|불가)")

def classify_period(time_str):
    try:
        hour = int(time_str.split(":")[0])
        if hour < 12:
            return "오전"
        if hour < 18:
            return "오후"
        return "야간"
    except Exception:
        return "전체"

class ChangwonPrecisionAdapter(BaseAdapter):
    """창원시립·3·15해양누리공원·덴소문화공원 전용 브라우저 정밀 수집기"""

    def fetch(self, test_mode=False):
        if test_mode:
            return self.build_result(
                status="ok",
                slots=[
                    {"time": "08:00", "period": "오전", "open": True},
                    {"time": "10:00", "period": "오전", "open": False},
                    {"time": "14:00", "period": "오후", "open": True},
                    {"time": "19:00", "period": "야간", "open": True},
                ],
                note="창원 정밀 로봇 테스트 정상 (실제 실행 시 브라우저로 시간표 추출)",
            )

        if sync_playwright is None:
            return PublicCourtAdapter(self.config).fetch(test_mode=False)

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(locale="ko-KR")
                page.goto(self.config["url"], wait_until="networkidle", timeout=25000)
                page.wait_for_timeout(2000)

                # Extract rendered visible text lines
                body_text = page.inner_text("body")
                browser.close()

            slots = []
            seen_times = set()
            for line in body_text.splitlines():
                line = line.strip()
                if not line:
                    continue
                m = TIME_RE.search(line)
                if not m:
                    continue
                t = m.group(1)
                if t in seen_times:
                    continue
                is_open = bool(OPEN_RE.search(line)) and not bool(CLOSED_RE.search(line))
                is_closed = bool(CLOSED_RE.search(line))
                if is_open or is_closed:
                    seen_times.add(t)
                    slots.append({
                        "time": t,
                        "period": classify_period(t),
                        "open": is_open,
                    })

            if slots:
                open_cnt = sum(1 for s in slots if s["open"])
                return self.build_result(
                    status="ok",
                    slots=slots[:12],
                    note=f"정밀 브라우저 스캔 완료 · 감지된 시간대 {len(slots)}개 중 {open_cnt}개 가능",
                )

            # Fallback summary if calendar requires login/date click
            has_open = bool(OPEN_RE.search(body_text))
            return self.build_result(
                status="ok",
                slots=[{"time": "현황", "period": "전체", "open": has_open}],
                note="브라우저 접속 성공 · 예약 가능 표시 감지" if has_open else "브라우저 접속 성공 · 날짜 선택 또는 로그인 필요",
            )
        except Exception as e:
            return self.build_result(status="error", note=f"창원 정밀 스캔 실패: {str(e)[:80]}")
