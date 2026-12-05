# EC2 배포 안내 (Ubuntu 24.04 + RDS MySQL, GPU 워커 분석)

목표는 **업로드 → AI 분석 → 클립 생성 → 앱에서 재생**이 인터넷을 거쳐 되는 것입니다.

EC2는 영상 보관, 작업 큐, 클립 생성만 맡습니다. AI 분석은 **GPU PC의 워커**(`gpu_worker/review_worker.py`)가
EC2에 접속해 작업을 가져가서 합니다. 그래서 EC2에는 torch·GPU가 필요 없습니다.
EC2는 http만 쓰므로, 워커는 **SSH 터널**로 EC2에 붙습니다(11번).

- `ANALYZER=real`: GPU 워커가 분석 (11번의 SSH 터널 필요)
- `ANALYZER=mock`: 가짜 사건 1건. GPU 워커 없이 업로드·클립·앱 연동만 확인할 때

| 항목 | 값 |
|---|---|
| 서버 | EC2 Ubuntu 24.04, t2.small(메모리 2GB) 이하, 디스크 50GiB |
| DB | RDS MySQL (로컬에서 쓰던 MariaDB 도커는 안 씀) |
| 포트 | 8000 (보안그룹에서 열기), 22 (SSH, GPU 워커 터널도 이걸 씀) |
| 서버 실행 | uvicorn 1개 프로세스, systemd로 상시 실행 |

아래 명령에서 `<EC2_IP>`(EC2 퍼블릭 IP), `<RDS_엔드포인트>`, `<키파일.pem>`, `<DB비밀번호>`는 실제 값으로 바꿔 넣습니다.

---

## 0. 코드에서 바꿔야 할 것 → 없음

MariaDB에서 RDS MySQL로 바꿔도 코드는 그대로 씁니다. 확인한 내용은 아래와 같습니다.

- 연결 주소는 `.env`의 `DATABASE_URL` 한 줄만 바꾸면 됩니다 (`mysql+pymysql://...`). MariaDB 전용 설정은 코드에 없습니다.
- MySQL 8의 기본 로그인 방식(caching_sha2_password)은 `requirements.txt`의 `cryptography`로 처리됩니다.
- 테이블은 서버가 켜질 때 자동으로 만들어집니다. 사건 원본을 넣는 `JSON` 컬럼과 `DEFAULT (now())`는 MySQL 8.0.13 이상에서 됩니다. RDS MySQL 8.0/8.4면 문제없습니다.
- `pool_pre_ping=True`로 되어 있어, 오래 쉬어서 끊긴 DB 연결은 자동으로 다시 붙습니다.
- 주의: 사건 저장·클립 생성 스레드와 GPU 큐 확인 스레드가 서버 프로세스 안에 있으므로 **uvicorn은 반드시 1개 프로세스로** 띄웁니다 (`--workers` 옵션 쓰지 않기, `--reload`도 쓰지 않기).

---

## 1. EC2 접속과 기본 설치

내 PC(PowerShell)에서 접속합니다.
```powershell
ssh -i <키파일.pem> ubuntu@<EC2_IP>
```
> `Permissions for '<키파일.pem>' are too open` 오류가 나면 키 파일 속성 → 보안에서 내 계정만 읽기 권한을 남깁니다.

EC2 안에서:
```bash
sudo apt update
sudo apt install -y python3-venv python3-pip ffmpeg git mysql-client
python3 --version        # 3.12.x
ffmpeg -version | head -1
```

### 메모리가 2GB 이하이므로 스왑 2GB 추가 (권장)
pip 설치나 ffmpeg 클립 생성 중에 메모리가 부족해 서버가 죽는 것을 막아 줍니다.
```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h                  # Swap: 2.0Gi 가 보이면 성공
```

---

## 2. 코드 올리기

### 방법 A. git clone (권장)
**먼저 내 PC에서 최신 코드를 GitHub에 push해야 합니다.** 커밋·push하지 않은 수정은 clone해도 따라오지 않습니다.
```bash
cd ~
git clone https://github.com/dororok12/dororok.git
cd dororok/backend
```
비공개 저장소라면 GitHub 사용자 이름과 **Personal Access Token**(비밀번호 대신)을 물어봅니다.
나중에 코드를 바꾼 뒤에는 이렇게 받습니다.
```bash
cd ~/dororok && git pull
sudo systemctl restart dororok
```

### 방법 B. scp로 직접 복사
PC에서 `backend` 폴더를 압축해 올립니다. **`.venv`, `storage`, `.env`, `__pycache__`는 빼고** 압축하세요. 용량이 크거나 비밀번호가 들어 있습니다.
```powershell
scp -i <키파일.pem> backend.zip ubuntu@<EC2_IP>:~/
```
EC2에서:
```bash
sudo apt install -y unzip
mkdir -p ~/dororok && cd ~/dororok && unzip ~/backend.zip
cd backend
```

---

## 3. 가상환경과 패키지

```bash
cd ~/dororok/backend
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```
EC2에는 GPU 워커 패키지(torch 등)를 **설치하지 않습니다.** 작업 큐(`app/gpu_dispatch`)는 표준 라이브러리만 씁니다. `gpu_worker/` 폴더는 git에서 빠져 있어 clone해도 따라오지 않고, EC2에는 필요 없습니다.

---

## 4. RDS 준비

### 4-1. RDS 보안그룹에서 EC2 접근 허용
AWS 콘솔 → RDS → 데이터베이스 → (내 DB) → 연결 및 보안 → VPC 보안 그룹 → 인바운드 규칙 편집에서 아래 규칙을 추가합니다.

| 유형 | 포트 | 소스 |
|---|---|---|
| MYSQL/Aurora | 3306 | **EC2 인스턴스의 보안그룹 ID** (sg-...) |

IP 대신 보안그룹 ID를 넣으면, EC2를 다시 켜서 IP가 바뀌어도 계속 접속됩니다. `0.0.0.0/0`(전체 공개)은 쓰지 마세요.
EC2와 RDS는 같은 VPC에 있어야 합니다. 학과에서 만들어 준 그대로라면 보통 같습니다.

### 4-2. 접속 확인과 DB 만들기
EC2 안에서:
```bash
mysql -h <RDS_엔드포인트> -P 3306 -u <마스터_사용자> -p
```
접속되면 아래를 실행합니다. 한글과 이모지가 깨지지 않게 utf8mb4로 만듭니다.
```sql
CREATE DATABASE IF NOT EXISTS dororok CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

-- (권장) 앱 전용 계정. 마스터 계정을 그대로 써도 동작은 합니다.
CREATE USER 'dororok'@'%' IDENTIFIED BY '<DB비밀번호>';
GRANT ALL PRIVILEGES ON dororok.* TO 'dororok'@'%';
FLUSH PRIVILEGES;
EXIT;
```
- 접속이 몇십 초 멈추다 실패하면 4-1의 보안그룹 설정이나 VPC가 다른 경우입니다.
- `Access denied`가 나오면 사용자 이름이나 비밀번호가 틀린 것입니다.

---

## 5. `.env` 만들기

```bash
cd ~/dororok/backend
cp .env.example .env
nano .env
```
아래처럼 고칩니다. 변수 이름은 `app/config.py`와 같습니다.
```ini
APP_ENV=prod
API_PREFIX=/api/v1

# RDS MySQL. 비밀번호에 @ : / ? # % 같은 특수문자가 있으면 URL 인코딩 (예: @ → %40)
DATABASE_URL=mysql+pymysql://dororok:<DB비밀번호>@<RDS_엔드포인트>:3306/dororok?charset=utf8mb4

# ===== 로그인 (필수) =====
# JWT 서명 비밀 값. 공백 없는 ASCII 32자 이상. 비어 있으면 서버가 안 켜진다. 워커 토큰과 다른 값으로
#   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
# 바꾸면 모두 로그아웃되고 받아 둔 클립 주소도 무효가 된다. 서버를 여러 대 쓰면 같은 값을 넣는다
JWT_SECRET=<48자 이상 랜덤 값>
JWT_EXPIRE_DAYS=7
# 앱(Capacitor 웹뷰) 주소. 쉼표 구분. 배포 도메인에서 웹으로 열면 그 주소(https://...)도 추가
CORS_ORIGINS=https://localhost,http://localhost,capacitor://localhost
# 사용자 웹사이트 파일(프론트 dist 안의 파일)을 둘 폴더. 서버가 / 에서 내보낸다 (16번)
WEB_DIST_DIR=web
# 카카오 로그인 (인가 코드 방식). 앱 키 화면의 REST API 키, Client Secret은 켰을 때만
KAKAO_REST_API_KEY=<REST API 키>
KAKAO_CLIENT_SECRET=
KAKAO_REDIRECT_URIS=http://localhost:5173/oauth/kakao,https://localhost/oauth/kakao,http://15.165.92.55:8000/oauth/kakao
PASSWORD_RESET_EXPIRE_SEC=300
PASSWORD_RESET_MAX_ATTEMPTS=5

# 앱에 돌려줄 클립 주소 앞부분. EC2 퍼블릭 IP로 (끝에 / 없이)
PUBLIC_BASE_URL=http://<EC2_IP>:8000

# 영상·클립 저장 위치 (backend/storage). 블랙박스 1분 클립(약 75MB) 기준 상한
STORAGE_DIR=storage
CLIP_PADDING_SEC=30
# 클립에 필요한 앞·뒤 1분 영상을 기다리는 최대 시간(초)
CLIP_WAIT_SEC=180
MAX_UPLOAD_MB=200
CHUNK_SIZE_MB=10
UPLOAD_EXPIRE_HOURS=24

FFMPEG_PATH=ffmpeg
FFPROBE_PATH=ffprobe

# real: GPU 워커가 분석 / mock: 가짜 사건 1건 (워커 없이 확인할 때)
ANALYZER=real
AUTO_ANALYZE=true

# GPU 워커와 똑같이 넣는 비밀 토큰. 로컬에서 쓰던 값과 다른 새 값으로 만든다
#   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
DOROROK_WORKER_TOKEN=<32자 이상 랜덤 값>
GPU_POLL_SEC=5
```
`.env`에는 DB 비밀번호, 워커 토큰, `JWT_SECRET`이 들어가므로 git에 올리거나 단톡방에 붙여 넣지 마세요. 토큰은 GPU 워커 담당에게만 따로 전달합니다.
`.env`에 코드에 없는 설정 이름(예: 예전 `WORKER_DIR`)이 있으면 서버가 `Extra inputs are not permitted` 오류로 켜지지 않습니다.
```bash
chmod 600 .env
```

### RDS가 SSL 연결을 요구하는 경우
서버 로그에 `Connections using insecure transport are prohibited`가 나오면 RDS 인증서를 받아 주소 끝에 붙입니다. 코드는 바꾸지 않아도 됩니다.
```bash
curl -o ~/rds-global-bundle.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
```
```ini
DATABASE_URL=mysql+pymysql://dororok:<DB비밀번호>@<RDS_엔드포인트>:3306/dororok?charset=utf8mb4&ssl_ca=/home/ubuntu/rds-global-bundle.pem
```

---

## 6. 먼저 손으로 실행해 보기

```bash
cd ~/dororok/backend
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```
- `[startup] 테이블 생성 실패`가 나오면 DB 연결 문제입니다. 4번과 5번을 다시 확인하세요.
- `[startup] 분석기: real`(또는 mock)이 보이면 정상입니다.
- `Configure a random worker credential…` 오류가 나면 `DOROROK_WORKER_TOKEN`이 비었거나 32자보다 짧은 것입니다.

다른 SSH 창에서 확인합니다.
```bash
curl http://localhost:8000/health
# {"status":"ok","db":"ok","env":"prod","analyzer":"real"}
```
확인이 끝나면 `Ctrl+C`로 끕니다.

### EC2 보안그룹에서 8000 포트 열기
AWS 콘솔 → EC2 → 인스턴스 → 보안 → 보안그룹 → 인바운드 규칙 편집에서 아래 규칙을 추가합니다.

| 유형 | 포트 | 소스 |
|---|---|---|
| 사용자 지정 TCP | 8000 | 테스트하는 사람들의 IP (`내 IP`) 또는 `0.0.0.0/0` |

> ⚠️ 0.5.0부터 영상 API는 로그인이 있어야 쓸 수 있지만, **회원가입은 누구나** 할 수 있고 http라서 비밀번호·토큰이 암호화되지 않은 채 오갑니다. `0.0.0.0/0`은 테스트할 때만 열고, 가능하면 팀원 IP로 좁히세요. 학교 와이파이나 휴대폰 데이터처럼 IP가 자주 바뀌면 테스트하는 동안만 `0.0.0.0/0`으로 여세요.
>
> ⚠️ `.env`의 `APP_ENV=prod`를 빼먹지 마세요. 없으면 기본값 `local`로 켜져서 가짜 사건을 직접 넣는 테스트 API(`POST /videos/{id}/events`)가 열립니다. `/health`의 `"env"`가 `"prod"`인지 확인하세요.

---

## 7. systemd로 상시 실행

SSH를 끊어도, EC2가 재부팅돼도 서버가 계속 돌게 합니다.
```bash
sudo nano /etc/systemd/system/dororok.service
```
```ini
[Unit]
Description=Dororok backend (FastAPI)
After=network-online.target
Wants=network-online.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/dororok/backend
ExecStart=/home/ubuntu/dororok/backend/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```
- `WorkingDirectory`가 중요합니다. 서버는 이 폴더에서 `.env`와 `storage/`를 찾습니다.
- `PYTHONUNBUFFERED=1`을 넣어야 `[analysis]`, `[gpu]`, `[clips]` 로그가 바로바로 보입니다.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dororok
sudo systemctl status dororok          # active (running) 이면 성공
journalctl -u dororok -f               # 실시간 로그 (Ctrl+C로 나가기)
```
자주 쓰는 명령:
```bash
sudo systemctl restart dororok         # 코드나 .env를 바꾼 뒤
sudo systemctl stop dororok
journalctl -u dororok -n 100           # 최근 로그 100줄
```

---

## 8. 동작 확인 순서

### 8-1. 브라우저 (내 PC나 휴대폰)
- `http://<EC2_IP>:8000/health`에서 `"db":"ok"`, `"analyzer"`가 `.env` 값과 같은지 확인
- `http://<EC2_IP>:8000/docs`에서 API 문서가 열리는지 확인

### 8-2. 업로드 → done → 클립 재생 (내 PC PowerShell, 짧은 mp4 하나 준비)
API는 로그인이 필요합니다. 가장 쉬운 방법은 `backend/scripts/upload_test.py`입니다 (없는 이메일이면 자동 가입).
```powershell
python scripts/upload_test.py C:\경로\test.mp4 --base-url http://<EC2_IP>:8000/api/v1 --email me@example.com --password <8자 이상>
```
손으로 확인하려면:
```powershell
# 0) 가입(처음 한 번) → 로그인 → access_token 복사
curl.exe -H "Content-Type: application/json" -d '{\"name\":\"me\",\"email\":\"me@example.com\",\"password\":\"password123\"}' http://<EC2_IP>:8000/api/v1/auth/signup
curl.exe -H "Content-Type: application/json" -d '{\"email\":\"me@example.com\",\"password\":\"password123\"}' http://<EC2_IP>:8000/api/v1/auth/login
$H = "Authorization: Bearer <access_token>"

# 1) 업로드 → 응답의 id 복사
curl.exe -H $H -F "file=@C:\경로\test.mp4" http://<EC2_IP>:8000/api/v1/videos

# 2) 상태 조회: queued → processing → done
#    mock이면 수십 초 이내. real이면 GPU 워커가 켜져 있어야 하고 1분 영상에 2~3분
curl.exe -H $H http://<EC2_IP>:8000/api/v1/videos/<id>

# 3) 사건 목록 → clip_status가 done이고 clip_url이 http://<EC2_IP>:8000/... 인지 확인
curl.exe -H $H http://<EC2_IP>:8000/api/v1/videos/<id>/events
```
4) `clip_url`(`?sig=` 포함, 1시간 유효)을 브라우저에 붙여 넣어 재생되는지 확인합니다. 그다음 앱에 서버 주소를 `http://<EC2_IP>:8000`으로 넣고 같은 흐름을 확인합니다.
   - 앱은 http 주소이므로 Android `network_security_config`에서 이 IP(또는 개발용 cleartext)를 허용해야 합니다.
5) 큰 파일은 조각 업로드(`/api/v1/uploads`, docs/API.md 1-B)로 한 번 시험합니다.

`clip_url`이 `localhost`로 나오면 `.env`의 `PUBLIC_BASE_URL`을 고친 뒤 `sudo systemctl restart dororok` 합니다. 이미 만들어진 사건의 주소도 바로 바뀝니다 (주소는 응답할 때 만들어짐).

---

## 9. 디스크 50GiB 관리 ⚠️

영상 하나가 디스크에 **두 배 넘게** 남을 수 있습니다.

| 위치 | 내용 | 언제 지워지나 |
|---|---|---|
| `storage/uploads/<id>/` | 원본 영상 | 영상 삭제 API를 부를 때 |
| `storage/clips/<id>/` | 사건 클립 (60초 클립 한 개에 수십 MB) | 영상 삭제 API를 부를 때 |
| `storage/chunks/<id>/` | 조각 업로드 임시 파일 | 완료되면 바로, 미완료는 24시간 뒤 |
| `storage/results/<job_id>/` | 분석 결과 (real은 `result.json`, 수십 KB) | 영상 삭제 API를 부를 때 |
| `storage/gpu_queue.db` | GPU 작업 큐 (SQLite) | 지우지 않음 (작고, 지우면 진행 중 작업을 잃음) |
| `/tmp` | 한 번에 올리기(`POST /videos`)할 때 받는 임시 파일 | 요청이 끝나면 |

- 조각 업로드를 완료하는 순간에는 조각과 합친 파일이 잠깐 같이 있어서 **파일 크기의 2배**가 필요합니다. `MAX_UPLOAD_MB=200`이면 한 번에 최대 400MB 정도입니다.
- 남은 용량 확인:
  ```bash
  df -h /
  du -sh ~/dororok/backend/storage/*
  ```
- 테스트 영상 지우기 (원본, 클립, 결과가 같이 지워짐):
  ```bash
  curl -X DELETE -H "Authorization: Bearer <access_token>" http://localhost:8000/api/v1/videos/<id>
  ```
- 그 밖의 정리:
  ```bash
  sudo journalctl --vacuum-size=200M   # 오래된 서버 로그
  sudo apt clean                       # apt 설치 파일 캐시
  rm -rf ~/.cache/pip                  # pip 캐시
  ```
- 디스크가 꽉 차면 업로드와 클립 생성이 실패하고, 영상이나 클립이 `failed`로 표시됩니다. `df -h`에서 사용률이 80%를 넘으면 테스트 영상을 지워 주세요.

---

## 10. 문제가 생겼을 때

| 증상 | 확인할 것 |
|---|---|
| `/health`가 브라우저에서 안 열림 | EC2 보안그룹 8000 포트, `systemctl status dororok`, 주소가 `http://`인지 (https 아님) |
| `"db": "error: OperationalError"` | RDS 보안그룹(EC2 보안그룹 허용), `DATABASE_URL` 엔드포인트·비밀번호, 5번의 SSL |
| 업로드 400 `ffprobe를 찾을 수 없음` | `sudo apt install ffmpeg` |
| 상태가 `queued`에서 안 바뀜 (real) | GPU 워커가 켜져 있는지, 워커 로그에 오류가 없는지. 워커가 없으면 큐에서 계속 기다립니다 |
| 상태가 `processing`에서 오래 안 바뀜 | `journalctl -u dororok -n 100`에서 `[gpu]`, `[clips]` 줄 확인. 클립만 다시 만들기: `POST /api/v1/videos/{id}/clips` |
| 워커가 `Server rejected the request (401)` | EC2 `.env`와 워커의 `DOROROK_WORKER_TOKEN`이 다름 |
| 워커가 `Use an HTTPS server URL` | 워커의 `--server`에 EC2 IP를 직접 넣음. 11번처럼 터널을 열고 `http://127.0.0.1:18000`을 넣기 |
| 워커가 `Server unavailable`을 반복 | SSH 터널 창이 닫혔거나 끊김. 터널을 다시 열면 워커가 알아서 이어서 받음 |
| 서버가 `Extra inputs are not permitted`로 안 켜짐 | `.env`에서 코드에 없는 설정 줄(예: `WORKER_DIR`) 지우기 |
| 앱에서 클립이 안 열림 | `clip_url`의 IP, Android cleartext 허용 |
| 서버가 갑자기 꺼짐 | `free -h`로 메모리 확인, 스왑 설정(1번) |

EC2를 중지했다가 다시 켜면 **퍼블릭 IP가 바뀝니다** (탄력적 IP를 붙인 경우는 제외). 그러면 `.env`의 `PUBLIC_BASE_URL`과 앱의 서버 주소를 새 IP로 바꾸고 `sudo systemctl restart dororok` 합니다.

---

## 11. GPU 워커 연결 (ANALYZER=real) — SSH 터널

GPU 워커는 보안을 위해 **https 주소나 같은 PC의 `http://127.0.0.1`만** 받습니다. EC2는 http만 쓰므로,
GPU PC에서 EC2로 SSH 터널을 열어 EC2의 8000 포트를 GPU PC의 `127.0.0.1:18000`처럼 보이게 합니다.
코드는 바꾸지 않아도 되고, 통신은 SSH로 암호화됩니다.

### 11-1. GPU PC에서 터널 열기 (PowerShell 창 ①, 켜 둔 채로)
Windows 10/11에는 `ssh`가 기본으로 들어 있습니다.
```powershell
ssh -i <키파일.pem> -N -o ServerAliveInterval=30 -L 18000:127.0.0.1:8000 ubuntu@<EC2_IP>
```
- 아무것도 출력되지 않고 멈춰 있으면 정상입니다. 이 창을 닫으면 터널도 끊깁니다.
- 로컬 포트를 8000이 아니라 18000으로 쓴 것은, 같은 PC에서 로컬 백엔드(8000)를 켜 둬도 겹치지 않게 하려는 것입니다.
- GPU PC에도 EC2 키 파일이 필요합니다. 키는 팀 안에서만 직접 전달하고, 단톡방 등에 올리지 마세요.

### 11-2. GPU PC에서 워커 켜기 (PowerShell 창 ②)
GPU PC에 `gpu_worker` 폴더를 복사하고 `PC_GPU_사용법.md`대로 설치한 뒤:
```powershell
cd <gpu_worker 폴더>
$env:DOROROK_WORKER_TOKEN="<EC2 .env와 같은 값>"
.\.venv\Scripts\python.exe .\review_worker.py --server http://127.0.0.1:18000 --device cuda:0
```
- `Worker ready (mode=events, device=cuda:0)`가 나오면 대기 중입니다. 8-2처럼 영상을 올리면 워커 창에 `Completed job …`이 찍히고, EC2 로그(`journalctl -u dororok -f`)에 `[gpu] … 결과 받음`이 보입니다.
- 워커는 EC2로 **나가는** 연결(SSH)만 쓰므로 GPU PC 쪽 포트를 열 필요가 없습니다.

### 11-3. 창이 닫히거나 끊겼을 때
- 터널이나 워커 창 중 하나라도 닫히면 분석이 멈춥니다. 그동안 올라온 영상은 EC2 큐에서 `queued`로 기다립니다.
- 터널과 워커를 다시 켜면 기다리던 영상부터 이어서 처리합니다. 분석 도중에 끊긴 작업은 약 2분(작업 임대 시간) 뒤 다시 대기열로 돌아갑니다.
- 워커가 `Server unavailable`을 계속 출력하면 터널 창(①)부터 확인하세요.

---

## 12. 로그인 도입(0.5.0) 업데이트 절차

이미 돌고 있는 서버(RDS에 `videos` 데이터가 있는 경우)를 올릴 때:

1. 코드 받기, `pip install -r requirements.txt` (새 패키지: `pwdlib[argon2]`, `PyJWT`)
2. `.env`에 `JWT_SECRET`(필수)과 `CORS_ORIGINS` 추가 (5번 항목 참고). **`JWT_SECRET`이 없으면 서버가 켜지지 않습니다.**
3. `sudo systemctl restart dororok` → `users`, `password_resets` 테이블이 자동으로 생깁니다.
4. RDS에 `backend/migrations/001_add_user_id.sql`을 실행해 `videos`·`chunk_uploads`에 `user_id`를 추가하고 `external_id` 유일 제약을 바꿉니다. (기존 영상은 주인이 없어 앱에 안 보입니다. 파일 끝의 `UPDATE` 예시로 한 회원에게 넘길 수 있습니다.)
   - 아직 지워도 되는 데이터뿐이면 테이블을 지우고 서버를 다시 켜서 새로 만들어도 됩니다.
5. 비밀번호 재설정 인증번호는 `.env`의 `SMTP_*`(0.7.0부터)로 메일을 보냅니다. `SMTP_HOST`가 비어 있으면 메일 대신 **서버 로그**(`journalctl -u dororok | grep 인증번호`)에 찍힙니다.
6. 앱이 http가 아닌 `https://localhost`(Capacitor)에서 서버를 부르므로 `CORS_ORIGINS`에 그 주소가 있어야 합니다.

---

## 13. 앞뒤 영상 이어 자르기(0.6.0) 업데이트 절차

1. 서버 끄기: `sudo systemctl stop dororok`
2. 코드 받기 (새 패키지 없음)
3. RDS에 `backend/migrations/002_linked_clips.sql` 실행 → `videos.recorded_at`, `events.clip_sources`, `events.clip_wait_until` 추가
4. `.env`에 (필요하면) `CLIP_WAIT_SEC=180` 추가. 없으면 기본 180초
5. `sudo systemctl start dororok`
6. 확인: 같은 회원으로 이어진 1분 전방 영상 2개(`OWD_..._F.mp4`)를 시간 순서대로 올리고, 앞 영상 끝쪽 사건의 `clip_sources`에 두 영상이 들어 있는지, `clip_offset_sec`가 30 근처인지 봅니다. `journalctl -u dororok | grep clips`에 `OWD_...[46.6~60.0] + OWD_...[0.0~16.8]` 처럼 이어 붙인 조각이 찍힙니다.

---

## 14. 탈퇴·카카오·관리자·자동 삭제·메일(0.7.0) 업데이트 절차

1. 서버 끄기: `sudo systemctl stop dororok`
2. 코드 받기 (새 패키지 없음)
3. RDS에 `backend/migrations/003_retention_admin_kakao.sql` 실행 → `users.role`, `users.kakao_id`, `videos.source_deleted_at`, `events.clip_expires_at` 추가, 이메일·비밀번호 칸을 비워 둘 수 있게 바꿈
4. `.env`에 `.env.example`의 0.7.0 항목 추가
   - 꼭: `ADMIN_EMAILS`(관리자 이메일), `KAKAO_APP_ID`(카카오 로그인 쓸 때), `SMTP_*`(인증번호 메일)
   - 기본값으로 충분: `DELETE_SOURCE_AFTER_ANALYSIS=true`, `SOURCE_KEEP_MIN=10`, `CLIP_RETENTION_DAYS=3`, `RETENTION_POLL_SEC=600`, `MAX_ACTIVE_UPLOADS=60`
   - EC2 보안 그룹의 나가는 방향이 막혀 있다면 `kapi.kakao.com:443`(카카오 확인)과 SMTP 포트(587 또는 465)를 열어야 합니다
5. `sudo systemctl start dororok`
6. 확인
   - `journalctl -u dororok | grep startup` 에 오류가 없는지
   - 비밀번호 찾기 요청 → 메일 도착 (`journalctl -u dororok | grep mail` 에 `보냄` 또는 `보내기 실패` 사유)
   - `ADMIN_EMAILS`의 회원으로 로그인 → `GET /auth/me`의 `role`이 `admin`

---

## 15. 방향지시등 관측 테이블 정리 (0.7.1에 추가, 0.9.0에서 삭제)

0.9.0에서 방향지시등 관측 API 3개와 테이블 2개(`turn_signal_observations`, `turn_signal_failures`)를 없앴습니다. 방향지시등 미점등은 이제 `NO_TURN_SIGNAL` 사건으로 `events`에 들어갑니다. `.env`·패키지는 그대로입니다.

0.9.0 코드로 서버를 다시 켠 뒤, 예전에 `004` 마이그레이션을 실행했던 RDS라면 남은 테이블을 지웁니다. 안 지워도 서버는 동작합니다.

1. (필요하면) 백업: `mysqldump -h <RDS_엔드포인트> -P 3306 -u dororok -p dororok turn_signal_observations turn_signal_failures > turn_signal_backup.sql`
2. 테이블 지우기 (EC2에서, 4번에서 설치한 `mysql-client` 사용)
   ```bash
   cd ~/dororok/backend        # 코드를 둔 위치에 맞게
   mysql -h <RDS_엔드포인트> -P 3306 -u dororok -p dororok < migrations/005_drop_turn_signal_observations.sql
   # RDS가 SSL을 요구하면 (5번 "RDS가 SSL 연결을 요구하는 경우")
   mysql -h <RDS_엔드포인트> -P 3306 -u dororok -p --ssl-ca=/home/ubuntu/rds-global-bundle.pem dororok < migrations/005_drop_turn_signal_observations.sql
   ```
   - `DROP TABLE IF EXISTS`라서 두 번 실행해도, 테이블이 없어도 괜찮습니다. **지운 기록은 되돌릴 수 없습니다.**
3. 확인
   - `mysql ... dororok -e "SHOW TABLES LIKE 'turn_signal%';"` → 0줄
   - `curl -s http://127.0.0.1:8000/openapi.json | grep -c turn-signals` → `0`

---

## 16. 사용자 웹사이트를 같은 서버에서 내보내기 (0.7.2)

서버가 http뿐이라 웹사이트를 https 호스팅에 올리면 브라우저가 API 요청을 막습니다. 그래서 API 서버(`http://15.165.92.55:8000/`)가 웹사이트도 같이 내보냅니다.

1. 코드 받기 후 `.env`에 추가 (없으면 기본값)
   ```
   WEB_DIST_DIR=web
   KAKAO_REDIRECT_URIS=http://localhost:5173/oauth/kakao,https://localhost/oauth/kakao,http://15.165.92.55:8000/oauth/kakao
   ```
   `CORS_ORIGINS`에 `https://localhost`(Android 앱)가 있는지도 확인합니다.
2. `sudo systemctl restart dororok`
3. 프론트에게 받은 `dist` 폴더 **안의 파일**을 `backend/web/`에 넣습니다 (내 PC PowerShell에서)
   ```powershell
   scp -i <키.pem> -r .\dist\* ubuntu@15.165.92.55:~/dororok/backend/web/
   ```
   - 처음이면 EC2에서 `mkdir -p ~/dororok/backend/web` 먼저
   - 새 빌드로 바꿀 때: EC2에서 `rm -rf ~/dororok/backend/web/*` 후 다시 복사 (예전 `assets/` 파일이 쌓이지 않게). 서버 재시작은 필요 없습니다
   - `web/`은 빌드 결과라 git에 올리지 않습니다 (`.gitignore`)
4. 확인
   - 브라우저에서 `http://15.165.92.55:8000/` → 웹사이트, `http://15.165.92.55:8000/login` 새로고침 → 같은 웹사이트
   - `curl -s http://127.0.0.1:8000/health` → JSON 그대로, `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/api/v1/nope` → `404`
5. 카카오 콘솔(프론트 담당): 플랫폼 > Web 사이트 도메인에 `http://15.165.92.55:8000`, 카카오 로그인 > Redirect URI에 `http://15.165.92.55:8000/oauth/kakao`

---

## 17. 분석 대기 영상 취소(0.7.3) 업데이트 절차

DB·`.env`·패키지 변경 없습니다. 코드만 바꾸고 다시 켭니다.

1. 코드 받기 (새 패키지 없음)
2. `sudo systemctl restart dororok`
3. 확인
   - `journalctl -u dororok | grep startup` 에 오류가 없는지
   - 분석 대기(`queued`) 영상에 `DELETE /api/v1/videos/{id}` → `204`, 분석 중(`processing`)이면 `409`

---

## 18. 관리자 웹(0.8.0) 업데이트 절차

DB·패키지 변경 없습니다. 관리자 웹 파일(`backend/admin/`)은 git에 들어 있어서 코드만 받으면 같이 옵니다 (빌드 없음).

1. 코드 받기 (새 패키지 없음)
2. `.env`에 `ADMIN_EMAILS`가 있는지 확인 (0.7.0부터. 없으면 관리자가 없어서 관리자 웹에 로그인해도 `403`)
   ```
   ADMIN_EMAILS=관리자로_쓸_이메일
   ```
   - 쉼표로 여러 명 가능. 서버를 켤 때, 그리고 그 회원이 가입·로그인할 때 관리자가 됩니다
   - **그 이메일로 먼저 가입해 두세요.** 가입 때 이메일 인증이 없어서, 비어 있는 관리자 이메일로 다른 사람이 먼저 가입하면 그 사람이 관리자가 됩니다
3. `sudo systemctl restart dororok`
4. 확인
   - `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/admin/` → `200`
   - 브라우저에서 `http://<EC2_IP>:8000/admin/` → 관리자 이메일로 로그인 → 대시보드가 보이면 끝
   - 관리자가 아닌 회원으로 로그인하면 "관리자만 쓸 수 있어요"가 나와야 정상
5. 관리자 웹 파일만 바뀐 경우(`admin.js` 등)는 `git pull`만 하면 바로 반영됩니다 (재시작 불필요, 캐시 안 함)

## 18-1. 실패한 영상의 원본 남기기(0.8.1) 업데이트 절차

DB·패키지 변경 없습니다. 분석이 실패(`failed`)한 영상의 원본은 이제 자동 삭제하지 않습니다 (다시 분석할 수 있게).

1. 코드 받기 → `sudo systemctl restart dororok`
2. (선택) 실패 영상 원본을 기한 두고 지우려면 `.env`에 `FAILED_SOURCE_KEEP_DAYS=7` 같이 넣고 다시 켭니다. 안 넣으면 무기한 보관
3. 실패 영상이 쌓이면 관리자 웹 "영상" 탭에서 상태를 failed로 골라 지웁니다 ("분석 대기열" 탭에서는 실패 목록만 보이고 삭제 버튼은 없음). 대시보드의 "원본이 남은 영상" 수로 확인할 수 있습니다

## 18-2. AI 통합본 위반 후보 7종 받기(0.9.0) 업데이트 절차

**`.env`·패키지 변경 없습니다.** DB는 방향지시등 관측 테이블 2개를 지우는 `migrations/005`만 있습니다(아래 3번, 자세한 건 15번). 새 `type`(최대 22자)·`reason`은
기존 `events` 컬럼 길이(`type` 32, `reason` 128) 안에 들어가고, GPU 큐 DB(`gpu_queue.db`)도 그대로입니다.
기존 적색신호(v4) 결과는 그대로 받으므로 GPU 워커를 먼저 바꿀 필요가 없습니다.

1. 코드 받기 (새 패키지 없음)
   ```
   cd ~/dororok && git pull
   ```
2. `sudo systemctl restart dororok`
3. RDS에 `migrations/005_drop_turn_signal_observations.sql` 실행 (15번 2단계 명령, 안 해도 서버는 동작)
4. 확인
   - `curl -s http://127.0.0.1:8000/openapi.json | grep -o '"version":"[^"]*"' | head -1` → `"version":"0.9.0"`
   - `journalctl -u dororok -n 50` 에 오류가 없는지
   - 브라우저 관리자 웹 `http://<EC2_IP>:8000/admin/` → 사건 탭 유형 목록에 "백색 실선 차로 변경" 등이 보이면 끝 (관리자 웹 파일은 git pull만으로 바뀜)
5. 새 후보가 실제로 들어오는 건 GPU 워커가 AI 통합본 결과를 보내도록 바뀐 뒤입니다 (docs/API.md "11")

---

## 19. `.env` 최종 점검 (0.9.0 기준, 0.9.0에서 새로 생긴 값 없음)

0.7.x에서 새로 생긴 값입니다. 없어도 서버는 켜지지만, 해당 기능이 꺼지거나 기본값으로 돕니다.

| 값 | 없으면 | 비고 |
|---|---|---|
| `ADMIN_EMAILS` | 관리자 없음 → 관리자 웹 못 씀 | 18번 |
| `KAKAO_APP_ID` | 카카오 액세스 토큰 로그인 `503` | 카카오 콘솔 > 앱 ID(숫자) |
| `KAKAO_REST_API_KEY` | 카카오 인가 코드 로그인(웹사이트·웹뷰) `503` | 카카오 콘솔 > 앱 키 > REST API 키 |
| `KAKAO_REDIRECT_URIS` | 기본값 사용 (`http://15.165.92.55:8000/oauth/kakao` 포함) | IP가 바뀌면 꼭 수정 |
| `WEB_DIST_DIR` | 기본값 `web` (= `backend/web`) | 기본 위치를 쓰면 안 넣어도 됨 |
| `SMTP_*` | 인증번호를 메일 대신 서버 로그에 찍음 | 메일 계정이 생기면 추가 |
| `FAILED_SOURCE_KEEP_DAYS` (0.8.1) | 기본 0: 분석 실패한 영상의 원본을 무기한 보관 | 디스크가 걱정되면 예: `7` (실패 7일 뒤 삭제) |

`.env`를 고친 뒤에는 `sudo systemctl restart dororok`.
