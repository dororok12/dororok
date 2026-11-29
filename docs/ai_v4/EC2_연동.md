# 최규섭 · EC2에서 블랙박스 영상 접수와 결과 조회

이 ZIP은 학과 CPU EC2에서 사용한다. EC2는 전방 MP4를 접수하고 작업 큐를 관리한다. 승호 PC의 워커가 접속해 `events` 모드로 처리한 뒤 사건 목록을 돌려준다. EC2에서 사용하는 결과 JSON 형식은 기존과 같다. 유빈이의 `full` 결과는 GPU PC의 별도 출력 폴더에 저장된다.

## 업로드 완료 후

청크 합치기가 끝난 전방 MP4를 비공개 `uploads/<서버가 발급한 UUID>/source.mp4`에 원자적으로 확정한다. 한 파일은 한 작업이다. 웹에서 한 주행을 등록할 때는 소유자 권한을 확인한 모든 업로드 ID를 촬영 순서대로 넘긴다.

```python
from gpu_dispatch.server import create_app
from gpu_dispatch.store import Queue
from gpu_dispatch.trips import Trips
import os

queue = Queue(os.environ["DOROROK_QUEUE_DB"], os.environ["DOROROK_UPLOAD_ROOT"])
trips = Trips(queue)
app.mount("/gpu", create_app(queue, os.environ["DOROROK_WORKER_TOKEN"]))
# app은 기존 FastAPI 앱이다. 아래 호출은 인증된 백엔드에서 수행한다.
# segments = [{"upload_id": first_uuid, "recorded_at": "2026-11-29T09:00:00+09:00"},
#             {"upload_id": second_uuid, "recorded_at": "2026-11-29T09:01:03+09:00"}]
trips.register(trip_id, segments)
report = trips.summary(trip_id)
```

촬영 시각을 확인할 수 없으면 `recorded_at`을 생략한다. 반환값의 `events[*].local_range_sec`는 원본 파일에서 재생할 위치다. 주행 시작 시각과 해당 파일의 촬영 시각을 모두 알 때 `trip_range_sec`가 채워진다. 순번에 60초를 곱하지 않는다. 사건 키에 `upload_id`를 포함해야 두 파일의 같은 추적 ID가 합쳐지지 않는다.

단일 접수는 `queue.enqueue(upload_id)`, 상태 확인은 `queue.status(upload_id)`, 완료된 전체 사건 JSON은 `queue.result(upload_id)`로 읽는다. 중복 접수와 동일 결과 재전송은 한 번만 반영한다. 실패 원인을 해소한 뒤 `queue.retry_failed(upload_id)`로 해당 파일만 다시 대기시킬 수 있다. 주행별 결과와 클립 조회 API에서는 그 주행과 원본에 대한 소유권을 확인한다. 프론트는 원본 영상의 파일별 사건 시각을 사용한다. GPU 워커가 EC2에 돌려주는 내용은 사건·관측 근거·시간 정보이며, 주석을 그린 동영상 파일은 로컬 검토 기능으로 생성한다.

## EC2에서 워커 접속 열기

기존 앱에 마운트하거나 아래처럼 독립 프로세스로 띄운다. Python 3.12에서 `DOROROK_UPLOAD_ROOT`에 존재하는 비공개 업로드 폴더, `DOROROK_QUEUE_DB`에 이 폴더 바깥의 SQLite 경로를 지정한다. `DOROROK_WORKER_TOKEN`에는 서버와 승호 PC에 같은 임의 토큰을 비밀 설정으로 주입한다. 공백 없는 인쇄 가능 ASCII 32자 이상을 사용한다.

```sh
python3 -m pip install -r requirements-ec2.txt
python3 -m uvicorn gpu_dispatch.server:from_env --factory --host 127.0.0.1 --port 8080
```

기존 HTTPS 리버스 프록시로 `/gpu/jobs/*`를 연결한다. 업로드가 끝난 원본을 워커가 내려받을 수 있도록 보관하고, 데이터베이스와 원본은 비공개 경로에 둔다. 임대 갱신과 원본·결과 전송은 전용 토큰을 사용하며 임대가 만료된 작업자의 완료 요청은 거절된다.

## 승호와 첫 작업 확인

1. 규섭이가 테스트용 전방 MP4 하나의 업로드를 확정하고 해당 `upload_id`를 작업 큐에 넣는다.
2. 승호가 GPU PC의 `review_worker.py`를 `--once`로 실행한다. 워커 로그의 `analysis_metrics`에서 `analysis_mode=events`와 `stopline_coverage=event_windows`를 확인한다.
3. 규섭이가 `queue.status(upload_id)["state"]`의 `completed`를 확인하고 `queue.result(upload_id)["events"]`에서 근거와 시각을 읽는다. 결과에 `UNDETERMINED`가 있으면 화면에 ‘판정 보류’로 표시한다. 빈 목록은 ‘검토 후보 없음’으로 표시한다.

## 파일 경계

두 파일 사이에서 정지선 통과가 일어나면 각각의 추적만으로 사건이 빠질 수 있다. `boundaries_for_review`는 앞 파일 끝 3초와 다음 파일 첫 3초를 짝지어 반환한다. 촬영 시각이 있으면 간격·중첩 추정치도 함께 제공한다. 두 구간은 사람이 이어서 검토하고, 자동 위반 건수에서는 제외한다. 분석 완료 0건은 그 파일 안에서 연결된 후보가 0건이라는 뜻이다.
