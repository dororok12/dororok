"""0.9.2: GPU 워커 v3.4가 사건 details에 넣는 번호판·촬영 위치를 앱 응답용으로 꺼낸다.

워커는 결과 형식(POST /gpu/jobs/{job_id}/result)을 바꾸지 않고 각 후보의 details 안에 값을 넣는다.
서버는 사건 JSON을 raw 컬럼에 통째로 저장하므로 DB 컬럼을 늘리지 않고 응답할 때 raw에서 읽는다.

- details.plate_text: 번호판 확정(CONFIRMED)일 때만 문자열, 아니면 null
- details.plate_evidence: {status: CONFIRMED/UNKNOWN, confidence, evidence_count, reasons}
- details.gps: {status, latitude, longitude, evidence}  (촬영 차량 블랙박스 화면의 좌표)
- details.address: {status, road_address, jibun_address, provider, ...}
- details.position_reference, details.incident_location_verified(항상 false)

예전 결과·3번 API로 직접 넣은 사건처럼 값이 없거나 모양이 달라도 오류 없이 null로 돌려준다.
3번 API로 넣은 JSON은 details 없이 최상위에 같은 키를 둘 수도 있어 둘 다 본다 (details 우선).
"""
import math

MAX_TEXT = 200  # 주소·번호판 문자열 최대 길이 (화면·신고서용, 이상하게 긴 값은 버린다)


def _source(raw: dict | None) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    details = raw.get("details")
    details = details if isinstance(details, dict) else {}
    return {**{k: raw[k] for k in ("plate_text", "plate_evidence", "gps", "address", "position_reference")
               if k in raw}, **details}


def _text(v) -> str | None:
    if isinstance(v, str):
        v = v.strip()
        if v and len(v) <= MAX_TEXT:
            return v
    return None


def _num(v, limit: float) -> float | None:
    if type(v) in (int, float) and math.isfinite(v) and -limit <= v <= limit:
        return float(v)
    return None


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def plate(raw: dict | None) -> dict:
    """{"plate_text": 확정 번호 또는 None, "plate_status": "CONFIRMED"/"UNKNOWN"/None}."""
    src = _source(raw)
    evidence = _dict(src.get("plate_evidence"))
    status = _text(evidence.get("status"))
    text = _text(src.get("plate_text"))
    if status is not None and status != "CONFIRMED":
        text = None          # 확정이 아니면 문자열이 와도 신고서에 쓰지 않는다
    if text is not None and status is None:
        status = "CONFIRMED"  # 근거 없이 번호만 온 경우 (워커는 확정일 때만 번호를 넣음)
    return {"plate_text": text, "plate_status": status}


def location(raw: dict | None) -> dict | None:
    """촬영 위치. gps·address가 둘 다 없으면(예전 결과) None."""
    src = _source(raw)
    if not isinstance(src.get("gps"), dict) and not isinstance(src.get("address"), dict):
        return None
    gps, addr = _dict(src.get("gps")), _dict(src.get("address"))
    lat, lon = _num(gps.get("latitude"), 90), _num(gps.get("longitude"), 180)
    if lat is None or lon is None:
        lat = lon = None     # 한쪽만 있는 좌표는 쓰지 않는다
    road, jibun = _text(addr.get("road_address")), _text(addr.get("jibun_address"))
    return {
        "latitude": lat,
        "longitude": lon,
        "address": road or jibun,
        "road_address": road,
        "jibun_address": jibun,
        "gps_status": _text(gps.get("status")),
        "address_status": _text(addr.get("status")),
        "position_reference": _text(src.get("position_reference")),
        "verified": False,   # 촬영 차량 위치이며 사건 차량 위치로 확인된 값이 아님 (워커도 항상 false)
    }
