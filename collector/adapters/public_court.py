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

class PublicCourtAdapter(BaseAdapter):
    """지자체 통합예약 / 시설관리공단 페이지 상태 확인 블록"""

    def fetch(self, test_mode=False):
        if test_mode:
            return self.build_result(
                status="ok",
                slots=[
                    {"time": "09:00", "period": "오전", "open": True},
                    {"time": "14:00", "period": "오후", "open": False},
                    {"time": "19:00", "period": "야간", "open": True},
                ],
                note="테스트 모드로 정상 동작 확인",
            )

        if requests is None or BeautifulSoup is None:
            return self.build_result(status="error", note="requests/beautifulsoup4 설치 필요")

        try:
            resp = requests.get(self.config["url"], headers=HEADERS, timeout=12)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            text = soup.get_text(" ", strip=True)

            # 예약 가능/신청 가능 신호 탐지
            has_open_keyword = bool(re.search(r"(예약\s*가능|신청\s*가능|접수\s*중)", text))
            has_closed_keyword = bool(re.search(r"(예약\s*마감|접수\s*마감|마감됨)", text))

            slots = [
                {"time": "현황", "period": "전체", "open": has_open_keyword}
            ]
            if has_open_keyword:
                note = "공식 페이지에서 예약 가능 표시 감지됨"
            elif has_closed_keyword:
                note = "공식 페이지에서 마감 표시 감지됨"
            else:
                note = "페이지 접속 성공 (로그인 또는 달력 클릭 필요)"

            return self.build_result(status="ok", slots=slots, note=note)
        except Exception as e:
            return self.build_result(status="error", note=f"접속 실패: {str(e)[:80]}")
