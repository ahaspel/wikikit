"""Host a book at its own domain: S3 behind CloudFront, DNS in Route 53, search
on the shared search server.  Run from the book's repository:

    H="uv run --no-sync --with boto3 python -m wikikit.site.hosting"
    $H                  say what exists and what is missing; change nothing
    $H --apply          create what is missing, as far as it can go now
    $H --password       set the preview password (typed here, never shown)
    $H --open           take the password off: THE SITE BECOMES PUBLIC
    $H --shut           shut it again, to everyone, until a password is set

It only ADDS, and only things named for this book's domain.  Something already
there under one of those names, and not made by this program (its tag), stops
it: the account holds other sites.  It deletes nothing.  A new site is shut.

boto3, never the `aws` program: an old one silently drops settings it does not
know, and has taken a site down.
"""
import argparse
import getpass
import hashlib
import json
import os
import re
import sys
from base64 import b64encode
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

EDGE = Path(__file__).resolve().parent / "edge"
REGION = "us-east-1"            # where CloudFront looks for certificates
TAG = "wikikit-site"
READER = "reader"               # the preview's one user name
SHUT, OPEN = "unset", ""
# AWS's own ids: the zone every CloudFront alias points to; its managed policies
CLOUDFRONT_ZONE = "Z2FDTNDATAQYW2"
CACHE_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"
CACHE_NEVER = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
FORWARD_ALL_BUT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"
GATE = re.compile(r"var GATE = '([^']*)';")


class NotOurs(SystemExit):
    def __init__(self, what: str):
        super().__init__(f"STOPPED: {what} exists already and this program did not make it.")


def domain() -> str:
    from wikikit.corpora import current_corpus

    return current_corpus().need("site").removeprefix("https://").strip("/")


def items(n: list) -> dict:
    return {"Quantity": len(n), "Items": n}


def code(name: str, **fill: str) -> bytes:
    text = (EDGE / f"{name}.js").read_text(encoding="utf-8")
    for key, value in fill.items():
        blank = f"__{key}__"
        assert text.count(blank) == 1
        text = text.replace(blank, value)
    return text.encode("utf-8")


class Host:
    def __init__(self, apply: bool, *, static_domain: str | None = None):
        """A standalone static site needs neither a book profile nor a search origin."""
        self.static = static_domain is not None
        self.apply, self.domain = apply, static_domain if self.static else domain()
        self.www = f"www.{self.domain}"
        self.serving = f"distribution for {self.domain}"
        self.tags = [{"Key": TAG, "Value": self.domain}]
        self.s3 = boto3.client("s3", region_name=REGION)
        self.cf = boto3.client("cloudfront")
        self.dns = boto3.client("route53")
        self.acm = boto3.client("acm", region_name=REGION)
        self.account = boto3.client("sts").get_caller_identity()["Account"]

    def missing(self, what: str) -> bool:
        """Report a missing thing; True when it is to be made now."""
        print(f"  {'making ' if self.apply else 'MISSING'} {what}")
        return self.apply

    def have(self, what: str) -> None:
        print(f"  ok      {what}")

    def own(self, tags: list, what: str) -> None:
        if {"Key": TAG, "Value": self.domain} not in tags:
            raise NotOurs(what)

    # ── the domain's records ─────────────────────────────────────────────
    def zone(self) -> str | None:
        name = f"DNS zone {self.domain}"
        found = [z for z in self.dns.list_hosted_zones_by_name(DNSName=self.domain)["HostedZones"]
                 if z["Name"] == f"{self.domain}."]
        if found:
            zone = found[0]["Id"].rpartition("/")[2]
            self.own(self.dns.list_tags_for_resource(ResourceType="hostedzone", ResourceId=zone)
                     ["ResourceTagSet"]["Tags"], name)
            self.have(name)
        elif self.missing(name):
            zone = self.dns.create_hosted_zone(
                Name=self.domain, CallerReference=f"{TAG}-{self.domain}",
                HostedZoneConfig={"Comment": f"{TAG} {self.domain}"},
            )["HostedZone"]["Id"].rpartition("/")[2]
            self.dns.change_tags_for_resource(ResourceType="hostedzone", ResourceId=zone, AddTags=self.tags)
        else:
            return None
        servers = self.dns.get_hosted_zone(Id=zone)["DelegationSet"]["NameServers"]
        print("            the registrar's name servers for the domain must be:")
        for server in servers:
            print(f"              {server}")
        return zone

    def record(self, zone: str, name: str, kind: str, **value) -> None:
        got = self.dns.list_resource_record_sets(
            HostedZoneId=zone, StartRecordName=name, StartRecordType=kind, MaxItems="1")["ResourceRecordSets"]
        what = f"DNS record {kind} {name}"
        if got and got[0]["Name"].rstrip(".") == name.rstrip(".") and got[0]["Type"] == kind:
            self.have(what)
        elif self.missing(what):
            self.dns.change_resource_record_sets(HostedZoneId=zone, ChangeBatch={"Changes": [
                {"Action": "CREATE", "ResourceRecordSet": {"Name": name, "Type": kind, **value}}]})

    def certificate(self, zone: str | None) -> str | None:
        """The certificate's ARN once it is ISSUED, else None."""
        name = f"certificate for {self.domain} and {self.www}"
        arn = None
        for page in self.acm.get_paginator("list_certificates").paginate():
            for c in page["CertificateSummaryList"]:
                if c["DomainName"] == self.domain:
                    self.own(self.acm.list_tags_for_certificate(CertificateArn=c["CertificateArn"])["Tags"], name)
                    arn = c["CertificateArn"]
        if arn is None:
            if not self.missing(name):
                return None
            arn = self.acm.request_certificate(
                DomainName=self.domain, SubjectAlternativeNames=[self.www], ValidationMethod="DNS",
                IdempotencyToken=hashlib.sha256(self.domain.encode()).hexdigest()[:32],
                Tags=self.tags)["CertificateArn"]
        cert = self._proofs(arn)
        for option in cert["DomainValidationOptions"]:
            proof = option.get("ResourceRecord")
            if proof and zone:
                self.record(zone, proof["Name"], proof["Type"], TTL=300,
                            ResourceRecords=[{"Value": proof["Value"]}])
        if cert["Status"] != "ISSUED":
            print(f"  WAITING {name}: {cert['Status']}.  It is issued within the hour once the"
                  " registrar has the name servers above; then run this again.")
            return None
        self.have(name)
        return arn

    def _proofs(self, arn: str) -> dict:
        """The certificate, once AWS has worked out its validation records."""
        import time
        for _ in range(15):
            cert = self.acm.describe_certificate(CertificateArn=arn)["Certificate"]
            options = cert.get("DomainValidationOptions", [])
            if options and all("ResourceRecord" in o for o in options):
                break
            time.sleep(2)
        return cert

    # ── the files ────────────────────────────────────────────────────────
    def bucket(self) -> None:
        name = f"bucket {self.domain}"
        try:
            self.s3.head_bucket(Bucket=self.domain)
        except ClientError as e:
            if e.response["Error"]["Code"] != "404":
                raise NotOurs(name) from None
            if not self.missing(name):
                return
            self.s3.create_bucket(Bucket=self.domain)
            self.s3.put_bucket_tagging(Bucket=self.domain, Tagging={"TagSet": self.tags})
        else:
            try:
                tags = self.s3.get_bucket_tagging(Bucket=self.domain)["TagSet"]
            except ClientError:
                tags = []
            self.own(tags, name)
            self.have(name)
        if self.apply:              # nobody reads it but this book's distribution
            self.s3.put_public_access_block(Bucket=self.domain, PublicAccessBlockConfiguration={
                k: True for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy",
                                  "RestrictPublicBuckets")})

    # ── the functions at the edge ────────────────────────────────────────
    def function_name(self, part: str) -> str:
        return f"{self.domain.replace('.', '-')}-{part}"

    def live_code(self, part: str) -> bytes | None:
        try:
            return self.cf.get_function(Name=self.function_name(part), Stage="LIVE")["FunctionCode"].read()
        except ClientError as e:
            if e.response["Error"]["Code"] != "NoSuchFunctionExists":
                raise
            return None

    def gate(self) -> str:
        live = self.live_code("pages")
        return SHUT if live is None else GATE.search(live.decode("utf-8"))[1]

    def function(self, part: str, want: bytes, cases: list) -> None:
        """Bring one function to `want`, tested before it is live."""
        name = self.function_name(part)
        what = f"edge function {name}"
        config = {"Comment": f"{TAG} {self.domain}", "Runtime": "cloudfront-js-2.0"}
        try:
            there = self.cf.describe_function(Name=name, Stage="DEVELOPMENT")
            if there["FunctionSummary"]["FunctionConfig"]["Comment"] != config["Comment"]:
                raise NotOurs(what)
        except ClientError as e:
            if e.response["Error"]["Code"] != "NoSuchFunctionExists":
                raise
            there = None
        if there and self.live_code(part) == want:
            self.have(what)
            return
        if not self.missing(what):
            return
        put = (self.cf.update_function(Name=name, IfMatch=there["ETag"], FunctionConfig=config, FunctionCode=want)
               if there else self.cf.create_function(Name=name, FunctionConfig=config, FunctionCode=want))
        for (method, host, uri, headers), expected in cases:
            event = {"version": "1.0", "context": {"eventType": "viewer-request"},
                     "viewer": {"ip": "198.51.100.1"},
                     "request": {"method": method, "uri": uri, "querystring": {}, "cookies": {},
                                 "headers": {"host": {"value": host},
                                             **{k: {"value": v} for k, v in headers.items()}}}}
            result = self.cf.test_function(Name=name, IfMatch=put["ETag"], Stage="DEVELOPMENT",
                                           EventObject=json.dumps(event).encode())["TestResult"]
            if result.get("FunctionErrorMessage"):
                sys.exit(f"STOPPED: {name} failed its test: {result['FunctionErrorMessage']}; not published")
            out = json.loads(result["FunctionOutput"])
            got = out["response"]["statusCode"] if "response" in out else out["request"]["uri"]
            if got != expected:
                sys.exit(f"STOPPED: {name}: {method} {uri} gave {got}, not {expected}; not published")
        self.cf.publish_function(Name=name, IfMatch=put["ETag"])

    def pages_function(self, gate: str) -> None:
        shut = gate != OPEN
        ask = lambda uri, host=self.domain, **h: ("GET", host, uri, h)
        self.function("pages", code("pages", GATE=gate), [
            (ask("/home.html"), 401 if shut else "/home.html"),
            (ask("/article/01-0073-3b52aa"), 401 if shut else "/viewer.html"),
            (ask("/data/articles/index.json", authorization="Basic bm86bm8="),
             401 if shut else "/data/articles/index.json"),
            (ask("/home.html", self.www), 301),
        ])

    def search_function(self) -> None:
        from wikikit.corpora import current_corpus

        index = current_corpus().need("search_index")
        ask = lambda method, uri: (method, self.domain, f"/search-api{uri}", {})
        own = f"/indexes/{index}"
        self.function("search", code("search", INDEX=index), [
            (ask("POST", own + "/search"), own + "/search"),
            (ask("GET", "/health"), "/health"),
            (ask("POST", "/indexes/another/search"), 403),
            (ask("GET", "/keys"), 403),
            (ask("DELETE", own), 403),
            (ask("POST", own + "/documents"), 403),
        ])

    # ── the distribution ─────────────────────────────────────────────────
    def find_distribution(self) -> dict | None:
        for page in self.cf.get_paginator("list_distributions").paginate():
            for d in page["DistributionList"].get("Items", []):
                if self.domain in d["Aliases"].get("Items", []):
                    self.own(self.cf.list_tags_for_resource(Resource=d["ARN"])["Tags"]["Items"],
                             self.serving)
                    return d
        return None

    def access_control(self) -> str:
        name = self.function_name("files")
        for o in self.cf.list_origin_access_controls().get("OriginAccessControlList", {}).get("Items", []):
            if o["Name"] == name:
                return o["Id"]
        return self.cf.create_origin_access_control(OriginAccessControlConfig={
            "Name": name, "Description": f"{TAG} {self.domain}", "SigningProtocol": "sigv4",
            "SigningBehavior": "always", "OriginAccessControlOriginType": "s3"},
        )["OriginAccessControl"]["Id"]

    def distribution(self, cert: str | None, search_host: str | None) -> dict | None:
        name = self.serving
        there = self.find_distribution()
        if there:
            self.have(f"{name} ({there['Id']}, {there['Status']})")
        elif cert is None:
            print(f"  LATER   {name}: it needs the certificate")
            return None
        elif self.missing(name):
            there = self.cf.create_distribution_with_tags(DistributionConfigWithTags={
                "DistributionConfig": self.config(cert, search_host, self.access_control()),
                "Tags": {"Items": self.tags}})["Distribution"]
        else:
            return None
        if self.apply:
            self.s3.put_bucket_policy(Bucket=self.domain, Policy=json.dumps({
                "Version": "2012-10-17", "Statement": [{
                    "Sid": "ThisDistributionReads", "Effect": "Allow",
                    "Principal": {"Service": "cloudfront.amazonaws.com"}, "Action": "s3:GetObject",
                    "Resource": f"arn:aws:s3:::{self.domain}/*",
                    "Condition": {"StringEquals": {"AWS:SourceArn": there["ARN"]}}}]}))
        return there

    def config(self, cert: str, search_host: str | None, access: str) -> dict:
        def behaviour(target, part, cache, methods, **more):
            return {"TargetOriginId": target, "ViewerProtocolPolicy": "redirect-to-https",
                    "AllowedMethods": {**items(methods), "CachedMethods": items(["GET", "HEAD"])},
                    "Compress": True, "CachePolicyId": cache,
                    "FunctionAssociations": items([{
                        "FunctionARN": f"arn:aws:cloudfront::{self.account}:function/{self.function_name(part)}",
                        "EventType": "viewer-request"}]), **more}
        origins = [{"Id": "files", "DomainName": f"{self.domain}.s3.{REGION}.amazonaws.com",
                    "OriginAccessControlId": access, "S3OriginConfig": {"OriginAccessIdentity": ""}}]
        if not self.static:
            if not search_host:
                raise ValueError("A book needs a search host")
            origins.append({"Id": "search", "DomainName": search_host, "CustomOriginConfig": {
                "HTTPPort": 7700, "HTTPSPort": 443, "OriginProtocolPolicy": "http-only",
                "OriginSslProtocols": items(["TLSv1.2"])}})
        return {
            "CallerReference": f"{TAG}-{self.domain}", "Comment": f"{TAG} {self.domain}",
            "Aliases": items([self.domain, self.www]),
            "DefaultRootObject": "index.html" if self.static else "home.html",
            "Origins": items(origins),
            "DefaultCacheBehavior": behaviour("files", "pages", CACHE_OPTIMIZED, ["GET", "HEAD"]),
            "CacheBehaviors": {"Quantity": 0} if self.static else items([behaviour(
                "search", "search", CACHE_NEVER,
                ["GET", "HEAD", "OPTIONS", "PUT", "PATCH", "POST", "DELETE"],
                PathPattern="/search-api/*", OriginRequestPolicyId=FORWARD_ALL_BUT_HOST)]),
            "ViewerCertificate": {"ACMCertificateArn": cert, "SSLSupportMethod": "sni-only",
                                  "MinimumProtocolVersion": "TLSv1.2_2021"},
            "HttpVersion": "http2and3", "IsIPV6Enabled": True, "PriceClass": "PriceClass_All",
            "Enabled": True}

    def everything(self, search_host: str | None) -> None:
        if not self.static and not search_host:
            raise ValueError("A book needs a search host")
        zone = self.zone()
        cert = self.certificate(zone)
        self.bucket()
        self.pages_function(self.gate())
        if not self.static:
            self.search_function()
        there = self.distribution(cert, search_host)
        if zone and there:
            for name in (self.domain, self.www):
                for kind in ("A", "AAAA"):
                    self.record(zone, name, kind, AliasTarget={
                        "HostedZoneId": CLOUDFRONT_ZONE, "DNSName": there["DomainName"],
                        "EvaluateTargetHealth": False})
        state = {SHUT: "shut to everyone: no password set yet", OPEN: "OPEN TO THE PUBLIC"}
        print(f"  the site is {state.get(self.gate(), 'behind its password')}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = ap.add_mutually_exclusive_group()
    for flag in ("--apply", "--password", "--open", "--shut"):
        what.add_argument(flag, action="store_true")
    ap.add_argument("--search-host", default=os.environ.get("SEARCH_HOST"), help="or SEARCH_HOST")
    args = ap.parse_args()
    host = Host(apply=args.apply or args.password or args.open or args.shut)
    print(f"{host.domain}, in AWS account …{host.account[-4:]}")
    if args.password:
        word = getpass.getpass("New preview password: ")
        if len(word) < 12 or not word.isascii():
            sys.exit("at least 12 characters, plain letters, digits and signs")
        if getpass.getpass("Again: ") != word:
            sys.exit("they differ; nothing changed")
        header = "Basic " + b64encode(f"{READER}:{word}".encode()).decode()
        host.pages_function(hashlib.sha256(header.encode()).hexdigest())
        print(f"set: the user name is {READER!r}")
    elif args.open:
        if input(f"Type the domain to open it to the public ({host.domain}): ") != host.domain:
            sys.exit("nothing changed")
        host.pages_function(OPEN)
    elif args.shut:
        host.pages_function(SHUT)
    else:
        if not args.search_host:
            sys.exit("SEARCH_HOST is not set: the search server's address")
        host.everything(args.search_host)


if __name__ == "__main__":
    main()
