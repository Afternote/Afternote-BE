# 4단계: Docker·MySQL 8.4·15시간 스케줄 준비

> **현재 구성 변경:** DB CB1 20GB + 호스트 LUKS2 및 SSM 자동 잠금 해제를 추가했다. 아래의 기존 60GB/10.3만 원/16개 계획·DB 루트 데이터 경로·DB 먼저 시작 설명보다 [최신 암호화 구성](encrypted-db-and-daily-start.md)을 우선한다. 현재 NCP 17개/약 105,653원(30일), 앱 relay 먼저 시작이다.

기준일: 2026-12-13. **운영 실행 절차가 준비된 상태이며 실제 서버 생성·설치·스케줄 활성화는 하지 않았다.** 기존 AWS 운영 스케줄과 데이터는 그대로다.

## 이번에 준비한 것

- NCP Ubuntu 24.04용 공식 Docker apt 저장소 설치, Compose plugin, 사용자 docker 그룹.
- DB 전용 MySQL **8.4.11 이미지 digest 고정**. 앱의 readiness client도 동일한 이미지 사용.
- MySQL 데이터는 DB 서버 기존 30GB 루트 디스크의 `/home/deploy/mysql/data`에 보존. 추가 NCP 디스크 없음.
- DB 사설 IP에만 3306 게시. NCP ACG에서는 기존처럼 앱 ACG에서만 접근 허용.
- root 원격 접속 제한, 비밀번호 파일, TLS 필수, utf8mb4/0900_ai_ci/UTC, SQL event OFF.
- MySQL 컨테이너 메모리 3GiB / 버퍼 풀 1536MiB / 최대 연결 150. 앱 풀 최대 80과 관리 연결 여유를 고려한 초기값이며 실제 부하로 조정한다.
- MySQL systemd 기동·종료와 앱의 인증된 SQL 접속 준비 확인.
- 별도 비활성 EventBridge/Lambda root. DB→앱 시작, 앱 종료 완료→DB 정지, 지연 이벤트와 중복 시작 방지, 실패 알림.

Docker 설치는 [공식 Ubuntu 가이드](https://docs.docker.com/engine/install/ubuntu/), 비밀번호 파일은 [공식 MySQL 이미지](https://hub.docker.com/_/mysql)의 `_FILE` 기능을 사용한다. Ubuntu 기본 mysql-server 패키지를 설치해 다른 버전으로 바뀌는 방식을 사용하지 않는다.

## 파일과 설치 시점

| 파일 | 역할 |
|---|---|
| `deploy/ncp/install-docker.sh` | Ubuntu 24.04에서 Docker·Compose 설치, app/db 호스트 역할 기록 |
| `deploy/ncp/prepare-app.sh` | 앱 호스트 Docker와 고정 MySQL client 사전 다운로드. 앱은 시작 안 함 |
| `deploy/ncp/install-mysql.sh` | DB 호스트 사설 IP 확인, 비밀번호 파일·MySQL 설정·systemd 설치 |
| `deploy/ncp/mysql-image.txt` | 조회·검증한 MySQL 8.4.11 고정 digest |
| `deploy/mysql/compose.yml` | DB 컨테이너·데이터 경로·메모리·로그·health·종료 유예 |
| `deploy/mysql/my.cnf` | 문자셋·시간대·TLS·내구성·메모리·binlog 보관 초기 설정 |
| `deploy/scripts/wait-for-mysql.py` | 앱 호스트에서 실제 DB 계정으로 TLS SELECT 1 성공 후 기동 허용 |
| `infra/terraform-ncp-scheduler/` | 준비된 비활성 EventBridge/Lambda/IAM/로그/알람 |

Terraform의 최초 SSH init은 네트워크 다운로드를 하지 않는 기존 구조를 유지한다. 앱 공인 IP가 연결되고 DB의 임시 NAT가 준비된 뒤 설치 도구를 실행한다. DB는 설치/업데이트 때만 NAT가 필요하며 평소 부팅은 캐시된 이미지와 로컬 데이터로 동작한다.

## 향후 실제 서버가 생긴 뒤의 설치 순서

아래는 이후 실행할 절차다. 지금 실행하거나 서버 생성 승인을 대신하는 명령이 아니다.

1. 운영 환경파일·키를 섞지 않고 설치 파일만 묶는다.

```bash
tar -czf /tmp/afternote-host-setup.tgz \
  deploy/ncp deploy/mysql/compose.yml deploy/mysql/my.cnf deploy/scripts/wait-for-mysql.py
```

2. 검증한 SSH 호스트 키와 기존 배포 개인키로 앱에 전송하고, DB에는 앱을 경유해 전송한다. 전체 `deploy/`를 복사하면 운영 `.env`나 비밀파일이 섞일 수 있으므로 위 허용 목록만 사용한다.
3. 앱 호스트에서 압축을 푼 경로 기준으로 실행한다.

```bash
sudo bash deploy/ncp/prepare-app.sh deploy
```

4. NCP Terraform의 유지보수 NAT를 활성화한 뒤 DB 호스트에서 실행한다. 기존 앱의 `DB_PASSWORD`와 일치하는 값을 **권한 600인 파일**로 안전하게 전달한다. 값 자체를 명령줄·로그에 넣지 않는다. `MYSQL_USER`도 앱의 `DB_USERNAME`과 일치해야 한다.

```bash
sudo bash deploy/ncp/install-mysql.sh /safe/path/app-db-password 10.60.2.10 deploy
```

root 비밀번호는 최초 설치 때 DB 호스트에서 자동 생성한다. 재실행 시 기존 비밀번호/데이터를 덮어쓰지 않는다. 기존 데이터에 비밀번호 파일이 없거나 설정이 달라지면 자동 초기화/교체하지 않고 실패한다. 비밀번호 파일은 보호된 별도 보관·복구 절차에 포함한다.

5. DB에서 MySQL 8.4·health·TZ·문자셋·접근 제한을 확인하고 기존 도구로 전체 백업을 복원한다. 새 `afternote` DB는 테이블이 없는 상태이므로 기존 복원 도구의 빈 대상 검사와 호환된다. 관리자 접속은 컨테이너 내부 로컬 socket, 원격 복원은 권한 있는 DB 계정과 앱 경유 경로를 사용한다.
6. 정상 기동·재기동과 이미지 캐시를 확인한 뒤 유지보수 NAT를 비활성화한다. DB가 운영 S3에 직접 업로드할 경로를 추가하지 않는다. 백업은 앱 호스트가 DB에서 읽고 기존 AWS S3로 암호화 전송하는 후속 운영 절차를 사용한다.

## 부팅·종료

DB systemd `afternote-mysql.service`는 Docker 다음에 시작해 MySQL health를 기다린다. OS 종료 시 MySQL에 SIGTERM과 90초 종료 유예를 준다. Docker timeout은 무한 대기가 아니므로 실제 데이터 규모에서 정상 종료 시간을 반드시 측정한다. 스케줄러는 별도의 NCP 강제 정지 API로 전환하지 않는다.

앱 설치는 `/etc/afternote/role=app`과 `~/deploy/.mysql-client-image`를 기록한다. 배포 및 systemd ExecStartPre에서 DB 주소·계정·비밀번호를 읽어 캐시된 client로 TLS SELECT 1을 실행한다. 실패하면 앱 시작을 막고 systemd가 재시도한다. VM RUN 상태만으로 MySQL이 준비됐다고 처리하지 않는다.

기존 AWS 호스트에는 역할 파일이 없으므로 새 SQL gate가 추가 네트워크 요청을 하지 않고 기존 앱 기동 동작을 유지한다. NCP 앱은 MySQL 접속 성공 이후에도 기존 Compose의 Redis/app health를 확인한 다음 nginx가 시작된다.

## 스케줄러 준비 상태

[스케줄러 상세 문서](../../infra/terraform-ncp-scheduler/README.md)를 따른다. 현재 `enabled=false`이고 기존 AWS 스케줄은 수정하지 않았다. 서버가 없으므로 실제 ID와 IP는 아직 빈 값이다.

기존 NCP API 키 두 개를 향후 SSM SecureString에 보관해 Lambda가 읽는다. Terraform은 키 값 대신 Parameter 이름만 관리한다. 새 계정이나 새 API 키 발급은 이번 구성의 필수 조건이 아니다.

KST 12:00~다음 날 03:00으로 15시간 제어 요청을 준비했다. 부팅·종료 대기 시간 때문에 실제 서비스 이용 시간과 과금 시간이 정확히 15시간인 것은 아니다. AWS 측 Scheduler/Lambda/SSM/로그 등의 사용료는 기존 NCP 기본 약 10.3만 원 견적과 별도다.

## 검증 범위

로컬에서는 가짜 데이터만 사용한다. NCP start/stop과 실제 AWS 스케줄/SSM/SNS 호출은 테스트에서 모두 대체한다.

```bash
python3 scripts/ncp/test_bootstrap.py
python3 scripts/ncp/validate_mysql.py
python3 scripts/ncp/integration_mysql.py
python3 -m unittest discover -s infra/terraform-ncp-scheduler/tests -p 'test_*.py'
terraform -chdir=infra/terraform-ncp-scheduler validate
terraform -chdir=infra/terraform-ncp-scheduler test -no-color
```

로컬 MySQL 테스트는 실제 고정 이미지·my.cnf·secret-file 설정을 사용해 TLS 인증, charset/UTC, SQL event OFF, 정상 종료·재기동 후 데이터 보존을 확인한다. macOS 파일시스템과 달리 Linux는 대소문자를 구분하므로 테스트 데이터 경로만 폐기 가능한 Docker named volume으로 대체한다. 실제 NCP에는 추가 볼륨을 만들지 않는다.

Ubuntu VM의 apt 설치·systemd 실제 부팅·NCP 전원 제어·운영 데이터 복원·알림 실수신은 아직 검증하지 않았다. 실제 생성 뒤 해당 순서로 확인해야 하며, 기존 AWS 쓰기/배치 중단과 최종 데이터 전환이 끝나기 전에는 NCP production 앱·스케줄을 활성화하지 않는다.

검증 결과: SQL readiness 회귀 7개, 스케줄러 실행 회귀 18개, Terraform mock plan 3개 통과. 실제 로컬 MySQL 이미지로 TLS cipher·원격 root 거부·재기동 데이터 보존까지 통과했다. Compose 모델, ShellCheck와 workflow actionlint도 확인했다. 테스트는 생성한 고유 이름의 로컬 컨테이너/볼륨/네트워크를 정리했다.
