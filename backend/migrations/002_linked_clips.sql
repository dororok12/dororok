-- 앞뒤 1분 영상 이어 자르기(0.6.0)에 따른 기존 DB 변경. MariaDB/MySQL(RDS)용.
-- 새로 만드는 개발용 DB(`docker compose down -v` 후 다시 띄우기)는 서버가 테이블을 직접 만들므로 필요 없다.
-- 001_add_user_id.sql을 먼저 적용한 DB에 실행한다. 서버를 끈 상태에서 실행하고, 끝나면 새 코드로 켠다.
-- events.clip_status는 VARCHAR(20)이라 새 값 'waiting'을 위해 바꿀 것은 없다.

-- 영상: 파일명(OWD_20261125_124116_F.mp4)에서 읽은 촬영 시작 시각
ALTER TABLE videos ADD COLUMN recorded_at DATETIME NULL AFTER original_filename;
ALTER TABLE videos ADD INDEX ix_videos_user_recorded (user_id, recorded_at);

-- 사건: 클립을 만든 원본 조각 목록, 앞뒤 영상을 기다리는 마감 시각
ALTER TABLE events ADD COLUMN clip_sources JSON NULL AFTER clip_end_sec;
ALTER TABLE events ADD COLUMN clip_wait_until DATETIME NULL AFTER clip_sources;

-- (선택) 이미 올라온 영상의 촬영 시각을 파일명에서 채우기. '..._YYYYMMDD_HHMMSS_F.mp4' 형식만 (뒤 21글자에서 앞 15글자)
-- UPDATE videos
--    SET recorded_at = STR_TO_DATE(SUBSTRING(original_filename, -21, 15), '%Y%m%d_%H%i%s')
--  WHERE recorded_at IS NULL AND original_filename REGEXP '_[0-9]{8}_[0-9]{6}_[Ff][.][Mm][Pp]4$';
-- 이미 만들어진 클립은 예전 방식(그 영상 안에서만 자름) 그대로 남는다.
