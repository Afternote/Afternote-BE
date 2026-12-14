# AWS 보존 리소스와 퇴역 구성

운영 앱과 DB는 NCP를 사용한다. 이 Terraform root는 기존 AWS compute를 퇴역하고 다음 리소스만 유지한다.

- 업로드 S3, CloudFront/OAC, 기존 업로드 IAM 사용자/Access Key
- 암호화·버전 관리된 Terraform state S3
- NCP 경보가 사용하는 shared SNS topic/subscription
- 14일 보존의 기존 앱/제어 로그
- 복구 시 재사용할 무료 VPC/subnet/route/security group/DB subnet group/SSH public key

EC2/EBS/RDS/Elastic IP, 과거 start/stop Lambda·스케줄·전용 IAM, 과거 compute 알람·대시보드는 현재 구성에 없다. 전체 apply를 해도 이들을 다시 만들지 않는다. S3/CloudFront/업로드 사용자·키에는 `prevent_destroy`를 적용한다.

기존 EC2/EBS는 암호화 AMI/EBS snapshot으로, RDS는 암호화 DB snapshot으로 보관한다. 실제 임시 격리 EC2/RDS로 복원해 파일·인증서·Redis 및 MySQL 스키마/행/내용 해시를 검증한 뒤 원본을 삭제한다. 계정별 ID, 상태 및 삭제 완료 결과는 Git 제외 실행 기록에 저장한다. 이 백업은 옛 AWS의 마지막 데이터이며, 이후 NCP에서 받은 쓰기는 포함하지 않는다.

스냅샷 및 S3/CloudFront·제어 리소스·역사 로그의 비용은 남는다. 보존 AMI 메타데이터만으로는 볼륨 데이터가 복구되지 않으므로 backing snapshot과 KMS 접근 권한도 유지한다. AWS-managed KMS key를 사용한 백업은 이 계정/리전 복구용이다.

## AWS 복귀

[운영/복귀 절차](../../docs/infrastructure/production-operations.md)를 따른다. 즉시 재시작할 예전 서버나 Elastic IP는 없으므로 새 IP/DB endpoint를 준비해야 한다. 마지막 compute blueprint는 Git commit `303b9b6`에 남아 있다. 그 버전의 compute 관련 설정을 검토해 복구용 branch에서 준비하되, 현재 S3와 state 리소스를 재생성하거나 whole-stack destroy하지 않는다.

백업 AMI/RDS snapshot으로 복구하거나 새 compute를 만든 다음, 복귀 직전 NCP의 최신 MySQL/Redis를 이전하고 private DB·TLS·SSH 지문·배포 설정을 검증한다. GitHub의 AWS 대상은 `AWS_DEPLOY_ENVIRONMENT_ID=retired`로 막아두며 새 환경 검증 후에만 `aws-production`으로 재등록한다. 원본 AMI의 앱/배치 자동 기동 방지 marker와 restart=no는 데이터 전환 후에만 해제한다.

기존 로컬 tfvars의 legacy compute 변수는 복구 참고용으로 남아 있지만 이 root에서 compute를 생성하지 않는다. `db_password`는 더 이상 필수 입력이 아니다. 비밀값은 Git/공개 plan에 출력하지 않는다.

```bash
terraform -chdir=infra/terraform-pm init -input=false -lockfile=readonly
terraform -chdir=infra/terraform-pm validate
terraform -chdir=infra/terraform-pm plan
```

원격 상태는 기존 `prod/terraform.tfstate`를 유지한다. NCP compute 및 NCP scheduler 상태와 합치거나 migrate하지 않는다.
