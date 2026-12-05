import re
from datetime import datetime, timezone, timedelta
from .base import BaseAdapter
from .public_court import PublicCourtAdapter

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

KST = timezone(timedelta(hours=9))
TIME_RANGE_RE = re.compile(r"(\d{1,2}:\d{2}(?:\s*[~\-]\s*\d{1,2}:\d{2})?)")
OPEN_RE = re.compile(r"(예약\s*가능|신청\s*가능|접수\s*중|대관\s*가능|잔여|가능)")
CLOSED_RE = re.compile(r"(예약\s*마감|예약\s*완료|접수\s*마감|예약\s*불가|마감|완료|불가)")
LOGIN_RE = re.compile(r"(로그인이\s*필요|로그인\s*후\s*이용|본인\s*인증|회원\s*로그인)")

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

def extract_slots_from_chunks(chunks):
    slots = []
    seen = set()
    for raw in chunks:
        text = " ".join(str(raw).split())
        if not text:
            continue
        m = TIME_RANGE_RE.search(text)
        if not m:
            continue
        label = m.group(1).replace(" ", "")
        if label in seen:
            continue
        has_closed = bool(CLOSED_RE.search(text))
        has_open = bool(OPEN_RE.search(text)) and not has_closed
        if has_open or has_closed:
            seen.add(label)
            slots.append({
                "time": label,
                "period": classify_period(label),
                "open": has_open,
            })
    return slots[:16]

class ChangwonPrecisionAdapter(BaseAdapter):
    """창원 테니스장 예약 버튼·달력 자동 클릭 + 시간대별 슬롯 추출 수집기"""

    def fetch(self, test_mode=False):
        if test_mode:
            return self.build_result(
                status="ok",
                slots=[
                    {"time": "08:00~10:00", "period": "오전", "open": False},
                    {"time": "10:00~12:00", "period": "오전", "open": True},
                    {"time": "14:00~16:00", "period": "오후", "open": True},
                    {"time": "19:00~21:00", "period": "야간", "open": False},
                ],
                note="창원 시간표 정밀 로봇 테스트 정상",
            )

        if sync_playwright is None:
            return PublicCourtAdapter(self.config).fetch(test_mode=False)

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(locale="ko-KR")
                page.goto(self.config["url"], wait_until="networkidle", timeout=25000)
                page.wait_for_timeout(1800)

                # Step 1: Try clicking into the reservation/timetable button if on a list/intro page
                for btn_label in ["예약하기", "예약현황", "일정확인", "신청하기"]:
                    loc = page.locator(f"a:has-text('{btn_label}'), button:has-text('{btn_label}')")
                    if loc.count() > 0:
                        try:
                            loc.first.click(timeout=3000)
                            page.wait_for_timeout(2200)
                            break
                        except Exception:
                            pass

                # Step 2: Try clicking today's or tomorrow's date on a calendar if present
                now_kst = datetime.now(KST)
                for day_offset in (0, 1):
                    target_day = str((now_kst + timedelta(days=day_offset)).day)
                    day_btn = page.locator(
                        f"td a:text-is('{target_day}'), td button:text-is('{target_day}'), button[data-day='{target_day}']"
                    )
                    if day_btn.count() > 0:
                        try:
                            day_btn.first.click(timeout=2000)
                            page.wait_for_timeout(1500)
                            break
                        except Exception:
                            pass

                # Step 3: Collect structured row/item texts (table rows, list items, cards)
                chunks = page.evaluate("""() => {
                    const out = [];
                    document.querySelectorAll('tr, li, button, .time, .slot, [class*="time"], [class*="slot"]').forEach(el => {
                        const t = (el.innerText || '').trim();
                        if (t && t.length < 120) out.push(t);
                    });
                    return out;
                }""")
                body_text = page.inner_text("body")
                browser.close()

            slots = extract_slots_from_chunks(chunks)
            if not slots:
                slots = extract_slots_from_chunks(body_text.splitlines())

            if slots:
                open_cnt = sum(1 for s in slots if s["open"])
                return self.build_result(
                    status="ok",
                    slots=slots,
                    note=f"시간표 추출 성공 · {len(slots)}개 시간대 중 {open_cnt}개 예약 가능",
                )

            if LOGIN_RE.search(body_text):
                return self.build_result(
                    status="ok",
                    slots=[{"time": "로그인 필요", "period": "전체", "open": False}],
                    note="로그인·본인인증 후에만 시간표가 열리는 사이트야 (아래 버튼으로 바로 이동!)",
                )

            return self.build_result(
                status="ok",
                slots=[{"time": "달력 확인 필요", "period": "전체", "open": False}],
                note="사이트 보안·달력 구조 때문에 시간표를 못 읽었어 (아래 버튼으로 직접 확인해 줘)",
            )
        except Exception as e:
            return self.build_result(status="error", note=f"창원 시간표 스캔 실패: {str(e)[:80]}")
