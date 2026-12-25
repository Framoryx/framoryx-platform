import fnmatch
import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "foundation/hml.json"


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.template = json.loads(TEMPLATE.read_text())
        self.resources = self.template["Resources"]
        self.values = {
            "AWS::Partition": "aws",
            "AWS::Region": "us-east-1",
            "AWS::AccountId": "123456789012",
            "ProjectPrefix": "framoryx-hml",
            "StateBucketName": "framoryx-hml-state-test",
            "ArtifactBucketName": "framoryx-hml-artifacts-test",
            "GitHubOwner": "Framoryx",
            "GitHubOwnerId": "1234",
            "GitHubRepository": "framoryx-platform",
            "GitHubRepositoryId": "5678",
            "StateBucket.Arn": "arn:aws:s3:::framoryx-hml-state-test",
            "ArtifactBucket.Arn": "arn:aws:s3:::framoryx-hml-artifacts-test",
            "StateKey.Arn": "arn:aws:kms:us-east-1:123456789012:key/state",
            "ArtifactKey.Arn": "arn:aws:kms:us-east-1:123456789012:key/artifacts",
        }

    def resolve(self, value):
        if isinstance(value, dict) and "Fn::Sub" in value:
            return re.sub(
                r"\$\{([^}]+)\}", lambda found: self.values[found[1]], value["Fn::Sub"]
            )
        if isinstance(value, dict) and "Fn::GetAtt" in value:
            return self.values[".".join(value["Fn::GetAtt"])]
        if isinstance(value, dict) and "Ref" in value:
            return self.values[value["Ref"]]
        if isinstance(value, list):
            return [self.resolve(item) for item in value]
        return value

    def role_statements(self, role):
        properties = self.resources[role]["Properties"]
        return [
            statement
            for reference in properties["ManagedPolicyArns"]
            for statement in self.resources[reference["Ref"]]["Properties"][
                "PolicyDocument"
            ]["Statement"]
        ]

    def direct_permission(self, role, action, resource):
        effects = []
        for statement in self.role_statements(role):
            actions = statement["Action"]
            actions = actions if isinstance(actions, list) else [actions]
            resources = self.resolve(statement["Resource"])
            resources = resources if isinstance(resources, list) else [resources]
            if any(fnmatch.fnmatchcase(action, pattern) for pattern in actions) and any(
                fnmatch.fnmatchcase(resource, pattern) for pattern in resources
            ):
                effects.append(statement["Effect"])
        return "Allow" in effects and "Deny" not in effects

    def test_plan_can_read_foundation_outputs_and_region_version_catalog(self):
        resource = "arn:aws:cloudformation:us-east-1:123456789012:stack/framoryx-hml-foundation/id"
        self.assertTrue(
            self.direct_permission(
                "PlanRole", "cloudformation:DescribeStacks", resource
            )
        )
        self.assertFalse(
            self.direct_permission("PlanRole", "cloudformation:UpdateStack", resource)
        )
        self.assertTrue(
            self.direct_permission("PlanRole", "eks:DescribeClusterVersions", "*")
        )

    def test_trust_accepts_only_exact_main_subjects_and_expected_audience(self):
        for role in ["PlanRole", "ApplyRole"]:
            trust = self.resources[role]["Properties"]["AssumeRolePolicyDocument"][
                "Statement"
            ]
            self.assertEqual(len(trust), 1)
            statement = trust[0]
            self.assertEqual(statement["Action"], "sts:AssumeRoleWithWebIdentity")
            condition = statement["Condition"]["StringEquals"]
            self.assertEqual(
                condition["token.actions.githubusercontent.com:aud"],
                "sts.amazonaws.com",
            )
            subjects = self.resolve(
                condition["token.actions.githubusercontent.com:sub"]
            )
            self.assertCountEqual(
                subjects,
                [
                    "repo:Framoryx/framoryx-platform:ref:refs/heads/main",
                    "repo:Framoryx@1234/framoryx-platform@5678:ref:refs/heads/main",
                ],
            )
            for forbidden in [
                "repo:Framoryx/framoryx-platform:pull_request",
                "repo:Framoryx/framoryx-platform:ref:refs/heads/develop",
                "repo:Attacker/framoryx-platform:ref:refs/heads/main",
            ]:
                self.assertFalse(
                    any(fnmatch.fnmatchcase(forbidden, allowed) for allowed in subjects)
                )
            self.assertNotIn("StringLike", statement["Condition"])
            self.assertTrue(all("*" not in value for value in subjects))
            self.assertEqual(
                self.resources[role]["Properties"]["MaxSessionDuration"],
                3600 if role == "PlanRole" else 7200,
            )

    def test_provider_can_be_reused_without_mutating_existing_identity(self):
        self.assertEqual(
            self.resources["GitHubOidc"]["Condition"], "CreateOidcProvider"
        )
        self.assertEqual(self.resources["GitHubOidc"]["DeletionPolicy"], "Retain")
        self.assertEqual(
            self.resources["GitHubOidc"]["Properties"]["Url"],
            "https://token.actions.githubusercontent.com",
        )
        self.assertEqual(
            self.resources["GitHubOidc"]["Properties"]["ClientIdList"],
            ["sts.amazonaws.com"],
        )
        for role in ["PlanRole", "ApplyRole"]:
            provider = self.resources[role]["Properties"]["AssumeRolePolicyDocument"][
                "Statement"
            ][0]["Principal"]["Federated"]["Fn::If"]
            self.assertEqual(
                provider,
                [
                    "CreateOidcProvider",
                    {"Ref": "GitHubOidc"},
                    {"Ref": "ExistingOidcProviderArn"},
                ],
            )

    def test_storage_and_keys_are_private_separate_and_retained(self):
        for bucket, key in [
            ("StateBucket", "StateKey"),
            ("ArtifactBucket", "ArtifactKey"),
        ]:
            for name in [bucket, key]:
                self.assertEqual(self.resources[name]["DeletionPolicy"], "Retain")
                self.assertEqual(self.resources[name]["UpdateReplacePolicy"], "Retain")
            storage = self.resources[bucket]["Properties"]
            self.assertEqual(storage["VersioningConfiguration"]["Status"], "Enabled")
            self.assertTrue(all(storage["PublicAccessBlockConfiguration"].values()))
            self.assertEqual(
                storage["OwnershipControls"]["Rules"][0]["ObjectOwnership"],
                "BucketOwnerEnforced",
            )
            encryption = storage["BucketEncryption"][
                "ServerSideEncryptionConfiguration"
            ][0]["ServerSideEncryptionByDefault"]
            self.assertEqual(encryption["SSEAlgorithm"], "aws:kms")
            self.assertEqual(encryption["KMSMasterKeyID"], {"Fn::GetAtt": [key, "Arn"]})
            self.assertTrue(self.resources[key]["Properties"]["EnableKeyRotation"])
            self.assertEqual(
                self.resources[key]["Properties"]["PendingWindowInDays"], 30
            )
        self.assertNotEqual(
            self.resources["StateBucket"]["Properties"]["BucketName"],
            self.resources["ArtifactBucket"]["Properties"]["BucketName"],
        )
        self.assertIn("SeparateBuckets", self.template["Rules"])
        self.assertNotIn(
            "LifecycleConfiguration", self.resources["StateBucket"]["Properties"]
        )

    def test_buckets_deny_insecure_transport_for_bucket_and_objects(self):
        for bucket in ["StateBucket", "ArtifactBucket"]:
            statements = self.resources[bucket + "Policy"]["Properties"][
                "PolicyDocument"
            ]["Statement"]
            denied = next(
                item for item in statements if item["Sid"] == "DenyInsecureTransport"
            )
            self.assertEqual(
                (denied["Effect"], denied["Principal"], denied["Action"]),
                ("Deny", "*", "s3:*"),
            )
            self.assertEqual(
                denied["Condition"]["Bool"], {"aws:SecureTransport": "false"}
            )
            resources = self.resolve(denied["Resource"])
            self.assertEqual(
                resources,
                [self.values[bucket + ".Arn"], self.values[bucket + ".Arn"] + "/*"],
            )

    def test_plan_can_lock_but_cannot_write_state_or_bootstrap_bundle(self):
        state = self.values["StateBucket.Arn"] + "/hml/terraform.tfstate"
        self.assertTrue(self.direct_permission("PlanRole", "s3:GetObject", state))
        self.assertFalse(self.direct_permission("PlanRole", "s3:PutObject", state))
        for action in ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]:
            self.assertTrue(
                self.direct_permission("PlanRole", action, state + ".tflock")
            )
        self.assertTrue(
            self.direct_permission(
                "PlanRole",
                "s3:PutObject",
                self.values["ArtifactBucket.Arn"] + "/plans/commit/run.tfplan",
            )
        )
        self.assertFalse(
            self.direct_permission(
                "PlanRole",
                "s3:PutObject",
                self.values["ArtifactBucket.Arn"] + "/bootstrap/commit/bundle.zip",
            )
        )
        self.assertTrue(self.direct_permission("ApplyRole", "s3:PutObject", state))
        self.assertTrue(
            self.direct_permission(
                "ApplyRole",
                "s3:GetObject",
                self.values["ArtifactBucket.Arn"] + "/plans/commit/run.tfplan",
            )
        )
        self.assertTrue(
            self.direct_permission(
                "ApplyRole",
                "s3:PutObject",
                self.values["ArtifactBucket.Arn"] + "/bootstrap/commit/bundle.zip",
            )
        )
        for role in ["PlanRole", "ApplyRole"]:
            self.assertFalse(self.direct_permission(role, "s3:DeleteObject", state))
            self.assertFalse(
                self.direct_permission(role, "s3:DeleteObjectVersion", state)
            )

    def test_roles_do_not_fetch_secretsmanager_values_or_accept_secret_parameters(self):
        self.assertFalse(
            any(
                "GetSecretValue" in action
                for role in ["PlanRole", "ApplyRole"]
                for item in self.role_statements(role)
                for action in item["Action"]
            )
        )
        self.assertFalse(
            any(
                re.search(r"token|password|private.?key|access.?key", parameter, re.I)
                for parameter in self.template["Parameters"]
            )
        )
        self.assertNotIn("NoEcho", json.dumps(self.template))

    def test_direct_foundation_mutations_are_denied(self):
        for role in ["PlanRole", "ApplyRole"]:
            for suffix in ["plan", "apply"]:
                target = (
                    "arn:aws:iam::123456789012:role/framoryx-hml-foundation-" + suffix
                )
                for action in [
                    "iam:PutRolePolicy",
                    "iam:DeleteRole",
                    "iam:UpdateAssumeRolePolicy",
                    "iam:PassRole",
                ]:
                    self.assertFalse(self.direct_permission(role, action, target))
            self.assertFalse(
                self.direct_permission(
                    role,
                    "iam:CreatePolicyVersion",
                    "arn:aws:iam::123456789012:policy/framoryx-hml-foundation-compute-write",
                )
            )
            for name in ["StateKey", "ArtifactKey"]:
                for action in [
                    "kms:PutKeyPolicy",
                    "kms:DisableKey",
                    "kms:ScheduleKeyDeletion",
                    "kms:CreateGrant",
                ]:
                    self.assertFalse(
                        self.direct_permission(role, action, self.values[name + ".Arn"])
                    )
            for name in ["StateBucket", "ArtifactBucket"]:
                self.assertFalse(
                    self.direct_permission(
                        role, "s3:PutBucketPolicy", self.values[name + ".Arn"]
                    )
                )
                self.assertFalse(
                    self.direct_permission(
                        role, "s3:DeleteBucket", self.values[name + ".Arn"]
                    )
                )

    def test_passrole_and_policy_attachment_are_bounded(self):
        statements = self.resources["IdentityWritePolicy"]["Properties"][
            "PolicyDocument"
        ]["Statement"]
        passes = next(
            item for item in statements if item["Sid"] == "PassProjectServiceRoles"
        )
        self.assertEqual(
            passes["Condition"]["StringEquals"]["iam:PassedToService"],
            [
                "eks.amazonaws.com",
                "ec2.amazonaws.com",
                "codebuild.amazonaws.com",
                "pods.eks.amazonaws.com",
            ],
        )
        self.assertEqual(
            self.resolve(passes["Resource"]),
            "arn:aws:iam::123456789012:role/framoryx-hml-*",
        )
        attachment = next(
            item
            for item in statements
            if item["Sid"] == "AttachReviewedServicePolicies"
        )
        policies = self.resolve(attachment["Condition"]["ArnLike"]["iam:PolicyARN"])
        self.assertFalse(
            any(
                fnmatch.fnmatchcase(
                    "arn:aws:iam::aws:policy/AdministratorAccess", policy
                )
                for policy in policies
            )
        )
        self.assertFalse(
            any(
                fnmatch.fnmatchcase(
                    "arn:aws:iam::123456789012:policy/another-project-admin", policy
                )
                for policy in policies
            )
        )

    def test_policies_fit_aws_limits_without_unrestricted_actions(self):
        self.assertLessEqual(TEMPLATE.stat().st_size, 51200)
        for name, resource in self.resources.items():
            if resource["Type"] == "AWS::IAM::ManagedPolicy":
                document = resource["Properties"]["PolicyDocument"]
                self.assertLessEqual(
                    len(json.dumps(document, separators=(",", ":"))), 6144, name
                )
                for statement in document["Statement"]:
                    if statement["Effect"] == "Allow":
                        self.assertNotIn("*", statement["Action"])
                        self.assertNotIn("iam:*", statement["Action"])
                        self.assertNotIn("AdministratorAccess", json.dumps(statement))
            if resource["Type"] == "AWS::IAM::Role":
                self.assertLessEqual(
                    len(resource["Properties"]["ManagedPolicyArns"]), 10
                )

    def test_artifact_expiration_does_not_apply_to_state_or_business_data(self):
        rules = self.resources["ArtifactBucket"]["Properties"][
            "LifecycleConfiguration"
        ]["Rules"]
        expiring = [item for item in rules if "ExpirationInDays" in item]
        self.assertCountEqual(
            [item["Prefix"] for item in expiring], ["plans/", "bootstrap/"]
        )
        for rule in expiring:
            self.assertEqual(rule["ExpirationInDays"], 7)
            self.assertEqual(rule["NoncurrentVersionExpiration"]["NoncurrentDays"], 7)
            self.assertEqual(
                rule["AbortIncompleteMultipartUpload"]["DaysAfterInitiation"], 1
            )
        self.assertCountEqual(
            [
                name
                for name, resource in self.resources.items()
                if resource["Type"] == "AWS::S3::Bucket"
            ],
            ["StateBucket", "ArtifactBucket"],
        )

    def test_workflow_contract_outputs_are_present_and_non_secret(self):
        outputs = self.template["Outputs"]
        self.assertTrue(
            {
                "StateBucket",
                "StateKeyArn",
                "ArtifactBucket",
                "ArtifactKeyArn",
                "PlanRoleArn",
                "ApplyRoleArn",
                "StateObjectKey",
            }.issubset(outputs)
        )
        self.assertEqual(outputs["StateObjectKey"]["Value"], "hml/terraform.tfstate")
        self.assertNotRegex(
            json.dumps(outputs), r"(?i)password|token|private.?key|secret.?value"
        )
        self.assertNotIn("Metadata", self.template)


if __name__ == "__main__":
    unittest.main()
