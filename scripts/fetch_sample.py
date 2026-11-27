"""구현 2단계: DART 실제 응답 한 건을 받아 tests/fixtures/dart에 그대로 저장한다.

사용 예:
    uv run python scripts/fetch_sample.py                      # 삼성전자 2025 사업보고서, 연결
    uv run python scripts/fetch_sample.py --fs-div OFS         # 같은 보고서, 별도

응답 본문은 가공하지 않고 저장한다. 요청 기록(.meta.json)에는 인증키를 넣지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ratios.config import PROJECT_ROOT, ConfigError, get_dart_api_key
from ratios.dart import FS_DIVS, REPORT_CODES, DartClient, DartError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DART 단일회사 전체 재무제표 한 건을 받아 저장한다.")
    parser.add_argument("--corp-code", default="00126380", help="DART 고유번호 8자리 (기본: 삼성전자)")
    parser.add_argument("--year", default="2025", help="사업연도")
    parser.add_argument("--reprt-code", default="11011", choices=sorted(REPORT_CODES))
    parser.add_argument("--fs-div", default="CFS", choices=sorted(FS_DIVS))
    parser.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "tests" / "fixtures" / "dart")
    args = parser.parse_args(argv)

    try:
        api_key = get_dart_api_key()
    except ConfigError as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return 2

    with DartClient(api_key) as client:
        try:
            result = client.fetch_full_statements(args.corp_code, args.year, args.reprt_code, args.fs_div)
        except DartError as exc:
            print(f"실패: {exc}\n다음 행동: {exc.next_action}", file=sys.stderr)
            return 1

    if api_key.encode() in result.raw:  # 응답에 키가 되돌아온 경우 저장하지 않는다.
        print("중단: 응답 본문에 인증키가 들어 있어 저장하지 않았습니다.", file=sys.stderr)
        return 3

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"fnlttSinglAcntAll_{args.corp_code}_{args.year}_{args.reprt_code}_{args.fs_div}"
    body_path = args.out_dir / f"{stem}.json"
    meta_path = args.out_dir / f"{stem}.meta.json"
    body_path.write_bytes(result.raw)
    meta = {
        "request": result.request,
        "fetched_at": result.fetched_at,
        "status": result.data.get("status"),
        "item_count": len(result.items),
        "note": "응답 본문은 같은 이름의 .json 파일에 가공 없이 저장했다. 인증키는 기록하지 않는다.",
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"저장: {body_path.relative_to(PROJECT_ROOT)} (항목 {len(result.items)}개, 수집 {result.fetched_at})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
