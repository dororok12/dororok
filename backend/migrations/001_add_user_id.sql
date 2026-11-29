-- 로그인 도입(0.5.0)에 따른 기존 DB 변경. MariaDB/MySQL(RDS)용.
-- 새로 만드는 개발용 DB(`docker compose down -v` 후 다시 띄우기)는 서버가 테이블을 직접 만들므로 필요 없다.
-- 서버를 새 코드로 한 번 켜서 users 테이블이 만들어진 "뒤에" 실행한다 (user_id 외래키가 users를 가리킴).
-- 기존 영상·업로드는 주인이 없는(user_id NULL) 상태가 되어 앱에서는 보이지 않는다.
-- 보이게 하려면 마지막 UPDATE 예시로 한 회원에게 넘긴다.

ALTER TABLE videos ADD COLUMN user_id INT NULL AFTER id;
ALTER TABLE videos ADD INDEX ix_videos_user_id (user_id);
ALTER TABLE videos ADD CONSTRAINT fk_videos_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE;

ALTER TABLE chunk_uploads ADD COLUMN user_id INT NULL AFTER id;
ALTER TABLE chunk_uploads ADD INDEX ix_chunk_uploads_user_id (user_id);
ALTER TABLE chunk_uploads ADD CONSTRAINT fk_chunk_uploads_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE;

-- external_id 유일 제약: 전체에서 유일 → (user_id, external_id)에서 유일
ALTER TABLE videos DROP INDEX ix_videos_external_id;
ALTER TABLE videos ADD INDEX ix_videos_external_id (external_id);
ALTER TABLE videos ADD CONSTRAINT uq_video_user_external UNIQUE (user_id, external_id);

-- (선택) 기존 영상을 특정 회원(예: id=1)에게 넘기기
-- UPDATE videos SET user_id = 1 WHERE user_id IS NULL;
-- UPDATE chunk_uploads SET user_id = 1 WHERE user_id IS NULL;
