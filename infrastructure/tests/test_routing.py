"""Check the CloudFront contract and run its inline viewer code locally."""

import itertools
import json
import subprocess
import unittest

from test_foundation import load_template

DOMAIN = "example.test"
PREVIEW_HOST = "d123.cloudfront.net"
MULTI_QUERY = {
    "m": {"value": "1", "multiValue": [{"value": "1"}, {"value": "2"}]},
    "empty": {"value": ""},
    "encoded%20name": {"value": "%2F%26%3D%23+%25"},
}
QUERY_SUFFIX = "?m=1&m=2&empty=&encoded%20name=%2F%26%3D%23+%25"


def request(uri, host=DOMAIN, query=None):
    """Create a CloudFront viewer-request event payload."""
    return {
        "method": "GET",
        "uri": uri,
        "headers": {"host": {"value": host}},
        "querystring": {} if query is None else query,
        "cookies": {},
    }


def resolve(template, value, parameters):
    """Evaluate the local conditions and substitutions used for alias staging."""
    if isinstance(value, list):
        return [item for member in value if (item := resolve(template, member, parameters)) is not None]
    if not isinstance(value, dict):
        return value
    if "Ref" in value:
        return parameters.get(value["Ref"])
    if "Fn::Sub" in value:
        return value["Fn::Sub"].replace("${DomainName}", parameters["DomainName"])
    if "Fn::Equals" in value:
        left, right = resolve(template, value["Fn::Equals"], parameters)
        return left == right
    if "Condition" in value:
        return resolve(template, template["Conditions"][value["Condition"]], parameters)
    if "Fn::And" in value:
        return all(resolve(template, value["Fn::And"], parameters))
    if "Fn::If" in value:
        condition, yes, no = value["Fn::If"]
        selected = yes if resolve(template, {"Condition": condition}, parameters) else no
        return resolve(template, selected, parameters)
    raise AssertionError(f"Unsupported alias expression: {value}")


class RoutingTests(unittest.TestCase):
    """Verify staging, private origin access, and the live URL contract."""

    @classmethod
    def setUpClass(cls):
        """Load the template once without contacting AWS."""
        cls.template = load_template()
        cls.resources = cls.template["Resources"]

    def resource(self, resource_type):
        """Return the logical ID and properties of the sole matching resource."""
        matches = [
            (name, resource["Properties"])
            for name, resource in self.resources.items()
            if resource["Type"] == resource_type
        ]
        self.assertEqual(len(matches), 1, f"Expected one {resource_type} resource")
        return matches[0]

    def run_viewer(self, requests):
        """Execute the rendered template function against a batch of Node events."""
        _, props = self.resource("AWS::CloudFront::Function")
        code = resolve(self.template, props["FunctionCode"], {"DomainName": DOMAIN})
        runner = """
const requests = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(requests.map(request => handler({request}))));
"""
        completed = subprocess.run(
            ["node", "-e", code + "\n" + runner],
            input=json.dumps(requests),
            text=True,
            capture_output=True,
            check=False,
            timeout=5,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def assert_redirect(self, response, location):
        """Require a 301 and the exact canonical location."""
        self.assertEqual(response["statusCode"], 301)
        self.assertEqual(response["headers"]["location"]["value"], location)

    def test_alias_staging(self):
        """The preview distribution has no aliases, independent of the certificate SAN."""
        params = self.template["Parameters"]
        self.assertIn("AttachSiteAliases", params)
        self.assertEqual(params["AttachSiteAliases"]["Type"], "String")
        self.assertEqual(params["AttachSiteAliases"]["Default"], "false")
        self.assertCountEqual(params["AttachSiteAliases"]["AllowedValues"], ["true", "false"])
        distribution, props = self.resource("AWS::CloudFront::Distribution")
        config = props["DistributionConfig"]
        self.assertEqual(config["ViewerCertificate"]["AcmCertificateArn"], {"Ref": "SiteCertificate"})
        self.assertFalse(config["ViewerCertificate"].get("CloudFrontDefaultCertificate", False))
        certificate = self.resources["SiteCertificate"]["Properties"]
        outputs = self.template["Outputs"]
        target = {"Fn::GetAtt": [distribution, "DomainName"]}
        self.assertEqual(outputs["DistributionId"]["Value"], {"Ref": distribution})
        self.assertEqual(outputs["DistributionDomainName"]["Value"], target)
        self.assertNotIn("Condition", outputs["DistributionId"])
        self.assertNotIn("Condition", outputs["DistributionDomainName"])
        self.assertEqual(outputs["ApexDnsTarget"]["Value"], target)
        self.assertEqual(outputs["WwwDnsTarget"]["Value"], target)
        for attach, include_www in itertools.product((False, True), repeat=2):
            with self.subTest(attach=attach, include_www=include_www):
                parameters = {
                    "DomainName": DOMAIN,
                    "AttachSiteAliases": str(attach).lower(),
                    "IncludeWww": str(include_www).lower(),
                }
                aliases = resolve(self.template, config["Aliases"], parameters) or []
                self.assertCountEqual(
                    aliases,
                    ([DOMAIN] if attach else []) + ([f"www.{DOMAIN}"] if attach and include_www else []),
                )
                sans = resolve(self.template, certificate["SubjectAlternativeNames"], parameters) or []
                self.assertEqual(sans, [f"www.{DOMAIN}"] if include_www else [])
                for name, expected in (("ApexDnsTarget", attach), ("WwwDnsTarget", attach and include_www)):
                    self.assertEqual(
                        resolve(self.template, {"Condition": outputs[name]["Condition"]}, parameters),
                        expected,
                    )

    def test_distribution_and_oac(self):
        """The edge uses the private regional S3 API, compression, and custom errors."""
        _, props = self.resource("AWS::CloudFront::Distribution")
        oac, oac_props = self.resource("AWS::CloudFront::OriginAccessControl")
        cache, cache_props = self.resource("AWS::CloudFront::CachePolicy")
        function, function_props = self.resource("AWS::CloudFront::Function")
        config = props["DistributionConfig"]
        for key, value in (
            ("Enabled", True),
            ("PriceClass", "PriceClass_All"),
            ("IPV6Enabled", True),
            ("HttpVersion", "http2and3"),
        ):
            with self.subTest(property=key):
                self.assertEqual(config[key], value)
        self.assertNotIn("Logging", config)
        self.assertFalse(config.get("CacheBehaviors"))
        self.assertEqual(len(config["Origins"]), 1)
        origin = config["Origins"][0]
        self.assertEqual(origin["DomainName"], {"Fn::GetAtt": ["ContentBucket", "RegionalDomainName"]})
        self.assertEqual(origin["OriginAccessControlId"], {"Ref": oac})
        self.assertFalse(origin["S3OriginConfig"].get("OriginAccessIdentity"))
        self.assertEqual(oac_props["OriginAccessControlConfig"]["OriginAccessControlOriginType"], "s3")
        self.assertEqual(oac_props["OriginAccessControlConfig"]["SigningBehavior"], "always")
        self.assertEqual(oac_props["OriginAccessControlConfig"]["SigningProtocol"], "sigv4")

        behavior = config["DefaultCacheBehavior"]
        self.assertEqual(behavior["TargetOriginId"], origin["Id"])
        self.assertEqual(behavior["ViewerProtocolPolicy"], "redirect-to-https")
        self.assertCountEqual(behavior["AllowedMethods"], ["GET", "HEAD"])
        self.assertCountEqual(behavior["CachedMethods"], ["GET", "HEAD"])
        self.assertTrue(behavior["Compress"])
        self.assertEqual(behavior["CachePolicyId"], {"Ref": cache})
        self.assertNotIn("OriginRequestPolicyId", behavior)
        self.assertEqual(
            behavior["FunctionAssociations"],
            [{"EventType": "viewer-request", "FunctionARN": {"Fn::GetAtt": [function, "FunctionARN"]}}],
        )
        self.assertTrue(function_props["AutoPublish"])
        self.assertIn(function_props["FunctionConfig"]["Runtime"], ("cloudfront-js-1.0", "cloudfront-js-2.0"))
        cache_config = cache_props["CachePolicyConfig"]
        self.assertEqual(cache_config["MinTTL"], 0)
        self.assertEqual(
            cache_config["ParametersInCacheKeyAndForwardedToOrigin"],
            {
                "CookiesConfig": {"CookieBehavior": "none"},
                "HeadersConfig": {"HeaderBehavior": "none"},
                "QueryStringsConfig": {"QueryStringBehavior": "none"},
                "EnableAcceptEncodingGzip": True,
                "EnableAcceptEncodingBrotli": True,
            },
        )
        self.assertCountEqual(
            [(error["ErrorCode"], str(error["ResponseCode"]), error["ResponsePagePath"])
             for error in config["CustomErrorResponses"]],
            [(403, "404", "/404.html"), (404, "404", "/404.html")],
        )

    def test_exact_bucket_grant(self):
        """Only this distribution can use the added CloudFront GetObject grant."""
        statements = self.resources["ContentBucketPolicy"]["Properties"]["PolicyDocument"]["Statement"]
        self.assertEqual(len(statements), 2, "Expected the existing deny and one new grant")
        distribution, _ = self.resource("AWS::CloudFront::Distribution")
        self.assertEqual(
            [{key: value for key, value in statement.items() if key != "Sid"}
             for statement in statements if statement["Effect"] == "Allow"],
            [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "cloudfront.amazonaws.com"},
                    "Action": "s3:GetObject",
                    "Resource": {"Fn::Sub": "${ContentBucket.Arn}/*"},
                    "Condition": {
                        "StringEquals": {
                            "AWS:SourceArn": {
                                "Fn::Sub": f"arn:${{AWS::Partition}}:cloudfront::${{AWS::AccountId}}:distribution/${{{distribution}}}",
                            },
                        },
                    },
                }
            ],
        )

    def test_rewrite_indexes_and_files(self):
        """Slash routes get an index, while explicit files and unknown keys pass through."""
        paths = {
            "/": "/index.html",
            "/p/fixing-invalid-helos/": "/p/fixing-invalid-helos/index.html",
            "/p/pxeboot-netboot.xyz-on-mikrotik-router/": "/p/pxeboot-netboot.xyz-on-mikrotik-router/index.html",
            "/2006/12/26/fixing-invalid-helos/": "/2006/12/26/fixing-invalid-helos/index.html",
            "/page/1/": "/page/1/index.html",
            "/posts/page/2/": "/posts/page/2/index.html",
            "/aws-migration-baseline-missing-20261128/": "/aws-migration-baseline-missing-20261128/index.html",
            "/p/mysql-time-zone-different-from-system-time-zone/index.html": None,
            "/p/linux-on-a-budget/screenshot.png": None,
            "/tags/linux/index.xml": None,
            "/bundle.min.js": None,
            "/favicon.ico": None,
            "/fonts/iosevka-latin-400-normal.woff2": None,
            "/sitemap.xml": None,
            "/404.html": None,
            "/CNAME": None,
            "/_redirects": None,
            "/unknown": None,
            "/nested/unknown": None,
            "/unknown.dotted": None,
        }
        events = [request(path, PREVIEW_HOST) for path in paths]
        for event, expected, result in zip(events, paths.values(), self.run_viewer(events), strict=True):
            with self.subTest(uri=event["uri"]):
                self.assertEqual(result, {**event, "uri": expected or event["uri"]})

    def test_slash_redirects_and_query(self):
        """Only known slashless route families redirect, preserving query pairs."""
        paths = (
            "/p/fixing-invalid-helos",
            "/p/pxeboot-netboot.xyz-on-mikrotik-router",
            "/2006/12/26/fixing-invalid-helos",
            "/2019/01/27/using-the-pressure-stall-information-interface-in-kernel-4.20",
            "/page/1",
            "/posts/page/2",
            "/tags/linux/page/2",
            "/posts",
            "/categories",
        )
        events = [request(uri, PREVIEW_HOST, MULTI_QUERY) for uri in paths]
        for uri, result in zip(paths, self.run_viewer(events), strict=True):
            with self.subTest(uri=uri):
                self.assert_redirect(result, f"{uri}/{QUERY_SUFFIX}")

    def test_feed_and_hidden_paths(self):
        """Feed misses reach the origin and built WebFinger paths are not served."""
        pairs = (
            ("/index.xml", "/index.xml"),
            ("/feed/", "/feed/index.xml"),
            ("/feed/index.xml", "/feed/index.xml"),
            ("/feed/rss", "/feed/rss"),
            ("/feed/rss/", "/feed/rss/index.html"),
            ("/feed/atom", "/feed/atom"),
            ("/feed/atom/", "/feed/atom/index.html"),
        )
        hidden = (
            "/.well-known/webfinger",
            "/.well-known/webfinger/",
            "/.well-known/webfinger/index.html",
            "/%2Ewell-known/%77ebfinger",
            "/.well-known%2fwebfinger",
            "/x/../.well-known/webfinger",
        )
        events = [request(uri) for uri, _ in pairs] + [request("/feed")] + [request(uri) for uri in hidden]
        results = self.run_viewer(events)
        for (uri, origin_uri), result in zip(pairs, results[: len(pairs)], strict=True):
            with self.subTest(uri=uri):
                self.assertEqual(result, {**request(uri), "uri": origin_uri})
        self.assert_redirect(results[len(pairs)], "/feed/")
        for uri, result in zip(hidden, results[len(pairs) + 1 :], strict=True):
            with self.subTest(uri=uri):
                self.assertEqual(result["statusCode"], 404)

    def test_www_redirect(self):
        """The www host redirects to the configured apex, not an attacker-supplied host."""
        uri = "/p/fixing-invalid-helos/"
        unsafe_uri = "//offsite.test/\\path\r\nX-Injected: yes"
        spoofed_host = request(uri, f"www.{DOMAIN}.offsite.test", MULTI_QUERY)
        events = [
            request(uri, f"www.{DOMAIN}", MULTI_QUERY),
            request("/p/fixing-invalid-helos", f"WWW.{DOMAIN.upper()}"),
            request(unsafe_uri, f"www.{DOMAIN}", {"name": {"value": "x\r\n&another=#"}}),
            spoofed_host,
        ]
        www, slashless, escaped, unrelated = self.run_viewer(events)
        self.assert_redirect(www, f"https://{DOMAIN}{uri}{QUERY_SUFFIX}")
        self.assert_redirect(slashless, f"https://{DOMAIN}/p/fixing-invalid-helos")
        self.assert_redirect(
            escaped,
            f"https://{DOMAIN}//offsite.test/%5Cpath%0D%0AX-Injected:%20yes?name=x%0D%0A%26another=%23",
        )
        self.assertEqual(unrelated, {**spoofed_host, "uri": uri + "index.html"})
