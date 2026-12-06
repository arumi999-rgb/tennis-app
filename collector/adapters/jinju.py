from datetime import datetime, timedelta
from .base import (
    BaseAdapter, KST, UA_DESKTOP, TIME_RANGE_RE, classify_period,
    get_month_offsets, read_visible_leaf_table_rows, parse_table_slots
)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

def extract_wjpsc_slots(page):
    rows = read_visible_leaf_table_rows(page)
    table_slots = parse_table_slots(
        rows,
        lambda txt, _: ("가능" in txt or "선택" in txt or "신청" in txt) and not any(k in txt for k in ("불가", "마감", "완료")),
    )
    if table_slots:
        return table_slots

    chunks = page.evaluate("""() => {
        const out = [];
        document.querySelectorAll('li, button, label, a, div, span').forEach(el => {
            if (el.offsetParent === null) return;
            const t = (el.innerText || '').trim();
            if (!t || t.length > 90) return;
            if (/\\d{1,2}:\\d{2}\\s*[~\\-]\\s*\\d{1,2}:\\d{2}/.test(t)) {
                out.push({ text: t, cls: String(el.className || ''), disabled: Boolean(el.disabled) });
            }
        });
        return out;
    }""")
    slots, seen = [], set()
    for item in chunks:
        txt = " ".join(str(item.get("text", "")).split())
        cls = str(item.get("cls", "")).lower()
        m = TIME_RANGE_RE.search(txt)
        if not m:
            continue
        t_label = m.group(1).replace(" ", "")
        if t_label in seen:
            continue
        closed = item.get("disabled") or any(k in txt for k in ("마감", "불가", "완료", "예약됨")) or any(k in cls for k in ("disabled", "closed", "full", "end", "off"))
        opened = any(k in txt for k in ("가능", "선택", "신청")) and not closed
        if opened or closed:
            seen.add(t_label)
            slots.append({"time": t_label, "period": classify_period(t_label), "open": opened})
    return slots[:32]

def click_jinju_day(page, day_num, require_open_btn=False):
    day_str = str(day_num)
    return page.evaluate("""([dayStr, reqOpen]) => {
        const tds = Array.from(document.querySelectorAll('table td'));
        for (const td of tds) {
            const txt = (td.innerText || '').trim();
            if (txt.split(/\\s+/)[0] !== dayStr) continue;
            const btns = Array.from(td.querySelectorAll('a, button'));
            const target = reqOpen
                ? btns.find(el => (el.innerText || '').includes('예약가능'))
                : (btns.find(el => (el.innerText || '').includes('예약가능')) || btns[0] || td);
            if (target) { target.click(); return true; }
        }
        return false;
    }""", [day_str, require_open_btn])

class JinjuAdapter(BaseAdapter):
    """진주종합경기장(jjsiseol.or.kr) 및 서진주스포츠클럽(wjpsc.or.kr) 전용 독립 수집기"""

    def fetch(self, test_mode=False):
        now = datetime.now(KST)
        today_str = now.strftime("%Y-%m-%d")
        if test_mode:
            s = [{"time": "06:00~07:00", "period": "오전", "open": True}, {"time": "19:00~20:00", "period": "야간", "open": False}]
            return self.build_result("ok", slots=s, slots_by_date={today_str: s}, note="진주 전용 모듈 테스트 정상")

        if sync_playwright is None:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="Playwright 미설치")

        url = self.config.get("url", "")
        is_jjsiseol = "jjsiseol.or.kr" in url
        month_offsets = get_month_offsets(now, self.config.get("collect_days", 30))
        slots_by_date = {}
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(locale="ko-KR", viewport={"width": 1280, "height": 1500}, user_agent=UA_DESKTOP)
                page = context.new_page()
                page.goto(url, wait_until="networkidle", timeout=28000)
                page.wait_for_timeout(1500)

                for offset in month_offsets:
                    target = now + timedelta(days=offset)
                    ds = target.strftime("%Y-%m-%d")
                    clicked = click_jinju_day(page, target.day, require_open_btn=is_jjsiseol)
                    if offset > 0 and not clicked:
                        continue
                    page.wait_for_timeout(1200)
                    if is_jjsiseol:
                        rows = read_visible_leaf_table_rows(page)
                        day_slots = parse_table_slots(rows, lambda txt, _: "예약가능" in txt and "불가" not in txt)
                    else:
                        day_slots = extract_wjpsc_slots(page)
                    if day_slots:
                        slots_by_date[ds] = day_slots
                browser.close()

            if slots_by_date:
                default_slots = slots_by_date.get(today_str) or next(iter(slots_by_date.values()))
                return self.build_result("ok", slots=default_slots, slots_by_date=slots_by_date, note=f"✅ 진주 전용 수집 ({len(slots_by_date)}일 완료)")
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="진주 시간표 미감지 (사이트 직접 확인)")
        except Exception as e:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note=f"진주 수집 오류 ({str(e)[:50]})")
