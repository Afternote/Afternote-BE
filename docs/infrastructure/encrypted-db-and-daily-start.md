# DB 데이터 암호화 + 매일 자동 시작 준비

> **진행 상태:** 2026-12-13 NCP compute 17개 생성 완료. AWS scheduler root는 미적용이다. 이후 LUKS 초기화·Docker/MySQL 설치·키 등록·실제 재부팅 검증을 완료했다. 호스트 검증 결과(실행별 로컬 기록). 생성 결과(실행별 로컬 기록). 아래의 미실행 표현은 해당 설계 작성 당시 기준이며, 남은 설치 절차는 계속 유효하다.

2026-12-13 최신 구성. 이전 60GB/약 10.3만 원안 대신 **루트 총 60GB + DB 데이터 20GB = 80GB**를 사용한다. **apply·서버 생성·SSM 키/Activation 등록·디스크 포맷·DNS 변경은 실행하지 않았다.**

## 구성과 비용

앱/DB VM은 각각 c2-g3a 2 vCPU/4GiB, Ubuntu 24.04, 기존 AWS S3 유지다. 추가 CB1 20GB를 DB에 연결하고, 호스트에서 LUKS2 → ext4로 초기화한다. `/home/deploy/mysql` 전체를 이 볼륨에 마운트해 MySQL 데이터·binlog·쿼리 임시 파일·MySQL 비밀번호 파일을 보관한다. 앱/DB 루트 디스크, 앱 Redis, Docker 호스트 로그 전체를 암호화하는 구성은 아니다.

| 항목 | 30일, 하루 15시간, 부가세 포함 |
|---|---:|
| 기존 NCP 기본 구성 | 103,118.4원 |
| 추가 디스크: 20 × 0.16원 × 720시간 × 1.1 | 2,534.4원 |
| NCP 기본 합계 | **105,652.8원** |
| 31일 같은 구성 | **109,174.56원** |

디스크는 정지 시간에도 과금된다. LUKS 라이선스 비용은 없다. AWS S3/CloudFront/백업·트래픽·임시 NAT·Lambda/Scheduler/로그·SSM/KMS 사용료는 별도다. SSM Standard Parameter/표준 처리량 API에는 별도 Parameter Store 요금이 없고, 외부 서버 Run Command는 2026-09-30 이후 **$0.002/호출**이므로 정상 하루 1회는 30일 **$0.06**다. 재시도/수동 명령은 추가된다. [AWS 요금표](https://aws.amazon.com/systems-manager/pricing/), [NCP 디스크 요금](https://www.ncloud.com/api-cms/service-product/static/blockStorage)

NCP 기본 스토리지 암호화는 KVM 3세대에서 미지원이다. 이번 방식은 그 옵션을 켜는 것이 아니라 Ubuntu에서 직접 운영하는 LUKS다. [NCP 지원 범위](https://guide.ncloud-docs.com/docs/server-storage-modify-vpc)

## 자동 시작 흐름

```text
12:00 KST EventBridge → Lambda
  1. 원래 AWS 두 스케줄이 비활성인지 확인
  2. NCP 앱 VM 시작 → RUN 확인 (SSM relay가 인터넷에 연결)
  3. NCP DB VM 시작 → RUN 확인 (DB는 계속 private/NAT 없음)
  4. 앱 SSM managed-node ID/IP/IAM 역할/Online 상태 확인
  5. 고정 SSM Document 실행 (키·임의 shell 인자 없음)
  6. 앱 relay가 SSM SecureString의 키를 메모리로 조회
  7. 앱 → 사설 DB SSH: 전용 키/호스트 지문/forced command
  8. DB가 stdin 키로 승인된 UUID 볼륨 열기 → mount → MySQL 시작
  9. 앱 SQL 준비 검사 통과 → HTTPS health UP 확인

03:00 KST → 앱 VM 정상 정지 완료 → DB VM 정상 정지 완료
```

앱 VM이 DB보다 먼저 켜지지만 애플리케이션은 DB 준비 검사에서 기다린다. Lambda 자체는 SSH나 private DB에 접속하지 않고 LUKS 키도 조회하지 않는다. NCP용 상시 NAT와 별도 relay VM은 필요하지 않다. SSM Agent는 앱의 인터넷 연결로 AWS와 통신한다.

## 보호 조건

- MySQL Docker restart는 `no`. systemd가 재시작을 관리한다. Docker가 부팅 때 암호화 mount 검사를 우회해 DB를 띄우지 못한다.
- MySQL ExecStartPre는 승인된 LUKS UUID → mapper → 실제 mount를 확인한다. 실패하면 기동 실패/재시도하며 평문 루트 경로에 DB를 만들지 않는다.
- 자동 unlock은 **포맷 명령이 없다**. 최초 initialize만 운영자가 확인한 `/dev/disk/by-id/...` 20GB 빈 전체 디스크를 두 번 지정해 실행한다. 기존 서명/파티션/데이터가 있으면 거부한다.
- 키는 256비트 무작위 hex이며 SSM SecureString에 저장한다. Terraform/state/Lambda 환경변수/SSM 명령 인자/SSH 인자/일반 파일에 넣지 않는다. 복호화된 값은 프로세스 메모리·SSH stdin으로만 전달한다. 두 호스트의 비암호화 swap은 금지하고 key helper의 core dump를 비활성화한다.
- 앱 SSM role의 Parameter 읽기는 해당 LUKS key만 허용한다. Agent용 임시 AWS 자격증명은 앱 root 전용 경로에 보관되고 갱신된다. NCP API 키나 기존 S3 업로드 키를 재사용하지 않는다.
- DB의 전용 `cryptunlock` SSH 공개키는 앱 사설 IP에서만 허용하며 고정 root helper `unlock`만 sudo 가능하다. 일반 root shell 권한은 주지 않는다. 앱은 DB SSH 호스트 키를 미리 고정한다.
- 앱 root/배포 사용자(Docker/sudo 권한)가 탈취되면 키 조회·DB 접근이 가능하다. 이 설계는 실행 중인 앱 침해를 막는 기능이 아니라 DB 데이터 디스크 사본의 단독 유출을 방어한다. SSM Agent 자격증명도 보안 자산으로 취급한다.
- 키를 잃으면 볼륨/스냅샷을 복원할 수 없다. 키·LUKS header 복구 보관과 암호화 DB 백업/복원 절차를 별도로 검증한다. 키를 자동 재생성/덮어쓰기하지 않는다.

## 파일과 생성 계획

- NCP root: 추가 `ncloud_block_storage.db_data` 20GB CB1, 반환 보호/`prevent_destroy`. **17 add / 0 change / 0 destroy** 실제 계정 plan 통과. `storage_plan.encryption_managed_by_terraform=false`: cloud volume과 별도로 호스트 스크립트가 암호화를 관리함을 표시한다. 실제 설치 완료 여부는 호스트 검증 기록을 확인한다.
- AWS scheduler root: 기존 13개 + relay IAM role/관리 정책 연결/키 접근 정책/고정 SSM Document 4개 = **17 add / 0 change / 0 destroy** 실제 계정 plan 통과. 스케줄과 Lambda는 비활성 기본값. `unlock_relay_managed_id`가 없으면 활성화 불가.
- `deploy/ncp/db-volume.py`: 최초 initialize, idempotent unlock/mount, MySQL 시작 전 check.
- `deploy/ncp/install-db-encryption.sh`: DB root helper와 제한 SSH 계정 준비. 포맷하지 않음.
- `deploy/ncp/install-unlock-relay.sh`: 앱 SSM Agent·전용 SSH 키·relay 준비. AWS 등록하지 않음.
- `deploy/ncp/register-unlock-relay.py`: 한 번의 SSM Activation JSON을 stdin으로 받아 앱 등록. activation code는 등록 도구의 일시적 인자로 사용되지만 로그/파일로 저장하지 않음.
- `scripts/ncp/create_luks_parameter.py`: 미래에 명시 실행할 키 최초 등록 도구. 무작위 생성값을 공식 AWS SDK로 전송하며 기존 key는 덮어쓰지 않음. boto3가 있는 격리 Python 환경에서 실행.

## 실제 생성 이후 실행할 순서 — 이번에는 실행하지 않음

아래는 미래 작업 절차다. 지금 로컬에서 호스트 설치 스크립트를 실행하지 않는다.

1. NCP 새 plan 재검토/apply, scheduler root는 `enabled=false`로만 준비한다. 실제 NCP ID/IP를 기록한다.
2. DB 초기 Docker/cryptsetup 설치 시간에만 NAT를 연결한다. 앱/DB에 `install-docker.sh`로 역할을 먼저 설정하고 Ubuntu 패키지 설치를 준비한다. 두 호스트에서 swap이 없음을 확인한다.
3. 기존 운영자 AWS 프로필로 `python3 scripts/ncp/create_luks_parameter.py`를 한 번 실행한다. **AWS 서울 → Systems Manager → Parameter Store**에서 `/afternote/ncp/mysql/luks-key`가 Standard/SecureString인지 확인한다. 값을 화면에 표시하지 않는다.
4. 앱에서 `sudo bash install-unlock-relay.sh`를 실행한다. 생성된 `/etc/afternote/unlock-ssh-key.pub` **공개키만** DB에 복사하고, DB에서 `sudo bash install-db-encryption.sh 공개키파일`을 실행한다. 개인키는 앱 root 전용으로 둔다.
5. SSH 호스트 지문을 신뢰 경로로 확인하고 앱의 `/etc/afternote/db-known-hosts`에 `10.60.2.10 ssh-ed25519 ...` 형식의 DB 호스트 공개키를 root 소유로 고정한다. 네트워크에서 처음 받은 키를 검증 없이 신뢰하지 않는다.
6. NCP Storage에서 Terraform 출력의 `db_data_volume_id`와 DB 디바이스를 대조한다. `lsblk`/udev로 안정적인 `/dev/disk/by-id/...`를 확인한다. 장치 이름을 `/dev/vdb`라고 추정하지 않는다.
7. 운영자 AWS CLI의 `get-parameter --with-decryption --query Parameter.Value --output text` 출력을 **직접 SSH 파이프**로 보내 DB root helper의 `initialize DEVICE DEVICE` stdin에 전달한다. 운영자 SSH의 ProxyJump로 앱을 거쳐 DB에 접속하며 key를 로컬/DB 파일이나 shell 변수에 쓰지 않는다. 아래 명령은 템플릿이며 실제 APP_IP/DEVICE/SSH 키·지문을 확인한 뒤 사용한다.

   ```bash
   aws --profile afternote-pm --region ap-northeast-2 ssm get-parameter \
     --name /afternote/ncp/mysql/luks-key --with-decryption \
     --query Parameter.Value --output text \
     | ssh -T -J deploy@APP_IP deploy@10.60.2.10 \
       'sudo -n /usr/local/sbin/afternote-db-volume initialize /dev/disk/by-id/DEVICE /dev/disk/by-id/DEVICE'
   ```

   빈 디스크만 초기화한다. `/home/deploy/mysql`에 기존 평문 데이터가 있으면 거부하며 별도 백업/복원으로 이전한다. 포맷 도중 중단된 경우 재포맷으로 자동 복구하지 않는다.

8. 암호화 mount가 확인된 뒤 기존 `install-mysql.sh`를 실행한다. 비밀번호 입력 파일은 `/run` 등 tmpfs에 제한 권한으로 전달하고 설치 후 제거한다. MySQL secrets/data는 암호화 mount 안에 생성된다.
9. 운영자 AWS CLI에서 **registration limit 1**의 SSM activation을 만들고 응답 JSON을 SSH stdin으로 앱의 `sudo python3 /usr/local/sbin/afternote-register-relay`에 바로 전달한다. IAM role은 scheduler output `unlock_setup.activation_iam_role` (`afternote-ncp-unlock-relay`)다. Activation secret을 Terraform이나 GitHub에 넣지 않는다. 예시:

   ```bash
   aws --profile afternote-pm --region ap-northeast-2 ssm create-activation \
     --iam-role afternote-ncp-unlock-relay --registration-limit 1 \
     --default-instance-name afternote-app --output json \
     | ssh -T deploy@APP_IP 'sudo -n python3 /usr/local/sbin/afternote-register-relay'
   ```

   운영자에게 `ssm:CreateActivation`과 해당 역할 `iam:PassRole` 권한이 필요하다. 권한이 없을 때만 계정 관리자에게 요청한다. 기존 활성화에 다른 서버를 중복 등록하지 않는다.

10. AWS **Systems Manager → Fleet Manager/Managed nodes**에서 앱 node `mi-...`가 Online이고 IP `10.60.1.10`/IAM role이 맞는지 확인한다. scheduler 로컬 tfvars의 `unlock_relay_managed_id`에 입력한다. Agent 등록은 영구 API 키 새 발급이 아니라 갱신되는 임시 자격증명 사용이다. [Agent 인증 동작](https://docs.aws.amazon.com/systems-manager/latest/userguide/ssm-agent-technical-details.html)
11. 앱에서 fixed relay를 실행해 정상 mount를 확인한다. MySQL unit/Compose를 설치한 후 **실제 DB 재부팅 후 잠긴 상태 → relay unlock → 기존 데이터 유지**까지 검증한다. NAT를 제거한 상태에서도 성공해야 한다. 앱 먼저 부팅하면 DB 준비 검사에서 대기/재시도하는지도 확인한다.
12. 전체/역방향 데이터 복원·일일 백업·TLS/배포 SSH 경로·알림을 검증한다. 최종 전환 때 기존 AWS 쓰기/스케줄을 중단하고 DNS 전환 후에만 NCP scheduler를 활성화한다. 첫 03시 종료/12시 재시작을 관찰한다.

## 검증 범위

Python 안전성/스케줄 테스트와 Terraform mock plan은 실제 디스크 포맷·AWS/NCP 제어 없이 실행한다. 로컬 MySQL 컨테이너는 TLS/정상 정지·재시작 데이터 보존을 확인한다. LUKS 컨테이너 검사는 호스트 block device/privileged 권한 없이 일회용 일반 파일에서 헤더 생성·정상 키 승인·다른 키 거부만 확인한다. **실제 NCP 디바이스 마운트·systemd 부팅·제한 SSH 키 중계·정상 재부팅 데이터 보존은 검증 완료**했다. SSM Agent 등록/권한 갱신·실제 Run Command·스케줄 제어는 아직 검증 전이며 운영 전환 완료로 간주하지 않는다.
