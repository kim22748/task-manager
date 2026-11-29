"""과제 관리 서버 — 모든 데이터를 SQLite DB(data/taskflow.db)에 저장합니다. (저장 계층: db.py)

예전에는 data/*.json 파일에 저장했습니다. 그 파일이 남아 있으면 처음 켤 때 한 번 DB 로 옮기고 data/legacy_json/ 으로 치워 둡니다.
여러 사용자가 동시에 써도 되도록 WAL·트랜잭션을 씁니다(db.py 맨 위 설명). 백업: python3 server.py --backup 백업파일.db

외부 라이브러리 없이 Python 표준 라이브러리만 사용합니다.

실행 (Python 3.7 이상):
    python3 server.py              # http://localhost:8885
    python3 server.py --port 9000
    python3 server.py --reset-demo # data/ 의 과제·AI 과제·사용자를 demo-data.json 더미데이터로 되돌림

로그인 (A01, auth_users.py):
    아래 과제 API 는 모두 로그인이 필요합니다. 조회는 모든 역할, 등록·수정·삭제·첨부는
    사이트관리자(admin)·과제책임자(owner)만, 서비스 게시(registered) 변경은 사이트관리자만 할 수 있습니다.
    로그인·사용자 관리 API 는 auth_users.py 맨 위 설명을 보세요.
    data/ 파일이 없으면 demo-data.json 의 더미데이터(과제 10건, AI 과제 10건, 사용자 10명)로 채웁니다.

API:
    GET    /api/tasks          과제 목록
    POST   /api/tasks          과제 생성   {"title": "...", "assignee", "due": "YYYY-MM-DD", "priority": "high|mid|low", "memo"}
    PATCH  /api/tasks/<id>     과제 수정   {"title", "assignee", "due", "priority", "memo", "progress": 0~100,
                                            "pubRequested": 게시 요청(과제책임자), "registered": 서비스 게시(사이트관리자), "useEnded": 활용 종료(사이트관리자)}
                               개발단계는 진행률로 정해진다: 0% 기획중 / 1~99% 개발중 / 100% 개발완료 (AI 과제의 stage 에 서버가 맞춰 적는다)
                               활용상태: 개발진행중(100% 미만) → 신청대기중(100%) → 게시검토중(과제책임자가 게시 요청) → 게시활용중(사이트관리자가 게시) → 활용종료
                               (변경 내용은 history 에 자동 기록됩니다)
    DELETE /api/tasks/<id>     과제 삭제
    POST   /api/tasks/import   여러 과제 한 번에 가져오기 (localStorage 이전용)

    GET    /api/tasks/<id>/files          첨부 파일 목록
    POST   /api/tasks/<id>/files?name=..  첨부 파일 올리기 (요청 본문 = 파일 내용, 20MB 이하)
    GET    /api/tasks/<id>/files/<fid>    첨부 파일 내려받기
    DELETE /api/tasks/<id>/files/<fid>    첨부 파일 삭제
                               (파일은 data/files/<과제id>/ 에, 목록은 과제의 files 항목에 저장)

    GET    /api/ai-projects        AI 과제 목록 (data/ai_projects.json)
    POST   /api/ai-projects        AI 과제 등록
    PUT    /api/ai-projects/<id>   AI 과제 수정 (등록 때와 같은 항목 전체)
    DELETE /api/ai-projects/<id>   AI 과제 삭제
    GET    /api/ai-projects/export        (사이트관리자) AI 과제 목록을 엑셀(.xlsx)로 내려받기
    GET    /api/ai-projects/template      (사이트관리자) 엑셀 올리기 양식 내려받기
    POST   /api/ai-projects/import[?dry=1] (사이트관리자) 엑셀로 한 번에 등록 (요청 본문 = .xlsx 파일, 5MB·1000행 이하)
                                   dry=1 이면 검사 결과만 돌려주고 저장하지 않음. 한 행이라도 틀리면 아무것도 저장하지 않음
    POST   /api/ai-projects/bulk-delete   (사이트관리자) 선택한 AI 과제 한 번에 삭제 {"ids": [...]}
    GET    /api/work-log                  (사이트관리자) AI 과제 삭제·엑셀 올리기·분류 변경 작업 기록 (최근 500건)
    GET    /api/categories                (로그인 사용자) AI 과제 분류 목록과 분류별 과제 수 {"items": [{"name","count"}], "total"}
    POST   /api/categories                (사이트관리자) 분류 추가 {"name"}
    PUT    /api/categories                (사이트관리자) 분류 이름 변경 {"from","to"} — 그 분류의 AI 과제도 모두 새 이름으로 바뀜
    DELETE /api/categories?name=..        (사이트관리자) 분류 삭제 — 그 분류의 AI 과제가 한 건이라도 있으면 거부(409)

    과제 진행(/api/tasks)은 AI 과제(/api/ai-projects)와 1:1 로 맞춥니다 (sync_tasks_with_projects).
    AI 과제를 등록·올리면 진행 기록이 생기고, 지우면 함께 지워지며, 명칭·과제책임자 변경은 진행 기록에도 반영됩니다.
                                   AI 과제는 명칭+과제책임자가 같으면 중복으로 보고 등록·수정·올리기를 막습니다 (409)

    /api/project-requests*           신규 과제 등록 신청·승인 (일반회원의 신규작성은 사이트관리자 승인 후 등록) — approval.py 참고
    /api/board*                      공유 게시판 (게시 완료 과제 소개 글·첨부) — board.py 맨 위 설명 참고
    /api/llm/*, /api/similar/group   유사과제 탐색 AI(LLM) 창구 — similar_llm.py 맨 위 설명 참고
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import runmode  # 시연/운영 모드 — 다른 모듈보다 먼저 (운영 모드면 더미데이터를 넣지 않는다)
import db  # 저장 계층 (SQLite)
import approval  # 신규 과제 등록 신청·승인 (data/project_requests.json)
import board  # 공유 게시판 (data/board.json, data/board_files/)
import similar_llm  # 유사과제 탐색 AI(LLM) 창구 (A04)
import work_log  # AI 과제 삭제·엑셀 올리기 작업 기록 (data/work_log.jsonl)
import xlsx_util  # 엑셀(.xlsx) 쓰기·읽기 (표준 라이브러리만)
from auth_users import DEFAULT_SEED_PASSWORD, DEMO_FILE, AuthMixin, ValidationError, active_admin_count, create_admin_cli, users_store

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "data" / "tasks.json"
FILES_DIR = BASE_DIR / "data" / "files"
MAX_FILE = 20 * 1024 * 1024  # 첨부 파일 1개 최대 크기 (20MB)
FILE_ROUTE = re.compile(r"^/api/tasks/(\d+)/files(?:/([0-9a-f]{32}))?$")
AI_DATA_FILE = BASE_DIR / "data" / "ai_projects.json"
AI_CATEGORIES = ["개발", "법률", "노사", "IT"]   # 처음 실행할 때의 기본 분류. 이후에는 사이트 설정 → 분류 관리(data/categories.json)
CAT_FILE = BASE_DIR / "data" / "categories.json"
MAX_CATEGORY = 20
# 개발단계 3종. 직접 고르는 값이 아니라 진행률로 정해진다 (dev_stage). 등록·엑셀 올리기에서 받은 값은 처음 진행률을 정하는 데만 쓴다.
AI_STAGES = ["기획중", "개발중", "개발완료"]
# 예전 단계 6종 → 개발단계 3종 (예전 엑셀 파일·데이터도 받아 준다)
AI_STAGES_OLD = {"승인요청": "기획중", "승인검토중": "개발중", "활용중": "개발완료", "활용종료": "개발완료"}
norm_stage = lambda v: AI_STAGES_OLD.get(v, v)


def dev_stage(progress):
    """개발단계: 진행률 0% = 기획중, 1~99% = 개발중, 100% = 개발완료."""
    p = progress if isinstance(progress, int) and not isinstance(progress, bool) else 0
    return "개발완료" if p >= 100 else "개발중" if p > 0 else "기획중"


AI_ACCESS = ["공개", "비공개"]   # 공개: 로그인한 모든 사용자가 세부사항을 봄 / 비공개: 과제책임자·과제참여자만
# 예전 접근권한범위 3종 → 공개/비공개 (예전 데이터·엑셀도 받아 준다)
AI_ACCESS_OLD = {"전사": "공개", "소속부서": "비공개", "사용자별 지정": "비공개"}
norm_access = lambda v: AI_ACCESS_OLD.get(v, v)
# 엑셀 열: (항목, 머리글, 같은 뜻으로 받아 주는 머리글들, 열 너비)
AI_COLUMNS = [
    ("title", "명칭", ("과제명", "AI 과제명"), 30),
    ("purpose", "목적", (), 60),
    ("category", "분류", (), 10),
    ("stage", "개발단계", ("단계",), 12),
    ("ownerName", "과제책임자", ("과제책임자 이름", "책임자"), 14),
    ("ownerDept", "소속부서", ("과제책임자 소속부서", "부서"), 16),
    ("access", "공개 여부", ("접근권한범위", "접근권한", "공개여부"), 14),
    ("due", "마감일", ("마감기한", "마감 일자", "마감일자"), 12),   # 과제 진행의 마감일 (과제 정보가 아니라 진행 기록에 저장)
]
MAX_XLSX = 5 * 1024 * 1024   # 올리는 엑셀 파일 최대 크기
MAX_IMPORT_ROWS = 1000
STATUSES = {"todo", "doing", "done"}
PRIORITIES = {"high", "mid", "low"}
MAX_TITLE = 200
MAX_HISTORY = 100

# 변경 이력에 쓰는 화면 이름 (storage.js 의 TRACK 과 같은 형식)
STAGE_LABEL = {"todo": "검토", "doing": "진행", "done": "종료"}
PRIORITY_LABEL = {"high": "높음", "mid": "보통", "low": "낮음"}
TRACKED = [
    ("s", "단계", lambda v: STAGE_LABEL.get(v, v)),
    ("progress", "진행률", lambda v: f"{v}%"),
    ("pubRequested", "게시 요청", lambda v: "요청" if v else "없음"),
    ("registered", "서비스 게시", lambda v: "게시" if v else "해제"),
    ("useEnded", "활용 종료", lambda v: "종료" if v else "활용 중"),
    ("approver", "승인자", lambda v: v or "없음"),
    ("regReason", "게시 사유", lambda v: v or "없음"),
    ("assignee", "과제책임자", lambda v: v or "없음"),
    ("due", "마감일", lambda v: v or "없음"),
    ("priority", "우선순위", lambda v: PRIORITY_LABEL.get(v, v)),
    ("title", "과제명", lambda v: v),
    ("memo", "메모", lambda v: v or "없음"),
    ("participants", "과제참여자", lambda v: v or "없음"),
]


def _norm(d, key):
    if key == "progress":
        return d.get(key, 0)
    if key in ("registered", "pubRequested", "useEnded"):
        return bool(d.get(key, False))
    if key == "participants":      # 비교·표시는 이름 목록으로
        return ", ".join(p.get("name", "") for p in (d.get(key) or []))
    return d.get(key, "")


def describe_changes(before, fields):
    parts = []
    for key, label, fmt in TRACKED:
        if key in fields and _norm(before, key) != _norm(fields, key):
            parts.append(f"{label}: {fmt(_norm(before, key))} → {fmt(_norm(fields, key))}")
    return " / ".join(parts)


def stamp(text, by=None, file=None):
    """변경 이력 한 줄. by = 작업한 사람 이름, file = 첨부 파일 이력이면 그 파일 정보(이름·종류·크기·세부 설명)."""
    rec = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "text": text}
    if by:
        rec["by"] = by
    if file:
        rec["file"] = {k: file[k] for k in ("id", "name", "kind", "size", "note") if file.get(k) not in (None, "")}
    return rec


def demo_items():
    """demo-data.json 의 과제·AI 과제를 오늘 날짜 기준으로 바꿔 돌려준다.

    브라우저 쪽 demo-data.js 의 build() 와 같은 규칙이다 (한쪽을 고치면 다른 쪽도 고칠 것).
    """
    demo = json.loads(DEMO_FILE.read_text(encoding="utf-8"))
    now = datetime.now().astimezone()

    def day(n):
        return now - timedelta(days=n)

    def at(n, hour):
        return day(n).replace(hour=hour, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    # 과제참여자: AI 과제 항목의 members(사번 목록) → 같은 명칭 과제의 participants [{empNo, name, dept}] (사용 중인 사용자만)
    active = {u["empNo"]: u for u in demo["users"] if u.get("status") == "active"}
    parts = {a["title"]: [{"empNo": e, "name": active[e]["name"], "dept": active[e]["dept"]} for e in a.get("members", []) if e in active]
             for a in demo["aiProjects"]}

    tasks = []
    for i, d in enumerate(demo["tasks"]):
        n, s, prog = d["daysAgo"], d["s"], d.get("progress", 0)
        hist = [{"at": at(n, 10), "text": "과제 등록"}]
        if prog:
            hist.append({"at": at(int(n * 0.5), 14), "text": f"진행률: 0% → {prog}%"})
        if d.get("pubRequested"):
            hist.append({"at": at(int(n * 0.3), 16), "text": "게시 요청: 없음 → 요청", "by": d.get("assignee", "")})
        task = {
            "id": int(day(n).replace(hour=10, minute=0, second=0, microsecond=0).timestamp() * 1000) + i,
            "title": d["title"], "s": s, "date": day(n).date().isoformat(),
            "assignee": d.get("assignee", ""), "due": day(-d["dueInDays"]).date().isoformat() if "dueInDays" in d else "",
            "priority": d.get("priority", "mid"), "memo": d.get("memo", ""), "progress": prog,
        }
        if d.get("registered"):
            r = d.get("registeredDaysAgo", 0)
            hist.append({"at": at(r, 17), "text": f"서비스 게시: 해제 → 게시 / 승인자: 없음 → {d['approver']} / 게시 사유: 없음 → {d['regReason']}"})
            task.update(registered=True, approver=d["approver"], regReason=d["regReason"], registeredAt=day(r).date().isoformat())
        if d.get("pubRequested"):
            task["pubRequested"] = True
        if d.get("useEnded"):
            hist.append({"at": at(max(0, d.get("registeredDaysAgo", 0) - 1), 9), "text": "활용 종료: 활용 중 → 종료"})
            task["useEnded"] = True
        if parts.get(d["title"]):
            task["participants"] = parts[d["title"]]
        task["history"] = hist
        tasks.append(task)
    tasks.sort(key=lambda t: t["id"], reverse=True)   # 최신 등록이 위로

    ai = []
    for i, d in enumerate(demo["aiProjects"]):
        created = at(d["daysAgo"], 10)
        fields = {k: d[k] for k in ("title", "purpose", "category", "stage", "ownerName", "ownerDept", "access")}
        fields["access"] = norm_access(fields["access"])
        fields["stage"] = norm_stage(fields["stage"])
        ai.append({"id": int(day(d["daysAgo"]).replace(hour=10, minute=0, second=0, microsecond=0).timestamp() * 1000) + i,
                   **fields, "createdAt": created, "updatedAt": created})
    ai.sort(key=lambda t: t["id"], reverse=True)
    return tasks, ai


class TaskStore:
    """과제 진행 저장소 (SQLite: tasks · task_history · task_files · task_participants 표, db.py).

    `with self.lock:` 한 묶음이 DB 트랜잭션 하나입니다: 읽고 → 고치고 → 저장하는 사이에 다른 요청이 끼어들지 못하고,
    도중에 오류가 나면 그 묶음에서 바꾼 것이 모두 취소됩니다. 저장할 때는 바뀐 과제의 행만 다시 씁니다.
    """

    ENTITY, NAME = db.TASKS, "tasks"

    def __init__(self, path: Path, seed=None):
        self.path = path                # 예전 JSON 파일. 남아 있으면 처음 한 번 DB 로 옮긴다
        self.lock = db.tx
        # 처음 실행: 예전 JSON 파일이 있으면 그 내용을, 없으면 더미데이터를 넣는다
        db.adopt(self.NAME, path, self._write, default=lambda: seed or [])

    def replace_all(self, items):
        with self.lock:
            self._write(items)

    def _read(self):
        with db.read():
            return self.ENTITY.load()

    def _write(self, tasks):
        with db.tx:
            self.ENTITY.save(tasks)

    def _new_id(self, tasks):
        used = {t["id"] for t in tasks}
        nid = int(time.time() * 1000)
        while nid in used:
            nid += 1
        return nid

    def list(self):
        return self._read()             # 읽기만 하는 요청은 쓰기 차례를 기다리지 않는다

    def create(self, title, status="todo", created=None, extra=None):
        with self.lock:
            tasks = self._read()
            task = {
                "id": self._new_id(tasks),
                "title": title,
                "s": status,
                "date": created or date.today().isoformat(),
                "assignee": "", "due": "", "priority": "mid", "memo": "",
                "progress": 0, "history": [stamp("과제 등록")],
            }
            task.update(extra or {})
            tasks.insert(0, task)
            self._write(tasks)
            return task

    def update(self, task_id, fields, by=None):
        with self.lock:
            tasks = self._read()
            for t in tasks:
                if t["id"] == task_id:
                    text = describe_changes(t, fields)
                    t.update(fields)
                    if text:
                        t["history"] = (t.get("history") or []) + [stamp(text, by)]
                        t["history"] = t["history"][-MAX_HISTORY:]
                    self._write(tasks)
                    return t
            return None

    def delete(self, task_id):
        with self.lock:
            tasks = self._read()
            kept = [t for t in tasks if t["id"] != task_id]
            if len(kept) == len(tasks):
                return False
            self._write(kept)
            shutil.rmtree(FILES_DIR / str(task_id), ignore_errors=True)
            return True

    def get(self, task_id):
        return next((t for t in self._read() if t["id"] == task_id), None)

    def add_file(self, task_id, meta, by=None):
        with self.lock:
            tasks = self._read()
            for t in tasks:
                if t["id"] == task_id:
                    t["files"] = (t.get("files") or []) + [meta]
                    t["history"] = ((t.get("history") or []) + [stamp(f"파일 첨부: {meta['name']}", by, meta)])[-MAX_HISTORY:]
                    self._write(tasks)
                    return meta
            return None

    def remove_file(self, task_id, file_id, by=None):
        with self.lock:
            tasks = self._read()
            for t in tasks:
                if t["id"] == task_id:
                    files = t.get("files") or []
                    meta = next((f for f in files if f["id"] == file_id), None)
                    if meta is None:
                        return None
                    t["files"] = [f for f in files if f["id"] != file_id]
                    t["history"] = ((t.get("history") or []) + [stamp(f"파일 삭제: {meta['name']}", by, meta)])[-MAX_HISTORY:]
                    self._write(tasks)
                    return meta
            return None

    def import_many(self, items):
        with self.lock:
            tasks = self._read()
            added = []
            for it in items:
                used = {t["id"] for t in tasks}
                orig = it.get("id")
                task = {
                    # 원래 id(등록 시각)를 겹치지 않으면 유지 → 대시보드 등록 추이가 원래 날짜로 표시됨
                    "id": orig if isinstance(orig, int) and orig not in used else self._new_id(tasks),
                    "title": it["title"],
                    "s": it["s"],
                    "date": it.get("date") or date.today().isoformat(),
                    "progress": 0,
                    "history": [stamp("브라우저 저장분에서 가져옴")],
                }
                tasks.append(task)
                added.append(task)
            tasks.sort(key=lambda t: t["id"], reverse=True)  # 최신 등록이 위로
            self._write(tasks)
            return added


class AIProjectStore:
    """AI 과제 저장소 (SQLite: ai_projects 표). TaskStore 와 같은 방식(트랜잭션)으로 저장합니다."""

    ENTITY, NAME = db.AI_PROJECTS, "ai_projects"
    __init__ = TaskStore.__init__
    replace_all = TaskStore.replace_all
    _read = TaskStore._read
    _write = TaskStore._write
    _new_id = TaskStore._new_id

    def list(self):
        return self._read()

    def create(self, fields):
        with self.lock:
            items = self._read()
            check_duplicate(items, fields)
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            item = {"id": self._new_id(items), **fields, "createdAt": now, "updatedAt": now}
            items.insert(0, item)
            self._write(items)
            return item

    def update(self, item_id, fields):
        with self.lock:
            items = self._read()
            for it in items:
                if it["id"] == item_id:
                    check_duplicate(items, fields, skip_id=item_id)
                    it.update(fields)
                    it["updatedAt"] = datetime.now().astimezone().isoformat(timespec="seconds")
                    self._write(items)
                    return it
            return None

    def delete(self, item_id):
        """지운 과제를 돌려준다 (없으면 None)."""
        with self.lock:
            items = self._read()
            gone = next((it for it in items if it["id"] == item_id), None)
            if gone is not None:
                self._write([it for it in items if it["id"] != item_id])
            return gone

    def create_many(self, rows):
        """여러 건을 한 번에 저장 (모두 저장하거나 하나도 저장하지 않음). 엑셀 순서대로 위에서부터 보이게 한다."""
        with self.lock:
            items = self._read()
            for fields in rows:          # 검사와 저장 사이에 다른 사람이 같은 과제를 등록했을 수도 있어 다시 확인
                check_duplicate(items, fields)
            if len({dup_key(f) for f in rows}) != len(rows):
                raise ValidationError("올리는 파일 안에 명칭·과제책임자가 같은 행이 있습니다.", HTTPStatus.CONFLICT)
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            new = []
            for fields in rows:
                item = {"id": self._new_id(items + new), **fields, "createdAt": now, "updatedAt": now}
                new.append(item)
            self._write(new + items)
            return new

    def rename_category(self, old, new):
        """분류 old 인 AI 과제를 모두 new 로 바꾸고, 바뀐 과제 목록을 돌려준다."""
        with self.lock:
            items = self._read()
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            changed = []
            for it in items:
                if it.get("category") == old:
                    it["category"] = new
                    it["updatedAt"] = now
                    changed.append(it)
            if changed:
                self._write(items)
            return changed

    def delete_many(self, ids):
        """지운 과제 목록을 돌려준다."""
        with self.lock:
            items = self._read()
            ids = set(ids)
            gone = [it for it in items if it["id"] in ids]
            if gone:
                self._write([it for it in items if it["id"] not in ids])
            return gone


def dup_key(fields):
    """중복 판단 기준: 명칭 + 과제책임자 (앞뒤·연속 공백과 영문 대소문자는 무시)."""
    norm = lambda v: re.sub(r"\s+", " ", str(v or "")).strip().casefold()
    return norm(fields.get("title")), norm(fields.get("ownerName"))


def check_duplicate(items, fields, skip_id=None):
    key = dup_key(fields)
    if any(it.get("id") != skip_id and dup_key(it) == key for it in items):
        raise ValidationError(f"이미 같은 명칭·과제책임자의 과제가 있습니다. ({fields.get('title')} / {fields.get('ownerName')})", HTTPStatus.CONFLICT)

def clean_title(value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("과제 이름을 입력하세요.")
    value = value.strip()
    if len(value) > MAX_TITLE:
        raise ValidationError(f"과제 이름은 {MAX_TITLE}자 이하로 입력하세요.")
    return value


def clean_filename(value):
    """경로 문자를 없애고 화면에 보일 파일 이름만 남깁니다. (실제 저장은 무작위 id 로 함)"""
    name = re.split(r"[\\/]", value or "")[-1].strip()
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    if not name or name in (".", ".."):
        raise ValidationError("파일 이름이 올바르지 않습니다.")
    if len(name) > 200:
        raise ValidationError("파일 이름은 200자 이하로 해 주세요.")
    return name


def file_kind(name):
    """파일 형식 = 확장자 대문자 (없거나 이상하면 '기타'). 필수 첨부 3종 구분은 없앴다 (file-storage.js 의 kindOf 와 같은 규칙)."""
    m = re.search(r"\.([A-Za-z0-9]{1,10})$", name or "")
    return m.group(1).upper() if m else "기타"


def clean_status(value):
    if value not in STATUSES:
        raise ValidationError("상태 값이 올바르지 않습니다.")
    return value


MAX_PARTICIPANTS = 30


def clean_participants(value, current=()):
    """과제참여자: 사번 목록(또는 {"empNo": ...} 목록)을 받아 [{empNo, name, dept}] 로 돌려줍니다.

    새로 초대하는 사람은 사용 중인 사용자여야 합니다. 이미 참여자인 사람(current)은 그사이 비활성 계정이 됐더라도
    그대로 둘 수 있습니다 — 그래야 다른 참여자를 제외하는 저장이 막히지 않습니다. 목록에서 빠진 사람은 제외됩니다.
    """
    if not isinstance(value, list) or len(value) > MAX_PARTICIPANTS:
        raise ValidationError(f"과제참여자는 {MAX_PARTICIPANTS}명까지 지정할 수 있습니다.")
    users = {u["empNo"]: u for u in users_store.all() if u.get("status") == "active"}
    kept = {p.get("empNo"): p for p in current or [] if isinstance(p, dict)}
    out, seen = [], set()
    for v in value:
        emp = v.get("empNo") if isinstance(v, dict) else v
        if not isinstance(emp, str) or (emp not in users and emp not in kept):
            raise ValidationError("과제참여자로 지정할 수 없는 사용자가 있습니다. (사용 중인 사용자만 초대할 수 있습니다)")
        if emp not in seen:
            seen.add(emp)
            u = users.get(emp) or kept[emp]
            out.append({"empNo": emp, "name": u.get("name", ""), "dept": u.get("dept", "")})
    return out


def clean_extra(body):
    """담당자·마감일·우선순위·메모·진행률: 전달된 항목만 검증해 돌려줍니다."""
    out = {}
    if "assignee" in body:
        v = body["assignee"]
        if not isinstance(v, str) or len(v.strip()) > 50:
            raise ValidationError("과제책임자는 50자 이하로 입력하세요.")
        out["assignee"] = v.strip()
    if "memo" in body:
        v = body["memo"]
        if not isinstance(v, str) or len(v.strip()) > 500:
            raise ValidationError("메모는 500자 이하로 입력하세요.")
        out["memo"] = v.strip()
    if "due" in body:
        v = body["due"]
        if v in ("", None):
            out["due"] = ""
        else:
            try:
                out["due"] = date.fromisoformat(v).isoformat()
            except (TypeError, ValueError):
                raise ValidationError("마감일 형식이 올바르지 않습니다. (YYYY-MM-DD)")
    if "progress" in body:
        v = body["progress"]
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
            raise ValidationError("진행률은 0~100 사이 정수로 입력하세요.")
        out["progress"] = v
    for key, label in (("pubRequested", "게시 요청"), ("useEnded", "활용 종료")):
        if key in body:
            if not isinstance(body[key], bool):
                raise ValidationError(f"{label} 값이 올바르지 않습니다.")
            out[key] = body[key]
    if "registered" in body:
        v = body["registered"]
        if not isinstance(v, bool):
            raise ValidationError("서비스 게시 값이 올바르지 않습니다.")
        out["registered"] = v
        if v:
            approver = body.get("approver")
            reason = body.get("regReason")
            if not isinstance(approver, str) or not approver.strip():
                raise ValidationError("승인자를 입력하세요.")
            if len(approver.strip()) > 50:
                raise ValidationError("승인자는 50자 이하로 입력하세요.")
            if not isinstance(reason, str) or not reason.strip():
                raise ValidationError("게시 사유를 입력하세요.")
            if len(reason.strip()) > 500:
                raise ValidationError("게시 사유는 500자 이하로 입력하세요.")
            out["approver"] = approver.strip()
            out["regReason"] = reason.strip()
            out["registeredAt"] = date.today().isoformat()
        else:
            out["approver"] = ""
            out["regReason"] = ""
            out["registeredAt"] = ""
    if "priority" in body:
        if body["priority"] not in PRIORITIES:
            raise ValidationError("우선순위 값이 올바르지 않습니다.")
        out["priority"] = body["priority"]
    return out


def clean_ai_project(body):
    """AI 과제 등록·수정 입력을 검증해 저장할 항목만 돌려줍니다 (모든 항목 필수)."""
    def text(key, label, limit):
        v = body.get(key)
        if not isinstance(v, str) or not v.strip():
            raise ValidationError(f"{label}을(를) 입력하세요.")
        if len(v.strip()) > limit:
            raise ValidationError(f"{label}은(는) {limit}자 이하로 입력하세요.")
        return v.strip()

    def choice(key, label, allowed):
        v = body.get(key)
        if key == "access":
            v = norm_access(v)
        if key == "stage":          # 개발단계는 진행률로 정해지므로 안 보내도 된다(기획중에서 시작). 예전 단계 이름도 받는다.
            v = norm_stage(v) if isinstance(v, str) and v.strip() else AI_STAGES[0]
        if v not in allowed:
            raise ValidationError(f"{label} 값이 올바르지 않습니다.")
        return v

    return {
        "title": text("title", "명칭", MAX_TITLE),
        "purpose": text("purpose", "목적", 2000),
        "category": choice("category", "분류", cat_store.list()),
        "stage": choice("stage", "개발단계", AI_STAGES),
        "ownerName": text("ownerName", "과제책임자 이름", 50),
        "ownerDept": text("ownerDept", "과제책임자 소속부서", 100),
        "access": choice("access", "공개 여부", AI_ACCESS),
    }


def clean_due(value):
    """마감일(필수): YYYY-MM-DD. 엑셀에서 날짜 칸으로 읽힌 숫자(1900 날짜 체계 일련번호)와 2026.12.31·2026/12/31 도 받는다."""
    v = str(value if value is not None else "").strip()
    if not v:
        raise ValidationError("마감일을 입력하세요.")
    if re.fullmatch(r"\d{5}(\.0+)?", v):                   # 엑셀 날짜 일련번호 (예: 46022 → 2025-12-31)
        return (date(1899, 12, 30) + timedelta(days=int(float(v)))).isoformat()
    v = re.sub(r"[./]", "-", v.split(" ")[0].split("T")[0])
    try:
        return date.fromisoformat("-".join(p.zfill(2) for p in v.split("-"))).isoformat()
    except ValueError:
        raise ValidationError("마감일 형식이 올바르지 않습니다. (YYYY-MM-DD)")


def set_initial_due(dues):
    """새로 만든 과제의 진행 기록에 처음 마감일을 적는다. dues: {과제 id: 'YYYY-MM-DD'}.
    마감일은 과제 정보(ai_projects)가 아니라 과제 진행(tasks)에 두므로, 과제를 만들고 1:1 동기화로 진행 기록이 생긴 뒤에 넣는다.
    처음 값이라 변경 이력에는 남기지 않는다."""
    if not dues:
        return
    with store.lock:
        tasks = store._read()
        hit = False
        for t in tasks:
            if t.get("projectId") in dues and not t.get("due"):
                t["due"] = dues[t["projectId"]]
                hit = True
        if hit:
            store._write(tasks)


SITE_DEFAULT = {"title": "TaskFlow", "subtitle": "LH 현안해결형 AI 교육과제"}


def site_get():
    """사이트 제목·소제목 (사이트 설정 → 타이틀 설정). 저장한 적이 없으면 기본값."""
    cur = db.setting_get("site", {}) or {}
    return {k: (cur.get(k) if isinstance(cur.get(k), str) else v) for k, v in SITE_DEFAULT.items()}


def clean_site(body):
    """제목(필수, 30자)·소제목(선택, 60자). 줄바꿈·제어문자는 지운다 — 사이드바 한두 줄에 들어가야 하므로."""
    def text(key, label, limit, required):
        v = body.get(key)
        if v is None:
            v = ""
        if not isinstance(v, str):
            raise ValidationError(f"{label} 값이 올바르지 않습니다.")
        v = re.sub(r"[\x00-\x1f\x7f]", " ", v).strip()
        v = re.sub(r"\s+", " ", v)
        if required and not v:
            raise ValidationError(f"{label}을(를) 입력하세요.")
        if len(v) > limit:
            raise ValidationError(f"{label}은(는) {limit}자 이하로 입력하세요.")
        return v
    return {"title": text("title", "제목", 30, True), "subtitle": text("subtitle", "소제목", 60, False)}


def resolve_owner(fields, emp=None):
    """과제책임자를 사번으로 정해 fields["ownerEmpNo"] 에 적는다. 권한은 이름이 아니라 이 사번으로 판단한다(동명이인 대비).

    emp 가 있으면 그 사용자. 없으면 과제책임자 칸의 값으로 찾는다: 6자리 숫자면 사번, 아니면 이름.
    같은 이름의 사용자가 둘 이상이면 누구인지 알 수 없으므로 거절하고 사번을 적어 달라고 안내한다.
    사용자 목록에 없는 이름(예: 퇴사자·외부 인원)은 사번 없이 저장한다 — 그 과제는 사이트관리자만 관리할 수 있다.
    승인 대기·반려된 가입자는 찾지 않는다.
    """
    users = [u for u in users_store.all() if u.get("status") in ("active", "inactive")]
    name = (fields.get("ownerName") or "").strip()
    if not emp and re.fullmatch(r"\d{6}", name):
        emp = name
    if emp:
        u = next((u for u in users if u.get("empNo") == emp), None)
        if u is None:
            raise ValidationError(f"사번 {emp} 인 사용자가 없습니다. 과제책임자 칸을 확인하세요.")
        fields["ownerName"], fields["ownerEmpNo"] = u["name"], u["empNo"]
        return fields
    same = [u for u in users if (u.get("name") or "").strip() == name]
    if len(same) > 1:
        raise ValidationError(f"'{name}' 이름의 사용자가 {len(same)}명 있습니다. 과제책임자 칸에 이름 대신 사번(6자리)을 입력하세요.")
    fields["ownerEmpNo"] = same[0]["empNo"] if same else ""
    return fields


_demo_tasks, _demo_ai = (None, None) if runmode.PRODUCTION else demo_items()   # 운영 모드는 빈 상태로 시작
store = TaskStore(DATA_FILE, seed=_demo_tasks)
ai_store = AIProjectStore(AI_DATA_FILE, seed=_demo_ai)


def migrate_access():
    """예전 접근권한범위(전사/소속부서/사용자별 지정)로 저장된 AI 과제를 공개/비공개로 바꿔 둔다."""
    items = ai_store.list()
    old = [it for it in items if it.get("access") in AI_ACCESS_OLD]
    for it in old:
        it["access"] = norm_access(it["access"])
    if old:
        ai_store.replace_all(items)
    return len(old)


migrate_access()


def migrate_owner_empno():
    """과제책임자 사번(ownerEmpNo)이 없는 예전 과제에 한 번 채운다: 같은 이름의 사용자가 한 명뿐이면 그 사번.
    동명이인이거나 사용자 목록에 없는 이름이면 빈 값("")으로 두어 사이트관리자만 관리하게 한다(과제 상세의 '수정'에서
    과제책임자 칸에 사번을 넣으면 정해진다). 키가 이미 있는 과제(빈 값 포함)는 건드리지 않으므로, 나중에 같은 이름의
    사람이 가입해도 그 사람에게 권한이 넘어가지 않는다."""
    items = ai_store.list()
    todo = [it for it in items if "ownerEmpNo" not in it]
    for it in todo:
        try:
            resolve_owner(it)
        except ValidationError:
            it["ownerEmpNo"] = ""
    if todo:
        ai_store.replace_all(items)
    return len(todo)


migrate_owner_empno()


class CategoryStore:
    """AI 과제 분류 목록 (SQLite: categories 표). 사이트 설정 → 분류 관리에서 추가·이름 변경·삭제한다."""

    BAD = re.compile(r'[,"\'<>\\\x00-\x1f]')   # 쉼표·따옴표는 엑셀 드롭다운 목록을 깨뜨리므로 막는다

    def __init__(self, path, default, items):
        self.path = path                # 예전 JSON 파일. 남아 있으면 처음 한 번 DB 로 옮긴다
        self.lock = db.tx

        def first():
            # 처음: 기본 분류 + 이미 저장된 AI 과제에 쓰인 분류(순서 유지)
            names = list(default)
            for it in items:
                if it.get("category") and it["category"] not in names:
                    names.append(it["category"])
            return names
        db.adopt("categories", path, lambda names: self._write([str(x) for x in names]), default=first)

    def _write(self, names):
        with db.tx:
            db.categories_save(names)

    def _read(self):
        with db.read():
            return db.categories_load() or list(AI_CATEGORIES)

    def list(self):
        return self._read()

    def clean(self, name):
        name = re.sub(r"\s+", " ", name if isinstance(name, str) else "").strip()
        if not name:
            raise ValidationError("분류 이름을 입력하세요.")
        if len(name) > MAX_CATEGORY:
            raise ValidationError(f"분류 이름은 {MAX_CATEGORY}자 이하로 입력하세요.")
        if self.BAD.search(name):
            raise ValidationError("분류 이름에는 쉼표(,)·따옴표·<> 를 쓸 수 없습니다.")
        return name

    @staticmethod
    def _has(names, name, skip=None):
        return any(n.casefold() == name.casefold() and n != skip for n in names)

    def add(self, name):
        name = self.clean(name)
        with self.lock:
            names = self._read()
            if self._has(names, name):
                raise ValidationError(f"이미 있는 분류입니다: {name}", HTTPStatus.CONFLICT)
            names.append(name)
            self._write(names)
            return name

    def rename(self, old, new):
        """분류 이름을 바꾸고, 그 분류의 AI 과제도 모두 바꾼다. (바뀐 과제 목록, 새 이름)"""
        new = self.clean(new)
        with self.lock:
            names = self._read()
            if old not in names:
                raise ValidationError("바꿀 분류를 찾을 수 없습니다.", HTTPStatus.NOT_FOUND)
            if new == old:
                raise ValidationError("새 이름이 지금 이름과 같습니다.")
            if self._has(names, new, skip=old):
                raise ValidationError(f"이미 있는 분류입니다: {new}", HTTPStatus.CONFLICT)
            changed = ai_store.rename_category(old, new)     # 과제 먼저 바꾸고 목록을 저장
            names[names.index(old)] = new
            self._write(names)
            return changed, new

    def delete(self, name):
        with self.lock:
            names = self._read()
            if name not in names:
                raise ValidationError("삭제할 분류를 찾을 수 없습니다.", HTTPStatus.NOT_FOUND)
            used = sum(1 for it in ai_store.list() if it.get("category") == name)
            if used:
                raise ValidationError(f"'{name}' 분류의 과제가 {used}건 있어 삭제할 수 없습니다. 과제의 분류를 먼저 바꾸세요.", HTTPStatus.CONFLICT)
            if len(names) <= 1:
                raise ValidationError("분류는 하나 이상 있어야 합니다.")
            names.remove(name)
            self._write(names)

    def summary(self):
        names = self.list()
        items = ai_store.list()
        counts = {n: 0 for n in names}
        for it in items:
            c = it.get("category")
            counts[c] = counts.get(c, 0) + 1
        return {"items": [{"name": n, "count": counts[n]} for n in names], "total": len(items),
                "unknown": [{"name": n, "count": c} for n, c in counts.items() if n not in names]}


cat_store = CategoryStore(CAT_FILE, AI_CATEGORIES, ai_store.list())


# ---- AI 과제 ↔ 과제 진행 맞추기 ----
# AI 과제 1건 = 과제 진행 1건. 대시보드·세부 진행 현황·내 과제 진행률(과제 진행)과
# AI 과제 목록·유사과제 탐색·분류 관리(AI 과제)의 건수가 항상 같도록 서버가 맞춘다.
# 새 AI 과제의 진행 기록 시작값: 등록·엑셀에서 받은 개발단계 → (진행 구분, 진행률). 이후 개발단계는 진행률을 따라간다.
STAGE_TO_TASK = {"기획중": ("todo", 0), "개발중": ("doing", 30), "개발완료": ("done", 100)}
SYSTEM_USER = {"empNo": "system", "name": "시스템", "role": ""}


def _key(title, person):
    return str(title or "").strip(), str(person or "").strip()


def sync_tasks_with_projects():
    """과제 진행을 AI 과제에 맞춘다. 바뀐 건수 {"created", "removed", "updated"} 를 돌려준다.

    - AI 과제에 연결된 진행 기록이 없으면 만든다 (상태·진행률은 AI 과제 단계에 맞춤).
      projectId 가 없는 예전 기록은 같은 명칭 + 담당자(=과제책임자)이면 그 AI 과제에 연결한다.
    - 연결된 AI 과제가 없어진 진행 기록은 지운다 (첨부 파일 포함).
    - AI 과제의 명칭·과제책임자가 바뀌면 진행 기록의 과제명·담당자도 따라 바꾼다.
    - AI 과제의 개발단계(stage)를 진행 기록의 진행률에 맞춘다 (0% 기획중 / 1~99% 개발중 / 100% 개발완료).
    - 예전 데이터 옮기기(과제당 한 번): 예전 단계 '승인검토중'이면서 100%·미게시 → 게시 요청됨(게시검토중),
      예전 단계 '활용종료'이면서 게시됨, 또는 예전 '종료'(게시 전·100% 미만) → 활용 종료.
    """
    with ai_store.lock, store.lock:          # 잠그는 순서: AI 과제 → 과제 진행 (다른 곳은 하나씩만 잠금)
        projects = ai_store._read()
        tasks = store._read()
        pids = {pr["id"] for pr in projects}
        by_pid, loose = {}, {}
        for t in tasks:
            pid = t.get("projectId")
            if pid in pids and pid not in by_pid:
                by_pid[pid] = t
            else:
                loose.setdefault(_key(t.get("title"), t.get("assignee")), []).append(t)
        keep, created, updated, linked, moved, staged, emp_fixed = [], 0, 0, 0, 0, 0, 0
        for pr in projects:
            t = by_pid.get(pr["id"])
            if t is None:                          # 예전 기록을 명칭+담당자로 연결
                cands = loose.get(_key(pr.get("title"), pr.get("ownerName")))
                if cands:
                    t = cands.pop(0)
                    t["projectId"] = pr["id"]
                    linked += 1
            if t is None:                          # 새로 만들기
                s, prog = STAGE_TO_TASK.get(norm_stage(pr.get("stage")), ("todo", 0))
                t = {"id": store._new_id(tasks + keep), "projectId": pr["id"], "title": pr["title"], "s": s,
                     "date": str(pr.get("createdAt") or date.today().isoformat())[:10],
                     "assignee": pr.get("ownerName", ""), "assigneeEmpNo": pr.get("ownerEmpNo", ""),
                     "due": "", "priority": "mid", "memo": "",
                     "progress": prog, "history": [stamp("과제와 함께 생성")]}
                created += 1
            else:
                change = {}
                if t.get("title") != pr.get("title"):
                    change["title"] = pr["title"]
                if t.get("assignee") != pr.get("ownerName"):
                    change["assignee"] = pr.get("ownerName", "")
                if t.get("assigneeEmpNo") != pr.get("ownerEmpNo", ""):   # 권한 판단용 사번 (이력에는 남기지 않음)
                    t["assigneeEmpNo"] = pr.get("ownerEmpNo", "")
                    emp_fixed += 1
                if change:
                    text = describe_changes(t, change)
                    t.update(change)
                    t["history"] = ((t.get("history") or []) + [stamp(text + " (과제 수정에 따라)")])[-MAX_HISTORY:]
                    updated += 1
            # 예전 단계 6종에 들어 있던 '게시 검토 중 / 활용 종료' 정보를 활용상태 쪽으로 옮긴다 (키가 없을 때 한 번만)
            p100, reg = t.get("progress", 0) == 100, bool(t.get("registered"))
            if "pubRequested" not in t and pr.get("stage") == "승인검토중" and p100 and not reg:
                t["pubRequested"] = True
                moved += 1
            if "useEnded" not in t and ((pr.get("stage") == "활용종료" and reg) or (t.get("s") == "done" and not reg and not p100)):
                t["useEnded"] = True
                moved += 1
            stage = dev_stage(t.get("progress", 0))
            if pr.get("stage") != stage:
                pr["stage"] = stage
                staged += 1
            keep.append(t)
        kept_ids = {id(t) for t in keep}
        removed = [t for t in tasks if id(t) not in kept_ids]
        # 지워진 AI 과제에 딸린 기록(정상 삭제)은 'AI 과제 삭제' 기록에 이미 들어가므로, 연결이 없거나 겹친 기록만 따로 남긴다
        orphans = [t for t in removed if t.get("projectId") is None or t.get("projectId") in pids]
        if created or updated or linked or removed or moved or emp_fixed:
            keep.sort(key=lambda t: t["id"], reverse=True)    # 최신 등록이 위로
            store._write(keep)
        if staged:
            ai_store._write(projects)
        for t in removed:
            shutil.rmtree(FILES_DIR / str(t["id"]), ignore_errors=True)
    if orphans:
        work_log.record(SYSTEM_USER, "task_cleanup", [{"id": t["id"], "title": t.get("title", ""), "ownerName": t.get("assignee", "")} for t in orphans],
                        detail=f"과제와 연결되지 않거나 겹친 과제 진행 기록 {len(orphans)}건 정리")
    return {"created": created, "removed": len(removed), "updated": updated}


_first_sync = sync_tasks_with_projects()


def reset_demo():
    """과제·AI 과제·사용자를 더미데이터로 되돌린다 (첨부 파일은 지움)."""
    tasks, ai = demo_items()
    store.replace_all(tasks)
    ai_store.replace_all(ai)
    users_store.reset_demo()
    shutil.rmtree(FILES_DIR, ignore_errors=True)
    board.reset()
    approval.reset()
    cat_store._write(list(AI_CATEGORIES))
    migrate_owner_empno()
    sync_tasks_with_projects()


class Handler(AuthMixin, SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    # ---- 공통 ----
    def _json(self, status, payload=None, cookie=None):
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            raise ValidationError("요청이 너무 큽니다.")
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            raise ValidationError("JSON 형식이 올바르지 않습니다.")

    def _task_id(self):
        try:
            return int(self.path.split("?")[0].rstrip("/").rsplit("/", 1)[1])
        except ValueError:
            return None

    def end_headers(self):
        # 화면 파일은 브라우저가 저장해 둔 것을 쓰기 전에 서버에 바뀌었는지 묻게 한다(no-cache).
        # 바뀌지 않았으면 304 로 짧게 답하므로 느려지지 않고, 고친 css·js 가 바로 반영된다.
        if getattr(self, "_static", False):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _route(self):
        return self.path.split("?")[0].rstrip("/")

    def _handle(self, fn):
        try:
            fn()
        except ValidationError as e:
            self._json(e.status, {"error": str(e)})
        except Exception as e:  # 서버 오류도 JSON 으로 돌려줌
            self.log_error("error: %r", e)
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "저장 중 서버 오류가 발생했습니다."})

    # ---- 첨부 파일 ----
    def _file_list(self, task_id):
        task = store.get(task_id)
        if task is None:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "과제를 찾을 수 없습니다."})
        self._json(HTTPStatus.OK, task.get("files") or [])

    def _file_upload(self, task_id):
        if store.get(task_id) is None:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "과제를 찾을 수 없습니다."})
        self._check_task(task_id, ("admin", "owner", "member"), "첨부 파일은 이 과제의 과제책임자·과제참여자만 올릴 수 있습니다.")
        query = parse_qs(urlsplit(self.path).query)
        name = clean_filename((query.get("name") or [""])[0])
        # 세부사항(선택): 파일을 올리면서 적는 설명. 줄바꿈·탭을 뺀 제어문자는 지우고 500자까지.
        note = "".join(ch for ch in (query.get("note") or [""])[0] if (ord(ch) >= 32 and ord(ch) != 127) or ord(ch) in (9, 10)).strip()
        if len(note) > 500:
            raise ValidationError("세부사항은 500자 이하로 입력하세요.")
        try:
            length = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            length = -1
        if length < 0:
            raise ValidationError("파일 크기를 알 수 없습니다.")
        if length > MAX_FILE:
            raise ValidationError(f"파일은 {MAX_FILE // (1024 * 1024)}MB 이하만 올릴 수 있습니다.")
        file_id = uuid.uuid4().hex
        folder = FILES_DIR / str(task_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / file_id
        remaining = length
        with path.open("wb") as f:
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        if remaining:
            path.unlink(missing_ok=True)
            raise ValidationError("파일을 끝까지 받지 못했습니다. 다시 올려 주세요.")
        meta = {"id": file_id, "name": name, "size": length, "kind": file_kind(name),
                "uploadedAt": datetime.now().isoformat(timespec="seconds")}
        if note:
            meta["note"] = note
        if store.add_file(task_id, meta, by=self._actor()) is None:
            path.unlink(missing_ok=True)
            return self._json(HTTPStatus.NOT_FOUND, {"error": "과제를 찾을 수 없습니다."})
        self._json(HTTPStatus.CREATED, meta)

    def _file_download(self, task_id, file_id):
        task = store.get(task_id)
        meta = next((f for f in (task or {}).get("files") or [] if f["id"] == file_id), None)
        path = FILES_DIR / str(task_id) / file_id
        if meta is None or not path.is_file():
            return self._json(HTTPStatus.NOT_FOUND, {"error": "파일을 찾을 수 없습니다."})
        size = path.stat().st_size
        self.send_response(HTTPStatus.OK)
        # 올린 html 이 이 사이트 안에서 실행되지 않도록 항상 '내려받기'로만 보낸다
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(meta['name'])}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with path.open("rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def _file_delete(self, task_id, file_id):
        self._check_task(task_id, ("admin", "owner", "member"), "첨부 파일은 이 과제의 과제책임자·과제참여자만 삭제할 수 있습니다.")
        if store.remove_file(task_id, file_id, by=self._actor()) is None:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "파일을 찾을 수 없습니다."})
        (FILES_DIR / str(task_id) / file_id).unlink(missing_ok=True)
        self._json(HTTPStatus.NO_CONTENT)

    # ---- 로그인·권한 검사를 거쳐 실행 ----
    def _set_initial_due(self, dues):
        """approval.py 가 신청을 승인한 뒤 처음 마감일을 넣을 때 쓴다."""
        set_initial_due(dues)

    def _actor(self):
        """변경 이력에 남길 작업자 이름 (로그인한 사용자)."""
        u = self._user()
        return (u or {}).get("name") or None

    # ---- 과제별 권한: 사이트관리자 / 과제책임자(과제를 등록한 사람) / 과제참여자(책임자가 초대한 사람) / 일반회원 ----
    def _task_role(self, task):
        me = self._user() or {}
        if me.get("role") == "admin":
            return "admin"
        if task.get("assigneeEmpNo") and task.get("assigneeEmpNo") == me.get("empNo"):   # 이름이 아니라 사번으로 (동명이인 대비)
            return "owner"
        if any(p.get("empNo") == me.get("empNo") for p in task.get("participants") or []):
            return "member"
        return "general"

    def _check_task(self, task_id, allow, message):
        """과제가 있으면 이 사용자의 과제별 역할이 allow 안에 있어야 한다 (없는 과제는 뒤에서 404 로 답한다)."""
        task = store.get(task_id)
        if task is not None and self._task_role(task) not in allow:
            raise ValidationError(message, HTTPStatus.FORBIDDEN)

    # ---- 비공개 과제 보호 (서버에서 막는다) ----
    # 세부사항을 볼 수 있는 사람: 공개 과제는 로그인한 모두, 비공개 과제는 사이트관리자·그 과제의 과제책임자·과제참여자.
    # 볼 수 없는 과제도 목록·건수(대시보드·세부 진행 현황)에는 나와야 하므로 지우지 않고, 세부사항만 비워서 보낸다.
    #   과제 진행: memo·history·participants 를 비우고, files 는 개수만 남긴다(이름·설명·id 없음). locked=True 를 붙인다.
    #   AI 과제: purpose(과제설명)를 비우고 locked=True 를 붙인다.
    # 첨부 목록·내려받기는 403 으로 거절한다. (화면은 locked 과제를 누르면 '과제책임자에게 요청하세요' 안내를 띄운다)
    def _view_context(self):
        """(사이트관리자인지, 과제id → 볼 수 있는지 판정 함수, AI 과제id → 볼 수 있는지 판정 함수)"""
        me = self._user() or {}
        if me.get("role") == "admin":
            return True, (lambda t: True), (lambda a: True)
        emp = me.get("empNo")
        projects = {a.get("id"): a for a in ai_store.list()}
        tasks = store.list()

        def role_ok(t):
            return ((t.get("assigneeEmpNo") and t.get("assigneeEmpNo") == emp)
                    or any(p.get("empNo") == emp for p in t.get("participants") or []))

        def task_ok(t):
            a = projects.get(t.get("projectId"))
            return (a is not None and a.get("access") == "공개") or role_ok(t)

        member_projects = {t.get("projectId") for t in tasks if role_ok(t)}

        def ai_ok(a):
            return (a.get("access") == "공개" or (a.get("ownerEmpNo") and a.get("ownerEmpNo") == emp)
                    or a.get("id") in member_projects)
        return False, task_ok, ai_ok

    def _tasks_for_viewer(self):
        admin, task_ok, _ = self._view_context()
        items = store.list()
        if admin:
            return items
        out = []
        for t in items:
            if task_ok(t):
                out.append(t)
            else:
                out.append({**t, "memo": "", "history": [], "participants": [],
                            "files": [{} for _ in t.get("files") or []], "locked": True})
        return out

    def _ai_for_viewer(self):
        admin, _, ai_ok = self._view_context()
        items = ai_store.list()
        if admin:
            return items
        return [a if ai_ok(a) else {**a, "purpose": "", "locked": True} for a in items]

    def _check_task_view(self, task_id):
        """첨부 목록·내려받기: 세부사항을 볼 수 있는 사람만 (없는 과제는 뒤에서 404)."""
        task = store.get(task_id)
        if task is not None and not self._view_context()[1](task):
            raise ValidationError("비공개 과제입니다. 세부사항은 이 과제의 과제책임자와 과제참여자만 볼 수 있습니다.", HTTPStatus.FORBIDDEN)

    def _check_ai_owner(self, item_id, message):
        """AI 과제 수정·삭제: 사이트관리자와 그 과제의 과제책임자만."""
        me = self._user() or {}
        item = next((a for a in ai_store.list() if a.get("id") == item_id), None)
        if item is not None and me.get("role") != "admin" and not (item.get("ownerEmpNo") and item.get("ownerEmpNo") == me.get("empNo")):
            raise ValidationError(message, HTTPStatus.FORBIDDEN)

    def _handle_read(self, fn):
        """조회: 로그인한 사용자면 누구나."""
        def run():
            self._require()
            fn()
        self._handle(run)

    def _handle_write(self, fn):
        """등록·수정·삭제: 로그인한 사용자 (Origin 검사 포함). 과제별 권한은 각 처리에서 확인한다."""
        def run():
            self._require_writer()
            fn()
        self._handle(run)

    # ---- AI 과제 엑셀 (사이트관리자) ----
    def _site_put(self):
        """사이트 설정 → 타이틀 설정 저장 (사이트관리자만). 바꾼 내용은 작업 기록에 남긴다."""
        me = self._require_admin_write()
        new, old = clean_site(self._body()), site_get()
        db.setting_set("site", new)
        if new != old:
            work_log.record(me, "site_title", [], detail=f"제목: {old['title']} → {new['title']} / 소제목: {old['subtitle'] or '(없음)'} → {new['subtitle'] or '(없음)'}")
        self._json(HTTPStatus.OK, new)

    def _require_admin_write(self):
        self._check_origin()
        return self._require(admin=True)

    def _send_xlsx(self, data, filename):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename)}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _ai_xlsx(self, rows, extra_headers=()):
        heads = [c[1] for c in AI_COLUMNS] + list(extra_headers)
        widths = [c[3] for c in AI_COLUMNS] + [20] * len(extra_headers)
        idx = {k: i for i, (k, *_r) in enumerate(AI_COLUMNS)}
        choices = {idx["category"]: cat_store.list(), idx["stage"]: AI_STAGES, idx["access"]: AI_ACCESS}
        return xlsx_util.write_xlsx(heads, rows, sheet="과제", widths=widths, choices=choices)

    def _ai_export(self):
        self._require(admin=True)
        fmt = lambda v: str(v or "").replace("T", " ")[:19]
        items = sorted(ai_store.list(), key=lambda t: str(t.get("updatedAt", "")), reverse=True)
        dues = {t.get("projectId"): t.get("due", "") for t in store.list()}   # 마감일은 과제 진행 기록에 있다
        items = [{**t, "due": dues.get(t.get("id"), "")} for t in items]
        rows = [[t.get(k, "") for k, *_r in AI_COLUMNS] + [fmt(t.get("createdAt")), fmt(t.get("updatedAt"))] for t in items]
        self._send_xlsx(self._ai_xlsx(rows, ("등록일시", "수정일시")), f"과제목록_{date.today().strftime('%Y%m%d')}.xlsx")

    def _ai_template(self):
        self._require(admin=True)
        sample = [["(예시) 회의록 요약 도우미", "회의 녹취를 요약해 결정 사항을 정리한다. 이 줄은 지우고 쓰세요.", cat_store.list()[0], "기획중", "홍길동", "데이터운영팀", "공개", (date.today() + timedelta(days=90)).isoformat()]]
        self._send_xlsx(self._ai_xlsx(sample), "과제_올리기_양식.xlsx")

    def _ai_import(self):
        self._require_admin_write()
        try:
            length = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            length = -1
        if length <= 0:
            raise ValidationError("엑셀 파일을 선택하세요.")
        if length > MAX_XLSX:
            raise ValidationError(f"엑셀 파일은 {MAX_XLSX // (1024 * 1024)}MB 이하만 올릴 수 있습니다.")
        data = self.rfile.read(length)
        try:
            table = xlsx_util.read_xlsx(data, max_rows=MAX_IMPORT_ROWS)
        except xlsx_util.XlsxError as e:
            raise ValidationError(str(e))
        # 머리글 줄: 내용이 있는 첫 줄 (read_xlsx 는 내용이 있는 줄만 행 번호와 함께 돌려준다)
        if not table:
            raise ValidationError("엑셀 파일이 비어 있습니다.")
        norm = lambda v: re.sub(r"[\s*]", "", str(v))
        heads = [norm(v) for v in table[0][1]]
        col = {}
        for key, label, alias, _w in AI_COLUMNS:
            for name in (label, *alias):
                if norm(name) in heads:
                    col[key] = heads.index(norm(name))
                    break
        missing = [label for key, label, *_r in AI_COLUMNS if key not in col]
        if missing:
            raise ValidationError("첫 줄(머리글)에 이 열이 없습니다: " + ", ".join(missing) + ". '양식 내려받기'로 받은 파일에 맞춰 주세요.")
        ok_rows, errors = [], []
        existing = {dup_key(it): it for it in ai_store.list()}
        seen = {}                             # 파일 안에서 먼저 나온 같은 과제의 행 번호
        for n, r in table[1:]:
            cell = lambda k: str(r[col[k]]).strip() if col[k] < len(r) else ""
            body = {k: cell(k) for k in col}
            if not any(body.values()):
                continue                      # 빈 줄은 건너뜀
            if body["title"].startswith("(예시)"):
                continue                      # 양식의 예시 줄
            try:
                fields = resolve_owner(clean_ai_project(body))
                fields["due"] = clean_due(body.get("due"))   # 마감일 필수
            except ValidationError as e:
                errors.append({"row": n, "error": str(e)})
                continue
            key = dup_key(fields)
            if key in existing:
                errors.append({"row": n, "error": "이미 등록된 과제와 명칭·과제책임자가 같습니다 (중복)."})
            elif key in seen:
                errors.append({"row": n, "error": f"{seen[key]}행과 명칭·과제책임자가 같습니다 (중복)."})
            else:
                seen[key] = n
                ok_rows.append({"row": n, **fields})
        if not ok_rows and not errors:
            raise ValidationError("등록할 과제가 없습니다. 둘째 줄부터 내용을 넣어 주세요.")
        if len(ok_rows) + len(errors) > MAX_IMPORT_ROWS:
            raise ValidationError(f"한 번에 {MAX_IMPORT_ROWS}건까지만 올릴 수 있습니다.")
        dry = parse_qs(urlsplit(self.path).query).get("dry") == ["1"]
        if dry or errors:
            status = HTTPStatus.OK if dry else HTTPStatus.BAD_REQUEST
            return self._json(status, {"dry": True, "count": len(ok_rows), "rows": ok_rows[:200], "errors": errors,
                                       **({} if dry else {"error": f"틀린 행이 {len(errors)}개 있어 아무것도 저장하지 않았습니다."})})
        created = ai_store.create_many([{k: v for k, v in row.items() if k not in ("row", "due")} for row in ok_rows])
        sync_tasks_with_projects()
        set_initial_due({it["id"]: row["due"] for it, row in zip(created, ok_rows)})
        name = (parse_qs(urlsplit(self.path).query).get("name") or [""])[0]
        work_log.record(self._user(), "ai_import", created, file_name=name)
        self._json(HTTPStatus.CREATED, {"created": len(created)})

    def _ai_bulk_delete(self):
        self._require_admin_write()
        body = self._body()
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not ids or len(ids) > 5000:
            raise ValidationError("삭제할 과제를 선택하세요.")
        clean = []
        for v in ids:
            try:
                clean.append(int(v))
            except (TypeError, ValueError):
                raise ValidationError("과제 ID가 올바르지 않습니다.")
        gone = ai_store.delete_many(clean)
        sync_tasks_with_projects()
        if gone:
            work_log.record(self._user(), "ai_bulk_delete", gone)
        self._json(HTTPStatus.OK, {"deleted": len(gone)})

    # ---- AI 과제 분류 관리 ----
    def _categories(self, method):
        if method == "GET":
            self._require()
            return self._json(HTTPStatus.OK, cat_store.summary())
        me = self._require_admin_write()
        if method == "POST":
            name = cat_store.add((self._body() or {}).get("name"))
            work_log.record(me, "category_add", [], detail=f"분류 추가: {name}")
            return self._json(HTTPStatus.CREATED, cat_store.summary())
        if method == "PUT":
            body = self._body() or {}
            old = body.get("from")
            changed, new = cat_store.rename(old, body.get("to"))
            work_log.record(me, "category_rename", changed, detail=f"분류 이름 변경: {old} → {new} (과제 {len(changed)}건 함께 변경)")
            return self._json(HTTPStatus.OK, {**cat_store.summary(), "renamed": len(changed)})
        if method == "DELETE":
            name = (parse_qs(urlsplit(self.path).query).get("name") or [""])[0]
            cat_store.delete(name)
            work_log.record(me, "category_delete", [], detail=f"분류 삭제: {name}")
            return self._json(HTTPStatus.OK, cat_store.summary())

    def _work_log(self):
        self._require(admin=True)
        self._json(HTTPStatus.OK, {"actions": work_log.ACTIONS, "items": work_log.read()})

    # ---- 정적 파일: data/ 폴더·서버 코드·숨김 파일은 직접 노출하지 않음 ----
    def do_GET(self):
        route = self._route()
        if self.auth_get(route) or similar_llm.handle(self, "GET", route) or board.handle(self, "GET", route, store) or approval.handle(self, "GET", route, ai_store, sync_tasks_with_projects):
            return
        if route == "/api/site":   # 사이트 제목·소제목: 로그인 화면에서도 쓰므로 로그인 없이 읽는다
            return self._handle(lambda: self._json(HTTPStatus.OK, site_get()))
        m = FILE_ROUTE.match(route)
        if m:
            tid, fid = int(m.group(1)), m.group(2)
            def read_file():
                self._check_task_view(tid)   # 비공개 과제의 첨부는 과제책임자·과제참여자·사이트관리자만
                self._file_download(tid, fid) if fid else self._file_list(tid)
            return self._handle_read(read_file)
        if route == "/api/tasks":
            return self._handle_read(lambda: self._json(HTTPStatus.OK, self._tasks_for_viewer()))
        if route == "/api/ai-projects":
            return self._handle_read(lambda: self._json(HTTPStatus.OK, self._ai_for_viewer()))
        if route == "/api/ai-projects/export":
            return self._handle(self._ai_export)
        if route == "/api/ai-projects/template":
            return self._handle(self._ai_template)
        if route == "/api/work-log":
            return self._handle(self._work_log)
        if route == "/api/categories":
            return self._handle(lambda: self._categories("GET"))
        if (route.startswith("/api/") or route.startswith("/data") or route.endswith((".py", ".pyc"))
                or "/." in route or "__pycache__" in route):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        self._static = True   # 화면 파일(html·css·js): 고친 뒤 예전 파일이 보이지 않게 매번 바뀌었는지 확인시킨다 (end_headers)
        return super().do_GET()

    def do_POST(self):
        route = self._route()

        def create():
            body = self._body()
            task = store.create(clean_title(body.get("title")), extra=clean_extra(body))
            self._json(HTTPStatus.CREATED, task)

        def import_many():
            body = self._body()
            items = body.get("tasks")
            if not isinstance(items, list):
                raise ValidationError("tasks 배열이 필요합니다.")
            cleaned = [
                {
                    "title": clean_title(it.get("title")),
                    "s": it.get("s") if it.get("s") in STATUSES else "todo",
                    "date": it.get("date") if isinstance(it.get("date"), str) else None,
                    "id": it.get("id") if isinstance(it.get("id"), int) and not isinstance(it.get("id"), bool) else None,
                }
                for it in items
                if isinstance(it, dict)
            ]
            self._json(HTTPStatus.CREATED, store.import_many(cleaned))

        if self.auth_post(route) or similar_llm.handle(self, "POST", route) or board.handle(self, "POST", route, store) or approval.handle(self, "POST", route, ai_store, sync_tasks_with_projects):
            return
        m = FILE_ROUTE.match(route)
        if m and not m.group(2):
            return self._handle_write(lambda: self._file_upload(int(m.group(1))))
        if route == "/api/tasks":
            return self._handle_write(create)
        if route == "/api/ai-projects":
            def create_ai():
                body = self._body()
                fields = clean_ai_project(body)
                due = clean_due(body.get("due"))   # 마감일 필수 (과제 진행 기록에 저장)
                me = self._user()
                if me["role"] != "admin":   # 일반회원이 등록하면 본인이 그 과제의 과제책임자
                    fields["ownerName"] = me["name"]
                    fields["ownerDept"] = me.get("dept") or fields["ownerDept"]   # 소속부서도 본인 부서 (신규작성 창에서 편집 제한)
                    fields["ownerEmpNo"] = me.get("empNo", "")                     # 권한은 사번으로 판단
                    fields["due"] = due                                            # 승인할 때 진행 기록에 넣는다 (approval.py)
                    # 일반회원의 신규작성은 바로 등록하지 않고 신청으로 쌓는다 → 사이트관리자가 승인해야 등록된다
                    return approval.submit(self, me, fields, ai_store)
                item = ai_store.create(resolve_owner(fields))   # 사이트관리자: 과제책임자 칸(이름 또는 사번)으로 사번을 정한다
                sync_tasks_with_projects()
                set_initial_due({item["id"]: due})
                self._json(HTTPStatus.CREATED, item)
            return self._handle_write(create_ai)
        if route == "/api/tasks/import":
            return self._handle_write(import_many)
        if route == "/api/ai-projects/import":
            return self._handle(self._ai_import)
        if route == "/api/ai-projects/bulk-delete":
            return self._handle(self._ai_bulk_delete)
        if route == "/api/categories":
            return self._handle(lambda: self._categories("POST"))
        self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_PUT(self):
        if similar_llm.handle(self, "PUT", self._route()):
            return
        if self._route() == "/api/categories":
            return self._handle(lambda: self._categories("PUT"))
        if self._route() == "/api/site":
            return self._handle(self._site_put)
        if not self._route().startswith("/api/ai-projects/"):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def update():
            self._check_ai_owner(self._task_id(), "과제는 이 과제의 과제책임자와 사이트관리자만 수정할 수 있습니다.")
            fields = clean_ai_project(self._body())
            cur = next((a for a in ai_store.list() if a.get("id") == self._task_id()), None)
            if cur is not None and fields["ownerName"] == cur.get("ownerName") and "ownerEmpNo" in cur:
                fields["ownerEmpNo"] = cur["ownerEmpNo"]   # 과제책임자를 바꾸지 않았으면 사번도 그대로
            else:
                resolve_owner(fields)                      # 바꿨으면 이름(또는 사번)으로 다시 찾는다
            item = ai_store.update(self._task_id(), fields)
            if item is not None:
                sync_tasks_with_projects()
            if item is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "과제를 찾을 수 없습니다."})
            self._json(HTTPStatus.OK, item)

        self._handle_write(update)

    def do_PATCH(self):
        if self.auth_patch(self._route()) or board.handle(self, "PATCH", self._route(), store):
            return
        if not self._route().startswith("/api/tasks/"):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def update():
            task_id = self._task_id()
            body = self._body()
            # 과제 수정(진행률·메모·참여자 초대 포함)은 이 과제의 과제책임자와 사이트관리자만. 과제참여자는 첨부만 할 수 있다.
            self._check_task(task_id, ("admin", "owner"), "과제는 이 과제의 과제책임자와 사이트관리자만 수정할 수 있습니다. (과제참여자는 첨부만 할 수 있습니다)")
            fields = {}
            if "title" in body:
                fields["title"] = clean_title(body["title"])
            if "s" in body:
                fields["s"] = clean_status(body["s"])
            fields.update(clean_extra(body))
            if "due" in body and not fields.get("due"):
                raise ValidationError("마감일을 입력하세요. 마감일은 지울 수 없습니다.")
            if "participants" in body:
                cur_task = store.get(task_id) or {}
                fields["participants"] = clean_participants(body["participants"], cur_task.get("participants"))
            # 활용상태 흐름: 100% → (과제책임자) 게시 요청 → (사이트관리자) 서비스 게시 → (사이트관리자) 활용 종료
            cur = store.get(task_id) or {}
            admin = self._user()["role"] == "admin"
            new_prog = fields.get("progress", cur.get("progress", 0))
            if ("registered" in fields or "useEnded" in fields) and not admin:
                raise ValidationError("서비스 게시·해제와 활용 종료는 사이트관리자만 할 수 있습니다.", HTTPStatus.FORBIDDEN)
            if fields.get("pubRequested") and (cur.get("registered") or new_prog != 100):
                raise ValidationError("진행률 100%이고 아직 게시되지 않은 과제만 게시 요청할 수 있습니다.")
            if "progress" in fields and new_prog < 100 and cur.get("pubRequested") and "pubRequested" not in fields:
                fields["pubRequested"] = False          # 진행률을 100% 아래로 내리면 게시 요청도 풀린다
            if fields.get("registered"):
                if new_prog != 100:
                    raise ValidationError("진행률 100%인 과제만 서비스 게시할 수 있습니다.")
                if not fields.get("pubRequested", cur.get("pubRequested")):
                    raise ValidationError("과제책임자가 게시 요청한 과제(게시검토중)만 서비스 게시할 수 있습니다.")
            if fields.get("registered") is False and cur.get("useEnded") and "useEnded" not in fields:
                fields["useEnded"] = False              # 게시를 해제하면 활용 종료 표시도 지운다
            if fields.get("useEnded") and not fields.get("registered", cur.get("registered")):
                raise ValidationError("서비스 게시된 과제(게시활용중)만 활용 종료로 바꿀 수 있습니다.")
            if not fields:
                raise ValidationError("수정할 항목이 없습니다.")
            task = store.update(task_id, fields, by=self._actor())
            if task is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "과제를 찾을 수 없습니다."})
            if "progress" in fields:
                sync_tasks_with_projects()              # 진행률이 바뀌면 AI 과제의 개발단계도 맞춘다
            self._json(HTTPStatus.OK, task)

        self._handle_write(update)

    def do_DELETE(self):
        route = self._route()
        if similar_llm.handle(self, "DELETE", route) or board.handle(self, "DELETE", route, store) or approval.handle(self, "DELETE", route, ai_store, sync_tasks_with_projects):
            return
        if route == "/api/categories":
            return self._handle(lambda: self._categories("DELETE"))
        m = FILE_ROUTE.match(route)
        if m:
            if not m.group(2):
                return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return self._handle_write(lambda: self._file_delete(int(m.group(1)), m.group(2)))
        if not (route.startswith("/api/tasks/") or route.startswith("/api/ai-projects/")):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        target = ai_store if route.startswith("/api/ai-projects/") else store

        def delete():
            if target is ai_store:
                self._check_ai_owner(self._task_id(), "과제는 이 과제의 과제책임자와 사이트관리자만 삭제할 수 있습니다.")
            else:
                self._check_task(self._task_id(), ("admin", "owner"), "과제는 이 과제의 과제책임자와 사이트관리자만 삭제할 수 있습니다.")
            gone = target.delete(self._task_id())
            if gone:
                sync_tasks_with_projects()   # AI 과제를 지우면 진행 기록도, 진행 기록만 지우면 AI 과제 기준으로 다시 만든다
                if target is ai_store:
                    work_log.record(self._user(), "ai_delete", [gone])
                self._json(HTTPStatus.NO_CONTENT)
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "과제를 찾을 수 없습니다."})

        self._handle_write(delete)


def main():
    parser = argparse.ArgumentParser(description="과제 관리 서버")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8885)
    parser.add_argument("--reset-demo", action="store_true", help="과제·AI 과제·사용자를 demo-data.json 더미데이터로 되돌린 뒤 시작")
    parser.add_argument("--backup", metavar="파일", help="DB 전체를 이 파일로 복사하고 끝낸다 (서버가 켜져 있어도 안전)")
    parser.add_argument("--production", action="store_true", help="운영 모드로 처음 시작 (빈 data 폴더에서만. 더미데이터·시연 계정 없음, runmode.py 참고)")
    parser.add_argument("--create-admin", action="store_true", help="서버 PC에서 사이트관리자 계정을 만들고 끝낸다 (처음 설치면 운영 모드로 시작)")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):     # 한글 Windows 콘솔(cp949)에서 안내 문구의 특수문자 때문에 서버가 꺼지지 않게
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    if args.backup:
        print(f"백업했습니다: {db.backup(args.backup)}")
        return
    if args.create_admin:
        create_admin_cli()
        return
    if args.reset_demo:
        if runmode.PRODUCTION:   # 운영 데이터를 더미데이터로 덮어쓰지 않게
            print("운영 모드에서는 --reset-demo 를 쓸 수 없습니다. (모든 과제·사용자·첨부가 지워집니다)")
            sys.exit(2)
        reset_demo()
        print("더미데이터로 되돌렸습니다: 과제·AI 과제·사용자 (첨부 파일 삭제)")
    if runmode.PRODUCTION and active_admin_count() == 0:
        print("사이트관리자 계정이 없습니다. 먼저 서버 PC에서 아래 명령으로 관리자를 만드세요.")
        print("    python server.py --create-admin")
        sys.exit(2)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"과제 관리 서버: http://{args.host}:{args.port}  (저장: {db.DB_FILE})  [{'운영' if runmode.PRODUCTION else '시연'} 모드]")
    if not runmode.PRODUCTION:
        print(f"시연 계정: 100001 김하늘(사이트관리자) / 100002 이도윤·100007 오세훈(일반회원) — 비밀번호 {DEFAULT_SEED_PASSWORD}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 종료합니다.")


if __name__ == "__main__":
    main()
