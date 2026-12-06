import base64
import json
import os
import re
from datetime import datetime
from .base import BaseAdapter, KST, UA_DESKTOP

try:
    import requests
except ImportError:
    requests = None

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

MODELS_LIST_URL = "https://generativelanguage.googleapis.com/v1beta/models"
PREFERRED_MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-4-hydrogen", "gemini-3-flash-preview"]
_CACHED_MODEL = None

def resolve_active_model(api_key):
    global _CACHED_MODEL
    if _CACHED_MODEL:
        return _CACHED_MODEL
    try:
        resp = requests.get(MODELS_LIST_URL, headers={"x-goog-api-key": api_key}, timeout=15)
        resp.raise_for_status()
        usable = [
            (m.get("name") or "").replace("models/", "")
            for m in resp.json().get("models", [])
            if "generateContent" in m.get("supportedGenerationMethods", []) and m.get("name")
        ]
        for pref in PREFERRED_MODELS:
            if pref in usable:
                _CACHED_MODEL = pref
                return _CACHED_MODEL
        for name in usable:
            low = name.lower()
            if ("flash" in low or "hydrogen" in low) and not any(x in low for x in ("embedding", "tts", "audio")):
                _CACHED_MODEL = name
                return _CACHED_MODEL
    except Exception:
        pass
    _CACHED_MODEL = "gemini-3.5-flash-lite"
    return _CACHED_MODEL

class AiVisionAdapter(BaseAdapter):
    """함안스포츠클럽 및 사용자가 새로 추가한 일반 사이트 전용 AI 눈 수집기"""

    def fetch(self, test_mode=False):
        today_str = datetime.now(KST).strftime("%Y-%m-%d")
        if test_mode:
            s = [{"time": "19:00~21:00", "period": "야간", "open": True}]
            return self.build_result("ok", slots=s, slots_by_date={today_str: s}, note="AI 눈 전용 모듈 테스트 정상")

        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key or requests is None or sync_playwright is None:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note="직접 확인이 필요한 사이트야")

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(locale="ko-KR", viewport={"width": 1280, "height": 1400}, user_agent=UA_DESKTOP)
                page = context.new_page()
                page.goto(self.config["url"], wait_until="networkidle", timeout=25000)
                page.wait_for_timeout(1500)
                shot_b64 = base64.b64encode(page.screenshot(type="jpeg", quality=70, full_page=True)).decode("ascii")
                body_text = page.inner_text("body")
                browser.close()

            model_id = resolve_active_model(api_key)
            prompt = f"""테니스장({self.config['name']}, 오늘 {today_str}) 화면을 보고 실제로 보이는 예약 시간표만 JSON으로 정리해.
시간표가 안 보이거나 로그인이 필요하면 status를 "check_needed"로 해.
형식: {{"status":"ok"|"check_needed","note":"한줄요약","slots":[{{"time":"09:00~11:00","period":"오전","open":true}}]}}
텍스트 참고: {body_text[:2000]}"""

            resp = requests.post(
                f"{MODELS_LIST_URL}/{model_id}:generateContent",
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/jpeg", "data": shot_b64}}]}],
                    "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                },
                timeout=35,
            )
            resp.raise_for_status()
            raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            raw = re.sub(r"^```json\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            ai_res = json.loads(raw)
            if ai_res.get("status") == "ok" and ai_res.get("slots"):
                slots = ai_res["slots"][:24]
                return self.build_result("ok", slots=slots, slots_by_date={today_str: slots}, note=f"🤖 {ai_res.get('note') or 'AI 확인 완료'}")
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note=f"🤖 {ai_res.get('note') or '직접 확인 필요'}")
        except Exception as e:
            return self.build_result("check_needed", slots=[{"time": "직접 확인", "period": "전체", "open": False, "checkOnly": True}], note=f"AI 확인 실패 ({str(e)[:50]})")
