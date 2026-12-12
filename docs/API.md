# 백엔드 API 안내 (앱 연동용) · 0.9.3

서버를 띄운 뒤 **http://<서버주소>:8000/docs** 에서 모든 API를 직접 눌러볼 수 있습니다.
모든 주소 앞에 `/api/v1`이 붙습니다.

> ## 🗂️ 0.9.3: 관리자 API에 회원별 업로드 목록 `GET /admin/users/{id}/uploads` 추가 → 아래 "7" (앱·AI가 쓰는 API는 바뀐 점 없음)

> ## 🚗 0.9.2: 사건 응답에 **번호판 `plate_text`**·**촬영 위치 `location`** 추가 → 아래 "4-2"
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | 사건 목록·상세(`GET /videos/{id}/events`, `GET /events`, `GET /events/{id}`)에 `plate_text`, `plate_status`, `location` 추가 (GPU 워커 v3.4 이상 결과만 값이 있음) | 신고 초안의 **차량 번호**·**위반 장소** 칸을 이 값으로 미리 채우기 |
> | `plate_text`는 AI가 번호판을 **확정했을 때만** 문자열, 아니면 `null` | `null`이면 빈 칸으로 두고 사용자가 입력 |
> | `location.address`는 도로명 주소, 없으면 지번 주소. 좌표는 `latitude`/`longitude` | 주소가 `null`이면 빈 칸. **촬영 차량 위치**(`verified: false`)라 사용자가 확인·수정하게 하기 |
> | 예전 결과나 위치 정보가 없는 사건은 `plate_text`·`plate_status`·`location`이 모두 `null` | `null` 처리 (기존 필드는 그대로) |

> ## 📊 0.9.1: 영상 응답에 분석 진행률 `progress` 추가 → 아래 "2-1"
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | `GET /videos/{id}`, `GET /videos`(목록) 등 영상 응답에 **`progress`** 객체 추가. 분석 중이 아니거나 워커가 아직 안 보냈으면 `null` | 분석 중에는 2~3초마다 `GET /videos/{id}` 조회 → `progress_percent` 게이지 + `stage_label` 표시. `null`이면 지금처럼 스피너 |
> | 단계: 워커 단계(최대 95%) → 서버 클립 생성 `server_clips` 98% → `done` 100% | **완료 표시는 `status`가 `done`일 때만**. `failed`면 `progress`는 `null`, `error`로 실패 표시 |
> | `inference`(객체 인식) 단계에서만 `processed_frames`/`total_frames`, `processing_fps`, `eta_seconds`가 채워짐 | 이 단계에서만 프레임·FPS·남은 시간 표시. `eta_seconds`는 **객체 인식 단계의 남은 시간**(전체 아님) |
> | GPU 워커 전용 `POST /gpu/jobs/{job_id}/progress` 추가 → 아래 "12" (워커 담당용) | - |

> ## 🚧 0.9.0: AI 통합본의 새 위반 **후보** 7종이 사건 목록에 나옵니다 → 아래 "4-1" 표
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | 사건 `type`에 새 값: `NO_TURN_SIGNAL`, `SOLID_LINE_LANE_CHANGE`, `YELLOW_LINE_CROSSING`, `SAFETY_ZONE`, `BUS_LANE`, `BLUE_LINE_CROSSING`, `TAIL_LIGHT_OFF` (신호위반 `RED_LIGHT`는 그대로) | `type_label`을 그대로 표시. `type`으로 분기했다면 "4-1" 표의 값 추가. 모르는 `type`이 와도 화면이 깨지지 않게 |
> | 판정 `status`는 기존 두 값 그대로. **새 후보는 전부 `SUSPECTED`(위반 의심)** | `status_label` 그대로 표시. **자동 신고·"위반 확정" 표시 금지** (사용자가 영상을 보고 판단) |
> | `reason`/`reason_label`에 새 사유 코드 (표 참고) | `reason_label` 그대로 표시 |
> | 새 후보는 `frame_range`·`lane`·`signal_state`가 `null`. 클립·`occurred_at` 등은 기존과 같음 | `null` 처리 |
> | `GET /events?type=...` 필터에 새 값 사용 가능 | 보관함 유형 필터 (선택) |
> | **방향지시등 관측 API 3개 삭제** (`GET /videos/{id}/turn-signals`, `POST /gpu/jobs/{job_id}/turn-signals`, `.../failure`) → 이제 `404`. 방향지시등 미점등은 사건 목록에 `NO_TURN_SIGNAL` 후보로 나옴 | 없음 (앱에서 부른 적 없음) |
> | GPU 워커 결과 형식(`POST /gpu/jobs/{job_id}/result`)에 후보 형식 추가 → 아래 "11" (워커 담당용) | - |

> ## 🗂️ 0.8.1: 분석이 실패한(`failed`) 영상의 원본은 자동 삭제하지 않습니다
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | `failed` 영상은 원본이 남아 있어 `POST /videos/{id}/analyze`로 다시 분석할 수 있음 (`source_deleted: false`) | 없음. 필요 없으면 `DELETE /videos/{id}`로 지우기 |

> ## 🛠️ 0.8.0: 관리자 웹(`http://<서버>:8000/admin/`) + 관리자 API 2개 추가 → 아래 "7"
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | 같은 서버의 **`/admin/`** 에서 관리자 웹이 열림 (대시보드·회원·영상·사건·분석 대기열). 사용자 웹(`/`)보다 먼저 잡힘 | 없음 (앱·사용자 웹은 바뀐 것 없음) |
> | **`GET /admin/queue`** 분석 대기열(대기·분석 중·실패) + GPU 워커 최근 접속 | - |
> | **`POST /admin/queue/cancel-queued`** 분석 대기 영상 일괄 취소 | - |

> ## ⏹️ 0.7.3: 영상보관함에서 분석 대기 중(`queued`) 영상 취소 → 아래 "6"
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | **`DELETE /videos/{id}`** 가 `queued`(분석 대기) 영상도 받음 → 분석 대기열에서 빼고 원본까지 지움, `204` | 대기 중 영상에 "취소" 버튼을 달고 이 주소를 부름. 새 주소 없음 |
> | `processing`(분석 중)이거나 취소 직전에 분석이 시작됐으면 `409` `"분석 중이라 지금은 지울 수 없어요. 분석이 끝난 뒤 삭제할 수 있어요."` | `409`면 `detail` 문구를 그대로 보여 주고 목록 새로고침 |
> | 취소하면 업로드 한도(60개) 계산에서 바로 빠짐 | - |

> ## 🌐 0.7.2: 사용자 웹사이트를 API 서버와 같은 주소(`http://15.165.92.55:8000/`)에서 내보냅니다 → 아래 "10"
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | 서버가 `WEB_DIST_DIR`(기본 `backend/web`) 안의 프론트 빌드 파일을 `/`에서 내보냄. API가 아닌 GET 주소는 `index.html` (새로고침해도 화면 유지) | 웹사이트는 API 주소를 **같은 서버 상대 경로**(`/api/v1/...`)로 불러도 됨. CORS 필요 없음 |
> | 카카오 redirect_uri 허용 목록에 `http://15.165.92.55:8000/oauth/kakao` 추가 | 카카오 콘솔에도 같은 주소 등록 (JavaScript SDK 도메인 `http://15.165.92.55:8000` 포함) |
> | CORS 기본값에 `https://localhost`(Android 앱 화면 주소) 포함 확인 | - |

> ## 🚦 0.7.1: 방향지시등 관측 결과 조회 추가 → ❌ 0.9.0에서 삭제 (아래 "8")

> ## 🗂️ 0.7.0: 회의 결정사항 반영 (탈퇴·카카오 로그인·영상보관함·자동 삭제·60개 제한·관리자)
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | **회원 탈퇴** `DELETE /auth/me` (본문 `{"password": "..."}`, 카카오 회원은 본문 없이) → `204`. 영상·클립 전부 삭제. 분석 중인 영상이 있으면 `409` | 탈퇴 버튼 → 성공하면 토큰 지우고 로그인 화면 |
> | **비밀번호 변경** `PATCH /auth/me/password` `{current_password, new_password}` → `200`. 지금 비밀번호 틀리면 `401`, 카카오 회원은 `400` | 내 정보 화면의 비밀번호 변경 (카카오 회원에게는 숨기기) |
> | **카카오 로그인** `POST /auth/kakao` `{code, redirect_uri}`(카카오 JS SDK 인가 코드) 또는 `{access_token}` → `/auth/login`과 같은 응답 + `is_new_user` | 웹뷰 앱은 인가 코드와 그때 쓴 redirect_uri를 그대로 보내기 |
> | 회원 정보에 `role`(user/admin), `login_type`(email/kakao) 추가. 카카오 회원은 `email`이 `null`일 수 있음 | email `null` 처리 |
> | **영상보관함** `GET /events` = 내 사건·클립 전체 (최신순, `total`·`items`) | 보관함을 이 목록으로. 기기에 영상 id 기억하던 코드는 이제 필요 없음 |
> | **클립 3일 보관**: 사건마다 `clip_expires_at`. 지나면 클립과 사건이 서버에서 사라짐 | "OO일 뒤 삭제" 표시, 다운로드 안내 |
> | **다운로드** `download_url` (= `clip_url` + `&download=1`, 저장 창이 뜸) | 다운로드 버튼에 사용 |
> | **클립 삭제** `DELETE /events/{id}` → `204`. 만드는 중이면 `409` | 삭제 버튼 |
> | **원본 자동 삭제**: 그 회원이 올린 영상이 전부 분석·클립까지 끝나 결과가 준비되고 10분 뒤, 그 회원의 원본을 지움 (클립은 남음). 영상 응답에 `source_deleted: true`. 그 뒤 다시 분석·클립 다시 만들기는 `409` | 표시만 (선택) |
> | **업로드 60개 제한**: 올리는 중 + 분석 대기·분석 중인 영상이 60개면 새 업로드(`POST /uploads`, `POST /videos`)가 `429` | `detail` 표시, 앞 영상 분석이 끝나면 다시 |
> | 관리자 API `/admin/*` (관리자 웹 전용, 아래 "7") | - |

> ## 🎬 0.6.0: 사건 클립이 앞뒤 1분 영상까지 이어서 잘립니다 (전방 카메라만)
>
> | 바뀐 점 | 앱에서 할 일 |
> |---|---|
> | **후방 영상(`..._R.mp4`)은 업로드 시작 때 `400`** (`"후방 영상(_R)은 올릴 수 없어요. 전방 영상(_F)만 올려 주세요."`). 조각 업로드는 ① 시작에서, 한 번에 올리기는 바로 거절 | 파일 고를 때 `_F`만 고르게 하거나, `detail`을 그대로 표시 |
> | 업로드할 때 **블랙박스 파일명을 그대로** 보내 주세요 (`OWD_20261125_124116_F.mp4`). 서버가 파일명에서 촬영 시각(`recorded_at`)을 읽어 앞뒤 영상을 찾습니다. 이름을 바꿔 보내면 그 영상만 단독으로 처리 | 파일명 바꾸지 않기 |
> | 클립 = **사건 앞 30초 + 뒤 30초 (약 60초)**. 영상 경계를 넘으면 같은 회원의 앞·뒤 1분 영상을 이어 붙여 자릅니다. 앞뒤 영상이 없으면 있는 만큼만(더 짧음) | 클립 길이를 고정값으로 가정하지 않기 (`clip_duration_sec`) |
> | **"위반 장면 이동"은 `clip_offset_sec`** (클립 안에서 사건 위치, 보통 30초). 예전 `event_offset_in_clip_sec`도 같은 값으로 남김 | `video.currentTime = clip_offset_sec` |
> | 새 `clip_status`: **`waiting`** = 클립에 필요한 앞·뒤 영상이 아직 안 올라와서 기다리는 중. 그동안 영상 `status`는 `processing`에 머물고 `clips_waiting`에 개수가 나옵니다. 올라오면 자르고, 최대 `CLIP_WAIT_SEC`(기본 3분, 그 영상을 조각 업로드 중이면 더) 지나면 있는 만큼만 자름 | 지금처럼 `done`까지 조회하면 됨. 화면에 "앞뒤 영상 기다리는 중" 표시는 선택 |
> | `clip_start_sec`/`clip_end_sec`는 이 영상 시작=0초 기준이라 **음수(앞 영상)나 영상 길이보다 큰 값(뒤 영상)** 이 나올 수 있음 | 이 값으로 계산했다면 확인 |
> | 새 필드: 영상 `recorded_at`, `clips_waiting` / 사건 `recorded_at`, `occurred_at`(사건 시각 = 촬영 시각 + `start_sec`, 신고 일시에 쓰기 좋음), `clip_duration_sec`, `clip_offset_sec`, `clip_sources` | 선택 |
> | 클립 재료로 쓰는 중인 앞뒤 영상은 그 클립이 다 만들어질 때까지 `DELETE` → `409` | `detail` 표시 |

> ## 🔐 0.5.0: 로그인이 필수가 됐습니다 → 아래 "0. 로그인" 먼저 읽기
> `/videos`, `/uploads`, `/events`는 `Authorization: Bearer <토큰>`이 없으면 `401`. 상세·앱에서 바꿀 것은 "0. 로그인" 참고.

> ## ⚠️ 0.2.0 → 0.4.0 앱 영향 요약
>
> | 번호 | 바뀐 점 | 앱에서 할 일 |
> |---|---|---|
> | 흐름 | **업로드하면 서버가 알아서 AI 분석을 시작합니다.** 사건 등록(3번)은 앱이 부를 필요 없음 | 업로드 → 상태 조회 → 사건 목록만 |
> | 1·2 | **영상 `id`가 32자 → 36자 UUID(하이픈 포함)** 예: `3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b` | id를 문자열 그대로 저장·사용하면 문제 없음. 길이 검사를 했다면 고치기 |
> | 1·2 | **`status`에 `queued` 추가**, `processing`은 이제 "AI 분석 + 클립 생성 중" | `queued`/`processing`이면 계속 조회, `done`/`failed`면 멈춤 |
> | 1·2 | `error`가 사람이 읽는 문장 대신 **사유 코드** (예: `invalid_upload`) | 실패 화면에 코드 표시 또는 문구 매핑 |
> | 1·2 | 새 필드 `analyzer`, `analysis_ms`, `analyzed_at` | 선택 사항 |
> | 4 | **사건 필드가 AI 워커 JSON 형식으로 바뀜** (`type`, `status`, `start_sec`, `end_sec`, `track_id`, `reason` …). 화면용 한국어 `type_label`, `status_label`, `reason_label` 추가 | 새 필드로 옮기기 권장 |
> | 4 | 예전 필드 `violation_type`, `event_sec`, `vehicle_id`, `rationale`는 **호환용으로 그대로 남김** | 당장은 안 고쳐도 동작함 |
> | 4 | `GET /events/{id}`(상세)에 원본 JSON 전체 `raw`, 한국어 설명 `review_notes` 추가 | 상세 화면에 쓰고 싶으면 사용 |
> | 5 | 변경 없음 | - |
> | 🆕 0.4.0 | **조각(청크) 업로드 API 추가** (`/uploads`, 아래 "1-B"). 큰 영상은 이쪽 권장. 기존 1번은 그대로 | 선택. 끊김에 강하게 하려면 1-B로 |
> | 1 | 최대 크기 2GB → **서버 설정값(기본 200MB)** | 413/400 오류 처리 |
> | 🆕 | `POST /videos/{id}/clips` 클립만 다시 만들기 (AI 재분석 없음) | 선택 (관리·테스트용) |
> | 4 | mock 사건에는 `review_notes`가 없음(`null`)과 `raw.mock=true` | `review_notes`가 `null`일 때 화면 처리 |

## 흐름

0. 회원가입 → 로그인 → `access_token` (이후 모든 요청에 Bearer)
1. 영상 업로드 → `id` 받기. 응답의 `status`는 `queued`(분석 대기)
   - **전방 영상만**, 블랙박스 파일명 그대로 (`OWD_날짜_시각_F.mp4`). 이어진 1분 영상 여러 개는 **시간 순서대로** 올리면 클립이 가장 빨리 나옵니다
   - **앱은 조각 업로드(1-B번)만 사용합니다.** 끊겨도 이어 올릴 수 있음
   - `POST /videos` 한 번에 올리기(1번)는 테스트·관리용 (Swagger `/docs`, 스크립트에서 빠르게 확인할 때)
2. `GET /videos/{id}` 를 2~3초마다 조회 → `status`가 `done` 또는 `failed`가 될 때까지 (분석 중에는 `progress`로 진행률 표시, 아래 "2-1")
3. `GET /videos/{id}/events` 사건 목록 → 각 사건의 `clip_url`을 플레이어에 넣어 재생

`{id}` 자리에는 서버 UUID 또는 업로드할 때 넣은 팀 공통 영상 ID(`sample01` 등) 둘 다 쓸 수 있습니다.

지금 서버가 어떤 분석기로 도는지는 `GET /health`의 `analyzer`로 확인합니다.
- `mock`: 진짜 분석 없이 **가짜 사건 1건**(sample01을 본뜬 것)이 몇 초 만에 생깁니다. 앱 화면 개발용.
  사건 시각은 16.57초(영상이 그보다 짧으면 영상 가운데)이고, `review_notes`는 `null`, 상세의 `raw`에 `"mock": true`가 붙습니다.
- `real`: GPU 워커가 실제로 분석합니다. 1분 영상에 2~3분 정도 걸리고, 사건이 0건일 수도 있습니다.

## 0. 로그인 (인증) 🆕 0.5.0

**`/auth/*`를 뺀 모든 API(`/videos`, `/uploads`, `/events`)는 로그인해야 쓸 수 있습니다.** 로그인 응답의 `access_token`을 모든 요청에 붙입니다.
```
Authorization: Bearer <access_token>
```
- 토큰은 7일 유효(`expires_in`=604800초). refresh 토큰은 없으므로 **401을 받으면 저장한 토큰을 지우고 로그인 화면으로** 보냅니다.
- 내 영상·업로드·사건만 보입니다. **남의 영상 ID·사건 ID는 404**입니다 (있는지조차 알 수 없음). `external_id`도 회원마다 따로라서 다른 사람과 같은 이름을 써도 됩니다.
- 모든 `detail`은 화면에 그대로 보여 줄 수 있는 **한국어 문장**입니다. (`/auth/*`의 입력 형식 오류 422도 문자열 한 문장입니다. 그 밖의 API의 422는 예전처럼 목록입니다.)
- GPU 워커용 `/gpu/*`는 로그인과 무관하게 `DOROROK_WORKER_TOKEN`으로만 인증합니다. 앱은 쓰지 않습니다.

| 주소 | 설명 |
|---|---|
| `POST /auth/signup` | `{name, email, password}` → `201` `{user_id, name, email, created_at}`. 비밀번호 8자 이상. 이미 가입된 이메일 `409`. 이메일은 소문자로 저장(대소문자 무시) |
| `POST /auth/login` | `{email, password}` → `{access_token, token_type:"bearer", expires_in, user:{user_id,name,email,created_at}}`. 틀리면 `401` `{"detail":"이메일 또는 비밀번호가 맞지 않아요."}` (이메일이 없는지 비밀번호가 틀렸는지 구분하지 않음) |
| `GET /auth/me` | Bearer → 내 정보 `{user_id,name,email,role,login_type,created_at}` |
| `DELETE /auth/me` 🆕 | **회원 탈퇴.** 본문 `{password}` (이메일 가입 회원은 필수, 틀리면 `401` / 카카오로만 가입한 회원은 본문 없이). 영상·클립·분석 결과·업로드 중인 조각까지 전부 지움 → `204`. 분석 중인 영상이 있으면 `409` |
| `POST /auth/kakao` 🆕 | **카카오 로그인.** 둘 중 하나로 보냄 ① **인가 코드** `{code, redirect_uri}` (웹뷰 앱, 카카오 JS SDK): 서버가 REST API 키로 `kauth.kakao.com/oauth/token`에서 토큰으로 바꿈. `redirect_uri`는 코드를 받을 때 쓴 주소 그대로, 서버 허용 목록(`KAKAO_REDIRECT_URIS`, 기본 `http://localhost:5173/oauth/kakao`, `https://localhost/oauth/kakao`)에 있어야 함. 코드는 1회용 ② **액세스 토큰** `{access_token}`: 서버가 우리 앱(`KAKAO_APP_ID`)에서 발급된 토큰인지 확인. → `/auth/login`과 같은 응답 + `is_new_user`(방금 가입했으면 true). 처음이면 자동 가입. 카카오가 확인한 이메일이 이미 이메일로 가입돼 있으면 그 계정에 연결. 오류: 둘 다 없거나 둘 다 있음·`redirect_uri` 빠짐 `422`, 등록 안 된 `redirect_uri` `400`, 코드 만료·재사용·토큰 오류 `401`(카카오 로그인부터 다시), 카카오 서버 오류 `502`, 서버 설정(`KAKAO_REST_API_KEY`/`KAKAO_APP_ID`) 없음 `503` |
| `PATCH /auth/me/password` 🆕 | **비밀번호 변경** (로그인한 상태). Bearer + `{current_password, new_password}` → `{message}`. 새 비밀번호 8자 이상. 지금 비밀번호가 틀리면 `401`, 새 비밀번호가 지금과 같으면 `400`, 카카오로만 가입한 회원(`login_type: "kakao"`)은 `400`. 쓰던 로그인 토큰은 그대로 유효 |
| `POST /auth/password-reset/request` | `{email}` → `{expires_in: 300}`. **가입 여부와 상관없이 항상 같은 응답.** 가입된 이메일이면 6자리 인증번호를 만든다 (30초 안 재요청은 무시). 인증번호는 **메일로** 보낸다 (제목 `[도로록] 비밀번호 재설정 인증번호`, 유효 5분). 서버에 메일 설정(`SMTP_HOST`)이 없는 개발 환경에서는 서버 로그에 `[mail] ... 인증번호 이메일 → 123456`으로 찍힌다 |
| `POST /auth/password-reset/verify` | `{email, code}` → `{verified:true}`. 틀림·만료·없는 이메일은 모두 `400` 같은 문구. 5번 틀리면 그 번호는 잠김(다시 요청). 번호는 소모되지 않음 |
| `POST /auth/password-reset/confirm` | `{email, code, new_password}` → `{message}`. 번호는 1회용. 성공하면 새 비밀번호로 로그인 |

### 클립 주소는 서명이 들어 있습니다
`<video src>`나 다운로드 링크는 `Authorization` 머리글을 보낼 수 없어서, 사건의 `clip_url`에는 **1시간짜리 서명**이 붙어 나옵니다.
```
http://<서버>/api/v1/events/12/clip?sig=1795951614.0b4f3d...
```
- `clip_url`을 **그대로** `<video src>`·다운로드에 쓰면 됩니다. 로그인 머리글이 필요 없습니다.
- 1시간이 지나면 `401`(`"클립 주소가 만료됐거나..."`) → 사건 목록을 다시 불러와 새 `clip_url`을 받습니다. **`clip_url`을 저장해 두지 말고** 화면을 열 때마다 사건 목록에서 받으세요.
- 코드에서는 주인의 Bearer 토큰으로도 `/events/{id}/clip`을 열 수 있습니다 (남의 사건이면 404).
- `POST /videos/{id}/events`(사건 직접 등록, 테스트용)는 `APP_ENV`가 `local`/`dev`일 때만 열립니다. 운영(`prod`)에서는 `403`.

### 앱에서 바꿀 것
- 모든 요청(clip_url 제외)에 Bearer 머리글 + **401이면 자동 로그아웃**
- 영상 목록은 `GET /videos` 사용 (내 영상만 내려옴)
- 업로드 최대 크기를 4GB → **200MB**로 (`MAX_UPLOAD_MB`, 초과 시 413)
- 오류 문구는 서버의 `detail`을 그대로 보여 주므로, 앱에서 코드별로 따로 만든 메시지는 정리

---

## 1. 영상 업로드 (테스트용)

> ⚠️ **테스트·관리용입니다. 앱에서는 쓰지 말고 [1-B. 조각(청크) 업로드](#1-b-조각청크-업로드--mp4만)만 사용하세요.**
> 한 번에 올리기는 연결이 끊기면 처음부터 다시 올려야 하고, 모바일 데이터에서 큰 파일이 실패하기 쉽습니다.
> 응답 형식(영상 정보)은 1-B의 ③ 완료 응답과 같아서, 아래 필드 설명은 두 방식에 모두 해당합니다.

`POST /api/v1/videos` (multipart/form-data)

| 필드 | 필수 | 설명 |
|---|---|---|
| `file` | O | 파일명은 블랙박스 이름 그대로 (`OWD_20261125_124116_F.mp4`). **`_R`(후방)로 끝나면 `400`**. mp4 / avi / mov / mkv. **AI 분석(real)은 mp4만**. 최대 크기는 서버 설정 `MAX_UPLOAD_MB`(기본 200MB, 블랙박스 1분 클립 약 75MB 기준). 요청의 Content-Length가 이보다 크면 본문을 받기 전에 `413` |
| `external_id` | | 팀 공통 영상 ID (예: `sample01`) |

응답 `201`
```json
{
  "id": "3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b",
  "external_id": "sample01",
  "original_filename": "OWD_20261125_124116_F.mp4",
  "recorded_at": "2026-11-25T12:41:16",
  "size_bytes": 75221223,
  "duration_sec": 60.0,
  "status": "queued",
  "error": null,
  "analyzer": null,
  "analysis_ms": null,
  "analyzed_at": null,
  "event_count": 0,
  "clips_done": 0,
  "clips_waiting": 0,
  "created_at": "2026-11-28T17:40:14",
  "updated_at": "2026-11-28T17:40:14"
}
```
- `recorded_at`: 파일명 `..._YYYYMMDD_HHMMSS_F.<확장자>`에서 읽은 촬영 시작 시각(블랙박스 시계). 형식이 다르면 `null`이고, 그 영상은 앞뒤 영상 없이 단독으로 클립을 만듭니다.
- `clips_waiting`: 앞·뒤 영상을 기다리는 클립 수 (2번 참고).

오류 `400`: 후방 영상(`_R`), 지원하지 않는 형식, 읽을 수 없는 영상, 이미 있는 `external_id`, 크기 초과. 본문은 `{"detail": "사유"}`.

> **모든 API 공통 오류 형식**
> - `400`/`404`/`409`/`413`: `{"detail": "한국어 사유 문장"}` — `detail`이 **문자열**
> - `422`(필수 값이 빠지거나 형식이 틀림, 예: `file` 없이 업로드): `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` — `detail`이 **목록**
>
> **시간 필드**(`created_at`, `updated_at`, `analyzed_at`, `expires_at`)는 시간대 표시가 없는 ISO 문자열입니다. `analyzed_at`처럼 소수점 초가 붙을 수 있습니다(`2026-11-28T21:10:27.187580`). EC2+RDS에서는 모두 **UTC**입니다. 로컬 PC(도커 MariaDB)에서는 `created_at`/`updated_at`(DB 시계)과 `analyzed_at`/`expires_at`(서버 PC 시계)이 9시간 다를 수 있습니다.

## 1-B. 조각(청크) 업로드 🆕 (mp4만)

큰 영상을 **10MB씩** 잘라 올립니다. 최대 크기는 1번과 같은 서버 설정을 따릅니다. 중간에 끊겨도 빠진 조각만 다시 보내면 됩니다.

> **조각 크기는 앱에 숫자로 박아 두지 말고, ① 응답의 `chunk_size`(바이트) 값을 그대로 쓰세요.** 지금 기본값은 10MB(10,485,760바이트)지만 서버 설정(`CHUNK_SIZE_MB`)으로 바뀔 수 있고, 한 업로드 안에서는 시작할 때 받은 값이 끝까지 유지됩니다. 조각 수도 직접 계산하지 말고 `total_chunks`를 쓰면 됩니다.
완료하면 1번과 똑같이 영상이 만들어지고 분석이 시작됩니다(`queued`). 그 뒤는 2번부터 같습니다.

### 순서

```
① POST /uploads                       → upload_id, chunk_size, total_chunks
② PUT  /uploads/{upload_id}/chunks/0  ┐
   PUT  /uploads/{upload_id}/chunks/1  │ 조각마다 한 번씩 (순서 상관없음, 한 번에 1~3개씩 보내기 권장)
   ...                                 │
   PUT  /uploads/{upload_id}/chunks/N-1┘
③ POST /uploads/{upload_id}/complete  → 영상 정보 (1번 응답과 같음, status=queued)
④ GET  /uploads/{upload_id}           → 받은 조각 수, 빠진 조각(missing) — 이어 올릴 때
```

### ① 시작

`POST /api/v1/uploads` (JSON)
```json
{ "filename": "OWD_20261125_124116_F.mp4", "total_size": 75221223, "external_id": "drive_001" }
```
- `filename`: **블랙박스 파일명 그대로** (촬영 시각을 여기서 읽음). `_R`(후방)로 끝나면 조각을 받기 전에 `400`
- `total_size`: 파일 전체 바이트 수. `external_id`는 없어도 됨

응답 `201`
```json
{
  "upload_id": "3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b",
  "status": "uploading",
  "error": null,
  "filename": "OWD_20261125_124116_F.mp4",
  "external_id": "drive_001",
  "total_size": 312456789,
  "chunk_size": 10485760,
  "total_chunks": 30,
  "received_count": 0,
  "received_bytes": 0,
  "missing": [0, 1, 2, "...", 29],
  "video_id": null,
  "expires_at": "2026-11-29T18:00:00",
  "created_at": "2026-11-28T18:00:00"
}
```
오류 `400`: 후방 영상(`_R`), mp4가 아님, 크기가 0이거나 서버 최대 크기 초과, 이미 있는(또는 업로드 중인) `external_id`.

### ② 조각 올리기

`PUT /api/v1/uploads/{upload_id}/chunks/{index}`
- 헤더 `Content-Type: application/octet-stream`, 본문은 **조각 바이트 그대로** (multipart 아님)
- `index`는 0부터. index번 조각 = 파일의 `index × chunk_size` 바이트부터 `chunk_size` 바이트 (`chunk_size`는 ① 응답 값)
- 마지막 조각만 더 짧음 (= `total_size - chunk_size × (total_chunks-1)`). 나머지는 **정확히 `chunk_size`** 여야 함
- **같은 index를 다시 보내도 됩니다** (덮어씀). 실패·타임아웃이면 그 조각만 다시 보내세요

응답 `200`
```json
{ "index": 0, "size": 10485760, "received_count": 1, "total_chunks": 30 }
```
오류: `400` 크기가 틀림 / index 범위 밖 / 0번 조각이 mp4가 아님, `413` 조각이 chunk_size보다 큼, `404` 업로드 없음(만료), `409` 이미 완료된 업로드.

Android(OkHttp) 예시
```kotlin
val chunkSize = start.chunkSize             // ① 응답의 chunk_size (10MB를 직접 쓰지 말 것)
val bytes = ByteArray(chunkSize)            // RandomAccessFile 등으로 index*chunkSize 위치부터 읽기
val body = bytes.copyOf(readLen).toRequestBody("application/octet-stream".toMediaType())
val req = Request.Builder().url("$base/api/v1/uploads/$uploadId/chunks/$index").put(body).build()
```

### ③ 완료

`POST /api/v1/uploads/{upload_id}/complete` (본문 없음)

응답 `200`: **1번 업로드 응답과 같은 영상 정보**. `id`는 `upload_id`와 같고 `status`는 보통 `queued`. 이제 2번(상태 조회)으로 넘어가면 됩니다.
- 빠진 조각이 있으면 `400` (`"빠진 조각이 있음: 12, 13"`) → ④로 확인 후 그 조각만 올리고 다시 완료
- 합친 파일이 영상이 아니면 `400`이고 업로드는 `failed`가 됩니다 (처음부터 다시)
- **완료 요청을 다시 보내도 안전합니다.** 이미 완료됐다면 같은 영상을 **그때의 상태로** 다시 돌려줍니다(`processing`, `done` 등). 응답을 못 받았을 때 재시도 OK
- `409`: 다른 완료 요청을 처리하는 중이거나, 이미 `failed`가 된 업로드 (①부터 다시)
- `400`: 그 사이 같은 `external_id`의 영상이 먼저 등록된 경우

### ④ 상태 조회 (이어 올리기)

`GET /api/v1/uploads/{upload_id}` → ①과 같은 형식. `missing`에 있는 조각만 다시 올리면 됩니다.
`status`: `uploading`(조각 받는 중) / `completing`(합치는 중) / `completed`(완료, `video_id` 있음) / `failed`(`error`에 사유)

### 재시도·만료 규칙

- 조각 하나가 실패하면 **같은 index로 다시 PUT** (2~3번, 간격을 1초 → 2초 → 4초로 늘려 가며)
- 앱이 꺼졌다 켜졌으면 저장해 둔 `upload_id`로 ④ 조회 → `missing`만 올림 → ③
- **마지막 조각을 받은 뒤 24시간** 안에 완료하지 않으면 서버가 지웁니다 (`expires_at`). 그 뒤에는 `404`이니 ①부터 다시
- 취소: `DELETE /api/v1/uploads/{upload_id}` → `204`

## 2. 영상 상태 조회

`GET /api/v1/videos/{id}` → **1번 업로드 응답과 같은 형식** (영상 정보).

| status | 의미 | 앱 동작 |
|---|---|---|
| `uploaded` | 저장만 됨, 분석 요청 전 (서버 설정 `AUTO_ANALYZE=false`일 때만) | - |
| `queued` 🆕 | 분석 대기 중 (앞 영상 분석이 끝나길 기다림) | 계속 조회 |
| `processing` | AI 분석 + 클립 생성 중. **앞·뒤 영상을 기다리는 클립이 있으면(`clips_waiting` > 0) 그동안에도 processing** | 계속 조회. `progress`로 진행률 표시 (아래 "2-1"). 클립 단계에선 `clips_done`/`event_count`도 참고 |
| `done` | 분석과 클립 작업이 끝남. **사건 0건이어도 done**. 클립이 실패해도 done이므로 사건별 `clip_status`를 확인 | 사건 목록 조회 |
| `failed` | 실패. `error`에 사유 코드 | 실패 표시 |

### 2-1. 분석 진행률 `progress` 🆕 0.9.1

영상 응답(`GET /videos/{id}`, `GET /videos`, 업로드 완료 응답 등)에 `progress`가 붙습니다. **내 영상만** 조회되므로 남의 영상 진행률은 볼 수 없습니다.

```json
"progress": {
  "stage": "inference",
  "stage_label": "객체 인식 중",
  "progress_percent": 41,
  "processed_frames": 900,
  "total_frames": 1800,
  "processing_fps": 6.94,
  "eta_seconds": 129.7,
  "updated_at": "2026-12-06T15:30:12.123456"
}
```

| `stage` | `stage_label` | `progress_percent` (근사) | 누가 정함 |
|---|---|---:|---|
| `downloading` | 영상 내려받는 중 | 2 | GPU 워커 |
| `loading_models` | AI 모델 준비 중 | 5 | GPU 워커 |
| `inference` | 객체 인식 중 | 8~75 | GPU 워커 |
| `indicator` | 방향지시등 분석 중 | 75 | GPU 워커 |
| `rules` | 교통위반 판정 중 | 80 | GPU 워커 |
| `plate` | 번호판 인식 중 | 85 | GPU 워커 |
| `taillamp` | 후미등 분석 중 | 89 | GPU 워커 |
| `clips` | 로컬 증거 미리보기 생성 중 | 92 | GPU 워커 |
| `submitting` | 서버로 결과 전송 중 | 95 | GPU 워커 |
| `server_clips` | 증거 클립 만드는 중 | 98 | 서버 (결과를 받아 사건 저장·클립 생성 중. 앞·뒤 영상을 기다리는 동안도 여기) |
| `done` | 분석 완료 | 100 | 서버 (`status`가 `done`) |

| 영상 `status` | `progress` |
|---|---|
| `uploaded`, `queued` | `null` (아직 워커가 안 가져감) |
| `processing` (워커 분석 중) | 워커가 보낸 최신 값. **워커가 아직 안 보냈거나 진행률을 안 보내는 옛 워커면 `null`** |
| `processing` (서버 클립 생성 중) | `server_clips`, 98 |
| `done` | `done`, 100 (나머지 필드는 `null`) |
| `failed` | `null` (`error`로 실패 표시. 100으로 바꾸지 않음) |

- `processed_frames`·`total_frames`·`processing_fps`·`eta_seconds`는 주로 `inference` 단계에서만 값이 있고 나머지는 `null`. 객체 인식의 실제 비율은 `processed_frames / total_frames`(`total_frames`가 있을 때만).
- `eta_seconds`는 **객체 인식 단계의 남은 시간 추정**입니다. 전체 분석 남은 시간은 제공하지 않습니다.
- `progress_percent`는 같은 분석 안에서 줄어들지 않습니다. 단, 워커가 멈춰 작업이 다른 워커에 다시 넘어가면 처음부터 다시 셉니다 (그사이 잠깐 `null`).
- `updated_at`은 워커가 마지막으로 보낸 시각 (서버 단계 `server_clips`/`done`은 `null`).
- 빠른 중간 단계는 건너뛸 수 있습니다 (워커가 약 2초마다 최신 값만 보냄).
- 모르는 `stage`가 와도 화면이 깨지지 않게 `stage_label`을 그대로 표시하세요.

앱 화면 권장: 분석 중(`queued`/`processing`)이면 2~3초마다 `GET /videos/{id}` 조회 → `progress`가 있으면 게이지(`progress_percent`) + `stage_label`, `inference`일 때만 프레임/FPS/남은 시간, `null`이면 스피너. `done`/`failed`가 되면 조회를 멈추고 보관함·사건 목록을 새로고침합니다. 분석 중에도 다른 영상 업로드는 따로 할 수 있습니다.

### 클립 만들기: 앞뒤 1분 영상 이어 붙이기 🆕 0.6.0

클립은 사건 **앞 30초 + 뒤 30초** (`start_sec - 30` ~ `end_sec + 30`, 약 60초)입니다.

- 이 구간이 영상 앞쪽·뒤쪽을 넘으면, **같은 회원이 올린 바로 앞·뒤 전방 영상**을 이어 붙여 자릅니다. "바로 앞·뒤" = 파일명 촬영 시각으로 봤을 때 앞 영상의 끝(촬영 시각 + 길이)과 다음 영상의 시작이 3초(`CLIP_NEIGHBOR_TOLERANCE_SEC`) 안으로 맞는 영상입니다.
- 필요한 앞·뒤 영상이 아직 없으면 그 사건은 `clip_status: "waiting"`, 영상은 `processing`으로 기다립니다. 그 영상이 올라오면(분석 끝날 때까지 기다리지 않음) 바로 자릅니다.
- `CLIP_WAIT_SEC`(기본 180초)이 지나도 안 오면 **있는 영상만으로** 자릅니다 (클립이 60초보다 짧아짐). 단, 그 앞·뒤 영상을 지금 조각 업로드 중이면 업로드가 이어지는 동안은 계속 기다립니다.
- 촬영 시각을 모르는 영상(파일명 형식이 다름)은 기다리지 않고 그 영상만으로 자릅니다.
- 앞·뒤 영상을 기다리는 동안 그 영상의 클립에 쓰일 수 있는 영상은 `DELETE` 하면 `409`.

> **done이어도 사건별 `clip_status`가 `failed`일 수 있습니다.** AI가 찾은 사건 정보는 그대로 남고, 그 사건의 클립(앞뒤 30초 mp4)만 만들지 못한 경우입니다(디스크 부족, ffmpeg 오류 등). 이때 `clip_url`은 없고 `clip_error`에 사유가 있습니다. 앱에서는 "클립 없음"으로 표시하면 되고, 서버에서 `POST /videos/{id}/clips`로 다시 만들 수 있습니다.

`error` 코드: `invalid_upload`·`invalid_upload_id`(영상 거절), `unsupported_format`(mp4 아님), `analysis_failed`, `analysis_timeout`, `source_mismatch`(GPU 워커가 받은 원본이 서버 파일과 다름), `source_changed`(분석 대기 중 원본이 바뀜), `device_unavailable`(GPU 워커 PC에서 GPU를 쓸 수 없음), `internal_error`(서버 내부 오류, 서버 로그 확인), `analyzer_not_configured`(서버 설정 문제).

분석 다시 돌리기: `POST /api/v1/videos/{id}/analyze` → `202`. 이미 `queued`/`processing`이면 `409`. 이미 저장된 사건은 두 번 저장되지 않습니다.

클립만 다시 만들기(AI 재분석 없음): `POST /api/v1/videos/{id}/clips` → `202`. 아직 안 만든 클립과 실패한 클립만 다시 만듭니다. 분석은 끝났는데 클립 단계에서 멈추거나 실패했을 때 씁니다. 작업 중이면 `409`, 사건이 없으면 `400`.

### 영상 목록 / 삭제

- `GET /api/v1/videos` → 영상 정보(1번 형식)의 **목록**, 최근 업로드 순.
- `DELETE /api/v1/videos/{id}` → `204`. 원본·클립·분석 결과·사건이 모두 지워집니다. `queued`(분석 대기)면 분석을 취소하고 지웁니다 (0.7.3, 아래 "6"). `processing`(분석 중)이면 `409`. 앞·뒤 영상이 이 영상으로 클립을 만드는 중(기다리는 중 포함)이어도 `409`. 이미 다 만들어진 앞·뒤 영상의 클립은 이 영상을 지워도 그대로 재생됩니다.

## 3. 사건 직접 등록 (테스트용, 앱에서는 안 씀)

업로드하면 분석 결과가 자동으로 저장되므로 보통은 필요 없습니다. AI 워커 JSON을 손으로 넣어 볼 때 씁니다.

`POST /api/v1/videos/{id}/events` (JSON). `events`의 각 항목은 **AI 워커 사건 JSON(linked_events.jsonl 한 줄) 그대로**입니다.

```json
{
  "source": "model",
  "events": [
    {
      "video_id": "sample01",
      "scene_id": 1,
      "track_id": "s1-t2",
      "kind": "red_light_review",
      "type": "RED_LIGHT",
      "status": "UNDETERMINED",
      "start_sec": 16.566667,
      "end_sec": 16.833333,
      "reason": "governing_signal_unresolved",
      "crossing": { "frame_range": [497, 505], "...": "..." },
      "v4_evidence": { "...": "..." },
      "governing_signal": { "state": null, "...": "..." },
      "observed_signals": [ "..." ],
      "review_notes": { "...": "..." }
    }
  ]
}
```
- 꼭 있어야 하는 값: `kind`, `type`, `status`, `start_sec`, `end_sec`. 나머지는 검사 없이 원본 그대로 보관합니다.
- `video_id`가 있으면 주소의 영상(UUID 또는 external_id)과 같아야 합니다. 다르면 `400`.
- 그 밖의 오류: `events`가 비면 `400`, `start_sec`이 영상 길이보다 크면 `400`, 영상이 `queued`/`processing` 중이면 `409`, 필수 값이 빠지면 `422`.
- 같은 영상에서 `scene_id + track_id + kind + crossing.frame_range`가 같은 사건은 건너뜁니다.
- `source`: `model`(모델 결과 파일) / `manual`(직접 만든 값, 기본)

응답 `202`
```json
{ "created": [ { "id": 3, "clip_status": "pending", "...": "..." } ], "skipped_duplicates": 0 }
```
클립은 뒤에서 만들어지고, 영상 `status`가 `queued` → `processing` → `done`으로 바뀝니다.

## 4. 사건 목록 / 상세 ⚠️ 형식 변경

`GET /api/v1/videos/{id}/events` (원본 시각 순), `GET /api/v1/events/{event_id}`

```json
{
  "id": 1,
  "video_id": "3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b",
  "source": "model",

  "scene_id": 1,
  "track_id": "s1-t2",
  "kind": "red_light_review",
  "type": "RED_LIGHT",
  "type_label": "신호위반",
  "status": "UNDETERMINED",
  "status_label": "판단 보류",
  "reason": "governing_signal_unresolved",
  "reason_label": "이 차로를 제어하는 신호등을 확정하지 못함",
  "start_sec": 16.566667,
  "end_sec": 16.833333,
  "recorded_at": null,
  "occurred_at": null,
  "frame_range": [497, 505],
  "lane": "unknown",
  "signal_state": null,
  "review_notes": {
    "vehicle_description_ko": "방호벽 오른쪽 분기 차로의 모닝. 차종은 영상 육안 식별.",
    "crossing_ko": "497~505프레임은 차량 검출 상자 하단 중앙점의 통과 추정 구간이다. ...",
    "visible_signal_ko": "화면 상단 우측의 가로형 신호등 s1-h32는 ...",
    "governing_signal_ko": "...",
    "image": "sample01_모닝_근거.jpg"
  },

  "plate_text": "12가3456",
  "plate_status": "CONFIRMED",
  "location": {
    "latitude": 37.47236,
    "longitude": 127.12216,
    "address": "서울특별시 송파구 장지동 704-3",
    "road_address": null,
    "jibun_address": "서울특별시 송파구 장지동 704-3",
    "gps_status": "ok",
    "address_status": "ok",
    "position_reference": "dashcam_at_event_time",
    "verified": false
  },

  "clip_status": "done",
  "clip_url": "http://localhost:8000/api/v1/events/1/clip?sig=...",
  "clip_start_sec": 0.0,
  "clip_end_sec": 46.833,
  "clip_duration_sec": 46.833,
  "clip_offset_sec": 16.567,
  "event_offset_in_clip_sec": 16.567,
  "clip_sources": [ { "video_id": "3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b", "from_sec": 0.0, "to_sec": 46.833 } ],
  "processing_ms": 2140,
  "clip_error": null,

  "violation_type": "red_light",
  "event_sec": 16.566667,
  "vehicle_id": "s1-t2",
  "rationale": "이 차로를 제어하는 신호등을 확정하지 못함"
}
```

0.6.0 클립 예 (사건이 이 영상 16.57초 → 앞 영상 끝 13.4초 + 이 영상 앞 46.8초를 이어 붙임)
```json
{
  "recorded_at": "2026-11-25T12:41:16",
  "occurred_at": "2026-11-25T12:41:32.566667",
  "clip_status": "done",
  "clip_url": "http://localhost:8000/api/v1/events/1/clip?sig=1795951614.0b4f3d...",
  "clip_start_sec": -13.433,
  "clip_end_sec": 46.833,
  "clip_duration_sec": 60.266,
  "clip_offset_sec": 30.0,
  "event_offset_in_clip_sec": 30.0,
  "clip_sources": [
    { "video_id": "<앞 영상 UUID>", "from_sec": 46.567, "to_sec": 60.0 },
    { "video_id": "<이 영상 UUID>", "from_sec": 0.0, "to_sec": 46.833 }
  ]
}
```

| 필드 | 설명 |
|---|---|
| `type` / `type_label` | 위반 유형. 0.9.0부터 8종 → 아래 "4-1" 표. **모두 후보이며 자동 신고하지 않음** |
| `status` / `status_label` 🆕 | AI 판정. `SUSPECTED`(위반 의심, 검수 대상) / `UNDETERMINED`(판단 보류). 0.9.0 새 후보는 모두 `SUSPECTED`. **영상 status, clip_status와는 다른 값** |
| `reason` / `reason_label` 🆕 | 판정 근거 코드와 한국어 문구. 상세 화면의 "판정 근거"에 `reason_label` 사용 |
| `start_sec` / `end_sec` 🆕 | **원본 발생 시각**(차량이 정지선을 지난 구간, 초). 화면에는 `start_sec`을 쓰면 됨 (16.57초 → 00:16) |
| `track_id` 🆕 | 차량 추적 ID (예전 `vehicle_id`) |
| `frame_range` 🆕 | 원본 프레임 번호 구간 (정답표 대조용) |
| `review_notes` 🆕 | 사람이 손으로 붙인 한국어 설명. **보통 `null`** — 워커(real)·mock 결과에는 없고, 3번으로 설명이 든 JSON을 직접 넣었을 때만 있습니다. `null`이면 화면에서 숨기세요 |
| `plate_text` / `plate_status` 🆕 0.9.2 | 번호판 번호 / 판독 상태. 자세히는 "4-2" |
| `location` 🆕 0.9.2 | 촬영 위치(촬영 차량 GPS·주소). 없으면 `null`. 자세히는 "4-2" |
| `recorded_at` / `occurred_at` 🆕 | 이 영상 촬영 시작 시각 / 사건 시각(= `recorded_at + start_sec`, 신고 위반 일시). 파일명 형식이 다르면 둘 다 `null` |
| `clip_status` | `pending`(만들 차례) / `waiting` 🆕(앞·뒤 영상 기다림) / `done` / `failed` |
| `clip_start_sec` / `clip_end_sec` | 클립 구간. **이 영상 시작 = 0초 기준** (`start_sec-30초` ~ `end_sec+30초`). 앞 영상을 붙였으면 음수(-13.4 = 이 영상 시작 13.4초 전), 뒤 영상을 붙였으면 영상 길이보다 큼. 앞뒤 영상이 없으면 이 영상 시작·끝에서 잘림 |
| `clip_duration_sec` 🆕 | 클립 길이(초). 보통 약 60초 |
| `clip_offset_sec` 🆕 | **클립 안에서 사건이 나오는 위치(초)** (= `start_sec - clip_start_sec`, 보통 30). "위반 장면 이동"에 사용 |
| `event_offset_in_clip_sec` | [호환용] `clip_offset_sec`과 같은 값 |
| `clip_sources` 🆕 | 클립을 만든 원본 조각 `[{video_id, from_sec, to_sec}]` (시간 순, 각 원본 안의 초) |
| `clip_url` | `clip_status`가 `done`일 때만 있음. `failed`면 `clip_error`에 사유 |
| `processing_ms` | 클립 하나 만드는 데 걸린 시간 (처리시간 비교용) |
| `violation_type`, `event_sec`, `vehicle_id`, `rationale` | **[호환용]** 0.2.0 앱 코드가 깨지지 않게 남긴 값. 각각 `type` 소문자, `start_sec`, `track_id`, `reason_label`과 같음. 나중에 없앨 예정 |

상세(`GET /events/{event_id}`)에만 `raw`(AI 워커 원본 JSON 전체: `crossing`, `v4_evidence`, `observed_signals` 등)가 더 붙습니다.

AI 분석에 걸린 전체 시간은 영상 응답(1·2번)의 `analysis_ms`에 있습니다.

## 4-1. 위반 유형·사유 코드 표 🆕 0.9.0 (프론트에 그대로 쓰세요)

모든 사건은 **사람이 영상을 보고 판단할 후보**입니다. 서버·앱이 자동으로 신고하지 않습니다.
화면에는 응답의 `type_label`·`status_label`·`reason_label`을 그대로 쓰면 되고, 아래 표는 필터·아이콘 분기용입니다.

### 유형 (`type` → `type_label`)

| `type` | `type_label` | `violation_type` (호환용) | 비고 |
|---|---|---|---|
| `RED_LIGHT` | 신호위반 | `red_light` | 기존. 적용 신호(이 차로 신호인지)는 미확정 |
| `NO_TURN_SIGNAL` | 방향지시등 미점멸 차로 변경 | `no_turn_signal` | 차로 변경 구간에서 방향지시등이 꺼져 보임. 같은 차량의 `SOLID_LINE_LANE_CHANGE`와 같은 시각에 함께 나올 수 있음 |
| `SOLID_LINE_LANE_CHANGE` | 백색 실선 차로 변경 | `solid_line_lane_change` | |
| `YELLOW_LINE_CROSSING` | 황색 실선 통과 (중앙선 의심) | `yellow_line_crossing` | **중앙선 침범 확정 아님** |
| `SAFETY_ZONE` | 안전지대 진입 | `safety_zone` | 빗금 무늬 기반. 백색 안전지대 미지원 |
| `BUS_LANE` | 버스전용차로 통행 | `bus_lane` | 운영 시간·허용 차량 미확인 |
| `BLUE_LINE_CROSSING` | 청색 실선 통과 | `blue_line_crossing` | |
| `TAIL_LIGHT_OFF` | 야간 후미등 미점등 | `tail_light_off` | 앞차 후면인지·실제 미점등인지 미확정 |
| `ILLEGAL_UTURN` | 불법 유턴 | `illegal_uturn` | 예정 (아직 AI가 내지 않음) |

### 판정 (`status` → `status_label`)

| `status` | `status_label` | 언제 |
|---|---|---|
| `SUSPECTED` | 위반 의심 | 0.9.0 새 후보 전부 (신호위반 후보 포함) + 기존 v4 신호위반 결과 |
| `UNDETERMINED` | 판단 보류 | 기존 v4 신호위반 결과 |

### 사유 (`reason` → `reason_label`)

| `type` | `reason` | `reason_label` |
|---|---|---|
| `RED_LIGHT` | `reviewer_mapped_red_at_box_proxy_crossing` | 정지선 통과 시점에 이 차로의 신호가 적색 |
| `RED_LIGHT` | `governing_signal_unresolved` | 이 차로를 제어하는 신호등을 확정하지 못함 |
| `RED_LIGHT` | `no_governing_red_observed_at_proxy_crossing` | 정지선 통과 시점에 적색 신호가 확인되지 않음 |
| `RED_LIGHT` | `red_signal_at_stop_line_crossing` | 정지선 통과 전후로 화면의 적색 신호가 이어서 보임 (이 차로 신호인지는 미확정) |
| `NO_TURN_SIGNAL` | `turn_signal_inactive_during_lane_change` | 차로를 바꾸는 동안 방향지시등이 켜지지 않은 것으로 관측됨 |
| `SOLID_LINE_LANE_CHANGE` | `crossed_solid_white_line` | 차량이 백색 실선을 넘어 차로를 바꾼 것으로 보임 |
| `YELLOW_LINE_CROSSING` | `crossed_solid_yellow_line` | 차량이 황색 실선을 넘은 것으로 보임 (중앙선인지는 미확정) |
| `SAFETY_ZONE` | `hatch_pattern_at_yellow_crossing` | 황색 실선을 넘은 자리 주변에 안전지대 빗금 무늬가 반복해서 보임 |
| `SAFETY_ZONE` | `hatch_pattern_at_white_crossing` | 백색 실선을 넘은 자리 주변에 빗금 무늬가 반복해서 보임 (진출로 분기점 등, 안전지대인지는 미확정) |
| `SAFETY_ZONE` | `inside_safety_zone_region` | 차량이 안전지대(빗금) 영역 안에서 관측됨 |
| `BUS_LANE` | `beside_blue_lane_boundary` | 청색 차선 옆 차로에서 관측됨 (버스전용차로인지·운영 시간 미확인) |
| `BUS_LANE` | `inside_bus_lane_region` | 차량이 버스전용차로 영역 안에서 관측됨 (운영 시간·허용 차량 미확인) |
| `BLUE_LINE_CROSSING` | `crossed_solid_blue_line` | 차량이 청색 실선을 넘은 것으로 보임 |
| `TAIL_LIGHT_OFF` | `no_red_tail_lamp_light_at_night` | 야간에 앞차 후면에서 2초 이상 적색 후미등 빛이 보이지 않음 |

프론트 코드에 상수로 두고 싶으면 (위 표와 같은 값):
```js
export const TYPE_LABELS = {
  RED_LIGHT: "신호위반",
  NO_TURN_SIGNAL: "방향지시등 미점멸 차로 변경",
  SOLID_LINE_LANE_CHANGE: "백색 실선 차로 변경",
  YELLOW_LINE_CROSSING: "황색 실선 통과 (중앙선 의심)",
  SAFETY_ZONE: "안전지대 진입",
  BUS_LANE: "버스전용차로 통행",
  BLUE_LINE_CROSSING: "청색 실선 통과",
  TAIL_LIGHT_OFF: "야간 후미등 미점등",
  ILLEGAL_UTURN: "불법 유턴",
};
export const STATUS_LABELS = {
  SUSPECTED: "위반 의심",
  UNDETERMINED: "판단 보류",
};
```

## 4-2. 번호판·촬영 위치 🆕 0.9.2 (신고 초안 자동 입력용)

GPU 워커 v3.4 이상이 분석한 사건에만 값이 있습니다. 예전에 분석한 사건, 3번으로 직접 넣은 사건은 보통 셋 다 `null`입니다.
목록(`GET /videos/{id}/events`, `GET /events`)과 상세(`GET /events/{id}`), 관리자 `GET /admin/events`에 똑같이 나옵니다.

**번호판**

| `plate_status` | `plate_text` | 뜻 · 앱 처리 |
|---|---|---|
| `CONFIRMED` | `"12가3456"` | 같은 차량을 여러 프레임에서 같은 번호로 읽음. 신고 초안 차량 번호에 미리 채우기 (사용자가 고칠 수 있게) |
| `UNKNOWN` | `null` | 번호판을 읽으려 했지만 확정 못 함 (번호판이 작거나 가림, 차량 움직임 미확인 등). 빈 칸 |
| `null` | `null` | 번호판 판독을 안 한 결과 (예전 결과). 빈 칸 |

**촬영 위치 `location`** (없으면 `null`)

| 필드 | 설명 |
|---|---|
| `address` | **화면·신고서에 쓸 주소**. 도로명 주소, 없으면 지번 주소, 둘 다 없으면 `null` |
| `road_address` / `jibun_address` | 도로명 / 지번 주소 (각각 없으면 `null`). 지금 AI 오프라인 주소 변환은 지번만 주는 경우가 많음 |
| `latitude` / `longitude` | 블랙박스 화면에 찍힌 GPS 좌표. 못 읽었으면 둘 다 `null`. 지도 표시에 사용 |
| `gps_status` | `ok` = 좌표 읽음. 그 밖의 값(`gps_unreadable` 등)은 못 읽은 이유 |
| `address_status` | `ok` = 주소 찾음. `near_parcel_boundary`(필지 경계 근처라 주소 보류), `no_address`, `gps_unreadable`, `offline_data_missing` 등은 주소 없음 |
| `position_reference` | `dashcam_at_event_time` = 사건 시각의 **촬영 차량** 위치 |
| `verified` | **항상 `false`**. 위반 차량이 아니라 촬영 차량(내 차) 위치이고 현장 확인 전 값 |

- 상태 코드는 AI 쪽 코드가 그대로 옵니다. 앱은 `ok`인지만 보고, 나머지는 "위치를 읽지 못했어요" 정도로 처리하면 됩니다.
- 위치는 **위반 장소 참고값**입니다. 신고 화면에서 사용자가 확인·수정할 수 있게 해 주세요.
- 원본 값(번호판 신뢰도·판독 근거, GPS 판독 근거 등)은 상세의 `raw.details`(`plate_evidence`, `gps`, `address`)에 있습니다. 앱에서는 안 써도 됩니다.

## 5. 클립 재생

`GET /api/v1/events/{event_id}/clip?sig=...` → `video/mp4` (H.264/AAC). Range 요청을 지원해서 사건의 `clip_url`을 플레이어에 그대로 넣으면 됩니다. `clip_url`의 `sig`는 1시간 유효 (자세히는 "0. 로그인").

클립 주소에 `&download=1`을 붙이면(`download_url`) 재생 대신 파일 저장으로 내려옵니다 (`Content-Disposition: attachment`).

## 6. 영상보관함 · 클립 삭제 🆕 0.7.0

| 주소 | 설명 |
|---|---|
| `GET /events` | 내 모든 영상의 사건을 **사건 시각 최신순**으로. `?clip_status=done`(클립 다 된 것만), `?type=RED_LIGHT`, `?limit=50&offset=0`. 응답 `{total, items:[사건...]}` (사건 형식은 4번과 같음) |
| `DELETE /events/{id}` | 클립 파일과 사건 삭제 → `204`. 클립을 아직 만드는 중이면 `409`, 남의 사건 `404` |
| `DELETE /videos/{id}` 🆕 0.7.3 | **분석 대기 중 영상 취소**(아래) 및 끝난 영상 삭제 → `204` |

### 분석 대기 중 영상 취소 🆕 0.7.3

영상보관함에서 `status: "queued"`(분석 대기)인 영상은 사용자가 취소할 수 있습니다. 따로 취소 주소는 없고 **삭제와 같은 `DELETE /api/v1/videos/{id}`** 를 부릅니다.

| 영상 상태 | 결과 |
|---|---|
| `queued` (분석 대기, AI가 아직 안 가져감) | `204`. 분석 대기열에서 빠지고 원본·조각·영상 정보가 모두 지워짐. `GET /videos/{id}`는 이후 `404` |
| `processing` (분석·클립 생성 중) | `409` `"분석 중이라 지금은 지울 수 없어요. 분석이 끝난 뒤 삭제할 수 있어요."` |
| `queued`였지만 취소 요청 직전에 AI가 가져감 | `409` (같은 문구). 목록을 새로고침하면 `processing`으로 보임 |
| `done` / `failed` / `uploaded` | 지금처럼 삭제 `204` |
| 앞·뒤 영상이 이 영상으로 클립을 만드는 중 | `409` (2번 "영상 목록 / 삭제" 참고) |
| 남의 영상 | `404` |

- 취소하면 업로드 한도(`MAX_ACTIVE_UPLOADS`, 60개) 계산에서 **바로** 빠져서 그만큼 다시 올릴 수 있습니다.
- 앱에서는 `queued` 영상에 "취소", `done`/`failed` 영상에 "삭제" 버튼을 보여 주고, `processing` 영상은 버튼을 숨기거나 눌렀을 때 `409` 문구를 보여 주면 됩니다.
- 아직 조각 업로드 중인 영상(완료 전)은 지금처럼 `DELETE /api/v1/uploads/{upload_id}`로 취소합니다 (1-B).

사건 응답에 새로 생긴 값:

| 필드 | 설명 |
|---|---|
| `clip_expires_at` | 이 시각이 지나면 클립과 사건이 자동으로 지워짐 (클립을 만든 뒤 3일, `CLIP_RETENTION_DAYS`) |
| `download_url` | 내려받기 주소 (`clip_url` + `&download=1`) |
| `original_filename` | 사건이 나온 영상 파일 이름 |

보고서(안전신문고 신고서 칸 채우기)는 앱이 사건 값(`occurred_at`, `type_label`, `reason_label`, `clip_offset_sec`, `download_url`)으로 만듭니다.

### 서버 저장 공간 규칙
- **원본 영상**: 회원 단위로, 그 회원이 올린 영상이 **전부** 분석과 클립까지 끝나 결과가 준비된 뒤에 지웁니다. ① 그 회원의 영상 중 분석 대기·분석 중인 것이 없고 ② 만드는 중인 클립(`pending`/`waiting`)이 없고 ③ 조각 업로드 중인 영상이 없고 ④ 마지막 영상이 끝난 지 10분(`SOURCE_KEEP_MIN`)이 지나면, 그 회원의 원본을 한꺼번에 지웁니다. 단 분석이 **실패한(`failed`) 영상의 원본은 다시 분석할 수 있게 지우지 않습니다** (0.8.1, 서버 설정 `FAILED_SOURCE_KEEP_DAYS`가 1 이상이면 실패한 지 그만큼 지난 뒤 지움, 기본 무기한). 회원이 `DELETE /videos/{id}`로, 관리자가 관리자 웹에서 지울 수 있습니다. 클립과 사건은 남습니다. 지운 뒤 영상 응답은 `source_deleted: true`이고, 다시 분석·클립 다시 만들기·사건 등록은 `409`입니다. 그 뒤에 올라온 이어지는 영상은 지워진 원본 없이 자기 영상만으로 클립을 자릅니다.
- **클립**: 만든 뒤 3일 지나면 사건째 지웁니다. 원본도 없고 사건도 남지 않은 영상은 `GET /videos`에서도 사라집니다.
- **업로드 수**: 한 회원이 올리는 중(조각 업로드) + 분석 대기·분석 중인 영상이 60개(`MAX_ACTIVE_UPLOADS`)면 `POST /uploads`·`POST /videos`가 `429` `"한 번에 60개까지 올릴 수 있어요. ..."`. 앞 영상들의 분석이 끝나면 다시 올릴 수 있습니다.

## 7. 관리자 웹 · 관리자 API 🆕 0.7.0 · 0.8.0 · 0.9.3

`role=admin` 회원만 쓸 수 있습니다 (일반 회원 `403`). 처음 관리자는 서버 `.env`의 `ADMIN_EMAILS`에 이메일을 적고 서버를 다시 켜거나 그 회원이 다시 로그인하면 됩니다. 로그인은 일반 `/auth/login`을 그대로 쓰고, `user.role`이 `admin`인지 확인하면 됩니다.

### 관리자 웹 🆕 0.8.0

- 주소: **`http://<서버>:8000/admin/`** (`/admin` 으로 들어와도 `/admin/`으로 이동). 로컬은 `http://localhost:8000/admin/`
- 파일: `backend/admin/` (`index.html`, `admin.js`, `admin.css`). 빌드 없음, git에 포함. 서버에서 `git pull`만 하면 바로 바뀝니다 (`Cache-Control: no-cache`)
- 로그인: 이메일·비밀번호로 `/auth/login` → 토큰은 브라우저 `sessionStorage`(탭을 닫으면 로그아웃). 관리자가 아니면 "관리자 계정이 아니에요" 안내 후 들어가지 않음. 카카오로만 가입한 계정은 여기서 로그인할 수 없습니다
- 화면: 대시보드 / 회원(검색·상세·관리자 지정·해제·강제 탈퇴, 🆕 0.9.3 이름이나 영상 개수 `▸`를 누르면 그 회원이 올린 영상 목록과 위반 종류별 사건 수가 펼쳐짐) / 영상(상태·회원 필터, 강제 삭제) / 사건(유형·판정·클립 상태·회원 필터, 클립 재생) / 분석 대기열(대기·분석 중·실패 목록, GPU 워커 접속, 대기 영상 모두 취소)
- 지우는 버튼(강제 탈퇴, 영상 삭제, 대기 영상 모두 취소)은 모두 확인창을 거칩니다

### API

| 주소 | 설명 |
|---|---|
| `GET /admin/stats` | 회원 수, 관리자 수, 영상 상태별·사건 유형별·클립 상태별 개수, 원본이 남은 영상 수, 저장 공간(`uploads`/`clips` 바이트) |
| `GET /admin/users` | 회원 목록 `?q=이름·이메일 검색&role=admin&limit&offset` → `{total, items}` (각 회원의 `video_count`, `event_count` 포함) |
| `GET /admin/users/{id}` | 회원 상세 |
| `GET /admin/users/{id}/uploads` 🆕 0.9.3 | 그 회원이 올린 영상 목록(최근 순) + 상태별 영상 수 + 위반 종류별 사건 수 `?limit=50&offset=0` → 아래 응답 |
| `PATCH /admin/users/{id}` | `{role: "user"|"admin"}` 역할 바꾸기. 자기 관리자 권한은 못 뺌(`400`) |
| `DELETE /admin/users/{id}` | 강제 탈퇴 (영상·클립 전부 삭제). 분석 중이면 `409` |
| `GET /admin/videos` | 전체 영상 `?status=&user_id=&limit&offset` (각 영상에 `user_id`, `user_email`) |
| `DELETE /admin/videos/{id}` | 영상 강제 삭제. 대기·분석 중이면 `409` (대기 영상은 아래 일괄 취소 사용) |
| `GET /admin/events` | 전체 사건 `?type=&status=SUSPECTED&clip_status=&user_id=&limit&offset`. `clip_url`로 바로 재생. 관리자 토큰으로 `/events/{id}/clip`, `/events/{id}`도 열 수 있음 |
| `GET /admin/queue` 🆕 0.8.0 | 분석 대기열 `?limit=100` (목록마다 최대 개수) → 아래 응답 |
| `POST /admin/queue/cancel-queued` 🆕 0.8.0 | 분석 대기(`queued`) 영상 **모두** 취소 → 아래 응답 |

#### `GET /admin/users/{id}/uploads` 응답 (`200`) 🆕 0.9.3

관리자 웹 회원 목록에서 회원을 눌렀을 때 펼치는 목록입니다. 기존 DB 데이터만 읽습니다 (스키마 변경 없음, 로그인 기록은 남기지 않음). 없는 회원이면 `404`, 일반 회원이면 `403`.

```json
{
  "user_id": 7,
  "video_count": 3,
  "event_count": 5,
  "videos_by_status": {"done": 2, "failed": 1},
  "events_by_type": [
    {"type": "RED_LIGHT", "type_label": "신호위반", "count": 3},
    {"type": "BUS_LANE", "type_label": "버스전용차로 통행", "count": 2}
  ],
  "total": 3,
  "items": [
    {
      "id": "3f2a9c0e-1b7d-4c55-9a8e-0d6f2b1c9e44",
      "name": "OWD_20261125_124116_F.mp4",
      "original_filename": "OWD_20261125_124116_F.mp4",
      "external_id": null,
      "created_at": "2026-12-08T03:15:20",
      "status": "done",
      "status_label": "완료",
      "error": null,
      "event_count": 3
    }
  ]
}
```

- `items`: 최근에 올린 순, `limit`개까지 (`total`은 전체 개수 = `video_count`)
- `name`: 화면에 쓰는 영상 이름 = 올린 파일명. 파일명이 비어 있으면 영상 ID
- `created_at`: 업로드 시각. 다른 서버 시각처럼 **시간대 표시 없는 UTC**라 한국 시간은 +9시간 (관리자 웹은 한국 시간으로 바꿔 보여 줌)
- `status` → `status_label`: `uploaded` 업로드됨 / `queued` 분석 대기 / `processing` 분석 중 / `done` 완료 / `failed` 실패 / `cancelled` 취소. 대기 취소한 영상은 곧바로 행이 지워지므로 `cancelled`는 취소 처리 중 아주 잠깐만 보입니다
- `error`: `failed`일 때 실패 사유 코드
- `event_count`: 그 영상의 사건 수. `events_by_type`은 그 회원의 모든 영상을 합친 위반 종류별 사건 수 (많은 순, 라벨은 "4-1" 표와 같음)
- 지운 영상·탈퇴한 회원의 기록은 남지 않으므로 "지금 남아 있는" 영상만 셉니다

#### `GET /admin/queue` 응답 (`200`)

```json
{
  "counts": {"queued": 2, "processing": 1, "failed": 0},
  "queued": [ /* /admin/videos 항목과 같은 형식. 먼저 올린 순서 = 분석 순서 */ ],
  "processing": [ /* 분석·클립 생성 중 (앞뒤 영상을 기다리는 클립 포함), 최근 순 */ ],
  "failed": [ /* 실패, 최근 순. error에 사유 코드 */ ],
  "gpu": {
    "mode": "real",
    "last_seen_at": "2026-12-03T08:20:33.531460+00:00",
    "seconds_ago": 5.2,
    "online": true,
    "jobs_by_state": {"queued": 1, "running": 1, "completed": 40}
  }
}
```

- `counts`는 전체 개수, 목록은 `limit`개까지
- `gpu.mode`: `real`(GPU PC 워커) / `mock`(서버 안 가짜 분석). `mock`이면 `last_seen_at`·`seconds_ago`·`online`은 `null`, `jobs_by_state`는 `{}`
- `gpu.last_seen_at`: 워커가 워커 토큰으로 `/gpu/...`에 마지막으로 접속한 시각 (UTC). 토큰이 틀린 요청은 세지 않음. **서버 메모리에만 있어서 서버를 다시 켜면 워커가 다시 올 때까지 `null`** (워커는 기본 8초마다 작업을 확인하므로 곧 채워짐)
- `gpu.online`: 마지막 접속이 120초 안이면 `true`
- `gpu.jobs_by_state`: GPU 작업 큐(`storage/gpu_queue.db`)의 상태별 작업 수

#### `POST /admin/queue/cancel-queued` 응답 (`200`)

본문 없이 부릅니다. 회원의 대기 영상 취소(`DELETE /videos/{id}`, "6" 참고)와 같은 처리로 하나씩 취소합니다: 분석 대기열·GPU 큐에서 빼고 원본·영상 행을 지움 → 업로드 한도에서도 바로 빠짐.

```json
{
  "cancelled": ["3f2a9c0e-...", "8b1d..."],
  "skipped": [{"id": "c4e7...", "reason": "취소 직전에 분석이 시작됐어요."}]
}
```

- 그사이 작업 스레드나 GPU 워커가 가져간 영상, 앞·뒤 영상 클립에 필요한 영상은 건너뛰고(`skipped`) 나머지는 계속 취소
- 분석 중(`processing`) 영상은 건드리지 않음. 대기 영상이 없으면 `{"cancelled": [], "skipped": []}`
- 되돌릴 수 없습니다 (관리자 웹은 실행 전에 확인창을 띄움)

## 8. 방향지시등 관측 결과 ❌ 0.9.0에서 삭제

0.7.1에 넣었던 `GET /videos/{video_id}/turn-signals`는 쓰는 곳이 없어 없앴습니다 (이제 `404`).
방향지시등 미점등은 사건 목록(`/events`)에 `NO_TURN_SIGNAL`(방향지시등 미사용 의심) 후보로 나옵니다 → "4-1" 표.

## 9. GPU 워커 전용: 방향지시등 관측 저장 ❌ 0.9.0에서 삭제

`POST /gpu/jobs/{job_id}/turn-signals`와 `POST /gpu/jobs/{job_id}/turn-signals/failure`를 없앴습니다 (워커 토큰을 넣고 부르면 `404 unknown_route`).
워커는 방향지시등 미점등을 `POST /gpu/jobs/{job_id}/result`의 후보(`no_turn_signal_candidate`)로 보냅니다 → "11".
DB 테이블 `turn_signal_observations`·`turn_signal_failures`도 없앴습니다. 기존 DB는 `backend/migrations/005_drop_turn_signal_observations.sql`을 실행합니다.

## 10. 사용자 웹사이트 (같은 서버에서 내보내기) 🆕 0.7.2

서버가 http뿐이라 웹사이트를 https 호스팅(Vercel 등)에 올리면 브라우저가 http API 요청을 막습니다. 그래서 API 서버가 웹사이트도 같이 내보냅니다.

- 프론트가 `npm run build`로 만든 `dist` 폴더 **안의 파일**(`index.html`, `assets/`, 아이콘 등)을 서버의 `backend/web/`에 넣습니다 (`WEB_DIST_DIR`로 바꿀 수 있음). 서버 재시작은 필요 없습니다.
- `http://<서버>:8000/` → `index.html`. `web/`에 있는 파일 주소는 그 파일, 없는 주소(`/login`, `/oauth/kakao?code=...` 등)는 `index.html`을 돌려줘서 리액트 화면 주소로 새로고침해도 열립니다.
- API 주소 `/api/v1/...`, `/gpu/...`, `/docs`, `/redoc`, `/openapi.json`, `/health`는 예전 그대로입니다 (없는 API 주소는 계속 `404` JSON). `/admin/...`은 관리자 웹입니다 ("7" 참고, 0.8.0).
- `index.html`은 `Cache-Control: no-cache`(새 빌드가 바로 반영), `assets/` 아래는 1년 캐시(파일 이름에 해시가 있으므로).
- `web/index.html`이 없으면 웹사이트 기능은 꺼진 것과 같습니다 (`/`가 `404`).
- 같은 주소에서 열리므로 웹사이트에는 CORS가 필요 없습니다. Android 앱(`https://localhost`)은 계속 `CORS_ORIGINS`에 있어야 합니다.
- 카카오 로그인 redirect_uri: `http://15.165.92.55:8000/oauth/kakao` (서버 `KAKAO_REDIRECT_URIS`와 카카오 콘솔 둘 다에 있어야 함).

## 11. GPU 워커 전용: 분석 결과에 AI 통합본 후보 넣기 🆕 0.9.0 (앱에서는 안 씀)

`POST /gpu/jobs/{job_id}/result` (워커 토큰 + `X-Lease-Token`). **결과 바깥 형식은 그대로**입니다:
`video_id`, `source_sha256`, `frames`, `fps`, `device`, `events`, (선택) `last_frame_time_sec`.
`events`에 기존 v4 적색신호 사건(`kind=red_light_review`)과 아래 후보를 섞어 넣을 수 있습니다. 하나라도 형식이 틀리면 결과 전체가 `422 invalid_request`입니다.

### 11-1. violation_v5 → 서버 형식 대응

`traffic_ai_v3`의 `events.json`(또는 `violation_v5/events.json`) `events[]` 한 건을 아래처럼 바꿉니다.

| violation_v5 `type` | 보낼 `kind` | 보낼 `type` | 보낼 `reason` |
|---|---|---|---|
| `RED_LIGHT_CANDIDATE` | `red_light_candidate` | `RED_LIGHT` | `red_signal_at_stop_line_crossing` |
| `NO_TURN_SIGNAL_CANDIDATE` | `no_turn_signal_candidate` | `NO_TURN_SIGNAL` | `turn_signal_inactive_during_lane_change` |
| `SOLID_LINE_CROSSING_CANDIDATE` | `solid_line_candidate` | `SOLID_LINE_LANE_CHANGE` | `crossed_solid_white_line` |
| `YELLOW_LINE_CROSSING_SUSPECT` (재분류 전 `CENTER_LINE_CROSSING_SUSPECT`도 허용) | `yellow_line_candidate` | `YELLOW_LINE_CROSSING` | `crossed_solid_yellow_line` |
| `SAFETY_ZONE_INTRUSION_SUSPECT` | `safety_zone_candidate` | `SAFETY_ZONE` | `region_source`가 `yellow_crossing_hatch_heuristic`이면 `hatch_pattern_at_yellow_crossing`, `white_crossing_hatch_heuristic`이면 `hatch_pattern_at_white_crossing` (V3.4.8, 백색 실선 후보가 빗금으로 들어간 경우), 그 밖(분할 영역)은 `inside_safety_zone_region` |
| `BUS_LANE_OCCUPANCY_SUSPECT` | `bus_lane_candidate` | `BUS_LANE` | `region_source`가 `blue_right_corridor_heuristic` 또는 `leftmost_lane_left_of_blue_heuristic`(V3.4.8)이면 `beside_blue_lane_boundary`, 그 밖(분할 영역)은 `inside_bus_lane_region` |
| `BLUE_LINE_CROSSING_REVIEW` | `blue_line_candidate` | `BLUE_LINE_CROSSING` | `crossed_solid_blue_line` |
| `TAIL_LIGHT_OFF_SUSPECT` | `tail_light_candidate` | `TAIL_LIGHT_OFF` | `no_red_tail_lamp_light_at_night` |
| `LANE_CHANGE_CANDIDATE` (점선 차로 변경) | **보내지 않음** | - | 위반 후보가 아님 (방향지시등 판정 재료일 뿐) |

| 서버 필드 | 값 |
|---|---|
| `video_id` | 작업의 `upload_id` |
| `scene_id` | `null` (v5에는 장면이 없음. 쓰려면 1 이상 정수) |
| `track_id` | v5 `track_id`를 **문자열로** (`142` → `"142"`, 영문·숫자·`_`·`-` 128자 이하) |
| `status` | `"REVIEW_REQUIRED"`(violation_v5 그대로) 또는 `"SUSPECTED"`. 다른 값은 거절. **서버는 둘 다 `SUSPECTED`(위반 의심)로 저장·응답** (상세 `raw`에는 보낸 값이 그대로 남음) |
| `start_sec` / `cross_sec` / `end_sec` | v5 값 그대로. `0 ≤ start ≤ cross ≤ end ≤ 1200`, `last_frame_time_sec`를 보냈으면 `end ≤ last_frame_time_sec` |
| `frame_index` | v5 `frame_index` (`frames`보다 작은 정수). 없으면 `null` (`NO_TURN_SIGNAL_CANDIDATE`는 없음) |
| `bbox` | v5 `bbox_at_confirmation` `[x1, y1, x2, y2]`. 없으면 `null` |
| `source_type` | v5 `type` 원문 |
| `limitations` | v5 `limitations` 그대로 (영문 코드 32개 이하) |
| `details` | 위에서 쓰지 않은 나머지 v5 필드 객체 (예: `boundary_class`, `direction_image`, `indicator_context`, `hatch_context`, `region_source`, `lamp_evidence`, `signal_assessment`, v5 `event_id` → `v5_event_id`). JSON 32KB 이하, NaN·Infinity 불가. **PC 로컬 경로(`evidence_preview.file` 등)는 빼 주세요** |

바깥 필드: `source_sha256` = 작업의 `sha256` (= `events.json`의 `original_source_sha256`이 같아야 함), `frames` = `summary.json`의 `frames_processed`, `fps` = `source_fps`.

클립은 서버가 원본에서 사건 앞뒤 30초로 직접 자르므로 v5의 `clips/` 영상은 보내지 않습니다.

### 11-2. 예 (전체 8종 예시는 [`docs/ai_v3/result_example_v5.json`](ai_v3/result_example_v5.json), 테스트가 이 파일을 그대로 검사함)

```json
{
  "video_id": "77bbca62-e57e-4313-8a8a-7a414c64c127",
  "source_sha256": "6f1c2a9d0b7e4c3f8a5d1e2b9c0f7a6e5d4c3b2a1f0e9d8c7b6a5f4e3d2c1b0a",
  "frames": 1800,
  "fps": 30.0,
  "device": "cuda:0",
  "last_frame_time_sec": 59.967,
  "events": [
    {
      "video_id": "77bbca62-e57e-4313-8a8a-7a414c64c127",
      "scene_id": null,
      "track_id": "215",
      "kind": "solid_line_candidate",
      "type": "SOLID_LINE_LANE_CHANGE",
      "status": "REVIEW_REQUIRED",
      "start_sec": 12.2,
      "end_sec": 13.5,
      "reason": "crossed_solid_white_line",
      "cross_sec": 12.733,
      "frame_index": 405,
      "bbox": [
        1050,
        430,
        1290,
        610
      ],
      "source_type": "SOLID_LINE_CROSSING_CANDIDATE",
      "limitations": [
        "image_plane_geometry_only",
        "boundary_identity_heuristic",
        "vehicle_ground_point_approximation",
        "no_ego_motion_or_legal_context_validation"
      ],
      "details": {
        "v5_event_id": 2,
        "boundary_class": "solid_white",
        "direction_image": "LEFT",
        "merged_hypotheses": 1,
        "indicator_context": {
          "window_counts": {
            "INACTIVE": 3
          },
          "window_start_sec": 10.733,
          "window_end_sec": 13.133,
          "full_visible_windows": 2,
          "source_sha256_verified": true,
          "assessment": "INACTIVE_EVIDENCE_REVIEW"
        }
      }
    },
    {
      "video_id": "77bbca62-e57e-4313-8a8a-7a414c64c127",
      "scene_id": null,
      "track_id": "215",
      "kind": "no_turn_signal_candidate",
      "type": "NO_TURN_SIGNAL",
      "status": "REVIEW_REQUIRED",
      "start_sec": 12.2,
      "end_sec": 13.5,
      "reason": "turn_signal_inactive_during_lane_change",
      "cross_sec": 12.733,
      "frame_index": null,
      "bbox": null,
      "source_type": "NO_TURN_SIGNAL_CANDIDATE",
      "limitations": [
        "lane_change_not_verified",
        "indicator_model_not_accuracy_validated"
      ],
      "details": {
        "v5_event_id": 3,
        "source_boundary_class": "solid_white"
      }
    }
  ]
}
```

같은 차량·같은 시각의 `SOLID_LINE_LANE_CHANGE`와 `NO_TURN_SIGNAL`은 `kind`가 달라 서로 중복으로 보지 않고 둘 다 저장됩니다.
같은 결과를 다시 보내면(같은 임대) 그대로 `200`, 내용이 다르면 `409`입니다 (기존과 같음).

## 12. GPU 워커 전용: 분석 진행률 보내기 🆕 0.9.1 (앱에서는 안 씀)

AI 팀 "도로록 GPU 분석 진행률 연동 규격 (V3.4)"의 서버 쪽입니다. 워커 V3.4가 분석 중 약 2초마다 최신 값을 보냅니다.

`POST /gpu/jobs/{job_id}/progress`

| 머리글 | 값 |
|---|---|
| `Authorization` | `Bearer <DOROROK_WORKER_TOKEN>` (claim·heartbeat와 같음) |
| `X-Lease-Token` | claim 응답의 `lease_token` |
| `Content-Type` | `application/json` |

```json
{"sequence": 25, "stage": "inference", "progress_percent": 41, "processed_frames": 900,
 "total_frames": 1800, "processing_fps": 6.94, "eta_seconds": 129.7}
```

| 필드 | 규칙 |
|---|---|
| `sequence` | 필수. 1 이상 정수. 같은 임대 안에서 증가 |
| `stage` | 필수. "2-1" 표의 워커 단계 (`downloading` … `submitting`). `server_clips`·`done`은 서버 전용이라 `422` |
| `progress_percent` | 필수. 0~95 정수 |
| `processed_frames` | 0 이상 정수 또는 `null`/생략 |
| `total_frames` | 1 이상 정수 또는 `null`/생략 |
| `processing_fps` | 0보다 큰 수 또는 `null`/생략 |
| `eta_seconds` | 0 이상 수 또는 `null`/생략 |

모르는 키는 무시합니다. 본문은 1KB까지.

| 응답 | 언제 |
|---|---|
| `204` (본문 없음) | 저장함. **또는** 지금 저장된 것보다 `sequence`가 작거나 같아서 무시함 (오래된 값) |
| `401` | 워커 토큰이 틀림 |
| `409 lease_or_result_conflict` | 임대 토큰이 틀림·만료됨, 또는 이미 끝난(결과 제출·실패) 작업의 늦은 진행률 |
| `413 body_too_large` / `422 invalid_request` | 본문이 너무 큼 / 형식 오류 |

- 같은 임대에서는 `sequence`가 커질 때만 저장하고, `progress_percent`도 줄어들지 않게 둡니다. 임대가 만료돼 작업이 다시 할당되면(새 `lease_token`) 진행률을 처음부터 다시 받습니다 (`sequence`도 1부터 다시 써도 됨).
- **진행률은 heartbeat를 대신하지 않습니다** (임대 시간을 늘리지 않음). heartbeat·result·failure 계약은 그대로입니다.
- 진행률 요청이 실패해도(`409`·`5xx`·연결 오류, 이 주소가 없는 0.9.0 이하 서버의 `404`) 워커는 분석과 결과 제출을 계속하면 됩니다.
- 결과를 받은 뒤 서버 클립 생성 중에는 서버가 `server_clips` 98, 끝나면 `done` 100으로 표시합니다.
- 저장 위치: GPU 큐 파일(`storage/gpu_queue.db`)의 `gpu_progress` 테이블 (MariaDB 변경 없음). 끝난 작업의 행은 서버가 정리합니다.

## 휴대폰에서 접속할 때

- 서버: `uvicorn app.main:app --host 0.0.0.0 --port 8000`
- `.env`의 `PUBLIC_BASE_URL`을 PC 내부 IP로 (예: `http://192.168.0.10:8000`). 그래야 `clip_url`이 휴대폰에서 열립니다.
- Android 9 이상은 http 주소를 막으므로 앱의 `network_security_config`에서 개발용으로 허용해야 합니다.
- Windows 방화벽에서 8000 포트 허용이 필요할 수 있습니다.
