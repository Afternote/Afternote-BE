# NCP 운영과 AWS 복귀

현재 기본 배포 대상은 `ncp-production`이다. S3·CloudFront와 기존 업로드 키 방식은 AWS를 유지한다. 앱과 DB는 별도 NCP 서버이며 DB에는 공인 IP/NAT가 없다. MySQL 8.4 데이터는 별도 LUKS 볼륨에 저장한다.

## 매일 운영

- 한국 시간 12:00 시작 요청, 다음 날 03:00 종료 요청이다. 부팅·종료 대기 시간만큼 실제 사용 시간에 차이가 있다.
- AWS EventBridge의 `afternote-ncp` 그룹이 새 Lambda를 호출한다. 원래 AWS `default` 그룹의 일일 시작/종료 스케줄은 비활성 상태로 보존한다.
- 시작은 앱 → DB → SSM relay의 제한 명령으로 LUKS 해제 → MySQL/HTTPS 준비 확인 순서다. DB의 자체 인터넷 연결은 필요하지 않다.
- NCP VM의 RUN 상태와 guest SSH 준비는 다를 수 있다. relay는 SSH transport exit 255만 180초 내에서 재시도한다(SSM 실행 제한 240초). 호스트 지문 검증은 유지하고 실제 unlock/mount 실패는 즉시 실패한다. 호스트 helper 변경은 앱 이미지 배포와 별도로 `/usr/local/sbin/afternote-unlock-relay`에 설치한다.
- 종료는 앱의 정상 정지 확인 → DB 정상 정지 확인 순서다. 강제 정지로 대체하지 않는다.
- CloudWatch `afternote-ncp-env-errors`, `afternote-ncp-env-delivery-failures` 알람과 기존 SNS를 확인한다. 실패가 나면 15시간 과금으로 자동 수렴한다고 가정하지 않는다.
- 사용자 승인으로 기존 AWS EC2/EBS/RDS/EIP를 퇴역하고, 암호화된 복구 AMI/EBS snapshot 및 RDS snapshot만 보관한다. 이전 hourly cold-standby 스케줄은 제거했다. 백업 스토리지·유지 중인 S3/CloudFront·제어 서비스 비용은 남는다. 실행별 최종 삭제/검증 결과는 Git 제외 운영 기록을 확인한다.

## 배포와 점검

GitHub main 배포는 Repository variable `ACTIVE_DEPLOY_ENVIRONMENT`를 따른다. 환경별 등록 항목은 [배포 설정](migration-stage2-runbook.md)을 확인한다. GitHub Environment 생성 권한이 없어 Repository의 `NCP_`/`AWS_` 접두사로 분리했다.

워크플로는 이미지 digest, DB 호스트, SSH Ed25519 호스트 지문을 확인한다. GitHub runner의 IP 하나만 잠시 SSH 허용하고 실행 후 해당 규칙을 제거한다. 수동 workflow의 `skip_build=true`는 명시한 digest를 재사용하며, `skip_deploy=true`는 점검만 실행한다.

API 검증은 지정한 계약 테스트 계정의 GET 계약 검사와 소유 데이터 CRUD를 실행한다. 생성한 리소스 ID만 삭제한다. 메일·FCM 실발송, 타인의 데이터 변경, 기존 임시저장 일괄 삭제, 회원 탈퇴를 실행하지 않는다. 관리자·수신자 특수 인증·OAuth·패스키 등은 해당 권한/외부 기기를 갖춘 별도 검증이 필요하다.

`initialize`는 빈 디스크 최초 설치에만 사용한다. 운영 볼륨에 다시 실행하거나 SSM LUKS 키를 새 값으로 덮어쓰지 않는다. LUKS 헤더 복구 사본도 Git/state와 별도 제한 저장소에서 보관한다. 현재 볼륨 암호화는 DB 데이터 보호이며 앱/DB 루트 디스크 전체 암호화는 아니다.

## AWS로 돌아갈 때

1. NCP scheduler root에 `enabled=false`를 적용해 NCP 일일 시작/종료를 중단한다. 기존 AWS cold-standby는 삭제돼 있다.
2. 기존 AWS 서버·RDS·EIP는 삭제했으므로 다시 켜는 방식으로 복귀할 수 없다. 검증된 암호화 AMI/RDS snapshot으로 격리 환경에 복구하거나, 보존한 Terraform blueprint(퇴역 전 Git commit `303b9b6`)로 새 compute를 준비한다. 현재 AWS root는 S3/CloudFront/업로드 IAM/shared SNS와 무료 네트워크만 유지하며 EC2/RDS를 재생성하지 않는다.
3. 기존 백업은 AWS 원본이 쓰기를 중단한 시점의 데이터다. 복귀 직전 NCP 앱·배치 쓰기를 중단하고 **최신** MySQL/Redis를 암호화 백업한다. 새 AWS의 비어 있는 대상 DB에 복원하고 스키마/행 수/내용 해시를 검증한다. snapshot 복원으로 이미 데이터가 들어 있는 DB에 덮어쓰지 않는다.
4. RDS는 private로 구성한다. 새 IP/DB endpoint, TLS, 현재 앱 이미지 digest, Redis digest, SSH 호스트 지문을 준비한다. AMI에 남은 과거 DB 주소와 인증서를 그대로 활성화하지 않는다. 원래 compose 자동 기동 방지 marker 및 restart=no가 복원되므로 데이터 전환이 끝난 뒤에만 의도적으로 해제한다.
5. GitHub `AWS_DEPLOY_ENVIRONMENT_ID=retired` 보호를 새 환경 검증 후 `aws-production`으로 되돌리고, EC2_HOST/USER/KEY 및 AWS_DEPLOY_HOST_FINGERPRINT, DEPLOY_PRODUCTION_ENV, AWS_EXPECTED_DB_HOST를 새 대상 값으로 갱신한다. AWS IP를 직접 지정한 TLS/헬스/API 검증 후 DNS와 활성 배포 대상을 전환한다.
6. AWS TLS 갱신과 새 AWS 일일 스케줄은 쓰기/트래픽 전환 후에만 켠다. NCP와 AWS의 배치를 동시에 켜지 않는다. NCP는 복귀 확인 전까지 삭제하지 않는다.

DNS만 옛 AWS로 되돌리면 NCP에서 받은 최신 쓰기가 유실된다. 복귀도 데이터 이전 작업으로 처리한다.
