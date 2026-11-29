"""블랙박스 파일명에서 촬영 시각·카메라 읽기.

블랙박스는 1분짜리 파일을 `OWD_20261125_124116_F.mp4` 처럼 저장한다.
    날짜(YYYYMMDD) _ 시각(HHMMSS) _ 카메라(F=전방, R=후방)
팀은 전방 카메라만 쓰므로 `_R`로 끝나는 파일은 업로드 시작 때 거절한다.
형식이 다른 파일명은 그대로 받고, 촬영 시각이 없으니 앞뒤 영상 없이 그 영상만으로 클립을 만든다.
"""
import re
from datetime import datetime

REAR_REJECT_MESSAGE = "후방 영상(_R)은 올릴 수 없어요. 전방 영상(_F)만 올려 주세요."

# 앞에 붙는 글자(OWD 등)는 기종마다 달라서 따지지 않는다
_NAME = re.compile(r"(?:^|_)(\d{8})_(\d{6})_F$", re.IGNORECASE)
_REAR = re.compile(r"_R$", re.IGNORECASE)


def _stem(filename: str) -> str:
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[0] if "." in name else name


def is_rear(filename: str) -> bool:
    """파일명이 `_R`로 끝나면(확장자 제외) 후방 영상."""
    return bool(_REAR.search(_stem(filename)))


def recorded_at(filename: str) -> datetime | None:
    """`..._YYYYMMDD_HHMMSS_F.mp4`이면 촬영 시작 시각, 아니면 None (블랙박스 시계 기준, 시간대 없음)."""
    m = _NAME.search(_stem(filename))
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:  # 20261399 처럼 날짜가 아닌 숫자
        return None
