import argparse
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta
from adapters import ADAPTER_MAP

KST = timezone(timedelta(hours=9))

def main():
    parser = argparse.ArgumentParser(description="경남 테니스 예약 현황 수집기")
    parser.add_argument("--test", action="store_true", help="인터넷 없이 구조 테스트 실행")
    parser.add_argument("--out", default="status.json", help="결과 JSON 파일 경로")
    args = parser.parse_args()

    base_dir = Path(__file__).parent
    config = json.loads((base_dir / "config.json").read_text(encoding="utf-8"))

    results = []
    for site in config.get("sites", []):
        if not site.get("enabled", True):
            continue
        adapter_cls = ADAPTER_MAP.get(site.get("adapter", "public_court"))
        if not adapter_cls:
            continue
        adapter = adapter_cls(site)
        results.append(adapter.fetch(test_mode=args.test))

    output = {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "test" if args.test else "live",
        "count": len(results),
        "venues": results,
    }

    out_path = base_dir / args.out
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE: {len(results)}개 사이트 수집 완료 -> {out_path.name}")

if __name__ == "__main__":
    main()
