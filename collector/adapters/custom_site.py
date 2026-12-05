import re
from .base import BaseAdapter

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    requests = None
    BeautifulSoup = None

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/124.0 Mobile Safari/537.36"
}

class CustomSiteAdapter(BaseAdapter):
    """동호회·클럽·사설 테니스장 공지/모집 페이지 확인 블록"""

    def fetch(self, test_mode=False):
        if test_mode:
            return self.build_result(
                status="ok",
                slots=[
                    {"time": "19:00", "period": "야간", "open": True},
                ],
                note="동호회·클럽 테스트 모드 정상 동작",
            )

        if requests is None or BeautifulSoup is None:
            return self.build_result(status="error", note="requests/beautifulsoup4 설치 필요")

        try:
            resp = requests.get(self.config["url"], headers=HEADERS, timeout=12)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            text = soup.get_text(" ", strip=True)

            has_recruit = bool(re.search(r"(게스트|모집|정모|참가|테니스)", text))
            return self.build_result(
                status="ok",
                slots=[{"time": "모집확인", "period": "전체", "open": has_recruit}],
                note="모집/일정 키워드 감지됨" if has_recruit else "새 모집 글 없음",
            )
        except Exception as e:
            return self.build_result(status="error", note=f"접속 실패: {str(e)[:80]}")
