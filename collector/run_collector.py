import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from datetime import datetime, timezone, timedelta
from adapters import ADAPTER_MAP

KST = timezone(timedelta(hours=9))

def run_one(site, test_mode):
    adapter_cls = ADAPTER_MAP.get(site.get("adapter", "public_court"))
    if not adapter_cls:
        return None
    adapter = adapter_cls(site)
    return adapter.fetch(test_mode=test_mode)

def main():
    parser = argparse.ArgumentParser(description="경남·대구 테니스 1달치 고속 병렬 수집기")
    parser.add_argument("--test", action="store_true", help="인터넷 없이 구조 테스트 실행")
    parser.add_argument("--out", default="status.json", help="결과 JSON 파일 경로")
    parser.add_argument("--workers", type=int, default=4, help="동시 실행 브라우저 수")
    args = parser.parse_args()

    base_dir = Path(__file__).parent
    config = json.loads((base_dir / "config.json").read_text(encoding="utf-8"))
    default_days = int(config.get("collect_days", 30))

    sites = []
    for s in config.get("sites", []):
        if not s.get("enabled", True):
            continue
        s_copy = dict(s)
        s_copy.setdefault("collect_days", default_days)
        sites.append(s_copy)

    results_by_id = {}
    max_workers = 1 if args.test else max(1, min(args.workers, 4))

    if max_workers == 1:
        for s in sites:
            res = run_one(s, args.test)
            if res:
                results_by_id[s["id"]] = res
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {pool.submit(run_one, s, args.test): s for s in sites}
            for fut in as_completed(futs):
                s = futs[fut]
                try:
                    res = fut.result()
                    if res:
                        results_by_id[s["id"]] = res
                except Exception as e:
                    results_by_id[s["id"]] = {
                        "id": s["id"],
                        "name": s["name"],
                        "region": s["region"],
                        "category": s["category"],
                        "url": s["url"],
                        "checked_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
                        "status": "check_needed",
                        "slots": [{"time": "직접 확인 필요", "period": "전체", "open": False, "checkOnly": True}],
                        "slots_by_date": {},
                        "note": f"수집 오류 ({str(e)[:50]})",
                    }

    # Keep original config order
    ordered = [results_by_id[s["id"]] for s in sites if s["id"] in results_by_id]

    output = {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "test" if args.test else "live",
        "collect_days": default_days,
        "count": len(ordered),
        "venues": ordered,
    }

    out_path = base_dir / args.out
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE: {len(ordered)}개 사이트 ({default_days}일치) 수집 완료 -> {out_path.name}")

if __name__ == "__main__":
    main()
