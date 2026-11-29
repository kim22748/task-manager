"""실행 모드: 시연(demo) / 운영(production).

시연 모드(기본)   DB가 비어 있으면 demo-data.json 더미데이터(사용자 64명·과제 100건)와 시연 계정을 넣는다.
운영 모드         더미데이터·시연 계정 없이 빈 DB로 시작한다. 관리자는 `python server.py --create-admin` 으로 만든다.
                  --reset-demo(데이터 삭제)는 거절하고, 로그인 화면의 시연 계정 버튼과 콘솔의 시연 비밀번호도 숨긴다.

운영 모드가 되는 경우 (한 번 정해지면 data/PRODUCTION 표시 파일이 남아 계속 운영 모드로 켜진다)
  - data/ 에 DB가 아직 없을 때(처음 설치) `--production` 으로 켜거나 환경 변수 TASKFLOW_PRODUCTION=1 을 준 경우
  - data/ 에 DB가 아직 없을 때 `--create-admin` 으로 처음 실행한 경우
더미데이터가 이미 들어 있는 DB를 운영 모드로 바꾸는 것은 막는다(시연 계정과 공통 비밀번호가 남기 때문).
운영 서버에는 data/ 폴더를 복사하지 말고 새로 시작하세요.

이 모듈은 다른 모듈(auth_users, server)보다 먼저 읽혀야 한다: 표를 처음 채울 때 더미데이터를 넣을지가 여기서 정해진다.
"""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_FILE = DATA_DIR / "taskflow.db"
MARKER = DATA_DIR / "PRODUCTION"


def _mark():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MARKER.write_text("이 파일이 있으면 서버가 운영 모드로 켜집니다 (더미데이터·시연 계정 없음). 지우지 마세요.\n", encoding="utf-8")


def _decide():
    if MARKER.exists():
        return True
    asked = "--production" in sys.argv or os.environ.get("TASKFLOW_PRODUCTION") == "1"
    fresh = not DB_FILE.exists()
    if asked and not fresh:
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass
        print("운영 모드는 빈 data 폴더에서 처음 시작할 때만 켤 수 있습니다.\n"
              f"지금 {DB_FILE} 에는 시연용 더미데이터(시연 계정 포함)가 들어 있을 수 있습니다.\n"
              "운영 서버에는 data 폴더를 복사하지 말고, 빈 상태에서 `python server.py --create-admin` 으로 시작하세요.")
        sys.exit(2)
    if (asked or "--create-admin" in sys.argv) and fresh:
        _mark()
        return True
    return False


PRODUCTION = _decide()
