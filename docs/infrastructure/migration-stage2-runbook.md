# AWS ↔ NCP 이전 도구와 배포 환경 준비

## 범위

2단계는 코드·도구 준비다. 운영 배포, Secret 등록, DB 백업·복원, EventBridge 변경, DNS 변경, NCP 자원 생성은 자동 실행하지 않는다. 로컬 Docker 테스트는 폐기 가능한 가짜 데이터만 사용한다.

NCP Terraform 생성·g3a/SSD 30GB 검증과 AWS 복귀용 Private Subnet 변경은 다음 인프라 단계다. 현재 AWS Terraform 상태와 S3 관련 자원은 수정하지 않는다.

## 먼저 할 설정: GitHub Environments

`aws-production`, `ncp-production`을 만들고 각각 아래를 등록한다. 기존 Repository Secret을 일괄 덮어쓰지 않는다. 이 문서는 등록 절차이며 이번 작업에서 GitHub 설정을 실제로 바꾸지 않는다.

| 위치 | 이름 | 내용 |
|---|---|---|
| Repository variable | `ACTIVE_DEPLOY_ENVIRONMENT` | 자동 main 배포 대상. **전환 준비가 끝날 때만** `aws-production` 또는 `ncp-production` 설정 |
| Repository variable | `DOCKER_IMAGE_REPOSITORY` | `hwanggyuun/afternote-server` |
| Repository secrets | `DOCKER_USERNAME`, `DOCKER_PASSWORD` | 기존 DockerHub 로그인용 값 유지 |
| Environment variable | `DEPLOY_ENVIRONMENT_ID` | 해당 Environment 이름과 정확히 일치 |
| Environment variable | `EXPECTED_DB_HOST` | 환경파일 DB_URL 안의 실제 DB 호스트. AWS는 RDS endpoint, NCP는 DB 사설 주소 |
| Environment variable | `TLS_RENEW_ENABLED` | 실제 DNS를 서비스하는 환경은 `true`. DNS 전환 전 NCP는 `false` |
| Environment secrets | `DEPLOY_HOST` | 해당 앱 서버의 **공인 IPv4** |
| Environment secrets | `DEPLOY_USER`, `DEPLOY_SSH_KEY` | 해당 서버 전용 SSH 접속 정보 |
| Environment secret | `DEPLOY_HOST_FINGERPRINT` | 신뢰된 경로로 검증한 SSH SHA256 호스트 지문 |
| Environment secret | `DEPLOY_ENV_FILE` | 환경별 production.env 전체. 기존 JWT/ChaCha20/S3 설정 보존 |
| Environment secrets | `APP_BASE_URL`, `CERTBOT_EMAIL` | 기본 `https://afternote.kro.kr` 및 인증서 담당 메일 |
| Environment secrets | `CONTRACT_TEST_EMAIL`, `CONTRACT_TEST_PASSWORD` | 계약 검증용 계정 |

환경파일 등록 명령은 **실제 GitHub Secret을 변경**하므로 준비가 끝났을 때만 실행한다.

```bash
./scripts/push-deploy-env-secret.sh aws-production deploy/production.env
./scripts/push-deploy-env-secret.sh ncp-production /safe/path/ncp-production.env
```

새 workflow는 `DEPLOY_ENV_FILE`이라는 별도 Secret 이름을 사용한다. 기존 Repository `DEPLOY_PRODUCTION_ENV`가 NCP에 잘못 적용되지 않게 하고, 대상 DB 호스트도 검사한다. 환경 미설정 시 배포는 실패하며 기존 EC2 Secret으로 암묵적으로 돌아가지 않는다. **main에 반영하면 이 workflow가 적용되므로, 배포 활성화 시점을 별도로 정해야 한다.**

## 배포 동작

- push main: `ACTIVE_DEPLOY_ENVIRONMENT`만 배포. 전역 concurrency로 전환 중 중복 배포를 직렬화한다.
- 수동 실행: `target`으로 환경 지정 가능. `skip_build=true`면 해당 저장소의 `repository@sha256:...`를 반드시 지정한다.
- production workflow는 실제 운영 기동용이다. 새 NCP production 앱을 올리는 것은 원본 AWS의 쓰기·배치·자동 재기동을 중단한 최종 전환 시점에 수행한다. 두 production 앱을 동시에 켜서 복원한 알림 큐를 처리하지 않는다. 사전 앱 검증은 아래 격리 Compose를 사용한다.
- 빌드는 커밋 SHA 태그를 push하고, 실제 배포에는 이미지 digest를 기록한다. `latest`를 다시 pull하는 방식으로 롤백하지 않는다. `REDIS_IMAGE`도 원본에서 확인한 repository@sha256 digest로 환경파일에 고정한다. Redis 패치 버전/AOF 호환성을 유지하기 위해 필수다.
- `.env`는 필수이며, Secret 누락 시 서버에 남은 파일을 재사용하지 않는다. 이전 설정은 호스트의 권한 제한 `.deploy-backups/`에 보관한다. 원격 임시 환경파일과 runner 환경파일은 정리한다.
- Docker와 Compose는 사전 설치되어 있어야 한다. NCP 초기 설치는 다음 인프라 단계에서 준비한다.
- Compose는 Redis health → 앱 DB/Redis health → nginx 순서로 시작한다. systemd가 부팅 시 재시도하고 종료 시 Compose를 정상 정지한다. 리눅스 재부팅·실제 NCP 시작/정지는 다음 단계에서 검증한다.
- 앱 로그는 json-file 10MB × 3개로 제한한다. 기존 CloudWatch 앱 로그 수집은 이 새 Compose가 배포된 시점부터 중단된다. Sentry는 유지하며 NCP 로그 수집·보관은 인프라 단계에서 정한다.
- DNS 전환 전 NCP에 기존 도메인 인증서를 안전하게 복사하거나 별도 인증서 발급 절차가 필요하다. 자동 certbot webroot 발급은 DNS가 AWS를 가리키는 동안 새 NCP에서 성공하지 않는다. 인증서 없이 self-signed만 있으면 TLS smoke 검증은 정상적으로 실패한다.
- `TLS_RENEW_ENABLED=false`에서는 대상 호스트의 갱신 timer를 비활성화한다. DNS 전환 후 `true`로 설정하고 재배포해 갱신·timer를 활성화한다.
- smoke는 `curl --resolve`로 선택된 공인 IP를 직접 검증해 전환 전 AWS를 잘못 검사하지 않는다.
- 계약 테스트는 데이터를 변경할 수 있다. 수동 실행에서는 `run_contract=false`가 기본이며 DNS 전환 후 명시적으로 켠다. 자동 실행 및 명시적 계약 테스트는 DNS가 선택된 서버만 가리키는지 검사한 뒤 수행한다.

## MySQL 도구

필요 도구: Python 3.9+, MySQL **8.4** mysql/mysqldump, [age/age-keygen](https://github.com/FiloSottile/age). 백업/복원 호스트의 임시 디스크에는 평문 작업 파일이 잠시 생긴다. 권한 제한 TemporaryDirectory를 사용하고 종료 시 지우며 최종 산출물은 암호화한다. 작업 호스트 디스크와 임시 공간을 먼저 확인한다.

`deploy/migration/*.example.json`을 복사해 source/target 연결파일을 만든다. 실제 JSON과 백업은 gitignore 대상이다. 비밀번호는 JSON에 넣지 않고 `password_env`가 가리키는 환경변수에 제공한다. 파일을 shell `source`로 실행하지 않는다.

- Private DB는 기존 앱 호스트 또는 검증된 SSH 터널을 통해 접속한다. DB public 접속을 열지 않는다.
- 기본 `ssl_mode=REQUIRED`로 TLS 사용. 신뢰 CA가 있으면 `ssl_ca`와 VERIFY_CA/VERIFY_IDENTITY를 검토한다. 터널의 localhost와 DB 인증서 호스트 이름 차이를 고려한다.
- source는 SELECT·메타데이터/덤프에 필요한 권한, target은 별도 스키마 생성·복원 권한을 준비한다. 시스템 DB/IAM/관리 사용자·권한은 덤프 대상이 아니다.
- 앱 쓰기·스케줄러·DDL 변경을 멈춘 후 최종 백업한다. `--writes-paused`는 운영자가 이를 수행했다는 확인이며 도구가 운영 서비스를 중단하는 것은 아니다.
- 현재 지원 범위는 MySQL 8.4, InnoDB base table. view/trigger/routine/event가 생기면 도구가 거부하므로 이전 전에 지원 범위를 확장한다.

```bash
# 비밀번호 환경변수와 연결파일은 별도로 안전하게 준비한다.
mkdir -p migration-backups
age-keygen -o /safe/path/migration-identity.txt
age-keygen -y /safe/path/migration-identity.txt

# 데이터 내용은 출력하지 않고 스키마·행 수·행 내용 해시를 저장한다.
python3 scripts/migration/mysql.py inventory \
  --connection deploy/migration/source.json --output migration-backups/source-inventory.json

# 실제 쓰기 중단 이후에만 실행. AGE_RECIPIENT에는 위에서 얻은 공개키를 넣는다.
python3 scripts/migration/mysql.py backup \
  --connection deploy/migration/source.json --writes-paused \
  --recipient "$AGE_RECIPIENT" --output migration-backups/mysql.tar.gz.age

# role=restore-target, 빈 DB, event_scheduler=OFF, 정확한 대상 확인이 필수다.
# 연결파일이 localhost:23306/afternote인 경우의 예시.
python3 scripts/migration/mysql.py restore \
  --connection deploy/migration/target.json \
  --archive migration-backups/mysql.tar.gz.age \
  --identity /safe/path/migration-identity.txt \
  --sha256 "$(cat migration-backups/mysql.tar.gz.age.sha256)" \
  --confirm-target 127.0.0.1:23306/afternote

python3 scripts/migration/mysql.py verify \
  --connection deploy/migration/target.json --expected migration-backups/source-inventory.json
```

백업 안에는 SQL과 manifest가 함께 암호화되어 있다. 복원 시 체크섬과 복호화를 먼저 완료한 후 쓰기를 시작하고, 끝나면 스키마·행 수·전체 행 내용 해시를 비교한다. 기존 테이블을 자동 삭제하지 않는다. 실패하면 부분 복원된 전용 대상은 원인 조사 후 별도 재준비해야 하며 즉시 서비스하지 않는다. 원본과 동일한 서버 UUID/DB에 복원하지 못하게 검사한다.

manifest inventory와 dump는 서로 다른 DB 연결이다. 백업 전후 해시 비교만으로 동시 쓰기를 완전히 배제할 수는 없으므로 최종 이전에는 쓰기/DDL 중단이 필수다. 전환 전에 임시 결과만으로 계산한 중단 시간을 약속하지 않는다.

## Redis 도구

[Redis 7의 multipart AOF](https://redis.io/docs/latest/management/persistence/) 전체와 RDB를 함께 보존한다. AOF가 켜진 대상에 RDB 하나만 복사하는 방식은 사용하지 않는다. 절대 만료시간을 보존하므로 이전 중 자연스럽게 만료된 세션은 되살아나지 않는다.

- 먼저 앱 쓰기를 멈추고 Redis를 정상 종료한다. 이 도구는 운영 컨테이너를 자동으로 정지하지 않는다.
- Redis 7.4의 `/data` named volume만 지원. 양쪽 정확한 Redis 패치 버전도 일치해야 한다.
- helper 컨테이너는 원본 볼륨을 읽기 전용·network none으로 열고, 대상은 **정지 상태이며 비어 있는 볼륨**만 허용한다. FLUSHALL이나 기존 파일 삭제는 하지 않는다.
- Docker 컨테이너/볼륨 이름을 직접 확인한다. 고정 운영 이름을 추정하지 않는다. 원본·대상에서 동시에 컨테이너를 시작하는 작업을 금지한다.

```bash
python3 scripts/migration/redis.py backup --container afternote-redis \
  --recipient "$AGE_RECIPIENT" --output migration-backups/redis.tar.gz.age

python3 scripts/migration/redis.py restore --container TARGET_REDIS_CONTAINER \
  --archive migration-backups/redis.tar.gz.age --identity /safe/path/migration-identity.txt \
  --sha256 "$(cat migration-backups/redis.tar.gz.age.sha256)" \
  --confirm-volume EXACT_TARGET_VOLUME_NAME
```

복원 후 앱보다 Redis를 먼저 시작하고 DBSIZE·대표 자료형 값·만료 시각·AOF 로딩/쓰기 상태를 검사한다. 운영 전환에서는 키/토큰 내용을 로그에 남기지 않는다. 현재 원본 키는 0개이지만 향후 세션 이전에도 같은 절차를 사용한다.

## 격리 리허설

1. `deploy/rehearsal.env.example`을 gitignored `deploy/rehearsal.env`로 복사해 전용 DB 비밀번호, 앱 이미지 digest, 원본 Redis digest를 설정한다. **SchedulingConfig가 포함된 새 앱 이미지**가 필요하다. 예전 운영 이미지는 새 스케줄링 비활성화 옵션을 인식하지 못한다.
2. Compose 명령에 아래 env-file과 file 인수를 항상 함께 사용한다.

```bash
docker compose --env-file deploy/rehearsal.env -f deploy/rehearsal/compose.yml --profile app pull
docker compose --env-file deploy/rehearsal.env -f deploy/rehearsal/compose.yml up -d mysql
docker compose --env-file deploy/rehearsal.env -f deploy/rehearsal/compose.yml create redis
```

3. MySQL 127.0.0.1:23306의 `afternote`에 백업 복원·manifest 검증. root 또는 명시적 복원 계정 사용. 앱 계정으로 운영 관리 권한을 재사용하지 않는다.
4. Redis 대상 컨테이너·볼륨을 inspect하고 정지/빈 볼륨에 복원한 뒤 Redis만 시작한다.
5. 앱을 켜기 **전에** 순수 데이터 이전 일치를 확인한다. 이후 앱 초기화·스키마 migrator가 격리 복사본을 변경할 수 있다.

```bash
docker compose --env-file deploy/rehearsal.env -f deploy/rehearsal/compose.yml --profile app up -d
curl --fail http://127.0.0.1:18080/actuator/health
```

모든 컨테이너는 `internal: true` 네트워크만 사용하고 포트는 loopback에만 게시한다. 앱에 운영 환경파일을 넘기지 않으며 메일은 localhost 폐쇄 포트, Firebase/Sentry는 빈 설정, S3/Gemini/Google은 무효 자격증명을 사용한다. 스케줄링은 꺼진다. JWT/ChaCha20 키는 기존 데이터 검증에 필요한 경우에만 안전하게 제공한다. Docker 호스트 자체를 신뢰하는 로컬/관리용 리허설 구성이다.

앱 CRUD·로컬 로그인은 복사본에서 검사할 수 있다. 실제 소셜 로그인·메일·푸시·Gemini·S3 업로드는 이 격리 구성에서 성공하지 않는다. 이후 제한된 별도 테스트 자원으로 연결 검증한다. S3는 AWS에 유지하므로 실제 파일 복사는 없다.

역방향 연습은 NCP 복사본을 source로 백업하고 AWS 측 **새 빈 전용 DB/Redis 볼륨**을 target으로 복원한다. 기존 운영 DB를 덮어쓰는 연습은 하지 않는다. 실제 전환 이후 새 데이터가 생겼으면 DNS만 원복하지 말고 최신 데이터의 역방향 이전을 수행한다.

## 검증 명령

```bash
python3 scripts/migration/test_migration.py
python3 scripts/migration/validate_compose.py
python3 scripts/migration/integration_test.py
./gradlew standardTest --no-daemon
```

integration_test는 임시 MySQL 2대에서 정방향/역방향 복원과 내용 변조를 확인하고, 임시 Redis에서 multipart AOF/값/절대 만료시간을 확인한다. 종료 시 고유 이름의 테스트 컨테이너·볼륨·네트워크를 제거한다. age/age-keygen과 로컬 Docker가 필요하며 AWS/NCP Secret을 사용하지 않는다. GitHub `Migration validation` workflow도 같은 검증을 실행한다.

이 검증은 실제 운영 데이터 복원, NCP 연결·성능, Linux systemd 부팅, EventBridge NCP 제어, 인증서 이전 완료를 의미하지 않는다. 이 항목들은 다음 단계에서 순서대로 검증한다.

## 2026-12-11 로컬 검증 결과

- `./gradlew clean standardTest --no-daemon`: **570개 성공, 실패/오류/스킵 0**. 오래된 build 산출물 파일 읽기에서 지연된 실행은 종료하고 클린 빌드로 재검증했다.
- Python 안전성 회귀: **11개 성공**.
- 임시 Docker MySQL 정방향→역방향 복원: 성공. 한글·바이너리·NULL·소수·DATETIME 정밀도·빈 테이블 보존, 내용 변경 검출, 잘못된 체크섬과 기존 데이터 덮어쓰기 거부 확인.
- 임시 Docker Redis: multipart AOF와 값·절대 만료시각 보존, 실행 중 컨테이너/비어 있지 않은 볼륨 거부 확인.
- 테스트를 internal 네트워크에서도 반복했고 Redis 컨테이너에 외부 default route가 없음을 확인했다. 테스트 컨테이너·볼륨·네트워크는 정리했다.
- Compose 모델 격리/무효 외부 자격증명/로그 제한, actionlint, ShellCheck, git diff whitespace 검사 통과.
- 실제 AWS/NCP 운영 배포·Secret 등록·인프라 변경·운영 데이터 백업/복원은 수행하지 않았다. GitHub에서의 실제 workflow 실행 검증은 환경 등록 이후에 진행한다.
