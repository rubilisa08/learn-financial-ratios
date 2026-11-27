"""Ralph 검증 관문용 테스트 실행기.

pytest를 실행해 모두 통과하면 아무것도 출력하지 않고 0으로 끝난다.
실패하면 pytest 출력을 그대로 내보내고 pytest의 종료 코드로 끝난다.

이유: `omc ralph verify`는 종료 코드와 관계없이 명령이 출력한 줄을 모두 실패 표시로 센다.
pytest는 통과해도 결과 줄("64 passed")을 출력하므로 그대로 쓰면 성공을 실패로 판정한다
(DECISIONS.md C-18).

사용: uv run python scripts/check_tests.py
"""

from __future__ import annotations

import subprocess
import sys


def main() -> int:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
