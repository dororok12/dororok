"""사건 클립 구간 정하기: 앞·뒤 1분 영상까지 이어서 [사건 시작-30초, 사건 끝+30초]를 자른다.

블랙박스는 1분짜리 전방 파일(OWD_날짜_시각_F.mp4)을 이어서 저장한다. 사건이 파일 앞쪽이나 뒤쪽에 있으면
앞뒤 30초가 이전·다음 파일로 넘어가므로, 같은 회원의 이어지는 영상을 찾아 붙인다.

    이어지는 영상 = 같은 회원 + 촬영 시각 있음 + (앞 영상 촬영 시각 + 앞 영상 길이) ≈ 다음 영상 촬영 시각
                   (CLIP_NEIGHBOR_TOLERANCE_SEC 만큼 어긋나도 됨)

시간은 "이 영상 시작 = 0초" 기준으로 센다. 앞 영상은 음수 쪽, 뒤 영상은 영상 길이 뒤쪽에 놓인다.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.models import ChunkUpload, Video
from app.models.upload import UploadStatus
from app.services import recording

_EPS = 0.05             # 이보다 짧은 조각·부족분은 무시 (프레임 1~2장)
_UPLOAD_STALL_SEC = 600  # 앞뒤 영상을 조각 업로드 중이면, 마지막 조각 뒤 이 시간까지는 계속 기다린다


@dataclass
class Plan:
    start: float                     # 이 영상 기준 클립 시작 (앞 영상을 붙이면 음수)
    end: float                       # 이 영상 기준 클립 끝
    pieces: list[tuple[Video, float, float]] = field(default_factory=list)  # (원본, 원본 안 시작, 끝) 시간 순
    missing_prev: bool = False       # 앞 영상이 있어야 30초를 채우는데 아직 없음
    missing_next: bool = False       # 뒤 영상이 있어야 30초를 채우는데 아직 없음

    @property
    def missing(self) -> bool:
        return self.missing_prev or self.missing_next


def _usable(v: Video) -> bool:
    return v.duration_sec is not None and v.duration_sec > 0 and Path(v.stored_path).exists()


def adjacent(db: Session, video: Video, direction: int) -> Video | None:
    """바로 앞(direction=-1) 또는 바로 뒤(+1)에 이어지는 같은 회원의 영상. 없으면 None."""
    if video.recorded_at is None or video.user_id is None or not video.duration_sec:
        return None
    tol = settings.clip_neighbor_tolerance_sec
    rec = video.recorded_at
    q = db.query(Video).filter(Video.user_id == video.user_id, Video.id != video.id,
                               Video.recorded_at.is_not(None), Video.duration_sec.is_not(None))
    if direction < 0:
        # 앞 영상: 끝(촬영 시각 + 길이)이 이 영상 시작과 맞아야 함. 길이를 모르니 넉넉히 10분 안에서 찾는다
        cands = q.filter(Video.recorded_at >= rec - timedelta(minutes=10), Video.recorded_at < rec).all()
        gap = lambda c: abs((c.recorded_at + timedelta(seconds=c.duration_sec) - rec).total_seconds())  # noqa: E731
    else:
        want = rec + timedelta(seconds=video.duration_sec)
        cands = q.filter(Video.recorded_at >= want - timedelta(seconds=tol),
                         Video.recorded_at <= want + timedelta(seconds=tol)).all()
        gap = lambda c: abs((c.recorded_at - want).total_seconds())  # noqa: E731
    cands = [c for c in cands if gap(c) <= tol and _usable(c)]
    # 같은 파일을 두 번 올린 경우 등: 가장 잘 맞는 것, 같으면 먼저 올린 것
    return min(cands, key=lambda c: (gap(c), c.created_at or datetime.min, c.id)) if cands else None


def chain(db: Session, video: Video, direction: int, need: float) -> list[Video]:
    """need초를 채울 때까지 앞(또는 뒤)으로 이어지는 영상들. 가까운 것부터. 중간에 끊기면 거기까지."""
    out, covered, cur, seen = [], 0.0, video, {video.id}
    while covered < need - _EPS:
        nxt = adjacent(db, cur, direction)
        if nxt is None or nxt.id in seen:
            break
        out.append(nxt)
        seen.add(nxt.id)
        covered += nxt.duration_sec
        cur = nxt
    return out


def plan(video: Video, start_sec: float, end_sec: float, prevs: list[Video], nexts: list[Video],
         padding: float) -> Plan:
    """사건 [start_sec, end_sec] 앞뒤 padding초 구간을 앞·뒤 영상(prevs/nexts: 가까운 것부터)에 나눠 담는다."""
    duration = video.duration_sec
    want_start = start_sec - padding
    want_end = max(start_sec, end_sec) + padding
    timeline: list[tuple[Video, float]] = []   # (영상, 이 영상 기준 시작 위치)
    offset = 0.0
    for p in prevs:
        offset -= p.duration_sec
        timeline.insert(0, (p, offset))
    first = offset
    timeline.append((video, 0.0))
    offset = duration
    for n in nexts:
        timeline.append((n, offset))
        offset += n.duration_sec
    last = offset

    start, end = max(want_start, first), min(want_end, last)
    result = Plan(start=round(start, 3), end=round(end, 3),
                  missing_prev=want_start < first - _EPS, missing_next=want_end > last + _EPS)
    for v, at in timeline:
        s, e = max(start, at), min(end, at + v.duration_sec)
        if e - s > _EPS:
            result.pieces.append((v, round(s - at, 3), round(e - at, 3)))
    return result


def plan_for(db: Session, video: Video, start_sec: float, end_sec: float) -> Plan:
    padding = settings.clip_padding_sec
    need_before = padding - start_sec
    need_after = max(start_sec, end_sec) + padding - (video.duration_sec or 0)
    prevs = chain(db, video, -1, need_before) if need_before > _EPS else []
    nexts = chain(db, video, +1, need_after) if need_after > _EPS else []
    if video.recorded_at is None:  # 촬영 시각을 모르는 영상은 앞뒤를 찾을 수 없으니 기다리지 않는다
        p = plan(video, start_sec, end_sec, [], [], padding)
        p.missing_prev = p.missing_next = False
        return p
    return plan(video, start_sec, end_sec, prevs, nexts, padding)


def neighbor_upload_in_progress(db: Session, video: Video, p: Plan) -> bool:
    """빠진 앞·뒤 영상을 지금 조각 업로드 중인가 (파일명의 촬영 시각으로 판단)."""
    if video.recorded_at is None or video.user_id is None:
        return False
    tol = settings.clip_neighbor_tolerance_sec
    rec = video.recorded_at
    end = rec + timedelta(seconds=video.duration_sec or 0)
    alive = datetime.now() - timedelta(seconds=_UPLOAD_STALL_SEC)
    ups = db.query(ChunkUpload).filter(ChunkUpload.user_id == video.user_id,
                                       ChunkUpload.status.in_([UploadStatus.UPLOADING, UploadStatus.COMPLETING]),
                                       ChunkUpload.last_activity_at >= alive).all()
    for up in ups:
        t = recording.recorded_at(up.filename)
        if t is None:
            continue
        if p.missing_next and abs((t - end).total_seconds()) <= tol:
            return True
        if p.missing_prev and rec - timedelta(minutes=10) <= t < rec - timedelta(seconds=tol):
            return True
    return False


def dependents(db: Session, video: Video) -> list[Video]:
    """이 영상을 클립 재료로 쓸 수 있는 앞·뒤 영상들 (삭제 전에 확인용)."""
    padding = settings.clip_padding_sec
    return chain(db, video, -1, padding) + chain(db, video, +1, padding)
