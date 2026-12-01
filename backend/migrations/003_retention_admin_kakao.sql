-- 0.7.0: 회원 탈퇴·카카오 로그인·관리자(role)·원본 자동 삭제·클립 3일 보관
-- 0.6.x DB(로컬 MariaDB 또는 RDS)에 한 번 실행한다. 새로 만든 DB는 서버가 알아서 만들므로 필요 없다.
--   mysql -h <호스트> -u <사용자> -p <DB이름> < migrations/003_retention_admin_kakao.sql

-- 회원: 카카오로만 가입하면 비밀번호·이메일이 없을 수 있다
ALTER TABLE users
    MODIFY email VARCHAR(255) NULL,
    MODIFY password_hash VARCHAR(255) NULL,
    ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'user',
    ADD COLUMN kakao_id VARCHAR(64) NULL,
    ADD UNIQUE KEY uq_users_kakao_id (kakao_id);

-- 영상: 분석이 끝나 원본을 지운 시각
ALTER TABLE videos
    ADD COLUMN source_deleted_at DATETIME NULL;

-- 사건: 클립 자동 삭제 시각
ALTER TABLE events
    ADD COLUMN clip_expires_at DATETIME NULL,
    ADD INDEX ix_events_clip_expires_at (clip_expires_at);

-- 이미 만들어진 클립은 지금부터 3일 보관
UPDATE events SET clip_expires_at = DATE_ADD(NOW(), INTERVAL 3 DAY)
 WHERE clip_status = 'done' AND clip_expires_at IS NULL;
