# EC2 배포 안내 (Ubuntu 24.04 + RDS MySQL, mock 분석)

이번 배포의 목표는 **업로드 → 클립 생성 → 앱(서영 님)에서 재생**이 인터넷을 거쳐 되는지 확인하는 것입니다.
AI 분석은 `ANALYZER=mock`(가짜 사건 1건)으로 두고, 진짜 분석(real)은 올리지 않습니다.

| 항목 | 값 |
|---|---|
| 서버 | EC2 Ubuntu 24.04, t2.small(메모리 2GB) 이하, 디스크 50GiB |
| DB | RDS MySQL (로컬에서 쓰던 MariaDB 도커는 안 씀) |
| 포트 | 8000 (보안그룹에서 열기) |
| 서버 실행 | uvicorn 1개 프로세스, systemd로 상시 실행 |

아래 명령에서 `<EC2_IP>`(EC2 퍼블릭 IP), `<RDS_엔드포인트>`, `<키파일.pem>`, `<DB비밀번호>`는 실제 값으로 바꿔 넣습니다.

---

## 0. 코드에서 바꿔야 할 것 → 없음

MariaDB에서 RDS MySQL로 바꿔도 코드는 그대로 씁니다. 확인한 내용은 아래와 같습니다.

- 연결 주소는 `.env`의 `DATABASE_URL` 한 줄만 바꾸면 됩니다 (`mysql+pymysql://...`). MariaDB 전용 설정은 코드에 없습니다.
- MySQL 8의 기본 로그인 방식(caching_sha2_password)은 `requirements.txt`의 `cryptography`로 처리됩니다.
- 테이블은 서버가 켜질 때 자동으로 만들어집니다. 사건 원본을 넣는 `JSON` 컬럼과 `DEFAULT (now())`는 MySQL 8.0.13 이상에서 됩니다. RDS MySQL 8.0/8.4면 문제없습니다.
- `pool_pre_ping=True`로 되어 있어, 오래 쉬어서 끊긴 DB 연결은 자동으로 다시 붙습니다.
- 주의: 분석 대기열이 서버 프로세스 안에 있으므로 **uvicorn은 반드시 1개 프로세스로** 띄웁니다 (`--workers` 옵션 쓰지 않기, `--reload`도 쓰지 않기).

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
**먼저 내 PC에서 최신 코드를 GitHub에 push해야 합니다.** 아직 커밋하지 않은 수정(예: processing 멈춤 수정)은 clone해도 따라오지 않습니다.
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
PC에서 `backend` 폴더를 압축해 올립니다. **`.venv`, `storage`, `worker`, `.env`, `__pycache__`는 빼고** 압축하세요. 용량이 크거나 비밀번호가 들어 있습니다.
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
mock 분석만 쓰므로 워커 패키지(torch 등, `worker/requirements.txt`)는 **설치하지 않습니다.** 디스크와 메모리를 크게 아낄 수 있습니다.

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

# 앱에 돌려줄 클립 주소 앞부분. EC2 퍼블릭 IP로 (끝에 / 없이)
PUBLIC_BASE_URL=http://<EC2_IP>:8000

# 영상·클립 저장 위치 (backend/storage). 디스크 50GiB를 아끼려고 업로드 상한을 낮춤
STORAGE_DIR=storage
CLIP_PADDING_SEC=30
MAX_UPLOAD_MB=1024
CHUNK_SIZE_MB=10
UPLOAD_EXPIRE_HOURS=24

FFMPEG_PATH=ffmpeg
FFPROBE_PATH=ffprobe

# 이번 배포는 진짜 분석 없이 가짜 사건 1건
ANALYZER=mock
AUTO_ANALYZE=true
```
`.env`에는 DB 비밀번호가 들어가므로 git에 올리거나 단톡방에 붙여 넣지 마세요.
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
- `[startup] 분석기: mock`가 보이면 정상입니다.

다른 SSH 창에서 확인합니다.
```bash
curl http://localhost:8000/health
# {"status":"ok","db":"ok","env":"prod","analyzer":"mock"}
```
확인이 끝나면 `Ctrl+C`로 끕니다.

### EC2 보안그룹에서 8000 포트 열기
AWS 콘솔 → EC2 → 인스턴스 → 보안 → 보안그룹 → 인바운드 규칙 편집에서 아래 규칙을 추가합니다.

| 유형 | 포트 | 소스 |
|---|---|---|
| 사용자 지정 TCP | 8000 | 테스트하는 사람들의 IP (`내 IP`) 또는 `0.0.0.0/0` |

> ⚠️ 지금 서버에는 **로그인이 없습니다.** `0.0.0.0/0`으로 열면 주소를 아는 누구나 영상을 올리고 지울 수 있습니다. 테스트할 때만 열고, 가능하면 팀원 IP로 좁히세요. 학교 와이파이나 휴대폰 데이터처럼 IP가 자주 바뀌면 테스트하는 동안만 `0.0.0.0/0`으로 여세요.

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
- `PYTHONUNBUFFERED=1`을 넣어야 `[analysis]`, `[clips]` 로그가 바로바로 보입니다.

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
- `http://<EC2_IP>:8000/health`에서 `"db":"ok"`, `"analyzer":"mock"`가 나오는지 확인
- `http://<EC2_IP>:8000/docs`에서 API 문서가 열리는지 확인

### 8-2. 업로드 → done → 클립 재생 (내 PC PowerShell, 짧은 mp4 하나 준비)
```powershell
# 1) 업로드 → 응답의 id 복사
curl.exe -F "file=@C:\경로\test.mp4" http://<EC2_IP>:8000/api/v1/videos

# 2) 상태 조회: queued → processing → done (mock이면 클립 포함 수십 초 이내)
curl.exe http://<EC2_IP>:8000/api/v1/videos/<id>

# 3) 사건 목록 → clip_status가 done이고 clip_url이 http://<EC2_IP>:8000/... 인지 확인
curl.exe http://<EC2_IP>:8000/api/v1/videos/<id>/events
```
4) `clip_url`을 브라우저에 붙여 넣어 재생되는지 확인합니다. 그다음 서영 님 앱에 서버 주소를 `http://<EC2_IP>:8000`으로 넣고 같은 흐름을 확인합니다.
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
| `storage/results/<job_id>/` | 분석 결과 (mock은 아주 작음) | 영상 삭제 API를 부를 때 |
| `/tmp` | 한 번에 올리기(`POST /videos`)할 때 받는 임시 파일 | 요청이 끝나면 |

- 조각 업로드를 완료하는 순간에는 조각과 합친 파일이 잠깐 같이 있어서 **파일 크기의 2배**가 필요합니다. 그래서 `MAX_UPLOAD_MB=1024`(1GB)로 낮춰 두었습니다.
- 남은 용량 확인:
  ```bash
  df -h /
  du -sh ~/dororok/backend/storage/*
  ```
- 테스트 영상 지우기 (원본, 클립, 결과가 같이 지워짐):
  ```bash
  curl -X DELETE http://localhost:8000/api/v1/videos/<id>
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
| 상태가 `processing`에서 오래 안 바뀜 | `journalctl -u dororok -n 100`에서 `[analysis]`, `[clips]` 줄 확인. 클립만 다시 만들기: `POST /api/v1/videos/{id}/clips` |
| 앱에서 클립이 안 열림 | `clip_url`의 IP, Android cleartext 허용 |
| 서버가 갑자기 꺼짐 | `free -h`로 메모리 확인, 스왑 설정(1번) |

EC2를 중지했다가 다시 켜면 **퍼블릭 IP가 바뀝니다** (탄력적 IP를 붙인 경우는 제외). 그러면 `.env`의 `PUBLIC_BASE_URL`과 앱의 서버 주소를 새 IP로 바꾸고 `sudo systemctl restart dororok` 합니다.
