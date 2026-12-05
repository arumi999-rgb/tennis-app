from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))

class BaseAdapter:
    """모든 테니스 사이트 수집기가 따라야 하는 공통 블록"""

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
        raise NotImplementedError("각 사이트 어댑터에서 fetch를 구현해야 합니다.")
