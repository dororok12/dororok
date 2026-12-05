-- 0.9.0: 방향지시등 관측 기능(0.7.1) 삭제
-- 쓰는 곳이 없어서 정리한다. 앱은 GET /videos/{id}/turn-signals를 부르지 않았고, GPU 워커도 /turn-signals로 보내지 않는다.
-- 방향지시등 미점등은 이제 GPU 결과(POST /gpu/jobs/{job_id}/result)에 NO_TURN_SIGNAL 위반 후보로 들어와 events에 저장된다.
--
-- 004_turn_signal_observations.sql을 실행했던 DB(로컬 MariaDB 또는 RDS)에 한 번 실행한다. 테이블이 없으면 아무 일도 하지 않는다.
--   mysql -h <호스트> -u <사용자> -p <DB이름> < migrations/005_drop_turn_signal_observations.sql
-- 주의: 저장돼 있던 방향지시등 관측 기록이 모두 지워지고 되돌릴 수 없다. 필요하면 먼저 백업한다.
--   mysqldump -h <호스트> -u <사용자> -p <DB이름> turn_signal_observations turn_signal_failures > turn_signal_backup.sql

DROP TABLE IF EXISTS turn_signal_observations;
DROP TABLE IF EXISTS turn_signal_failures;

-- 확인
--   SHOW TABLES LIKE 'turn_signal%';   → 0줄
