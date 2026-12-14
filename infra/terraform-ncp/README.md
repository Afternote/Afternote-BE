# AfterNote NCP: 생성 전 검토용 Terraform

최신 설치·자동 잠금 해제 절차: [암호화 DB 실행 문서](../../docs/infrastructure/encrypted-db-and-daily-start.md). NCP 자체 암호화 대신 호스트 LUKS2를 설치한다. **NCP compute apply는 2026-12-13 완료**, LUKS/Docker/MySQL 설치와 실제 재부팅 데이터 보존 검증도 완료했다. 호스트 검증 결과(실행별 로컬 기록). 실제 생성 결과(실행별 로컬 기록).

앱과 MySQL 일반 서버를 NCP로 이전하는 독립 root다. AWS S3/CloudFront/IAM 및 기존 AWS Terraform은 관리하거나 변경하지 않는다. 2026-12-13 NCP 자원 17개를 생성했고 생성 후 plan은 No changes다. 기존 AWS 운영 리소스와 NCP용 AWS 스케줄러는 변경하지 않았다.

## 고정한 구성

| 항목 | 설정 |
|---|---|
| 리전 / 존 | 한국 / KR-2, 앱·DB 같은 존 |
| 앱 | `c2-g3a`, AMD x86_64, 2 vCPU / 4GiB, Public Subnet |
| DB | `c2-g3a`, 2 vCPU / 4GiB, **Private Subnet**, 공인 IP 없음 |
| OS | Ubuntu 24.04 KVM, 이미지 `104630229` |
| 디스크 | **앱 루트 CB1 30GB + DB 루트 CB1 30GB + DB 데이터 CB1 20GB = 총 80GB** |
| DB 데이터 위치 | 별도 20GB 데이터 볼륨을 LUKS2/ext4로 준비해 `/home/deploy/mysql`에 마운트. 루트 디스크는 비암호화 |
| 공인 IP | 앱에만 고정 IP 1개 |
| DB 접근 | 앱 ACG에서 오는 TCP 3306/22만 허용 |
| SSH | 지정한 운영자/배포 IPv4 CIDR만 앱의 22 허용 |
| NAT | 기본 `false`. 유지보수 시에만 NATGW 전용 Public Subnet + NAT + DB 기본 경로를 함께 추가 |
| 요금제 | 양쪽 `MTRAT` 시간 요금제 |
| 보호 | 양쪽 반환 보호 및 Terraform `prevent_destroy` |
| 파일 저장소 | 기존 AWS S3, Presigned URL 및 CloudFront 유지 |

2026-12-11 실제 NCP GET 조회에서 `c2-g3a`는 2 vCPU / 4,294,967,296바이트 메모리 / KVM / G3 / x86_64로 확인했다. Ubuntu 이미지도 NCP 제공·IN_SERVICE·KVM·x86_64이며 기본 CB1 10GB로 확인했다. 이미지 기본 크기를 그대로 사용하는 것이 아니라 서버 생성 요청에서 **루트 크기를 30GB로 명시**한다.

Provider는 [공식 v4.0.7](https://github.com/NaverCloudPlatform/terraform-provider-ncloud/releases/tag/v4.0.7)로 고정했다. 이 버전의 `base_block_storage_size`는 **GB 단위**, `base_block_storage_volume_type`은 `CB1`로 지정 가능하다. provider의 생성 매핑과 읽기 시 bytes→GB 변환도 확인했다. [고정 버전 서버 문서](https://github.com/NaverCloudPlatform/terraform-provider-ncloud/blob/v4.0.7/docs/resources/server.md)

카탈로그 postcondition이 CPU·메모리·이미지 OS/아키텍처·이미지 디스크 크기를 검사한다. 이미지가 사라지거나 다른 사양으로 조회되면 자동 대체하지 않고 계획을 실패시킨다. 존 목록에 KR-1/KR-2가 있음을 확인했지만 실시간 재고·쿼터·생성 성공을 보장하는 검증은 아니다. 실제 파일시스템 크기, 성능, 부팅은 생성 이후 확인해야 한다.

CB1은 AWS gp3와 같은 I/O 성능을 보장하는 상품이 아니다. 조회된 이미지 기본 IOPS는 100이었으며, 운영 전 DB 부하·백업·복원 성능을 측정한다. 2026-12-13 공식 가이드 확인 결과 **KVM 기반 3세대 서버는 스토리지 암호화를 지원하지 않는다**. RHV 전용 provider 암호화 옵션으로 해결하지 않고, 추가 DB 볼륨에 호스트 LUKS2를 설치하는 방식으로 변경했다. Terraform 생성만으로 LUKS가 설치되지는 않는다. [공식 스토리지 설정](https://guide.ncloud-docs.com/docs/server-storage-modify-vpc). 암호화 백업/TLS와 저장 데이터 암호화는 별개다. 암호화 및 SSM 자동 키 해제 코드는 준비했으며 실제 디바이스/부팅 검증은 생성 후 수행한다.

## 비용 기준

기존 검토에서 사용한 공개 단가로 계산한 참고값이며, 이 Terraform이 요금을 조회하거나 할인/크레딧을 적용하는 것은 아니다. [Server 요금](https://www.ncloud.com/product/compute/server?region=KR#pricing), [Block Storage 요금](https://www.ncloud.com/product/storage/blockStorage?region=KR#pricing)

| 항목 | 30일, 부가세 제외 |
|---|---:|
| 서버 2대 × 92원/시간 × 15시간 × 30일 | 82,800원 |
| CB1 총 80GB × 0.16원/GB·시간 × 720시간 | 9,216원 |
| 공인 IP 1개 × 5.6원/시간 × 720시간 | 4,032원 |
| 부가세 포함 합계 | **105,652.8원** |

31일이면 같은 기준 **109,174.56원**이다. AWS S3/CloudFront/백업, 전송량, 임시 NAT, AWS EventBridge/Lambda/로그 등은 별도다. 서버 정지 중에도 디스크와 공인 IP 비용은 유지된다.

**하루 15시간은 계산 가정이며 아직 자동화가 설치된 상태가 아니다.** `daily_schedule_contract`는 연동할 시간과 서버 ID를 제공한다. 별도 `infra/terraform-ncp-scheduler/`에 KST 12:00 시작·03:00 종료의 EventBridge/Lambda 코드를 기본 비활성으로 준비했다. 이 compute root에는 AWS 리소스가 없고 기존 AWS 스케줄도 변경하지 않았다. 그냥 생성하고 24시간 켜두면 같은 단가로 약 **160,300.8원/30일**이므로 운영 전 설치·복원 검증과 스케줄러 활성화 단계를 완료한다.

## 키와 로컬 입력

API 인증에는 사용자가 등록한 Access Key / Secret Key 두 개를 사용한다. 로컬 `.credentials.json`은 권한 600·gitignore 대상이며 provider 변수나 소스에 넣지 않는다. provider는 `NCLOUD_ACCESS_KEY` / `NCLOUD_SECRET_KEY` 환경변수로 인증한다. 계정 plan 검증에서는 이 파일을 읽어 자식 프로세스 환경에만 주입했다.

서버 로그인 키는 API 인증키와 다른 자원이다. 계정에서 기존 로그인 키가 0개로 조회되어 기본 계획에 `afternote-ncp-login` 생성을 포함했다. 2026-12-13 생성했으며 개인키는 암호화된 원격 state에서 관리한다. `login_key_name`을 지정하면 기존 키를 사용하고 새 키는 생성하지 않는다.

기본 SSH 초기화는 기존 저장소의 `../terraform-pm/deploy-key.pub` **공개키만** 재사용해 `deploy` 사용자를 만든다. 기존 SSH 개인키를 Terraform 변수/state로 읽어들이지 않는다. 생성 후 운영 배포는 해당 개인키를 NCP Environment의 `DEPLOY_SSH_KEY`로 설정하는 후속 단계다. 사용자에게 새 SSH 키 발급을 요구하지 않는다.

Terraform이 생성할 NCP 로그인 키의 `private_key`는 provider가 sensitive로 표시하지만 향후 state에는 저장된다. 2026-12-13 아래 암호화된 원격 backend 연결을 완료했다. 로그인 개인키를 일반 output이나 Git 파일로 노출하지 않는다.

`terraform.tfvars.example`에는 확인한 이미지 번호와 기본값을 넣었다. 예시 파일의 운영자 CIDR은 문서용 `203.0.113.10/32`다. 로컬 gitignored `terraform.tfvars`에는 조회 당시 실제 운영자 IP/32를 준비했다. IP가 바뀌면 갱신한다. 실제 계정 plan 검토에는 이 IP/32와 기존 배포 공개키를 사용했다. 운영자 IP만 허용한 상태에서 GitHub-hosted runner는 SSH 접속할 수 없으므로, 실제 배포 단계에서 runner의 임시 /32 허용 등 접속 경로를 별도로 연결한다. 0.0.0.0/0으로 영구 개방하지 않는다.

## 상태 분리와 검증 명령

검증은 원격 backend와 API 키 없이 실행 가능하다.

```bash
terraform -chdir=infra/terraform-ncp init -backend=false -input=false -lockfile=readonly
terraform -chdir=infra/terraform-ncp fmt -check -recursive
terraform -chdir=infra/terraform-ncp validate -no-color
python3 scripts/ncp/test_verify_plan.py
```

`terraform providers schema`/`plan` 등 일부 명령은 partial backend 설정 상태에서 backend 초기화를 요구한다. backend 없이 계정별 plan을 검토할 때는 **원본 backend 선언을 바꾸지 않고** 임시 설정 복사본에서만 local backend를 사용한다. 실제 계정 검토에서 이 방법을 사용했고 관리 리소스 생성 API는 호출하지 않았다.

실제 운영 상태는 기존 AWS 상태 버킷의 **다른 key**로 저장한다. 2026-12-13 로컬 gitignored `backend.hcl`(0600)을 준비하고 두 root에서 `init -reconfigure -backend-config=backend.hcl -input=false -lockfile=readonly`를 실행했다. 이어 실제 원격 backend plan을 통과했다. 기존 state 이관이나 apply는 하지 않았다. 아래는 같은 연결을 새 작업 환경에 준비할 때의 명령이다.

```bash
terraform -chdir=infra/terraform-ncp init -backend-config=backend.hcl.example
```

- NCP: `ncp/prod/terraform.tfstate`
- 기존 AWS: `prod/terraform.tfstate` — 그대로 보존
- 기존 버킷·버전 관리·암호화·허용 AWS 계정을 사용한다.
- AWS→NCP 상태를 migrate하지 않는다. 다른 root의 state를 복사하거나 import하지 않는다.
- API 키는 state 입력으로 넣지 않는다. backend 인증과 NCP provider 인증은 별개다.
- NCP compute apply만 2026-12-13 수행했다. AWS 전체 `destroy`, 스케줄러 invoke/활성화, DNS 변경은 수행하지 않았다.

## 생성 전 plan 결과

2026-12-13 원격 backend에 연결한 실제 NCP plan도 **17 add / 0 change / 0 destroy**로 통과했다. AWS 스케줄러의 실제 계정 plan도 **17 add / 0 change / 0 destroy**, 기본 비활성으로 통과했다. S3 버전 관리·AES256 암호화·공개 차단·TLS 강제 정책을 읽기 전용으로 확인했다. 이후 compute apply를 완료했고 S3 state 객체의 AES256/VersionId를 확인했다. 생성 후 plan은 No changes다. 잠금 파일은 정상 종료 후 해제됐다.

실제 계정 데이터 소스 조회와 공식 provider의 plan 검증을 통과했다. **17 create / 0 change / 0 destroy** 검토 후 실제 17개를 생성했다. 임시 바이너리 plan과 원본 `review.plan.json`은 검토 후 삭제했다. apply 후 계획 JSON에는 로그인 개인키 등 state의 민감값이 포함될 수 있어 별도 사본을 보관하지 않는다. 아래 검사는 별도로 보호된 JSON을 준비했을 때만 실행한다.

```bash
python3 scripts/ncp/verify_plan.py infra/terraform-ncp/review.plan.json
```

계획 검사는 사양·80GB CB1·시간 요금제·DB private 경로·앱 전용 공인 IP·NAT 기본 제외·AWS 자원 제외·15시간 비용 가정과 파괴적 변경 유무를 확인한다. CI는 민감값을 제거한 실제 계획 fixture로 15개 안전성 회귀 테스트를 실행한다. CI에서 실제 NCP plan/apply는 실행하지 않는다.

기존 60GB안에서 유지보수 옵션을 별도 읽기 전용 plan으로 검사했다. 현재 80GB안에서는 `enable_maintenance_nat=true`일 때만 NATGW 전용 서브넷·NAT·DB 기본 경로 3개가 추가되어 20개 생성 예정으로 바뀐다. 기존 `maintenance.review.plan.json`은 60GB안의 과거 검토본이며 최신 생성에 사용하지 않는다. 현재 기본 구성은 여전히 NAT 비활성이다. 이때 표시되는 기본 비용에는 NAT 추가 요금이 포함되지 않는다.

초기화 스크립트는 SSH 사용자와 공개키만 설정한다. `deploy/ncp/`에 별도 Docker 설치·앱 준비·MySQL 8.4.11 설치 도구를 준비했다. 실제 생성 이후 공인 IP/유지보수 NAT가 연결된 시점에 실행한다. 절차는 [4단계 문서](../../docs/infrastructure/migration-stage4-hosts-and-scheduler.md)에 정리했다.

## 다음 단계

1. 최신 암호화 실행 문서를 검토한다. 추가 데이터 볼륨 초기화/mount → MySQL 설치 순서를 지킨다.
2. 별도 기본 비활성 EventBridge/Lambda 코드를 검토한다. 기존 AWS 스케줄은 변경하지 않는다.
3. NCP 생성 및 실제 사양/디스크/SSH 검증은 완료했다. LUKS 초기화/설치·정상 재부팅 후 잠금 해제·데이터 보존 검증도 완료했다. 운영 데이터 이전 리허설을 이어간다.
4. 격리된 전체 데이터 복원과 역방향 복원 리허설을 거친 후에만 배포/DNS/활성 스케줄 대상을 전환한다.
5. AWS 복귀는 원래 AWS root를 유지해 재구축하고, 전용 Private Subnet에 RDS를 배치한다. NCP 자원 정리는 최신 백업·복원 검증 후 보호 해제와 함께 별도 단계로 수행한다.
