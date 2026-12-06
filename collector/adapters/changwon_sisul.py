from datetime import datetime, timedelta
from .base import (
    BaseAdapter, KST, UA_DESKTOP, get_month_offsets,
    read_visible_leaf_table_rows, parse_table_slots
)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

def click_sisul_day(page, day_num):
    variants = [str(day_num), f"{day_num:02d}", f"{day_num}일"]
    coords = page.evaluate("""(variants) => {
        const set = new Set(variants);
        const els = Array.from(document.querySelectorAll('td, button, a, [role="gridcell"], [class*="day"], [class*="date"], [class*="cal"] div'));
        const matched = [];
        for (const el of els) {
            const r = el.getBoundingClientRect();
            if (r.width < 18 || r.height < 18 || r.width > 220 || r.height > 180) continue;
            const txt = (el.innerText || '').trim();
            if (!txt || txt.length > 45) continue;
            const first = txt.split(/\\s+/)[0];
            if (!set.has(first) && !set.has(txt)) continue;
            const cls = String(el.className || '').toLowerCase();
            if (el.disabled || el.getAttribute('aria-disabled') === 'true' || /disabled|past|impossible/.test(cls)) continue;
            matched.push({ x: r.left + r.width / 2, y: r.top + r.height / 2, area: r.width * r.height });
        }
        if (!matched.length) return null;
        matched.sort((a, b) => a.area - b.area);
        return matched[0];
    }""", variants)
    if coords:
        page.mouse.click(coords["x"], coords["y"])
        page.wait_for_timeout(1600)
        return True
    return False

class ChangwonSisulAdapter(BaseAdapter):
    """창원시설공단(sisulreserve.cwsisul.or.kr) 창원시립 8코트 전용 독립 수집기"""

    def fetch(self, test_mode=False):
        now = datetime.now(KST)
        today_str = now.strftime("%Y-%m-%d")
        if test_mode:
            s = [{"time": "08:00~09:00", "period": "오전", "open": True}, {"time": "09:00~10:00", "period": "오전", "open": False}]
            return self.build_result("ok", slots=s, slots_by_date={today_str: s}, note="창원시립 전용 모듈 테스트 정상")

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
                page.wait_for_timeout(1500)

                prev_day = None
                for offset in month_offsets:
                    target = now + timedelta(days=offset)
                    ds = target.strftime("%Y-%m-%d")
                    if prev_day is not None:
                        click_sisul_day(page, prev_day)
                        page.wait_for_timeout(250)
                    if not click_sisul_day(page, target.day):
                        prev_day = None
                        continue
                    prev_day = target.day
                    rows = read_visible_leaf_table_rows(page)
                    day_slots = parse_table_slots(
                        rows,
                        lambda txt, _: ("가능" in txt or "0 / 1" in txt or "0/1" in txt) and ("불가" not in txt),
                    )
                    if day_slots:
                        slots_by_date[ds] = day_slots
                browser.close()

            if slots_by_date:
                default_slots = slots_by_date.get(today_str) or next(iter(slots_by_date.values()))
                return self.build_result("ok", slots=default_slots, slots_by_date=slots_by_date, note=f"✅ 창원시립 전용 수집 ({len(slots_by_date)}일 완료)")
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="창원시립 시간표 미감지")
        except Exception as e:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note=f"창원시립 오류 ({str(e)[:50]})")
