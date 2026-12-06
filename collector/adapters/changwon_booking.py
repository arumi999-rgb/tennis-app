from datetime import datetime, timedelta
from .base import (
    BaseAdapter, KST, UA_DESKTOP, get_month_offsets,
    read_visible_leaf_table_rows, parse_table_slots
)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

class ChangwonBookingAdapter(BaseAdapter):
    """창원시 일상플러스 통합예약(3·15, 우산동 무료 4코트) 전용 독립 수집기"""

    def fetch(self, test_mode=False):
        now = datetime.now(KST)
        today_str = now.strftime("%Y-%m-%d")
        if test_mode:
            s = [{"time": "09:00~11:00", "period": "오전", "open": True}, {"time": "19:00~21:00", "period": "야간", "open": False}]
            return self.build_result("ok", slots=s, slots_by_date={today_str: s}, note="창원 통합예약 전용 모듈 테스트 정상")

        if sync_playwright is None:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="Playwright 미설치")

        month_offsets = get_month_offsets(now, self.config.get("collect_days", 30))
        slots_by_date = {}
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(locale="ko-KR", viewport={"width": 1280, "height": 1500}, user_agent=UA_DESKTOP)
                page = context.new_page()
                page.goto(self.config["url"], wait_until="networkidle", timeout=28000)
                page.wait_for_timeout(1400)

                try:
                    btn = page.locator("a:has-text('예약하기'), button:has-text('예약하기')")
                    if btn.count() > 0:
                        btn.first.click(timeout=3500)
                        page.wait_for_timeout(1600)
                except Exception:
                    pass

                for offset in month_offsets:
                    target = now + timedelta(days=offset)
                    ds = target.strftime("%Y-%m-%d")
                    clicked_ok = page.evaluate("""(dayStr) => {
                        const tds = Array.from(document.querySelectorAll('table td'));
                        for (const td of tds) {
                            const txt = (td.innerText || '').trim();
                            if (txt.split(/\\s+/)[0] !== dayStr) continue;
                            const b = Array.from(td.querySelectorAll('a, button')).find(el => (el.innerText || '').includes('예약가능'));
                            if (b) { b.click(); return true; }
                        }
                        return false;
                    }""", str(target.day))
                    if not clicked_ok:
                        continue
                    page.wait_for_timeout(1200)
                    rows = read_visible_leaf_table_rows(page)
                    day_slots = parse_table_slots(
                        rows,
                        lambda txt, _: ("가능" in txt or "0/1" in txt or "0 / 1" in txt) and ("불가" not in txt),
                    )
                    if day_slots:
                        slots_by_date[ds] = day_slots
                browser.close()

            if slots_by_date:
                default_slots = slots_by_date.get(today_str) or next(iter(slots_by_date.values()))
                return self.build_result("ok", slots=default_slots, slots_by_date=slots_by_date, note=f"✅ 창원 무료코트 전용 수집 ({len(slots_by_date)}일 완료)")
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="창원 통합예약 시간표 미감지")
        except Exception as e:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note=f"창원 무료코트 오류 ({str(e)[:50]})")
