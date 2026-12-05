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
LOGIN_RE = re.compile(r"(로그인이\s*필요|로그인\s*후\s*이용|본인\s*인증|회원\s*로그인|아이디|비밀번호)")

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
    return slots[:24]

def read_page_chunks(page):
    return page.evaluate("""() => {
        const out = [];
        document.querySelectorAll('tr, li, button, .time, .slot, [class*="time"], [class*="slot"], [class*="schedule"]').forEach(el => {
            const t = (el.innerText || '').trim();
            if (t && t.length < 180) out.push(t);
        });
        return out;
    }""")

def click_calendar_day(page, day_num):
    """달력에서 특정 날짜(예: 6, 7, 8) 칸을 찾아 클릭"""
    day_str = str(day_num)
    selectors = [
        # 진주시설공단 스타일: td 안에 날짜 숫자와 '예약가능(N)' 버튼이 같이 있음
        f"td:has-text('{day_str}') a:has-text('예약가능')",
        f"td:has-text('{day_str}') button:has-text('예약가능')",
        # 일반 달력 셀
        f"td a:text-is('{day_str}')",
        f"td button:text-is('{day_str}')",
        f"button[data-day='{day_str}']",
        f"[role='gridcell'] button:text-is('{day_str}')",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                # 정확한 날짜 숫자가 포함된 셀 우선 클릭
                for i in range(min(loc.count(), 5)):
                    el = loc.nth(i)
                    parent_text = el.evaluate("e => (e.closest('td') || e).innerText || ''")
                    if re.search(rf"(^|\D){day_str}(\D|$)", parent_text):
                        el.click(timeout=2500)
                        page.wait_for_timeout(1400)
                        return True
        except Exception:
            continue
    return False

class SitePrecisionAdapter(BaseAdapter):
    """진주·창원·함안 3일치(오늘~모레) 정밀 브라우저 시간표 수집기"""

    def fetch(self, test_mode=False):
        now = datetime.now(KST)
        dates = [(now + timedelta(days=i)) for i in range(3)]

        if test_mode:
            by_date = {}
            for idx, d in enumerate(dates):
                ds = d.strftime("%Y-%m-%d")
                by_date[ds] = [
                    {"time": "06:00~07:00", "period": "오전", "open": idx != 2},
                    {"time": "09:00~10:00", "period": "오전", "open": True},
                    {"time": "14:00~15:00", "period": "오후", "open": idx % 2 == 0},
                    {"time": "19:00~20:00", "period": "야간", "open": True},
                ]
            first_ds = dates[0].strftime("%Y-%m-%d")
            return self.build_result(
                status="ok",
                slots=by_date[first_ds],
                slots_by_date=by_date,
                note="3일치 정밀 로봇 테스트 정상",
            )

        if sync_playwright is None:
            return PublicCourtAdapter(self.config).fetch(test_mode=False)

        site_id = self.config.get("id", "")
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(
                    locale="ko-KR",
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
                )
                page = context.new_page()
                page.goto(self.config["url"], wait_until="networkidle", timeout=28000)
                page.wait_for_timeout(1800)

                # 창원시립/3·15 등 목록 페이지인 경우 '예약하기' 버튼 먼저 클릭
                has_time_already = page.evaluate("""() => /\\d{1,2}:\\d{2}\\s*[~\\-]\\s*\\d{1,2}:\\d{2}/.test(document.body.innerText || '')""")
                if not has_time_already:
                    for btn_label in ["예약하기", "대관신청", "예약현황", "일정확인", "신청하기"]:
                        loc = page.locator(f"a:has-text('{btn_label}'), button:has-text('{btn_label}')")
                        if loc.count() > 0:
                            try:
                                loc.first.click(timeout=3000)
                                page.wait_for_timeout(2200)
                                break
                            except Exception:
                                pass

                # 오늘·내일·모레 3일치 시간표 각각 수집
                slots_by_date = {}
                for d in dates:
                    ds = d.strftime("%Y-%m-%d")
                    clicked = click_calendar_day(page, d.day)
                    chunks = read_page_chunks(page)
                    day_slots = extract_slots_from_chunks(chunks)
                    if not day_slots:
                        day_slots = extract_slots_from_chunks(page.inner_text("body").splitlines())
                    if day_slots:
                        slots_by_date[ds] = day_slots
                    elif clicked:
                        # 날짜 클릭은 됐는데 시간표가 비어있다면 해당 날짜 마감 또는 로그인 필요
                        body_now = page.inner_text("body")
                        if not LOGIN_RE.search(body_now):
                            slots_by_date[ds] = [{"time": "예약불가/마감", "period": "전체", "open": False}]

                body_text = page.inner_text("body")
                browser.close()

            # 하나라도 시간표를 뽑았으면 성공!
            if slots_by_date:
                first_key = dates[0].strftime("%Y-%m-%d")
                default_slots = slots_by_date.get(first_key) or next(iter(slots_by_date.values()))
                total_open = sum(1 for s in default_slots if s.get("open"))
                return self.build_result(
                    status="ok",
                    slots=default_slots,
                    slots_by_date=slots_by_date,
                    note=f"3일치 정밀 수집 완료 · {len(slots_by_date)}일 시간표 확보 (오늘 가능 {total_open}건)",
                )

            # 함안스포츠클럽 등 클럽 일정 페이지 처리
            if site_id == "ha-sportsclub":
                has_tennis = "테니스" in body_text
                return self.build_result(
                    status="check_needed",
                    slots=[{"time": "클럽 일정 직접 확인", "period": "전체", "open": has_tennis, "checkOnly": True}],
                    note="함안스포츠클럽 이달의 일정은 아래 버튼으로 바로 확인해 줘",
                )

            # 로그인/본인인증 벽 감지 시 정직하게 check_needed 반환 (마감으로 오표시 금지!)
            if LOGIN_RE.search(body_text):
                return self.build_result(
                    status="check_needed",
                    slots=[{"time": "로그인 후 확인", "period": "전체", "open": False, "checkOnly": True}],
                    note="로그인·본인인증 후에만 시간표가 열리는 사이트야 (아래 버튼으로 바로 이동!)",
                )

            return self.build_result(
                status="check_needed",
                slots=[{"time": "사이트 직접 확인", "period": "전체", "open": False, "checkOnly": True}],
                note="사이트 보안·팝업 달력 때문에 자동 추출이 막혀 있어 (아래 버튼으로 바로 확인!)",
            )
        except Exception as e:
            return self.build_result(
                status="check_needed",
                slots=[{"time": "사이트 직접 확인", "period": "전체", "open": False, "checkOnly": True}],
                note=f"접속 지연으로 직접 확인 필요 ({str(e)[:50]})",
            )
