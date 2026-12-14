# NCP 15시간 운영: 기존 AWS EventBridge 기반 제어 준비

**최신 암호화 구성:** [자동 잠금 해제 문서](../../docs/infrastructure/encrypted-db-and-daily-start.md). 시작 순서는 앱 relay → DB VM → SSM 고정 명령으로 LUKS 열기 → MySQL/HTTPS 준비 확인이다. 기본값은 비활성이며 relay managed-node ID 없이는 활성화할 수 없다. 운영 적용 후에는 Lambda 직렬화를 위한 DynamoDB lease를 포함해 18개 리소스를 관리한다.

이 root는 NCP 운영 전환에 적용했다. 기존 AWS EC2/RDS 리소스는 소유하지 않는다. 원래 AWS compute는 백업 후 삭제했고, 원래 일일 스케줄 및 이 root의 과거 stop-only 보존 스케줄도 제거했다. 계정별 ID·IP와 실행 결과는 Git 제외 운영 기록에 보관한다.

## 구성

```text
EventBridge Scheduler (Asia/Seoul)
  12:00 start ─┐
  03:00 stop  ─┴→ 새 Lambda afternote-ncp-env
                     ├─ SSM SecureString에서 기존 NCP API 키 2개 조회
                     ├─ 공개 NCP API로 상태 조회/시작/정지
                     └─ 실패 시 기존 SNS 알림 + CloudWatch Errors
```

- 시작: **앱 VM RUN → DB VM RUN → 앱 SSM relay로 LUKS unlock → NCP HTTPS health UP 확인**.
- 실제 MySQL 접속 준비는 앱 호스트의 systemd 시작 전 SQL readiness gate가 확인한다. VM RUN만으로 DB 준비 완료라고 판단하지 않는다.
- 종료: **앱 VM NSTOP 확인 → DB VM 정지 요청 → DB VM NSTOP 확인**. 앱 종료가 실패하면 DB 정지를 요청하지 않는다.
- NCP 일반 `stopServerInstances` API만 사용한다. 강제 정지·interrupt·reboot API는 노출하지 않는다.
- 동일 상태에서는 시작/정지 요청을 반복하지 않는다. 진행 중 START/SHTDN은 기다린다.
- Lambda는 AWS VPC에 넣지 않는다. NCP 공개 API 호출에 AWS NAT Gateway가 필요하지 않다.
- Lambda에서 Private DB나 SSH에 직접 접속하지 않는다. NCP DB의 일상 운영에 NAT도 필요하지 않다.

NCP 서버 제어는 [Server API](https://api.ncloud-docs.com/docs/compute-vserver)에 따른다. health는 NCP 공인 IP로 직접 연결하면서 `afternote.kro.kr`의 TLS 인증서를 검증한다. DNS가 아직 AWS를 가리키는 경우 AWS의 health를 잘못 성공 처리하지 않는다. 실제 전환 전에 NCP에 유효한 인증서를 준비해야 한다.

## 기본 비활성과 보호 조건

`enabled=false`가 기본값이다. 두 스케줄은 DISABLED이며 Lambda도 `CONTROL_ENABLED=false`라 수동 invoke를 해도 API/SSM 호출 없이 disabled로 반환한다.

활성화에는 실제 NCP 앱/DB ID와 앱 공인 IPv4가 필요하다. 저장소의 기본값은 빈 값으로 유지하며, 실제 값과 `enabled=true`는 Git 제외 로컬 tfvars에만 기록한다. **NCP API 키는 기존 두 개를 사용한다. 별도로 LUKS 무작위 키·앱 전용 SSH 키·SSM 1회 activation을 설치 단계에서 준비한다.**

실행 시에도 다음 조건을 검사한다.

| 검사 | 동작 |
|---|---|
| 기존 AWS 시작/종료 스케줄 | NCP 시작 전에 둘 다 DISABLED 또는 삭제 상태인지 확인. 조회 권한이 없으면 시작 거부 |
| 이벤트 시각 | 5분 초과 지연 또는 1분 초과 미래 이벤트 거부 |
| 시작 시간대 | 12:00~다음 날 03:00 KST 밖의 시작 거부 |
| 대상 VM | ID·서버 이름·KR 리전·c2-g3a 사양 확인 후 변경 |
| 네트워크 | 시작 전에 앱 공인 IP 일치와 DB 공인 IP 없음 확인 |
| 동시 실행 | DynamoDB 조건부 lease(900초), 실행 종료 시 소유자 조건부 해제 |
| 실패 | 정상 경로로 재시도/관찰하고 오류 알림. 강제 종료로 전환하지 않음 |

Scheduler 전달 재시도와 Lambda 비동기 재시도 모두 최대 이벤트 나이를 300초로 제한한다. Scheduler 전달 자체가 실패하면 암호화된 SQS DLQ와 알람이 기록한다. 함수 내부 실패/시간 초과는 Lambda Errors 알람과 SNS로 확인한다. 서버 제어가 실패하면 운영자가 상태를 확인해야 하며, 15시간 가동이 자동 보장되는 장애 복구 시스템은 아니다.

12시/03시는 **VM 제어 요청 시간**이다. DB·앱의 부팅/종료 대기 시간이 있어 실제 서비스 이용 시간과 VM 과금 시간이 정확히 15시간과 일치하지 않을 수 있다. NCP 기본 약 10.6만 원 외에 AWS Scheduler/Lambda/SSM/SQS/로그 등의 실제 사용료는 별도다.

## 파일

| 파일 | 역할 |
|---|---|
| `versions.tf` | 기존과 같은 AWS/archive provider 버전 고정, 별도 backend |
| `variables.tf` | 기본 비활성, 실제 서버 ID/IP 입력, 기존 SSM/SNS/스케줄 이름 |
| `main.tf` | Lambda·스케줄 2개·DLQ·로그·알람 |
| `iam.tf` | 해당 Parameter 읽기·기존 스케줄 조회·SNS·로그 권한. EC2/RDS 제어 권한 없음 |
| `lambda/handler.py` | 서명한 NCP API 요청과 순서·시간·상태·health 검사 |
| `tests/test_handler.py` | 네트워크를 mock한 실행 순서·인증·실패 경로 테스트 |
| `tests/schedules.tftest.hcl` | AWS/archive mock provider의 **plan 전용** 기본 비활성 검증 |

## 인증값과 상태

SSM Parameter 이름은 `/afternote/ncp/scheduler/credentials`이며 JSON 형식은 기존 로컬 `.credentials.json`과 같다. Lambda가 실행할 때 WithDecryption으로 읽는다. **키 값은 Terraform 변수/state나 Lambda 환경변수에 넣지 않는다.**

실제 전환 준비 때만 아래 명령으로 기존 로컬 키 두 개를 Standard SecureString에 보관한다. 실제 운영에서는 이미 설정했으므로 재등록할 필요가 없다. 명령줄에는 비밀값 대신 파일 경로를 전달한다.

```bash
aws --profile afternote-pm --region ap-northeast-2 ssm put-parameter \
  --name /afternote/ncp/scheduler/credentials --type SecureString \
  --value file://infra/terraform-ncp/.credentials.json
```

기존 파라미터를 변경할 때만 명시적으로 `--overwrite`를 사용한다. 기본 AWS-managed SSM key를 사용하며, customer-managed key를 쓰는 경우에만 `credentials_kms_key_arn`과 키 정책을 설정한다. NCP 서브 계정의 API Source가 제한되어 있다면 Lambda의 API 접근도 허용돼야 한다.

`backend.hcl`(gitignored, 0600)로 원격 S3 backend를 사용한다. 원래 비활성 계획을 검토한 뒤 전환 시 실제 relay와 서버 ID로 적용했다. 원격 상태 key는 `ncp/scheduler/terraform.tfstate`이다. 기존 AWS `prod/terraform.tfstate`, NCP 서버 `ncp/prod/terraform.tfstate`와 분리한다. 기존 상태를 migrate하거나 원본 스케줄 이름을 이 root로 import하지 않는다.

## 검증과 후속 순서

```bash
terraform -chdir=infra/terraform-ncp-scheduler init -backend=false -input=false -lockfile=readonly
terraform -chdir=infra/terraform-ncp-scheduler validate
terraform -chdir=infra/terraform-ncp-scheduler test -no-color
python3 -m unittest discover -s infra/terraform-ncp-scheduler/tests -p 'test_*.py'
```

신규 환경에서의 적용 순서는 다음과 같다.

1. 새 스케줄러를 기본 비활성으로 준비하고 Parameter/알림 권한을 검증한다.
2. NCP 생성 후 compute root 출력의 앱/DB ID·공인 IP를 이 root의 로컬 tfvars에 넣는다.
3. DB/MySQL·앱 부팅·TLS·전체 데이터 및 역방향 복원·정상 종료를 검증한다.
4. 최종 전환 때 기존 AWS 앱 쓰기·배치·재기동 스케줄을 중단하고 최신 데이터를 이전한다.
5. DNS/활성 배포를 전환한 후에만 `enabled=true`로 활성화한다.
6. 첫 03시 종료와 다음 12시 시작을 실제 관찰한다. AWS 복귀 때는 이 root를 먼저 비활성화하고 최신 데이터 복원 후 원본 AWS 스케줄을 재활성화한다.

기존 AWS compute는 백업 후 퇴역하는 정책으로 변경했다. hourly cold-standby 스케줄은 제거했고, 일일 NCP 시작/종료 두 개는 그대로 유지한다. 원래 AWS daily 스케줄이 삭제된 상태도 시작 보호 조건에서 허용하며, 권한 오류나 활성 스케줄은 계속 거부한다. AWS 복귀는 snapshot/최신 데이터 복원 및 새 IP/endpoint 검증 후 진행한다.

## Scheduler 입력 주의

`<aws.scheduler.scheduled-time>`은 wire JSON에 꺾쇠가 그대로 있어야 Scheduler가 실제 시각으로 치환한다. Terraform `jsonencode`는 꺾쇠를 Unicode escape로 바꾸므로 이 입력에는 literal heredoc을 사용한다. JSON을 decode한 값만 비교하면 이 회귀를 놓치므로 mock plan에서 원본 입력 문자열도 검사한다. 미치환 시각은 Lambda가 서버 변경 전에 거절한다.
