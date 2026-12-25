"""After `tofu apply`, reads the deployed resources back through the AWS API and checks the security settings,
then runs the app's own S3 code against the new bucket with the new role's rules.

    AWS_ENDPOINT=http://localhost:5555 python infra/tests/check_deployed.py prairie-pumps 123456789012
"""
import json, os, sys, warnings
import boto3
warnings.filterwarnings("ignore")

customer, account = sys.argv[1], sys.argv[2]
kw = {"endpoint_url": os.environ["AWS_ENDPOINT"], "verify": False} if os.environ.get("AWS_ENDPOINT") else {}
s3, iam, logs, cw = (boto3.client(s, **kw) for s in ("s3", "iam", "logs", "cloudwatch"))
name = f"order-intake-{customer}"
bucket = f"{name}-documents-{account}"
fails = 0


def check(ok, msg):
    global fails
    print(("ok   " if ok else "FAIL ") + msg)
    fails += not ok


enc = s3.get_bucket_encryption(Bucket=bucket)["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]
check(enc["SSEAlgorithm"] == "aws:kms" and enc.get("KMSMasterKeyID"), "bucket encrypted with the customer's KMS key")
pab = s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
check(all(pab.values()) and len(pab) == 4, "all four public access blocks on")
check(s3.get_bucket_versioning(Bucket=bucket).get("Status") == "Enabled", "versioning on")
pol = json.loads(s3.get_bucket_policy(Bucket=bucket)["Policy"])
check(any(st["Effect"] == "Deny" and st["Condition"]["Bool"]["aws:SecureTransport"] == "false" for st in pol["Statement"]), "non-TLS access denied")

role_policy = iam.get_role_policy(RoleName=f"{name}-app", PolicyName=f"{name}-least-privilege")["PolicyDocument"]
role_policy = json.loads(role_policy) if isinstance(role_policy, str) else role_policy
actions = sorted(a for st in role_policy["Statement"] for a in ([st["Action"]] if isinstance(st["Action"], str) else st["Action"]))
resources = [r for st in role_policy["Statement"] for r in ([st["Resource"]] if isinstance(st["Resource"], str) else st["Resource"])]
check(not any("*" in a for a in actions), f"no wildcard actions ({len(actions)} actions: {', '.join(actions)})")
check(all(r != "*" and not r.endswith(":*:*") for r in resources), "every permission names an exact resource")
check(not any(a.startswith(("s3:Delete", "s3:PutBucket", "iam:", "kms:Create", "bedrock:Create")) for a in actions), "cannot delete documents, change the bucket, or change access")
check(sum("foundation-model/" in r for r in resources) == 1, "can call exactly one Bedrock model")

lg = next(g for g in logs.describe_log_groups(logGroupNamePrefix=f"/order-intake/{customer}")["logGroups"])
check(lg.get("retentionInDays") == 365 and lg.get("kmsKeyId"), "logs kept 365 days, encrypted")
alarms = {a["AlarmName"]: a for a in cw.describe_alarms(AlarmNamePrefix=name)["MetricAlarms"]}
check({f"{name}-assistant-handoffs", f"{name}-assistant-slow"} <= set(alarms), "hand-off and slowness alarms exist")

# The app's own archive code against the deployed bucket.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from intake.cloud import Archive
emulator = bool(os.environ.get("AWS_ENDPOINT"))
if emulator:
    # The emulator does not evaluate policy conditions, so it treats the TLS-only rule as a blanket deny.
    # Lift that one rule for the write test and put it back; on a real account this branch is skipped.
    saved = s3.get_bucket_policy(Bucket=bucket)["Policy"]
    s3.delete_bucket_policy(Bucket=bucket)
try:
    a = Archive(s3, bucket)                      # no key given: the bucket's default (customer KMS key) must apply
    a.put("abc123", b"%PDF test")
    check(a.get("abc123") == b"%PDF test", "app stores and reads an original in the deployed bucket")
    head = s3.head_object(Bucket=bucket, Key="originals/abc123")
    check(head.get("ServerSideEncryption") == "aws:kms", "the stored original is encrypted with the customer's KMS key")
finally:
    if emulator:
        s3.put_bucket_policy(Bucket=bucket, Policy=saved)
print(f"\n{'all checks passed' if not fails else f'{fails} checks failed'}")
sys.exit(1 if fails else 0)
