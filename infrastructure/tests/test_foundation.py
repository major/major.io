"""Static checks for the major.io AWS foundation template and stack policy."""

import json
import re
import unittest
from pathlib import Path

from cfnlint.decode import cfn_yaml

INFRA_DIR = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = INFRA_DIR / "template.yaml"
PARAMETERS_EXAMPLE_PATH = INFRA_DIR / "parameters.example.json"
STACK_POLICY_PATH = INFRA_DIR / "stack-policy.json"
MAX_INLINE_TEMPLATE_BYTES = 51_200
BUCKET_NAMES = ("ContentBucket", "LogBucket")
PUBLIC_ACCESS_BLOCK = {
    "BlockPublicAcls": True,
    "BlockPublicPolicy": True,
    "IgnorePublicAcls": True,
    "RestrictPublicBuckets": True,
}
PROJECT_TAGS = [{"Key": "Project", "Value": {"Ref": "AWS::StackName"}}]


def load_template() -> dict:
    """Load the template with intrinsic functions normalized to plain dicts."""
    return cfn_yaml.load(str(TEMPLATE_PATH))


class FoundationTemplateTests(unittest.TestCase):
    """Checks the declarative contract of the foundation template."""

    def test_monthly_budget_alerts(self):
        """Use two absolute alerts on actual monthly account-wide USD costs."""
        template = load_template()
        budgets = [
            resource for resource in template["Resources"].values()
            if resource["Type"] == "AWS::Budgets::Budget"
        ]
        self.assertEqual(len(budgets), 1)
        self.assertNotIn("Condition", budgets[0])
        props = budgets[0]["Properties"]
        budget = props["Budget"]
        self.assertEqual(budget["BudgetType"], "COST")
        self.assertEqual(budget["TimeUnit"], "MONTHLY")
        self.assertEqual(budget["BudgetLimit"], {"Amount": {"Ref": "BudgetUpperThresholdUsd"}, "Unit": "USD"})
        self.assertFalse(budget.get("CostFilters"))
        self.assertFalse(budget.get("FilterExpression"))
        self.assertNotIn("BillingViewArn", budget)

        params = template["Parameters"]
        email = params["BudgetAlertEmail"]
        self.assertEqual(email["Type"], "String")
        self.assertNotIn("Default", email)
        self.assertIsNone(re.fullmatch(email["AllowedPattern"], ""))
        alerts = props["NotificationsWithSubscribers"]
        self.assertEqual(len(alerts), 2)
        for name, default in (("BudgetLowerThresholdUsd", 5), ("BudgetUpperThresholdUsd", 10)):
            with self.subTest(parameter=name):
                self.assertEqual(params[name]["Type"], "Number")
                self.assertEqual(params[name]["Default"], default)
                self.assertIn(
                    {
                        "Notification": {
                            "ComparisonOperator": "GREATER_THAN",
                            "NotificationType": "ACTUAL",
                            "Threshold": {"Ref": name},
                            "ThresholdType": "ABSOLUTE_VALUE",
                        },
                        "Subscribers": [{"Address": {"Ref": "BudgetAlertEmail"}, "SubscriptionType": "EMAIL"}],
                    },
                    alerts,
                )

    def test_budget_parameter_example(self):
        """Show both proposed thresholds without supplying a deployable email."""
        entries = json.loads(PARAMETERS_EXAMPLE_PATH.read_text(encoding="utf-8"))
        params = {entry["ParameterKey"]: entry["ParameterValue"] for entry in entries}
        self.assertEqual(params.get("BudgetLowerThresholdUsd"), "5")
        self.assertEqual(params.get("BudgetUpperThresholdUsd"), "10")
        self.assertEqual(params.get("BudgetAlertEmail"), "REPLACE_WITH_BUDGET_ALERT_EMAIL")
        pattern = load_template()["Parameters"]["BudgetAlertEmail"]["AllowedPattern"]
        self.assertIsNone(re.fullmatch(pattern, params["BudgetAlertEmail"]))
        self.assertIsNotNone(re.fullmatch(pattern, "billing+alerts@example.org"))

    def test_buckets_are_private_and_retained(self):
        """Both buckets block public access, enforce bucket owner, use SSE-S3, and retain on delete or replace."""
        resources = load_template()["Resources"]
        for name in BUCKET_NAMES:
            with self.subTest(bucket=name):
                resource = resources[name]
                props = resource["Properties"]
                self.assertEqual(resource["Type"], "AWS::S3::Bucket")
                self.assertEqual(resource["DeletionPolicy"], "Retain")
                self.assertEqual(resource["UpdateReplacePolicy"], "Retain")
                self.assertEqual(props["PublicAccessBlockConfiguration"], PUBLIC_ACCESS_BLOCK)
                self.assertEqual(
                    props["OwnershipControls"],
                    {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
                )
                self.assertEqual(
                    props["BucketEncryption"],
                    {
                        "ServerSideEncryptionConfiguration": [
                            {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
                        ]
                    },
                )
                self.assertEqual(props["Tags"], PROJECT_TAGS)
                self.assertNotIn("WebsiteConfiguration", props)
                self.assertNotIn("AccessControl", props)

    def test_lifecycle_matches_retention_parameters(self):
        """Retention parameters have safe defaults and minimums, and each bucket lifecycle uses them."""
        template = load_template()
        params = template["Parameters"]
        for name, default in (("ContentNoncurrentRetentionDays", 7), ("LogRetentionDays", 365)):
            with self.subTest(parameter=name):
                self.assertEqual(params[name]["Type"], "Number")
                self.assertEqual(params[name]["Default"], default)
                self.assertEqual(params[name]["MinValue"], 1)

        content = template["Resources"]["ContentBucket"]["Properties"]
        self.assertEqual(content["VersioningConfiguration"], {"Status": "Enabled"})
        rules = {rule["Id"]: rule for rule in content["LifecycleConfiguration"]["Rules"]}
        self.assertEqual(
            rules["ExpireNoncurrentVersions"]["NoncurrentVersionExpiration"],
            {"NoncurrentDays": {"Ref": "ContentNoncurrentRetentionDays"}},
        )
        self.assertEqual(
            rules["AbortIncompleteMultipartUploads"]["AbortIncompleteMultipartUpload"],
            {"DaysAfterInitiation": 7},
        )
        self.assertEqual(
            set(rules["RemoveExpiredDeleteMarkers"]),
            {"Id", "Status", "ExpiredObjectDeleteMarker"},
        )
        self.assertTrue(rules["RemoveExpiredDeleteMarkers"]["ExpiredObjectDeleteMarker"])
        for rule_id in ("ExpireNoncurrentVersions", "AbortIncompleteMultipartUploads", "RemoveExpiredDeleteMarkers"):
            with self.subTest(rule=rule_id):
                self.assertEqual(rules[rule_id]["Status"], "Enabled")

        logs = template["Resources"]["LogBucket"]["Properties"]
        self.assertNotIn("VersioningConfiguration", logs)
        self.assertEqual(
            logs["LifecycleConfiguration"],
            {
                "Rules": [
                    {
                        "Id": "ExpireLogObjects",
                        "Status": "Enabled",
                        "ExpirationInDays": {"Ref": "LogRetentionDays"},
                    }
                ]
            },
        )

    def test_bucket_policies_deny_cleartext_on_bucket_and_objects(self):
        """Each bucket has one deny for non-TLS requests to the bucket and its objects only."""
        resources = load_template()["Resources"]
        policy_types = sorted(name for name, res in resources.items() if res["Type"] == "AWS::S3::BucketPolicy")
        self.assertEqual(policy_types, ["ContentBucketPolicy", "LogBucketPolicy"])
        for bucket in BUCKET_NAMES:
            policy_name = f"{bucket}Policy"
            with self.subTest(policy=policy_name):
                policy = resources[policy_name]["Properties"]
                self.assertEqual(policy["Bucket"], {"Ref": bucket})
                statements = policy["PolicyDocument"]["Statement"]
                # 🔒 Service grants are checked by the security suite; every bucket keeps this one deny.
                denies = [statement for statement in statements if statement["Effect"] == "Deny"]
                self.assertEqual(
                    denies,
                    [
                        {
                            "Sid": "DenyCleartextRequests",
                            "Effect": "Deny",
                            "Principal": "*",
                            "Action": "s3:*",
                            "Resource": [
                                {"Fn::GetAtt": [bucket, "Arn"]},
                                {"Fn::Sub": f"${{{bucket}.Arn}}/*"},
                            ],
                            "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                        }
                    ],
                )
                self.assertTrue(
                    all(statement["Effect"] == "Allow" for statement in statements if statement["Effect"] != "Deny")
                )

    def test_stack_policy_prevents_bucket_replacement_and_removal(self):
        """The stack policy allows general updates but denies replace and delete on both buckets."""
        statements = json.loads(STACK_POLICY_PATH.read_text(encoding="utf-8"))["Statement"]
        self.assertIn(
            {"Effect": "Allow", "Action": "Update:*", "Principal": "*", "Resource": "*"},
            statements,
        )
        deny_statements = [s for s in statements if s["Effect"] == "Deny"]
        self.assertEqual(
            {s["Resource"]: set(s["Action"]) for s in deny_statements},
            {
                "LogicalResourceId/ContentBucket": {"Update:Replace", "Update:Delete"},
                "LogicalResourceId/LogBucket": {"Update:Replace", "Update:Delete"},
            },
        )
        self.assertEqual(
            {s["Resource"]: s["Principal"] for s in deny_statements},
            {
                "LogicalResourceId/ContentBucket": "*",
                "LogicalResourceId/LogBucket": "*",
            },
        )
        self.assertEqual(len(deny_statements), len(BUCKET_NAMES))

    def test_certificate_uses_manual_dns_and_www_is_opt_in(self):
        """The certificate uses manual DNS validation, caps the primary name at 64 characters, adds www only when IncludeWww is true, and creates no Route 53 records."""
        template = load_template()
        resources = template["Resources"]
        cert = resources["SiteCertificate"]
        self.assertEqual(cert["Type"], "AWS::CertificateManager::Certificate")
        props = cert["Properties"]
        self.assertEqual(props["DomainName"], {"Ref": "DomainName"})
        self.assertEqual(props["ValidationMethod"], "DNS")
        self.assertNotIn("DomainValidationOptions", props)
        self.assertEqual(props["Tags"], PROJECT_TAGS)
        self.assertEqual(
            props["SubjectAlternativeNames"],
            {
                "Fn::If": [
                    "IncludeWwwCondition",
                    [{"Fn::Sub": "www.${DomainName}"}],
                    {"Ref": "AWS::NoValue"},
                ]
            },
        )
        self.assertEqual(
            template["Conditions"]["IncludeWwwCondition"],
            {"Fn::Equals": [{"Ref": "IncludeWww"}, "true"]},
        )
        include_www = template["Parameters"]["IncludeWww"]
        self.assertEqual(include_www["Type"], "String")
        self.assertEqual(include_www["Default"], "false")
        self.assertEqual(include_www["AllowedValues"], ["true", "false"])
        self.assertEqual(template["Parameters"]["DomainName"]["MaxLength"], 64)
        route53_types = [res["Type"] for res in resources.values() if res["Type"].startswith("AWS::Route53")]
        self.assertEqual(route53_types, [])

    def test_template_fits_inline_upload(self):
        """The template stays within the CloudFormation inline upload size limit."""
        size = TEMPLATE_PATH.stat().st_size
        self.assertLessEqual(size, MAX_INLINE_TEMPLATE_BYTES, f"template is {size} bytes")


if __name__ == "__main__":
    unittest.main()
