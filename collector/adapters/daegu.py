from datetime import datetime, timedelta
from .base import (
    BaseAdapter, KST, UA_DESKTOP, get_month_offsets,
    read_visible_leaf_table_rows, parse_table_slots
)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

class DaeguDalseongAdapter(BaseAdapter):
    """대구 달성군시설관리공단(화원·다사매곡·현풍 18코트) 전용 독립 수집기"""

    def fetch(self, test_mode=False):
        now = datetime.now(KST)
        today_str = now.strftime("%Y-%m-%d")
        if test_mode:
            s = [{"time": "07:00~09:00", "period": "오전", "open": True}, {"time": "21:00~23:00", "period": "야간", "open": False}]
            return self.build_result("ok", slots=s, slots_by_date={today_str: s}, note="대구 달성군 전용 모듈 테스트 정상")

        if sync_playwright is None:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="Playwright 미설치")

        fac_label = self.config.get("facility_label", "")
        court_label = self.config.get("court_label", "")
        month_offsets = get_month_offsets(now, self.config.get("collect_days", 30))
        slots_by_date = {}

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(locale="ko-KR", viewport={"width": 1280, "height": 1400}, user_agent=UA_DESKTOP)
                page = context.new_page()
                page.goto(self.config["url"], wait_until="networkidle", timeout=28000)
                page.wait_for_timeout(1000)

                for offset in month_offsets:
                    target = now + timedelta(days=offset)
                    ds = target.strftime("%Y-%m-%d")
                    page.evaluate("""(ds) => {
                        const inputs = Array.from(document.querySelectorAll('input[type="text"], input[type="date"]'));
                        for (const inp of inputs) {
                            const ph = (inp.placeholder || '') + (inp.id || '') + (inp.name || '') + (inp.title || '');
                            if (/date|day|cal|예약일|날짜/i.test(ph) || /^\\d{4}-\\d{2}-\\d{2}$/.test(inp.value || '')) {
                                inp.value = ds;
                                inp.dispatchEvent(new Event('input', { bubbles: true }));
                                inp.dispatchEvent(new Event('change', { bubbles: true }));
                                break;
                            }
                        }
                    }""", ds)
                    page.wait_for_timeout(350)

                    popup = None
                    try:
                        with context.expect_page(timeout=12000) as popup_info:
                            btn = page.locator("a:has-text('예약현황'), button:has-text('예약현황')")
                            if btn.count() > 0:
                                btn.first.click(timeout=3000)
                        popup = popup_info.value
                        popup.wait_for_load_state("networkidle", timeout=15000)
                        popup.wait_for_timeout(600)

                        popup.evaluate("""(fac) => {
                            const sels = Array.from(document.querySelectorAll('select'));
                            if (sels[0] && fac) {
                                const opt = Array.from(sels[0].options).find(o => (o.text || '').includes(fac));
                                if (opt) { sels[0].value = opt.value; sels[0].dispatchEvent(new Event('change', { bubbles: true })); }
                            }
                        }""", fac_label)
                        popup.wait_for_timeout(650)

                        popup.evaluate("""(court) => {
                            const sels = Array.from(document.querySelectorAll('select'));
                            if (sels[1] && court) {
                                const opt = Array.from(sels[1].options).find(o => (o.text || '').trim() === court || (o.text || '').includes(court));
                                if (opt) { sels[1].value = opt.value; sels[1].dispatchEvent(new Event('change', { bubbles: true })); }
                            }
                        }""", court_label)
                        popup.wait_for_timeout(350)

                        search_btn = popup.locator("button:has-text('검색'), a:has-text('검색'), input[value='검색']")
                        if search_btn.count() > 0:
                            search_btn.first.click(timeout=3000)
                            popup.wait_for_timeout(1000)

                        rows = read_visible_leaf_table_rows(popup)
                        day_slots = parse_table_slots(rows, lambda txt, _: "예약가능" in txt)
                        if day_slots:
                            slots_by_date[ds] = day_slots
                    except Exception:
                        pass
                    finally:
                        if popup:
                            try:
                                popup.close()
                            except Exception:
                                pass
                browser.close()

            if slots_by_date:
                default_slots = slots_by_date.get(today_str) or next(iter(slots_by_date.values()))
                return self.build_result("ok", slots=default_slots, slots_by_date=slots_by_date, note=f"✅ 대구 달성군 전용 수집 ({len(slots_by_date)}일 완료)")
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="대구 달성군 시간표 미감지")
        except Exception as e:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note=f"대구 수집 오류 ({str(e)[:50]})")
