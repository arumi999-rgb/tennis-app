import re
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))
TIME_RANGE_RE = re.compile(r"(\d{1,2}:\d{2}\s*[~\-]\s*\d{1,2}:\d{2})")
UA_DESKTOP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"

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

def get_month_offsets(now, collect_days):
    offsets = [i for i in range(int(collect_days)) if (now + timedelta(days=i)).month == now.month]
    return offsets if offsets else [0, 1, 2]

def read_visible_leaf_table_rows(page):
    """화면에 실제로 보이는 가장 안쪽 tr 행만 추출 (숨겨진 이전 날짜 표 및 중첩 바깥 tr 완전 제외)"""
    return page.evaluate("""() => {
        return Array.from(document.querySelectorAll('table tr'))
            .filter(tr => !tr.querySelector('table') && tr.offsetParent !== null && tr.getBoundingClientRect().height > 0)
            .map(tr => Array.from(tr.children).map(td => (td.innerText || '').trim()));
    }""")

def parse_table_slots(rows, open_check_fn):
    slots = []
    seen = set()
    for cols in rows:
        row_text = " | ".join(cols)
        m = TIME_RANGE_RE.search(row_text)
        if not m:
            continue
        t_label = m.group(1).replace(" ", "")
        if t_label in seen:
            continue
        seen.add(t_label)
        slots.append({
            "time": t_label,
            "period": classify_period(t_label),
            "open": bool(open_check_fn(row_text, cols)),
        })
    return slots

class BaseAdapter:
    """모든 지역 전용 수집기가 상속하는 공통 틀"""

    def __init__(self, site_config):
        self.config = site_config

    def now_kst(self):
        return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")

    def build_result(self, status, slots=None, slots_by_date=None, note=""):
        return {
            "id": self.config["id"],
            "name": self.config["name"],
            "region": self.config["region"],
            "category": self.config["category"],
            "url": self.config["url"],
            "checked_at": self.now_kst(),
            "status": status,
            "slots": slots or [],
            "slots_by_date": slots_by_date or {},
            "note": note,
        }

    def fetch(self, test_mode=False):
        raise NotImplementedError
