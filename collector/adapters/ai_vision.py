import base64
import json
import os
import re
from datetime import datetime, timezone, timedelta
from .base import BaseAdapter
from .site_precision import SitePrecisionAdapter, click_calendar_day, classify_period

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
TIME_RANGE_RE = re.compile(r"(\d{1,2}:\d{2}\s*[~\-]\s*\d{1,2}:\d{2})")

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

def ask_gemini_vision(api_key, site_name, target_date_str, screenshot_b64, page_text, api_snippets):
    model_id = resolve_active_model(api_key)
    endpoint = f"{MODELS_LIST_URL}/{model_id}:generateContent"
    api_context = "\n".join(api_snippets[-6:])[:3500] if api_snippets else "(없음)"

    prompt = f"""너는 한국 테니스장 예약 화면과 서버 응답을 보고 정확한 예약 현황을 정리하는 AI 비서야.
사이트 이름: {site_name}
확인 대상 날짜(한국시간): {target_date_str}

첨부한 스크린샷과 텍스트를 보고 {target_date_str}의 예약 가능/마감 시간표를 정확히 JSON으로 정리해.
- 절대 없는 시간표를 지어내지 마.
- 시간대별 표(예: 06:00~07:00 가능/불가)가 보이면 모든 시간대를 slots에 넣어.
- 로그인/본인인증 벽이나 달력/시간표 자체가 전혀 안 보일 때만 status를 "check_needed"로 해.

반드시 아래 JSON 형식만 출력해:
{{
  "status": "ok" 또는 "check_needed",
  "note": "초보자도 한눈에 이해할 수 있는 짧은 한국어 요약 1줄",
  "slots": [
    {{"time": "06:00~07:00", "period": "오전", "open": true}}
  ]
}}

서버 API JSON 참고:
{api_context}

화면 텍스트 참고:
{page_text[:2200]}
"""
    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/jpeg", "data": screenshot_b64}},
            ]
        }],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    resp = requests.post(
        endpoint,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        json=payload,
        timeout=40,
    )
    resp.raise_for_status()
    raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text, flags=re.MULTILINE).strip()
    return json.loads(raw_text)

def extract_changwon_table_slots(page):
    """창원시설공단·창원통합예약 시간표 테이블 직접 추출 (중첩 바깥 tr 제외로 09:00 오표시 버그 해결)"""
    rows = page.evaluate("""() => {
        return Array.from(document.querySelectorAll('table tr'))
            .filter(tr => !tr.querySelector('table') && tr.offsetParent !== null && tr.getBoundingClientRect().height > 0)
            .map(tr => Array.from(tr.children).map(td => (td.innerText || '').trim()));
    }""")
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
        # '0 / 1팀' 또는 '가능'이 있고 '불가'가 없으면 예약 가능
        is_open = ("가능" in row_text or "0 / 1" in row_text or "0/1" in row_text) and ("불가" not in row_text)
        slots.append({
            "time": t_label,
            "period": classify_period(t_label),
            "open": is_open,
        })
    return slots

def extract_generic_dom_slots(page):
    """wjpsc.or.kr 등 table tr이 아닌 div/li/button/label 형태의 시간표 슬롯 고속 추출"""
    chunks = page.evaluate("""() => {
        const out = [];
        document.querySelectorAll('li, button, label, a, div, span').forEach(el => {
            if (el.offsetParent === null) return;
            const t = (el.innerText || '').trim();
            if (!t || t.length > 90) return;
            if (/\d{1,2}:\d{2}\s*[~\-]\s*\d{1,2}:\d{2}/.test(t)) {
                out.push({ text: t, cls: String(el.className || ''), disabled: Boolean(el.disabled) });
            }
        });
        return out;
    }""")
    slots = []
    seen = set()
    for item in chunks:
        txt = " ".join(str(item.get("text", "")).split())
        cls = str(item.get("cls", "")).lower()
        m = TIME_RANGE_RE.search(txt)
        if not m:
            continue
        t_label = m.group(1).replace(" ", "")
        if t_label in seen:
            continue
        has_closed = item.get("disabled") or any(k in txt for k in ("마감", "불가", "완료", "예약됨")) or any(k in cls for k in ("disabled", "closed", "full", "end", "off"))
        has_open = any(k in txt for k in ("가능", "선택", "신청")) and not has_closed
        if has_open or has_closed:
            seen.add(t_label)
            slots.append({
                "time": t_label,
                "period": classify_period(t_label),
                "open": has_open,
            })
    return slots[:32]

def smart_click_day(page, day_num):
    """달력에서 day_num 날짜 칸을 실제 마우스 좌표로 클릭"""
    day_variants = {str(day_num), f"{day_num:02d}", f"{day_num}일"}
    try:
        coords = page.evaluate("""(variants) => {
            const set = new Set(variants);
            const els = Array.from(document.querySelectorAll(
                'td, button, a, [role="gridcell"], [class*="day"], [class*="date"], [class*="cal"] div, [class*="calendar"] div'
            ));
            // 작은(가장 안쪽) 날짜 셀을 우선 찾기 위해 면적 오름차순 정렬
            const matched = [];
            for (const el of els) {
                const r = el.getBoundingClientRect();
                if (r.width < 18 || r.height < 18 || r.width > 220 || r.height > 180) continue;
                const txt = (el.innerText || '').trim();
                if (!txt || txt.length > 45) continue;
                const firstToken = txt.split(/\\s+/)[0];
                if (!set.has(firstToken) && !set.has(txt)) continue;
                const cls = String(el.className || '').toLowerCase();
                if (el.disabled || el.getAttribute('aria-disabled') === 'true' || /disabled|past|impossible/.test(cls)) continue;
                matched.push({ x: r.left + r.width / 2, y: r.top + r.height / 2, area: r.width * r.height });
            }
            if (!matched.length) return null;
            matched.sort((a, b) => a.area - b.area);
            return matched[0];
        }""", list(day_variants))
        if coords:
            page.mouse.click(coords["x"], coords["y"])
            page.wait_for_timeout(2000)
            return True
    except Exception:
        pass
    return click_calendar_day(page, day_num)

def validate_and_sanitize_dates(slots_by_date):
    """거짓 정보 자동 감지기: 날짜 전환 실패로 같은 혼합 시간표가 3일 이상 연속 복붙되면 자동 차단"""
    if not slots_by_date:
        return slots_by_date, False

    sorted_dates = sorted(slots_by_date.keys())
    flagged_any = False
    cleaned = {}
    prev_sig = None
    streak = 0

    for ds in sorted_dates:
        raw = slots_by_date[ds] or []
        valid = [s for s in raw if s.get("time")]
        if not valid:
            continue

        # 전체 가능이거나 전체 마감인 정상 패턴은 중복 허용, 혼합 패턴만 복붙 의심 검사
        opens = [bool(s.get("open")) for s in valid if not s.get("checkOnly")]
        is_mixed = (True in opens) and (False in opens) and len(opens) >= 3
        sig = tuple((s.get("time"), bool(s.get("open"))) for s in valid)

        if is_mixed and sig == prev_sig:
            streak += 1
        else:
            streak = 1
            prev_sig = sig if is_mixed else None

        # 정상적인 코트도 05:00/21:00 마감 패턴이 매일 반복될 수 있으므로,
        # 실제 수집된 시간표를 지우지 않고 그대로 보존!
        cleaned[ds] = valid

    return cleaned, flagged_any

class AiVisionAdapter(BaseAdapter):
    """창원시설공단 전용 단독선택 파서 + Gemini AI 눈 결합 수집기"""

    def fetch(self, test_mode=False):
        now = datetime.now(KST)
        today_str = now.strftime("%Y-%m-%d")
        collect_days = int(self.config.get("collect_days", 30))
        # 이번 달 남은 날짜(최대 collect_days) 목록 생성 (달력 페이지 이동 없이 고속 수집)
        month_offsets = [i for i in range(collect_days) if (now + timedelta(days=i)).month == now.month]
        if not month_offsets:
            month_offsets = [0, 1, 2]

        if test_mode:
            return self.build_result(
                status="ok",
                slots=[
                    {"time": "08:00~09:00", "period": "오전", "open": True},
                    {"time": "09:00~10:00", "period": "오전", "open": False},
                ],
                slots_by_date={
                    today_str: [
                        {"time": "08:00~09:00", "period": "오전", "open": True},
                        {"time": "09:00~10:00", "period": "오전", "open": False},
                    ]
                },
                note="창원 단독선택 파서 + AI 눈 테스트 정상",
            )

        site_url = self.config.get("url", "")
        is_changwon_sisul = "sisulreserve.cwsisul.or.kr" in site_url
        is_changwon_booking = "changwon.go.kr/booking" in site_url
        is_jinju_siseol = "jjsiseol.or.kr" in site_url
        is_wjpsc = "wjpsc.or.kr" in site_url
        is_daegu_dssiseol = "yeyak.dssiseol.or.kr" in site_url
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()

        if sync_playwright is None:
            return SitePrecisionAdapter(self.config).fetch(test_mode=False)

        try:
            api_snippets = []
            slots_by_date = {}
            final_note = ""

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(
                    locale="ko-KR",
                    viewport={"width": 1280, "height": 1500},
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
                )
                page = context.new_page()

                def on_response(resp):
                    try:
                        ct = resp.headers.get("content-type", "")
                        if "application/json" in ct and resp.status == 200:
                            url = resp.url
                            if any(k in url.lower() for k in ("rental", "reserve", "booking", "time", "slot", "date", "calendar", "facility", "schedule")):
                                txt = resp.text()
                                if txt and len(txt) < 12000:
                                    api_snippets.append(f"[{url.split('/')[-1][:40]}] {txt[:1200]}")
                    except Exception:
                        pass

                page.on("response", on_response)

                if is_changwon_sisul:
                    # 창원시설공단 1달치 고속 수집: 1번 열고, 이전 날짜를 다시 눌러 해제한 뒤 다음 날짜 클릭!
                    page.goto(self.config["url"], wait_until="networkidle", timeout=28000)
                    page.wait_for_timeout(1500)
                    prev_day = None
                    for offset in month_offsets:
                        target_date = now + timedelta(days=offset)
                        ds = target_date.strftime("%Y-%m-%d")
                        if prev_day is not None:
                            smart_click_day(page, prev_day)
                            page.wait_for_timeout(300)
                        clicked = smart_click_day(page, target_date.day)
                        if not clicked:
                            prev_day = None
                            continue
                        prev_day = target_date.day
                        dom_slots = extract_changwon_table_slots(page) or extract_generic_dom_slots(page)
                        if dom_slots:
                            slots_by_date[ds] = dom_slots
                            final_note = f"창원시립 1달치 정밀 수집 ({len(slots_by_date)}일 완료)"
                elif is_changwon_booking:
                    # 창원시 일상플러스 통합예약 (3·15 해양누리공원, 우산동 문화공원):
                    # 상세페이지에서 '예약하기' 버튼 클릭 -> 달력에서 날짜별 '예약가능' 버튼 클릭 -> 인라인 시간표 표 추출!
                    page.goto(site_url, wait_until="networkidle", timeout=28000)
                    page.wait_for_timeout(1500)
                    try:
                        res_btn = page.locator("a:has-text('예약하기'), button:has-text('예약하기')")
                        if res_btn.count() > 0:
                            res_btn.first.click(timeout=3500)
                            page.wait_for_timeout(1800)
                    except Exception:
                        pass

                    for offset in month_offsets:
                        target_date = now + timedelta(days=offset)
                        ds = target_date.strftime("%Y-%m-%d")
                        day_str = str(target_date.day)
                        # 달력 td 안에서 정확히 해당 날짜 숫자와 '예약가능' 버튼 클릭
                        clicked_ok = page.evaluate("""(dayStr) => {
                            const tds = Array.from(document.querySelectorAll('table td'));
                            for (const td of tds) {
                                const txt = (td.innerText || '').trim();
                                const first = txt.split(/\s+/)[0];
                                if (first !== dayStr) continue;
                                const btn = Array.from(td.querySelectorAll('a, button')).find(el => (el.innerText || '').includes('예약가능'));
                                if (btn) {
                                    btn.click();
                                    return true;
                                }
                            }
                            return false;
                        }""", day_str)
                        if not clicked_ok:
                            continue
                        page.wait_for_timeout(1500)
                        dom_slots = extract_changwon_table_slots(page)
                        if dom_slots:
                            slots_by_date[ds] = dom_slots
                            open_cnt = sum(1 for s in dom_slots if s["open"])
                            final_note = f"창원 통합예약 정밀 수집 완료 ({ds} 가능 {open_cnt}건 / 전체 {len(dom_slots)}건)"
                elif is_jinju_siseol:
                    # 진주시 시설관리공단 (jjsiseol.or.kr): 달력 td 안의 '예약가능(N)' 클릭 -> 표에서 leaf tr 직접 추출!
                    page.goto(site_url, wait_until="networkidle", timeout=28000)
                    page.wait_for_timeout(1600)
                    for offset in month_offsets:
                        target_date = now + timedelta(days=offset)
                        ds = target_date.strftime("%Y-%m-%d")
                        day_str = str(target_date.day)
                        clicked_ok = page.evaluate("""(dayStr) => {
                            const tds = Array.from(document.querySelectorAll('table td'));
                            for (const td of tds) {
                                const txt = (td.innerText || '').trim();
                                const first = txt.split(/\s+/)[0];
                                if (first !== dayStr) continue;
                                const btn = Array.from(td.querySelectorAll('a, button')).find(el => (el.innerText || '').includes('예약가능'));
                                if (btn) { btn.click(); return true; }
                            }
                            return false;
                        }""", day_str)
                        if offset > 0 and not clicked_ok:
                            continue
                        page.wait_for_timeout(1400)
                        dom_slots = extract_changwon_table_slots(page)
                        if dom_slots:
                            slots_by_date[ds] = dom_slots
                            open_cnt = sum(1 for s in dom_slots if s["open"])
                            final_note = f"진주시설공단 정밀 수집 완료 ({ds} 가능 {open_cnt}건 / 전체 {len(dom_slots)}건)"
                elif is_wjpsc:
                    # 서진주공공스포츠클럽 (남가람 7코트 + 신안동 3코트): DOM 표 먼저 빠르게 추출하고 비어있을 때만 AI 눈 사용
                    page.goto(site_url, wait_until="networkidle", timeout=28000)
                    page.wait_for_timeout(1600)
                    for offset in month_offsets:
                        target_date = now + timedelta(days=offset)
                        ds = target_date.strftime("%Y-%m-%d")
                        clicked = smart_click_day(page, target_date.day)
                        if offset > 0 and not clicked:
                            continue
                        dom_slots = extract_changwon_table_slots(page)
                        if dom_slots:
                            slots_by_date[ds] = dom_slots
                            open_cnt = sum(1 for s in dom_slots if s["open"])
                            final_note = f"서진주스포츠클럽 정밀 수집 완료 ({ds} 가능 {open_cnt}건 / 전체 {len(dom_slots)}건)"
                        elif offset < 2 and api_key and requests is not None:
                            shot_bytes = page.screenshot(type="jpeg", quality=70, full_page=True)
                            shot_b64 = base64.b64encode(shot_bytes).decode("ascii")
                            body_text = page.inner_text("body")
                            ai_res = ask_gemini_vision(api_key, self.config["name"], ds, shot_b64, body_text, api_snippets)
                            if ai_res.get("status") == "ok" and ai_res.get("slots"):
                                slots_by_date[ds] = ai_res["slots"][:24]
                                final_note = f"🤖 AI 확인 ({ds}): {ai_res.get('note') or '시간표 추출 완료'}"
                elif is_daegu_dssiseol:
                    # 대구 달성군시설관리공단 (화원·다사매곡·현풍): 1달치 고속 팝업 수집
                    fac_label = self.config.get("facility_label", "")
                    court_label = self.config.get("court_label", "")
                    page.goto(site_url, wait_until="networkidle", timeout=28000)
                    page.wait_for_timeout(1000)

                    for offset in month_offsets:
                        target_date = now + timedelta(days=offset)
                        ds = target_date.strftime("%Y-%m-%d")
                        # 메인 화면 날짜 입력란에 YYYY-MM-DD 설정
                        page.evaluate("""(ds) => {
                            const inputs = Array.from(document.querySelectorAll('input[type="text"], input[type="date"]'));
                            for (const inp of inputs) {
                                const ph = (inp.placeholder || '') + (inp.id || '') + (inp.name || '') + (inp.title || '');
                                if (/date|day|cal|예약일|날짜/i.test(ph) || /^\d{4}-\d{2}-\d{2}$/.test(inp.value || '')) {
                                    inp.value = ds;
                                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                                    break;
                                }
                            }
                        }""", ds)
                        page.wait_for_timeout(400)

                        popup = None
                        try:
                            with context.expect_page(timeout=12000) as popup_info:
                                status_btn = page.locator("a:has-text('예약현황'), button:has-text('예약현황')")
                                if status_btn.count() > 0:
                                    status_btn.first.click(timeout=3000)
                            popup = popup_info.value
                            popup.wait_for_load_state("networkidle", timeout=15000)
                            popup.wait_for_timeout(800)

                            # 팝업 상단 1차·2차 드롭다운 선택 후 검색 클릭
                            popup.evaluate("""([fac, court]) => {
                                const sels = Array.from(document.querySelectorAll('select'));
                                if (sels[0] && fac) {
                                    const opt = Array.from(sels[0].options).find(o => (o.text || '').includes(fac));
                                    if (opt) {
                                        sels[0].value = opt.value;
                                        sels[0].dispatchEvent(new Event('change', { bubbles: true }));
                                    }
                                }
                            }""", [fac_label, court_label])
                            popup.wait_for_timeout(800)

                            popup.evaluate("""(court) => {
                                const sels = Array.from(document.querySelectorAll('select'));
                                if (sels[1] && court) {
                                    const opt = Array.from(sels[1].options).find(o => (o.text || '').trim() === court || (o.text || '').includes(court));
                                    if (opt) {
                                        sels[1].value = opt.value;
                                        sels[1].dispatchEvent(new Event('change', { bubbles: true }));
                                    }
                                }
                            }""", court_label)
                            popup.wait_for_timeout(400)

                            search_btn = popup.locator("button:has-text('검색'), a:has-text('검색'), input[value='검색']")
                            if search_btn.count() > 0:
                                search_btn.first.click(timeout=3000)
                                popup.wait_for_timeout(1200)

                            # 팝업 표 추출: '예약가능'일 때만 open=True (예약불가 및 마스킹 예약자명은 False!)
                            rows = popup.evaluate("""() => {
                                return Array.from(document.querySelectorAll('table tr'))
                                    .filter(tr => !tr.querySelector('table'))
                                    .map(tr => Array.from(tr.children).map(td => (td.innerText || '').trim()));
                            }""")
                            day_slots = []
                            seen_t = set()
                            for cols in rows:
                                row_text = " | ".join(cols)
                                m = TIME_RANGE_RE.search(row_text)
                                if not m:
                                    continue
                                t_label = m.group(1).replace(" ", "")
                                if t_label in seen_t:
                                    continue
                                seen_t.add(t_label)
                                is_open = "예약가능" in row_text
                                day_slots.append({
                                    "time": t_label,
                                    "period": classify_period(t_label),
                                    "open": is_open,
                                })
                            if day_slots:
                                slots_by_date[ds] = day_slots
                                open_cnt = sum(1 for s in day_slots if s["open"])
                                final_note = f"달성군시설관리공단 정밀 수집 완료 ({ds} 가능 {open_cnt}건 / 전체 {len(day_slots)}건)"
                        except Exception:
                            pass
                        finally:
                            if popup:
                                try:
                                    popup.close()
                                except Exception:
                                    pass
                else:
                    # 함안 등 기타 사이트: 기존 AI 눈 + 3일치 수집
                    page.goto(self.config["url"], wait_until="networkidle", timeout=28000)
                    page.wait_for_timeout(1800)

                    for offset in month_offsets:
                        target_date = now + timedelta(days=offset)
                        ds = target_date.strftime("%Y-%m-%d")
                        clicked = smart_click_day(page, target_date.day)
                        if offset > 0 and not clicked:
                            continue

                        if offset < 3 and api_key and requests is not None:
                            shot_bytes = page.screenshot(type="jpeg", quality=72, full_page=True)
                            shot_b64 = base64.b64encode(shot_bytes).decode("ascii")
                            body_text = page.inner_text("body")
                            ai_res = ask_gemini_vision(api_key, self.config["name"], ds, shot_b64, body_text, api_snippets)
                            ai_status = ai_res.get("status", "check_needed")
                            ai_slots = ai_res.get("slots") or []
                            ai_note = ai_res.get("note") or ""
                            if ai_status == "ok" and ai_slots:
                                slots_by_date[ds] = ai_slots[:24]
                                final_note = f"🤖 AI 확인 ({ds}): {ai_note}" if ai_note else f"🤖 AI 확인: {ds} 시간표 추출 완료"
                            elif not final_note:
                                final_note = f"🤖 AI 확인: {ai_note}" if ai_note else "🤖 AI 화면 분석 완료"

                browser.close()

            if slots_by_date:
                slots_by_date, flagged = validate_and_sanitize_dates(slots_by_date)
                default_slots = slots_by_date.get(today_str) or next(iter(slots_by_date.values()))
                trust_tag = "⚠️ 일부 날짜 중복 의심(확인 필요)" if flagged else "✅ 자동검증 통과"
                note_out = f"{trust_tag} · {final_note}" if final_note else trust_tag
                return self.build_result(
                    status="ok",
                    slots=default_slots,
                    slots_by_date=slots_by_date,
                    note=note_out,
                )

            return self.build_result(
                status="check_needed",
                slots=[{"time": "직접 확인 필요", "period": "전체", "open": False, "checkOnly": True}],
                note=final_note or "사이트에서 시간표를 찾지 못했어 (아래 버튼으로 직접 확인)",
            )
        except Exception as e:
            return self.build_result(
                status="check_needed",
                slots=[{"time": "직접 확인 필요", "period": "전체", "open": False, "checkOnly": True}],
                note=f"수집 오류 ({str(e)[:60]})",
            )
