"""Security checks for CloudFront log delivery and the GitHub deploy role."""

import json
import re
import unittest
from pathlib import Path

import yaml

from test_foundation import INFRA_DIR, PUBLIC_ACCESS_BLOCK, TEMPLATE_PATH, load_template

REPO_DIR = INFRA_DIR.parent
PARAMETERS_EXAMPLE_PATH = INFRA_DIR / "parameters.example.json"
GITHUB_PAGES_WORKFLOW_PATH = REPO_DIR / ".github" / "workflows" / "github_pages.yml"

PROJECT_TAGS = [{"Key": "Project", "Value": {"Ref": "AWS::StackName"}}]
DISTRIBUTION_ARN = {
    "Fn::Sub": "arn:${AWS::Partition}:cloudfront::${AWS::AccountId}:distribution/${SiteDistribution}"
}
LOG_SOURCE_ARN = {
    "Fn::Sub": "arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:*"
}
LOG_FIELDS = [
    "date",
    "time",
    "c-ip",
    "c-country",
    "asn",
    "x-host-header",
    "cs-uri-stem",
    "cs-method",
    "cs(User-Agent)",
    "cs(Referer)",
    "sc-status",
    "sc-bytes",
    "x-edge-result-type",
    "x-edge-location",
    "time-taken",
    "x-edge-request-id",
    "cs-protocol",
    "cs-protocol-version",
    "ssl-protocol",
]
GITHUB_ISSUER = "https://token.actions.githubusercontent.com"
GITHUB_SUBJECT = "repo:major/major.io:ref:refs/heads/main"
SYNTHETIC_PROVIDER = (
    "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com"
)
REPLACE_SENTINEL = "REPLACE_WITH_EXISTING_GITHUB_PROVIDER_ARN"


def only(template, resource_type):
    """Return the logical ID and properties of the sole resource of a type."""
    matches = [
        (name, resource)
        for name, resource in template["Resources"].items()
        if resource["Type"] == resource_type
    ]
    if len(matches) != 1:
        raise AssertionError(f"Expected one {resource_type} resource, found {len(matches)}")
    return matches[0]


def statements_of(resource):
    """Return the statements of a bucket policy resource."""
    return resource["Properties"]["PolicyDocument"]["Statement"]


def cleartext_deny(bucket):
    """Build the expected TLS-only deny for a bucket."""
    return {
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


def resolve(template, value, parameters):
    """Evaluate the local conditions and references used for provider selection."""
    if isinstance(value, list):
        return [resolve(template, item, parameters) for item in value]
    if not isinstance(value, dict):
        return value
    if "Ref" in value:
        return parameters[value["Ref"]]
    if "Fn::If" in value:
        condition, yes, no = value["Fn::If"]
        selected = yes if resolve(template, {"Condition": condition}, parameters) else no
        return resolve(template, selected, parameters)
    if "Condition" in value:
        return resolve(template, template["Conditions"][value["Condition"]], parameters)
    if "Fn::Equals" in value:
        left, right = value["Fn::Equals"]
        return resolve(template, left, parameters) == resolve(template, right, parameters)
    raise AssertionError(f"Unsupported expression: {value}")


class SecurityTests(unittest.TestCase):
    """Verify access logs, OIDC selection, and least-privilege deployment."""

    @classmethod
    def setUpClass(cls):
        """Load the template once without contacting AWS."""
        cls.template = load_template()
        cls.resources = cls.template["Resources"]

    def test_log_delivery_chain(self):
        """CloudFront sends access logs through one source, JSON S3 destination, and delivery."""
        template = self.template
        source_name, source = only(template, "AWS::Logs::DeliverySource")
        destination_name, destination = only(template, "AWS::Logs::DeliveryDestination")
        delivery_name, delivery = only(template, "AWS::Logs::Delivery")
        _, distribution = only(template, "AWS::CloudFront::Distribution")

        self.assertEqual(source["Properties"]["LogType"], "ACCESS_LOGS")
        self.assertEqual(source["Properties"]["ResourceArn"], DISTRIBUTION_ARN)
        self.assertEqual(source["Properties"]["Tags"], PROJECT_TAGS)
        self.assertIn("${SiteDistribution}", source["Properties"]["Name"]["Fn::Sub"])

        self.assertEqual(
            destination["Properties"]["DestinationResourceArn"],
            {"Fn::Sub": "${LogBucket.Arn}/cloudfront"},
        )
        self.assertEqual(destination["Properties"]["OutputFormat"], "json")
        self.assertEqual(destination["Properties"]["Tags"], PROJECT_TAGS)
        self.assertIn("${SiteDistribution}", destination["Properties"]["Name"]["Fn::Sub"])

        self.assertEqual(delivery["Properties"]["DeliverySourceName"], {"Ref": source_name})
        self.assertEqual(
            delivery["Properties"]["DeliveryDestinationArn"],
            {"Fn::GetAtt": [destination_name, "Arn"]},
        )
        self.assertEqual(delivery["DependsOn"], "LogBucketPolicy")
        self.assertEqual(delivery["Properties"]["Tags"], PROJECT_TAGS)

        # 📭 Standard logging v2 replaces legacy distribution logging and uses no log group.
        self.assertNotIn("Logging", distribution["Properties"]["DistributionConfig"])
        self.assertEqual(
            [name for name, resource in self.resources.items() if resource["Type"] == "AWS::Logs::LogGroup"],
            [],
        )
        self.assertEqual(template["Outputs"]["LogPrefix"]["Value"], "cloudfront/")

    def test_private_log_writes(self):
        """Only the log delivery service can check the log bucket and write under its prefix."""
        resources = self.resources
        policy = resources["LogBucketPolicy"]
        self.assertEqual(policy["Properties"]["Bucket"], {"Ref": "LogBucket"})

        statements = statements_of(policy)
        self.assertEqual(
            [statement["Sid"] for statement in statements],
            ["DenyCleartextRequests", "AWSLogsDeliveryAclCheck", "AWSLogsDeliveryWrite"],
        )
        self.assertEqual(statements[0], cleartext_deny("LogBucket"))
        self.assertEqual(
            statements[1],
            {
                "Sid": "AWSLogsDeliveryAclCheck",
                "Effect": "Allow",
                "Principal": {"Service": "delivery.logs.amazonaws.com"},
                "Action": "s3:GetBucketAcl",
                "Resource": {"Fn::GetAtt": ["LogBucket", "Arn"]},
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}},
                    "ArnLike": {"aws:SourceArn": LOG_SOURCE_ARN},
                },
            },
        )
        self.assertEqual(
            statements[2],
            {
                "Sid": "AWSLogsDeliveryWrite",
                "Effect": "Allow",
                "Principal": {"Service": "delivery.logs.amazonaws.com"},
                "Action": "s3:PutObject",
                "Resource": {"Fn::Sub": "${LogBucket.Arn}/cloudfront/*"},
                "Condition": {
                    "StringEquals": {
                        "aws:SourceAccount": {"Ref": "AWS::AccountId"},
                        "s3:x-amz-acl": "bucket-owner-full-control",
                    },
                    "ArnLike": {"aws:SourceArn": LOG_SOURCE_ARN},
                },
            },
        )

        # 🔒 Both buckets keep one TLS-only deny on the bucket and its objects.
        for bucket in ("ContentBucket", "LogBucket"):
            with self.subTest(bucket=bucket):
                statements = statements_of(resources[f"{bucket}Policy"])
                denies = [statement for statement in statements if statement["Effect"] == "Deny"]
                self.assertEqual(denies, [cleartext_deny(bucket)])

        log_bucket = resources["LogBucket"]["Properties"]
        self.assertEqual(log_bucket["PublicAccessBlockConfiguration"], PUBLIC_ACCESS_BLOCK)
        self.assertEqual(
            log_bucket["OwnershipControls"],
            {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
        )

    def test_record_privacy_and_partition(self):
        """Delivery records only the approved fields and partitions by Hive date path."""
        _, delivery = only(self.template, "AWS::Logs::Delivery")
        properties = delivery["Properties"]

        self.assertEqual(properties["RecordFields"], LOG_FIELDS)
        self.assertEqual(len(set(LOG_FIELDS)), len(LOG_FIELDS))
        for excluded in (
            "cs-uri-query",
            "cs(Cookie)",
            "x-forwarded-for",
            "c-port",
            "ssl-cipher",
            "sc-content-type",
            "viewer-request-log-data",
        ):
            with self.subTest(field=excluded):
                self.assertNotIn(excluded, properties["RecordFields"])

        self.assertIs(properties["S3EnableHiveCompatiblePath"], True)
        self.assertEqual(properties["S3SuffixPath"], "/{yyyy}/{MM}/{dd}")

    def test_provider_selection(self):
        """The provider is explicit: an exact GitHub ARN or the CREATE sentinel, never a default."""
        parameter = self.template["Parameters"]["ExistingGitHubOidcProviderArn"]
        self.assertEqual(parameter["Type"], "String")
        self.assertNotIn("Default", parameter)
        self.assertIn("CREATE", parameter["Description"])
        self.assertIn(REPLACE_SENTINEL, parameter["Description"])
        self.assertNotIn("000000000000", parameter["Description"])

        pattern = parameter["AllowedPattern"]
        for accepted in ("CREATE", SYNTHETIC_PROVIDER):
            with self.subTest(value=accepted):
                self.assertIsNotNone(re.fullmatch(pattern, accepted))
        for rejected in (
            "create",
            "",
            REPLACE_SENTINEL,
            "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com/evil",
            "arn:aws:iam::123:oidc-provider/token.actions.githubusercontent.com",
            "arn:aws:iam::123456789012:oidc-provider/token.actions.github.com",
            "arn:aws:iam::123456789012:oidc-provider/accounts.google.com",
            "arn:aws:iam::123456789012:role/github",
        ):
            with self.subTest(value=rejected):
                self.assertIsNone(re.fullmatch(pattern, rejected))

        example_values = {
            item["ParameterKey"]: item["ParameterValue"]
            for item in json.loads(PARAMETERS_EXAMPLE_PATH.read_text(encoding="utf-8"))
        }
        checked_in = example_values["ExistingGitHubOidcProviderArn"]
        self.assertEqual(checked_in, REPLACE_SENTINEL)
        self.assertIsNone(re.fullmatch(pattern, checked_in))
        self.assertIsNotNone(re.fullmatch(pattern, SYNTHETIC_PROVIDER))

        provider_name, provider = only(self.template, "AWS::IAM::OIDCProvider")
        self.assertEqual(provider["Condition"], "CreateGitHubOidcProviderCondition")
        self.assertEqual(provider["DeletionPolicy"], "Retain")
        self.assertEqual(provider["UpdateReplacePolicy"], "Retain")
        self.assertEqual(provider["Properties"]["Url"], GITHUB_ISSUER)
        self.assertEqual(provider["Properties"]["ClientIdList"], ["sts.amazonaws.com"])
        self.assertEqual(provider["Properties"]["Tags"], PROJECT_TAGS)
        self.assertEqual(
            self.template["Conditions"]["CreateGitHubOidcProviderCondition"],
            {"Fn::Equals": [{"Ref": "ExistingGitHubOidcProviderArn"}, "CREATE"]},
        )

        trust = self.resources["DeployRole"]["Properties"]["AssumeRolePolicyDocument"]
        principal = trust["Statement"][0]["Principal"]["Federated"]
        created = resolve(
            self.template,
            principal,
            {
                "ExistingGitHubOidcProviderArn": "CREATE",
                provider_name: "arn:aws:iam::111111111111:oidc-provider/token.actions.githubusercontent.com",
            },
        )
        self.assertEqual(
            created,
            "arn:aws:iam::111111111111:oidc-provider/token.actions.githubusercontent.com",
        )
        existing = resolve(
            self.template,
            principal,
            {"ExistingGitHubOidcProviderArn": SYNTHETIC_PROVIDER},
        )
        self.assertEqual(existing, SYNTHETIC_PROVIDER)

        unconditioned = [
            name
            for name, resource in self.resources.items()
            if resource["Type"] == "AWS::IAM::OIDCProvider" and "Condition" not in resource
        ]
        self.assertEqual(unconditioned, [])

    def test_main_only_trust(self):
        """Only the main branch audience can assume the role, and its name is generated."""
        role = self.resources["DeployRole"]
        trust = role["Properties"]["AssumeRolePolicyDocument"]
        self.assertEqual(trust["Version"], "2012-10-17")
        self.assertEqual(len(trust["Statement"]), 1)

        statement = trust["Statement"][0]
        self.assertEqual(statement["Effect"], "Allow")
        self.assertEqual(statement["Action"], "sts:AssumeRoleWithWebIdentity")
        self.assertEqual(
            statement["Condition"],
            {
                "StringEquals": {
                    "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                    "token.actions.githubusercontent.com:sub": GITHUB_SUBJECT,
                }
            },
        )
        self.assertNotIn("StringLike", statement["Condition"])
        self.assertNotIn("RoleName", role["Properties"])
        self.assertEqual(role["Properties"]["Tags"], PROJECT_TAGS)

    def test_deploy_scope(self):
        """Deploy can manage content objects and invalidate only the site distribution."""
        role = self.resources["DeployRole"]
        self.assertNotIn("ManagedPolicyArns", role["Properties"])
        policies = role["Properties"]["Policies"]
        self.assertEqual([policy["PolicyName"] for policy in policies], ["DeploySite", "PreviewOnlyDeny"])

        statements = {
            statement["Sid"]: statement
            for statement in policies[0]["PolicyDocument"]["Statement"]
        }
        self.assertEqual(
            statements,
            {
                "ListContentBucket": {
                    "Sid": "ListContentBucket",
                    "Effect": "Allow",
                    "Action": ["s3:GetBucketLocation", "s3:ListBucket"],
                    "Resource": {"Fn::GetAtt": ["ContentBucket", "Arn"]},
                },
                "WriteSiteObjects": {
                    "Sid": "WriteSiteObjects",
                    "Effect": "Allow",
                    "Action": ["s3:DeleteObject", "s3:PutObject"],
                    "Resource": {"Fn::Sub": "${ContentBucket.Arn}/*"},
                },
                "SetObjectOwnerAcl": {
                    "Sid": "SetObjectOwnerAcl",
                    "Effect": "Allow",
                    "Action": "s3:PutObjectAcl",
                    "Resource": {"Fn::Sub": "${ContentBucket.Arn}/*"},
                    "Condition": {
                        "StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control"}
                    },
                },
                "InvalidateSiteDistribution": {
                    "Sid": "InvalidateSiteDistribution",
                    "Effect": "Allow",
                    "Action": [
                        "cloudfront:CreateInvalidation",
                        "cloudfront:GetInvalidation",
                    ],
                    "Resource": DISTRIBUTION_ARN,
                },
            },
        )

        actions = set()
        for statement in statements.values():
            action = statement["Action"]
            actions.update([action] if isinstance(action, str) else action)
        self.assertEqual(
            actions,
            {
                "s3:ListBucket",
                "s3:GetBucketLocation",
                "s3:DeleteObject",
                "s3:PutObject",
                "s3:PutObjectAcl",
                "cloudfront:CreateInvalidation",
                "cloudfront:GetInvalidation",
            },
        )
        # 🔐 No external IAM policy attaches to the role beyond the inline grants above.
        external_policies = [
            name
            for name, resource in self.resources.items()
            if resource["Type"]
            in ("AWS::IAM::Policy", "AWS::IAM::RolePolicy", "AWS::IAM::ManagedPolicy")
        ]
        self.assertEqual(external_policies, [])

        self.assertEqual(
            self.template["Outputs"]["DeployRoleArn"]["Value"],
            {"Fn::GetAtt": ["DeployRole", "Arn"]},
        )

    def test_preview_only_deny_overrides_mutations(self):
        """A separate unconditional deny blocks every write until a reviewed change removes it."""
        role = self.resources["DeployRole"]
        policies = {policy["PolicyName"]: policy for policy in role["Properties"]["Policies"]}
        self.assertEqual(set(policies), {"DeploySite", "PreviewOnlyDeny"})

        allows = {
            statement["Sid"]: statement
            for statement in policies["DeploySite"]["PolicyDocument"]["Statement"]
        }
        denies = {
            statement["Sid"]: statement
            for statement in policies["PreviewOnlyDeny"]["PolicyDocument"]["Statement"]
        }
        self.assertEqual(
            set(denies), {"DenyContentObjectMutations", "DenySiteInvalidations"}
        )

        # 🚫 The deny is temporary, unconditional, account-wide, and has no override.
        for name, statement in denies.items():
            with self.subTest(statement=name):
                self.assertEqual(statement["Effect"], "Deny")
                self.assertEqual(statement["Resource"], "*")
                self.assertNotIn("Condition", statement)
                self.assertNotIn("NotAction", statement)
        self.assertEqual(
            denies["DenyContentObjectMutations"]["Action"],
            ["s3:DeleteObject", "s3:PutObject", "s3:PutObjectAcl"],
        )
        self.assertEqual(
            denies["DenySiteInvalidations"]["Action"], "cloudfront:CreateInvalidation"
        )

        # 🔒 Effective policy = allows minus denies: preview can list and read an
        # invalidation but cannot mutate objects or create one.
        allowed_actions = set()
        for statement in allows.values():
            action = statement["Action"]
            allowed_actions.update([action] if isinstance(action, str) else action)
        denied_actions = set()
        for statement in denies.values():
            action = statement["Action"]
            denied_actions.update([action] if isinstance(action, str) else action)
        self.assertEqual(
            allowed_actions & denied_actions,
            {
                "s3:DeleteObject",
                "s3:PutObject",
                "s3:PutObjectAcl",
                "cloudfront:CreateInvalidation",
            },
        )
        self.assertEqual(
            allowed_actions - denied_actions,
            {"s3:GetBucketLocation", "s3:ListBucket", "cloudfront:GetInvalidation"},
        )

        # 🧷 No parameter, condition, or other policy can enable writes in preview.
        template_text = TEMPLATE_PATH.read_text(encoding="utf-8")
        self.assertIn("PreviewOnlyDeny", template_text)
        self.assertNotIn("AllowSiteMutations", template_text)
        preview_policy = policies["PreviewOnlyDeny"]["PolicyDocument"]
        self.assertEqual(preview_policy["Version"], "2012-10-17")
        self.assertEqual(preview_policy["Statement"], list(denies.values()))

    def test_pages_workflow_effective_permissions(self):
        """Build is read-only and only the Pages deploy job can write and mint OIDC tokens."""
        workflow = yaml.safe_load(GITHUB_PAGES_WORKFLOW_PATH.read_text(encoding="utf-8"))
        workflow_permissions = workflow.get("permissions") or {}
        self.assertNotIsInstance(workflow_permissions, str)
        self.assertEqual(
            [scope for scope, access in workflow_permissions.items() if access != "read"],
            [],
        )

        jobs = workflow["jobs"]
        # 🚧 This workflow only builds and publishes Pages; the AWS deploy job belongs in WP08's workflow.
        self.assertEqual(set(jobs), {"build", "deploy"})
        expected = {
            "build": {"contents": "read", "pages": "read"},
            "deploy": {"pages": "write", "id-token": "write"},
        }
        for name, permissions in expected.items():
            with self.subTest(job=name):
                self.assertEqual(jobs[name].get("permissions"), permissions)

        # 🔒 Every job states its own scopes; no job inherits writes from workflow defaults.
        for name, job in jobs.items():
            with self.subTest(job=name):
                self.assertIn("permissions", job)

        # 🔑 OIDC tokens must stay bound to the github-pages environment, and only deploy mints them.
        token_jobs = [
            name
            for name, job in jobs.items()
            if isinstance(job.get("permissions"), dict)
            and job["permissions"].get("id-token") == "write"
        ]
        self.assertEqual(token_jobs, ["deploy"])
        for name in token_jobs:
            with self.subTest(job=name):
                self.assertEqual(jobs[name]["environment"]["name"], "github-pages")


if __name__ == "__main__":
    unittest.main()
