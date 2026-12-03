-- 0.7.1: 방향지시등 관측 결과 (GPU 워커 → POST /gpu/jobs/{job_id}/turn-signals, 앱 → GET /api/v1/videos/{id}/turn-signals)
-- 0.7.0 DB(로컬 MariaDB 또는 RDS)에 한 번 실행한다. 서버도 켜질 때 없는 테이블을 만들므로, 이미 생겼으면 아무 일도 하지 않는다.
--   mysql -h <호스트> -u <사용자> -p <DB이름> < migrations/004_turn_signal_observations.sql
-- 새 테이블만 추가한다. 기존 videos·events 테이블은 바꾸지 않는다.

-- 창(4초, 1초 간격) 하나 = 1행. 같은 키는 한 번만 저장 (재전송해도 그대로, 다른 값이면 서버가 409)
CREATE TABLE IF NOT EXISTS turn_signal_observations (
    id            INT          NOT NULL AUTO_INCREMENT,
    video_id      VARCHAR(36)  NOT NULL,              -- 업로드 UUID (videos.id)
    job_id        VARCHAR(32)  NOT NULL,              -- 처음 저장한 GPU 작업
    source_sha256 VARCHAR(64)  NOT NULL,              -- 원본 SHA-256
    scene_id      INT          NOT NULL,
    track_id      VARCHAR(64)  NOT NULL,              -- 예: s1-t2
    model_version VARCHAR(32)  NOT NULL,              -- indicator_15hz_v3 / indicator_fusion_v4
    start_us      BIGINT       NOT NULL,              -- 창 시작(마이크로초, 키용)
    end_us        BIGINT       NOT NULL,              -- 창 끝(마이크로초, 키용, 끝 제외)
    start_sec     DOUBLE       NOT NULL,              -- 원본 기준 초
    end_sec       DOUBLE       NOT NULL,
    turn_signal   VARCHAR(16)  NOT NULL,              -- LEFT_ACTIVE / RIGHT_ACTIVE / HAZARD_ACTIVE / INACTIVE / UNKNOWN
    reason        VARCHAR(128) NOT NULL,
    samples       INT          NOT NULL,
    visible       INT          NOT NULL,
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_turn_signal_window (video_id, source_sha256, scene_id, track_id, model_version, start_us, end_us),
    KEY ix_turn_signal_observations_video_id (video_id),
    CONSTRAINT fk_turn_signal_observations_video FOREIGN KEY (video_id) REFERENCES videos (id) ON DELETE CASCADE
);

-- 워커 작업 오류 (원본 해시 불일치·입력 누락·프레임 불완전 등). 관측으로 저장하지 않고 차량·모델마다 마지막 코드 1행
CREATE TABLE IF NOT EXISTS turn_signal_failures (
    id            INT          NOT NULL AUTO_INCREMENT,
    video_id      VARCHAR(36)  NOT NULL,
    job_id        VARCHAR(32)  NOT NULL,
    scene_id      INT          NOT NULL,
    track_id      VARCHAR(64)  NOT NULL,
    model_version VARCHAR(32)  NOT NULL,
    code          VARCHAR(32)  NOT NULL,
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_turn_signal_failure (video_id, scene_id, track_id, model_version),
    KEY ix_turn_signal_failures_video_id (video_id),
    CONSTRAINT fk_turn_signal_failures_video FOREIGN KEY (video_id) REFERENCES videos (id) ON DELETE CASCADE
);

-- 확인
--   SHOW TABLES LIKE 'turn_signal%';
--   SELECT COUNT(*) FROM turn_signal_observations;
