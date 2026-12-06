import base64
import json
import os
import re
from datetime import datetime, timezone, timedelta
from .base import BaseAdapter
from .site_precision import SitePrecisionAdapter, click_calendar_day

try:
    import requests
except ImportError:
    requests = None

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

KST = timezone(timedelta(hours=9))
MODELS_LIST_URL = "https://generativelanguage.googleapis.com/v1beta/models"
PREFERRED_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-4-hydrogen",
    "gemini-3-flash-preview",
]

_CACHED_MODEL = None

def resolve_active_model(api_key):
    """구글 API에서 현재 사용 가능한 최신 Flash/빠른 모델을 자동으로 찾아 404 방지"""
    global _CACHED_MODEL
    if _CACHED_MODEL:
        return _CACHED_MODEL

    try:
        resp = requests.get(
            MODELS_LIST_URL,
            headers={"x-goog-api-key": api_key},
            timeout=15,
        )
        resp.raise_for_status()
        models = resp.json().get("models", [])
        usable = []
        for m in models:
            methods = m.get("supportedGenerationMethods", [])
            name = (m.get("name") or "").replace("models/", "")
            if "generateContent" in methods and name:
                usable.append(name)

        for pref in PREFERRED_MODELS:
            if pref in usable:
                _CACHED_MODEL = pref
                return _CACHED_MODEL

        for name in usable:
            low = name.lower()
            if ("flash" in low or "hydrogen" in low) and "embedding" not in low and "tts" not in low and "audio" not in low:
                _CACHED_MODEL = name
                return _CACHED_MODEL

        if usable:
            _CACHED_MODEL = usable[0]
            return _CACHED_MODEL
    except Exception:
        pass

    _CACHED_MODEL = "gemini-3.5-flash-lite"
    return _CACHED_MODEL

def ask_gemini_vision(api_key, site_name, today_str, screenshot_b64, page_text):
    model_id = resolve_active_model(api_key)
    endpoint = f"{MODELS_LIST_URL}/{model_id}:generateContent"

    prompt = f"""너는 한국 테니스장 예약 화면을 눈으로 보고 정리하는 AI 비서야.
사이트 이름: {site_name}
오늘 날짜(한국시간): {today_str}

첨부한 웹페이지 스크린샷과 텍스트를 보고, 화면에 실제로 보이는 예약 가능/마감 시간표만 정확히 JSON으로 정리해.
절대 화면에 없는 시간표를 지어내지 마.
만약 로그인이나 본인인증이 필요하거나, 달력/시간표가 화면에 아예 안 보이면 status를 "check_needed"로 해.

반드시 아래 JSON 형식만 출력해 (마크다운 코드블록 없이 순수 JSON):
{{
  "status": "ok" 또는 "check_needed",
  "note": "초보자도 한눈에 이해할 수 있는 짧은 한국어 요약 1줄 (예: 오늘 16개 시간대 예약 가능 / 로그인 필요)",
  "slots": [
    {{"time": "06:00~07:00", "period": "오전", "open": true}}
  ]
}}

페이지 텍스트 참고(일부):
{page_text[:2500]}
"""
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": "image/jpeg",
                            "data": screenshot_b64,
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(
        endpoint,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        json=payload,
        timeout=40,
    )
    resp.raise_for_status()
    data = resp.json()
    raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text, flags=re.MULTILINE).strip()
    return json.loads(raw_text)

def smart_click_day(page, day_num):
    """일반 table 달력 + 창원시설공단 같은 React div/grid 달력 모두에서 날짜 칸 클릭"""
    if click_calendar_day(page, day_num):
        return True
    try:
        clicked = page.evaluate("""(dayStr) => {
            const candidates = Array.from(document.querySelectorAll(
                'button, a, td, [role="gridcell"], [class*="day"], [class*="date"], [class*="cal"] div, [class*="calendar"] div'
            ));
            for (const el of candidates) {
                const rect = el.getBoundingClientRect();
                if (rect.width < 16 || rect.height < 16 || rect.width > 220 || rect.height > 180) continue;
                const txt = (el.innerText || '').trim();
                if (!txt || txt.length > 40) continue;
                const lines = txt.split(/\s+/);
                if (lines[0] === dayStr || txt === dayStr) {
                    const disabled = el.disabled || el.getAttribute('aria-disabled') === 'true' || /disabled|past|off/.test(el.className || '');
                    if (disabled) continue;
                    el.click();
                    return true;
                }
            }
            return false;
        }""", str(day_num))
        if clicked:
            page.wait_for_timeout(2000)
            return True
    except Exception:
        pass
    return False

class AiVisionAdapter(BaseAdapter):
    """Playwright로 화면을 찍고 Gemini AI 눈으로 시간표를 읽어 정리하는 어댑터"""

    def fetch(self, test_mode=False):
        now = datetime.now(KST)
        today_str = now.strftime("%Y-%m-%d")

        if test_mode:
            return self.build_result(
                status="ok",
                slots=[
                    {"time": "06:00~07:00", "period": "오전", "open": True},
                    {"time": "09:00~10:00", "period": "오전", "open": True},
                    {"time": "19:00~20:00", "period": "야간", "open": False},
                ],
                slots_by_date={
                    today_str: [
                        {"time": "06:00~07:00", "period": "오전", "open": True},
                        {"time": "09:00~10:00", "period": "오전", "open": True},
                        {"time": "19:00~20:00", "period": "야간", "open": False},
                    ]
                },
                note="AI 눈(자동 모델 탐지) 테스트 정상",
            )

        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key or requests is None or sync_playwright is None:
            fallback = SitePrecisionAdapter(self.config).fetch(test_mode=False)
            if not api_key:
                fallback["note"] = "[AI 열쇠 미등록] " + fallback.get("note", "")
            return fallback

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(
                    locale="ko-KR",
                    viewport={"width": 1280, "height": 1400},
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
                )
                page = context.new_page()
                page.goto(self.config["url"], wait_until="networkidle", timeout=28000)
                page.wait_for_timeout(1800)

                has_time = page.evaluate("""() => /\d{1,2}:\d{2}\s*[~\-]\s*\d{1,2}:\d{2}/.test(document.body.innerText || '')""")
                if not has_time:
                    # 1) 창원시립처럼 여러 코트 카드가 있는 경우 '실내테니스장 1번코트' 등 테니스 카드의 예약하기 우선 클릭
                    clicked_card = page.evaluate("""() => {
                        const keywords = ['실내테니스장 1번코트', '실내테니스장', '테니스장', '야외경기장'];
                        const btns = Array.from(document.querySelectorAll('a, button')).filter(el => (el.innerText || '').includes('예약하기'));
                        for (const kw of keywords) {
                            for (const btn of btns) {
                                const card = btn.closest('li, article, .card, .box, div');
                                if (card && (card.innerText || '').includes(kw)) {
                                    btn.click();
                                    return true;
                                }
                            }
                        }
                        return false;
                    }""")
                    if clicked_card:
                        page.wait_for_timeout(2600)
                    else:
                        for btn_label in ["예약하기", "대관신청", "예약현황", "일정확인"]:
                            loc = page.locator(f"a:has-text('{btn_label}'), button:has-text('{btn_label}')")
                            if loc.count() > 0:
                                try:
                                    loc.first.click(timeout=3000)
                                    page.wait_for_timeout(2200)
                                    break
                                except Exception:
                                    pass

                slots_by_date = {}
                final_note = ""
                final_status = "ok"

                for offset in (0, 1):
                    target_date = now + timedelta(days=offset)
                    ds = target_date.strftime("%Y-%m-%d")
                    if offset == 1:
                        clicked = smart_click_day(page, target_date.day)
                        if not clicked:
                            break
                    else:
                        smart_click_day(page, target_date.day)

                    shot_bytes = page.screenshot(type="jpeg", quality=72, full_page=True)
                    shot_b64 = base64.b64encode(shot_bytes).decode("ascii")
                    body_text = page.inner_text("body")

                    ai_res = ask_gemini_vision(api_key, self.config["name"], ds, shot_b64, body_text)
                    ai_status = ai_res.get("status", "check_needed")
                    ai_slots = ai_res.get("slots") or []
                    ai_note = ai_res.get("note") or ""

                    if offset == 0:
                        final_status = ai_status
                        final_note = f"🤖 AI 확인: {ai_note}" if ai_note else "🤖 AI 화면 분석 완료"

                    if ai_status == "ok" and ai_slots:
                        slots_by_date[ds] = ai_slots[:24]
                    elif offset == 0:
                        break

                browser.close()

            if slots_by_date:
                default_slots = slots_by_date.get(today_str) or next(iter(slots_by_date.values()))
                return self.build_result(
                    status="ok",
                    slots=default_slots,
                    slots_by_date=slots_by_date,
                    note=final_note,
                )

            return self.build_result(
                status="check_needed",
                slots=[{"time": "직접 확인 필요", "period": "전체", "open": False, "checkOnly": True}],
                note=final_note or "🤖 AI 확인: 로그인 또는 직접 확인이 필요한 사이트야",
            )
        except Exception as e:
            return self.build_result(
                status="check_needed",
                slots=[{"time": "직접 확인 필요", "period": "전체", "open": False, "checkOnly": True}],
                note=f"🤖 AI 분석 오류 ({str(e)[:60]})",
            )
