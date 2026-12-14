# NCP 운영과 AWS 복귀

현재 기본 배포 대상은 `ncp-production`이다. S3·CloudFront와 기존 업로드 키 방식은 AWS를 유지한다. 앱과 DB는 별도 NCP 서버이며 DB에는 공인 IP/NAT가 없다. MySQL 8.4 데이터는 별도 LUKS 볼륨에 저장한다.

## 매일 운영

- 한국 시간 12:00 시작 요청, 다음 날 03:00 종료 요청이다. 부팅·종료 대기 시간만큼 실제 사용 시간에 차이가 있다.
- AWS EventBridge의 `afternote-ncp` 그룹이 새 Lambda를 호출한다. 원래 AWS `default` 그룹의 일일 시작/종료 스케줄은 비활성 상태로 보존한다.
- 시작은 앱 → DB → SSM relay의 제한 명령으로 LUKS 해제 → MySQL/HTTPS 준비 확인 순서다. DB의 자체 인터넷 연결은 필요하지 않다.
- 종료는 앱의 정상 정지 확인 → DB 정상 정지 확인 순서다. 강제 정지로 대체하지 않는다.
- CloudWatch `afternote-ncp-env-errors`, `afternote-ncp-env-delivery-failures` 알람과 기존 SNS를 확인한다. 실패가 나면 15시간 과금으로 자동 수렴한다고 가정하지 않는다.
- 기존 AWS는 `afternote-aws-cold-standby`의 시간당 stop-only 호출로 정지 보존한다. RDS의 7일 후 자동 재기동에 대비한다. AWS EBS/RDS 저장소와 유지 중인 S3 등의 비용은 계속 발생한다.

## 배포와 점검

GitHub main 배포는 Repository variable `ACTIVE_DEPLOY_ENVIRONMENT`를 따른다. 환경별 등록 항목은 [배포 설정](migration-stage2-runbook.md)을 확인한다. GitHub Environment 생성 권한이 없어 Repository의 `NCP_`/`AWS_` 접두사로 분리했다.

워크플로는 이미지 digest, DB 호스트, SSH Ed25519 호스트 지문을 확인한다. GitHub runner의 IP 하나만 잠시 SSH 허용하고 실행 후 해당 규칙을 제거한다. 수동 workflow의 `skip_build=true`는 명시한 digest를 재사용하며, `skip_deploy=true`는 점검만 실행한다.

API 검증은 지정한 계약 테스트 계정의 GET 계약 검사와 소유 데이터 CRUD를 실행한다. 생성한 리소스 ID만 삭제한다. 메일·FCM 실발송, 타인의 데이터 변경, 기존 임시저장 일괄 삭제, 회원 탈퇴를 실행하지 않는다. 관리자·수신자 특수 인증·OAuth·패스키 등은 해당 권한/외부 기기를 갖춘 별도 검증이 필요하다.

`initialize`는 빈 디스크 최초 설치에만 사용한다. 운영 볼륨에 다시 실행하거나 SSM LUKS 키를 새 값으로 덮어쓰지 않는다. LUKS 헤더 복구 사본도 Git/state와 별도 제한 저장소에서 보관한다. 현재 볼륨 암호화는 DB 데이터 보호이며 앱/DB 루트 디스크 전체 암호화는 아니다.

## AWS로 돌아갈 때

1. NCP scheduler root에 `enabled=false`를 적용해 **NCP 일일 두 개와 AWS cold-standby를 모두** 중단한다. CloudWatch/콘솔에서 상태를 확인한다.
2. DB를 private로 둘 AWS 네트워크와 RDS 접근 정책을 검토한다. 이전 상태를 무조건 복원하지 않는다.
3. NCP 앱·배치 쓰기를 중단하고 현재 MySQL 전체와 Redis를 암호화 백업한다. [이전 도구](migration-stage2-runbook.md)로 AWS에 역방향 복원하고 행/스키마/내용 해시를 비교한다. 전환 당시 남겨 둔 옛 RDS는 최신 데이터가 아니다.
4. 기존 AWS 앱의 자동 기동 방지 marker와 restart 정책을 의도적으로 해제하고 새 DB 설정·TLS·이미지 digest를 준비한다. NCP와 AWS에서 배치를 동시에 켜지 않는다.
5. AWS IP를 직접 지정한 TLS/헬스/API 검증 후 DNS를 AWS로 바꾼다. AWS 배포 secret·DB 호스트·Redis digest·호스트 지문을 검토한 뒤 활성 대상을 `aws-production`으로 전환한다.
6. AWS TLS 갱신을 켜고 NCP 갱신을 끈다. 원래 AWS 일일 스케줄은 데이터/트래픽 전환 뒤에만 다시 켠다. NCP는 복귀 확인 전까지 삭제하지 않는다.

DNS만 옛 AWS로 되돌리면 NCP에서 받은 최신 쓰기가 유실된다. 복귀도 데이터 이전 작업으로 처리한다.
