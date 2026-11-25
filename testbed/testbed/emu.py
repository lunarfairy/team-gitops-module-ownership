"""Infrastructure spec, boto3 deployer and an independent CloudTrail-shaped recorder.

The student-facing artefact is Terraform HCL (modules/<m>/main.tf).  The machine-
executable equivalent is modules/<m>/plan.json: a flat JSON object with one
"<resource_address>.<attribute>": value pair per line.  The deployer reads plan.json,
diffs it against its own state file (like terraform state, without refresh) and issues
one boto3 call per changed attribute (plus one create call per new resource).
"""
import base64, json, itertools, re as _re
import botocore.credentials

MODULES = ["network", "compute", "data", "identity"]

# resource address -> (module, type, name, optional?)
RESOURCES = {
    "aws_vpc.main":               ("network", "aws_vpc", "main", False),
    "aws_subnet.app":             ("network", "aws_subnet", "app", False),
    "aws_security_group.web":     ("network", "aws_security_group", "web", False),
    "aws_subnet.data":            ("network", "aws_subnet", "data", True),
    "aws_launch_template.app":    ("compute", "aws_launch_template", "app", False),
    "aws_launch_template.worker": ("compute", "aws_launch_template", "worker", True),
    "aws_s3_bucket.assets":       ("data", "aws_s3_bucket", "assets", False),
    "aws_dynamodb_table.orders":  ("data", "aws_dynamodb_table", "orders", False),
    "aws_s3_bucket.logs":         ("data", "aws_s3_bucket", "logs", True),
    "aws_iam_role.app":           ("identity", "aws_iam_role", "app", False),
    "aws_iam_role.worker":        ("identity", "aws_iam_role", "worker", True),
}
# resource type -> {attribute: (domain, initial)}
ATTRS = {
    "aws_vpc": {"enable_dns_hostnames": ([True, False], True),
                "tag_env": (["dev", "staging", "prod"], "dev")},
    "aws_subnet": {"map_public_ip": ([False, True], False),
                   "tag_tier": (["app", "web", "private", "data"], "app")},
    "aws_security_group": {"allow_http": ([True, False], True),
                           "allow_ssh": ([False, True], False)},
    "aws_launch_template": {"instance_type": (["t3.micro", "t3.small", "t3.medium", "t3.large"], "t3.micro"),
                            "http_tokens": (["optional", "required"], "optional"),
                            "monitoring": ([False, True], False),
                            "tag_app": (["web", "api", "batch"], "web")},
    "aws_s3_bucket": {"versioning": (["Enabled", "Suspended"], "Suspended"),
                      "sse": (["AES256", "aws:kms"], "AES256"),
                      "block_public": ([True, False], True)},
    "aws_dynamodb_table": {"pitr": ([False, True], False),
                           "deletion_protection": ([False, True], False)},
    "aws_iam_role": {"max_session": ([3600, 7200, 14400, 43200], 3600),
                     "s3_access": (["read", "readwrite"], "read"),
                     "ddb_access": (["read", "readwrite"], "read"),
                     "description": (["app runtime role", "least-privilege app role", "app role (reviewed)"], "app runtime role")},
}


def module_of_key(key):
    return RESOURCES[key.rsplit(".", 1)[0]][0]


MARK = "__resource__"


def keys_for_resource(addr):
    return [f"{addr}.{a}" for a in ATTRS[RESOURCES[addr][1]]]


def initial_plan():
    plan = {}
    for addr, (mod, rtype, name, opt) in RESOURCES.items():
        if not opt:
            for a, (dom, init) in ATTRS[rtype].items():
                plan[f"{addr}.{a}"] = init
    return plan


def domain(key):
    addr, a = key.rsplit(".", 1)
    return ATTRS[RESOURCES[addr][1]][a][0]


def initial_value(key):
    addr, a = key.rsplit(".", 1)
    return ATTRS[RESOURCES[addr][1]][a][1]


def render_plan_json(plan, module):
    """One key per line, sorted -> git blame granularity == attribute."""
    items = sorted((k, v) for k, v in plan.items() if module_of_key(k) == module)
    lines = ["{"]
    for i, (k, v) in enumerate(items):
        lines.append(f"  {json.dumps(k)}: {json.dumps(v)}" + ("," if i < len(items) - 1 else ""))
    lines.append("}")
    return "\n".join(lines) + "\n"


def render_hcl(plan, module):
    out = [f"# Module: {module} (student-owned; see .github/CODEOWNERS)",
           "# Machine-executable equivalent: plan.json in this directory (one attribute per line).", ""]
    by_res = {}
    for k, v in sorted(plan.items()):
        if module_of_key(k) != module:
            continue
        addr, a = k.rsplit(".", 1)
        by_res.setdefault(addr, []).append((a, v))
    for addr, kv in by_res.items():
        rtype, name = addr.split(".")
        out.append(f'resource "{rtype}" "{name}" {{')
        for a, v in kv:
            out.append(f"  {a} = {json.dumps(v)}")
        out.append("}")
        out.append("")
    return "\n".join(out)


def parse_plan_json(text):
    return json.loads(text) if text else {}


# ---------------------------------------------------------------------------
class CredentialSwitch(botocore.credentials.Credentials):
    """One botocore client per service; the signing credentials are swapped per
    principal (avoids ~0.26 s EC2 client construction per CI run)."""

    def __init__(self):
        super().__init__("AKIAINSTRUCTOR000000", "secret", None)

    def use(self, ak, sk, tok=None):
        self.access_key, self.secret_key, self.token = ak, sk, tok


READ_PREFIXES = ("Describe", "Get", "List", "Head")


class TrailRecorder:
    """Independent CloudTrail-shaped recorder built on botocore event hooks.

    It never reads moto internals: the identity of each request is resolved from the
    access key that actually signed it, using key->identity mappings the recorder
    learned by observing CreateAccessKey and STS AssumeRole* responses (as CloudTrail
    does server side).  Ground-truth tags are kept in a separate side list (truth)
    that reconstructors never receive.
    """

    def __init__(self, account="123456789012", region="us-east-1"):
        self.account, self.region = account, region
        self.events, self.truth = [], []
        self.keymap = {}
        self.clock = lambda: 0.0
        self.truth_tag = None
        self._ids = itertools.count()

    def reset(self):
        self.events, self.truth = [], []

    def register_static(self, ak, identity):
        self.keymap[ak] = identity

    def attach(self, ev):
        ev.register("provide-client-params.*.*", self._capture)
        ev.register("before-call.*.*", self._before)
        ev.register("after-call.*.*", self._after)
        ev.register("after-call-error.*.*", self._after_err)

    @staticmethod
    def _capture(params, context, **kw):
        context["api_params"] = json.loads(json.dumps(params, default=str))

    def _before(self, model, params, request_signer, context, **kw):
        ak = request_signer._credentials.get_frozen_credentials().access_key
        ident = self.keymap.get(ak, {"type": "Unknown", "accessKeyId": ak})
        rp = dict(context.get("api_params", {}))
        ev = {"eventVersion": "1.09-emulated", "eventID": f"ev{next(self._ids):07d}",
              "eventTime": self.clock(), "eventSource": f"{model.service_model.endpoint_prefix}.amazonaws.com",
              "eventName": model.name, "awsRegion": self.region,
              "readOnly": model.name.startswith(READ_PREFIXES),
              "userIdentity": dict(ident), "requestParameters": rp,
              "responseElements": None, "resources": [], "errorCode": None}
        if model.name == "AssumeRoleWithWebIdentity":
            tok = rp.pop("WebIdentityToken", "")
            try:
                payload = json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=="))
            except Exception:
                payload = {}
            ev["userIdentity"] = {"type": "WebIdentityUser",
                                  "principalId": f"token.actions.githubusercontent.com:{payload.get('aud')}:{payload.get('sub')}",
                                  "userName": payload.get("sub"),
                                  "identityProvider": "token.actions.githubusercontent.com"}
        context["_trail_ev"] = ev

    def _finish(self, context, parsed, err):
        ev = context.pop("_trail_ev", None)
        if ev is None:
            return
        if err:
            ev["errorCode"] = err
        else:
            ev["responseElements"] = _slim(parsed)
            name = ev["eventName"]
            if name in ("AssumeRole", "AssumeRoleWithWebIdentity") and "Credentials" in parsed:
                aru, role_arn = parsed["AssumedRoleUser"], ev["requestParameters"]["RoleArn"]
                self.keymap[parsed["Credentials"]["AccessKeyId"]] = {
                    "type": "AssumedRole", "arn": aru["Arn"], "principalId": aru["AssumedRoleId"],
                    "accessKeyId": parsed["Credentials"]["AccessKeyId"],
                    "sessionContext": {"sessionIssuer": {"type": "Role", "arn": role_arn,
                                                         "userName": role_arn.split("/")[-1]}}}
            if name == "CreateAccessKey":
                k = parsed["AccessKey"]
                self.keymap[k["AccessKeyId"]] = {"type": "IAMUser", "userName": k["UserName"],
                                                 "arn": f"arn:aws:iam::{self.account}:user/{k['UserName']}",
                                                 "accessKeyId": k["AccessKeyId"]}
        ev["resources"] = _resources(ev)
        self.events.append(ev)
        self.truth.append(self.truth_tag)

    def _after(self, http_response, parsed, model, context, **kw):
        self._finish(context, parsed, None)

    def _after_err(self, context, exception=None, **kw):
        self._finish(context, None, type(exception).__name__ if exception else "Error")


def _slim(parsed):
    if not isinstance(parsed, dict):
        return None
    return json.loads(json.dumps({k: v for k, v in parsed.items() if k not in ("ResponseMetadata", "Credentials")},
                                 default=str))


def _resources(ev):
    rp, re_ = ev["requestParameters"] or {}, ev["responseElements"] or {}
    ids = [rp[k] for k in ("VpcId", "SubnetId", "GroupId", "LaunchTemplateId", "Bucket", "TableName", "RoleName", "UserName") if k in rp]
    for k, kk in (("Vpc", "VpcId"), ("Subnet", "SubnetId"), ("LaunchTemplate", "LaunchTemplateId")):
        if isinstance(re_.get(k), dict) and kk in re_[k]:
            ids.append(re_[k][kk])
    if "GroupId" in re_:
        ids.append(re_["GroupId"])
    ids += list(rp.get("Resources", []))
    return [{"ARN": i} for i in dict.fromkeys(ids)]


class AwsWorld:
    """Clients bound to one CredentialSwitch inside an active moto mock."""
    SERVICES = ["ec2", "s3", "dynamodb", "iam", "sts"]

    def __init__(self, recorder, session):
        self.rec, self.sw, self.c = recorder, CredentialSwitch(), {}
        for s in self.SERVICES:
            cl = session.client(s, region_name="us-east-1", aws_access_key_id="AKIAINSTRUCTOR000000",
                                aws_secret_access_key="secret")
            cl._request_signer._credentials = self.sw
            recorder.attach(cl.meta.events)
            self.c[s] = cl
        recorder.register_static("AKIAINSTRUCTOR000000",
                                 {"type": "IAMUser", "userName": "instructor-admin",
                                  "arn": f"arn:aws:iam::{recorder.account}:user/instructor-admin",
                                  "accessKeyId": "AKIAINSTRUCTOR000000"})

    def as_admin(self):
        self.sw.use("AKIAINSTRUCTOR000000", "secret")

    def as_creds(self, cred):
        self.sw.use(cred["AccessKeyId"], cred["SecretAccessKey"], cred.get("SessionToken"))


def make_jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).decode().rstrip("=")
    return enc({"alg": "none", "typ": "JWT"}) + "." + enc(claims) + ".emulated-signature"


SESSION_RE = _re.compile(r"^[\w+=,.@-]{2,64}$")  # AWS STS RoleSessionName constraint


def validate_session_name(name):
    """moto 5.2.5 accepts any RoleSessionName (verified), so enforce the STS rule here."""
    if not SESSION_RE.match(name):
        raise ValueError(f"invalid RoleSessionName {name!r}")
    return name


class Deployer:
    """Applies a declared plan (dict key->value) against moto, one call per change."""

    def __init__(self, world, ns):
        self.w, self.ns = world, ns
        self.ids, self.state = {}, {}
        self.refresh_sg = True

    def physical_name(self, addr):
        t, n = addr.split(".")
        return f"{self.ns}-{n}-{t.replace('aws_', '').replace('_', '')}"[:60].lower()

    def create(self, addr, declared):
        mod, rtype, name, opt = RESOURCES[addr]
        c, nm = self.w.c, self.physical_name(addr)
        tagspec = lambda rt: [{"ResourceType": rt, "Tags": [{"Key": "Name", "Value": nm}, {"Key": "tf_address", "Value": addr}]}]
        if rtype == "aws_vpc":
            self.ids[addr] = c["ec2"].create_vpc(CidrBlock="10.0.0.0/16", TagSpecifications=tagspec("vpc"))["Vpc"]["VpcId"]
            self.state[f"{addr}.enable_dns_hostnames"] = False
        elif rtype == "aws_subnet":
            cidr = {"app": "10.0.1.0/24", "data": "10.0.2.0/24"}[name]
            self.ids[addr] = c["ec2"].create_subnet(VpcId=self.ids["aws_vpc.main"], CidrBlock=cidr,
                                                    TagSpecifications=tagspec("subnet"))["Subnet"]["SubnetId"]
            self.state[f"{addr}.map_public_ip"] = False
        elif rtype == "aws_security_group":
            self.ids[addr] = c["ec2"].create_security_group(GroupName=nm, Description="web tier", VpcId=self.ids["aws_vpc.main"],
                                                            TagSpecifications=tagspec("security-group"))["GroupId"]
            self.state[f"{addr}.allow_http"] = False
            self.state[f"{addr}.allow_ssh"] = False
        elif rtype == "aws_launch_template":
            data = {"InstanceType": declared[f"{addr}.instance_type"],
                    "MetadataOptions": {"HttpTokens": declared[f"{addr}.http_tokens"]},
                    "Monitoring": {"Enabled": declared[f"{addr}.monitoring"]}}
            self.ids[addr] = c["ec2"].create_launch_template(LaunchTemplateName=nm, LaunchTemplateData=data,
                                                             TagSpecifications=tagspec("launch-template"))["LaunchTemplate"]["LaunchTemplateId"]
            for a in ("instance_type", "http_tokens", "monitoring"):
                self.state[f"{addr}.{a}"] = declared[f"{addr}.{a}"]
        elif rtype == "aws_s3_bucket":
            c["s3"].create_bucket(Bucket=nm)
            self.ids[addr] = nm
            self.state[f"{addr}.versioning"] = "Suspended"
        elif rtype == "aws_dynamodb_table":
            c["dynamodb"].create_table(TableName=nm, KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                                       AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
                                       BillingMode="PAY_PER_REQUEST", Tags=[{"Key": "tf_address", "Value": addr}])
            self.ids[addr] = nm
            self.state[f"{addr}.pitr"] = False
            self.state[f"{addr}.deletion_protection"] = False
        elif rtype == "aws_iam_role":
            trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"},
                                                             "Action": "sts:AssumeRole"}]}
            c["iam"].create_role(RoleName=nm, AssumeRolePolicyDocument=json.dumps(trust),
                                 Tags=[{"Key": "tf_address", "Value": addr}])
            self.ids[addr] = nm
            self.state[f"{addr}.max_session"] = 3600

    def set_attr(self, key, v):
        addr, a = key.rsplit(".", 1)
        rtype, rid, c = RESOURCES[addr][1], self.ids[addr], self.w.c
        if rtype == "aws_vpc":
            if a == "enable_dns_hostnames":
                c["ec2"].modify_vpc_attribute(VpcId=rid, EnableDnsHostnames={"Value": v})
            else:
                c["ec2"].create_tags(Resources=[rid], Tags=[{"Key": "env", "Value": v}])
        elif rtype == "aws_subnet":
            if a == "map_public_ip":
                c["ec2"].modify_subnet_attribute(SubnetId=rid, MapPublicIpOnLaunch={"Value": v})
            else:
                c["ec2"].create_tags(Resources=[rid], Tags=[{"Key": "tier", "Value": v}])
        elif rtype == "aws_security_group":
            port = 80 if a == "allow_http" else 22
            perm = [{"IpProtocol": "tcp", "FromPort": port, "ToPort": port,
                     "IpRanges": [{"CidrIp": "0.0.0.0/0" if port == 80 else "10.0.0.0/8"}]}]
            # authorize/revoke are not idempotent: refresh the live rule first (as terraform does)
            if self.refresh_sg and self.read_live(key) == v:
                self.state[key] = v
                return
            (c["ec2"].authorize_security_group_ingress if v else c["ec2"].revoke_security_group_ingress)(
                GroupId=rid, IpPermissions=perm)
        elif rtype == "aws_launch_template":
            if a == "tag_app":
                c["ec2"].create_tags(Resources=[rid], Tags=[{"Key": "app", "Value": v}])
            else:
                # moto 5.2.5 does not merge SourceVersion data, so send the full template data
                cur = {x: self.state.get(f"{addr}.{x}") for x in ("instance_type", "http_tokens", "monitoring")}
                cur[a] = v
                data = {"InstanceType": cur["instance_type"], "MetadataOptions": {"HttpTokens": cur["http_tokens"]},
                        "Monitoring": {"Enabled": cur["monitoring"]}}
                c["ec2"].create_launch_template_version(LaunchTemplateId=rid, LaunchTemplateData=data)
        elif rtype == "aws_s3_bucket":
            if a == "versioning":
                c["s3"].put_bucket_versioning(Bucket=rid, VersioningConfiguration={"Status": v})
            elif a == "sse":
                c["s3"].put_bucket_encryption(Bucket=rid, ServerSideEncryptionConfiguration={
                    "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": v}}]})
            else:
                c["s3"].put_public_access_block(Bucket=rid, PublicAccessBlockConfiguration={
                    "BlockPublicAcls": v, "IgnorePublicAcls": v, "BlockPublicPolicy": v, "RestrictPublicBuckets": v})
        elif rtype == "aws_dynamodb_table":
            if a == "pitr":
                c["dynamodb"].update_continuous_backups(TableName=rid, PointInTimeRecoverySpecification={
                    "PointInTimeRecoveryEnabled": v})
            else:
                c["dynamodb"].update_table(TableName=rid, DeletionProtectionEnabled=v)
        elif rtype == "aws_iam_role":
            if a == "max_session":
                # moto's UpdateRole clears an omitted Description (real IAM does not): pass it through
                kw = {"Description": self.state[f"{addr}.description"]} if f"{addr}.description" in self.state else {}
                c["iam"].update_role(RoleName=rid, MaxSessionDuration=v, **kw)
            elif a == "description":
                c["iam"].update_role_description(RoleName=rid, Description=v)
            else:
                svc = "s3" if a == "s3_access" else "dynamodb"
                acts = {"read": [f"{svc}:Get*", f"{svc}:List*"], "readwrite": [f"{svc}:Get*", f"{svc}:List*", f"{svc}:Put*"]}[v]
                doc = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": acts, "Resource": "*"}]}
                c["iam"].put_role_policy(RoleName=rid, PolicyName=a, PolicyDocument=json.dumps(doc))
        self.state[key] = v

    def apply(self, declared, truth_of=None):
        """Diff declared vs state; create missing resources, then set changed attributes."""
        n = 0
        for addr in RESOURCES:
            if addr not in self.ids and any(k.startswith(addr + ".") for k in declared):
                self.w.rec.truth_tag = truth_of(f"{addr}.__resource__") if truth_of else None
                self.create(addr, declared)
                self.state[f"{addr}.__resource__"] = declared.get(f"{addr}.__resource__", RESOURCES[addr][1])
                n += 1
        for key in sorted(declared):
            if key.endswith(".__resource__"):
                continue
            if json.dumps(self.state.get(key)) != json.dumps(declared[key]):
                self.w.rec.truth_tag = truth_of(key) if truth_of else None
                self.set_attr(key, declared[key])
                n += 1
        self.w.rec.truth_tag = None
        return n

    def read_live(self, key):
        addr, a = key.rsplit(".", 1)
        rtype, rid, c = RESOURCES[addr][1], self.ids.get(addr), self.w.c
        if rid is None:
            return None
        if rtype == "aws_vpc":
            if a == "enable_dns_hostnames":
                return c["ec2"].describe_vpc_attribute(VpcId=rid, Attribute="enableDnsHostnames")["EnableDnsHostnames"]["Value"]
            tags = c["ec2"].describe_tags(Filters=[{"Name": "resource-id", "Values": [rid]}, {"Name": "key", "Values": ["env"]}])["Tags"]
            return tags[0]["Value"] if tags else None
        if rtype == "aws_subnet":
            sn = c["ec2"].describe_subnets(SubnetIds=[rid])["Subnets"][0]
            if a == "map_public_ip":
                return sn["MapPublicIpOnLaunch"]
            return {t["Key"]: t["Value"] for t in sn.get("Tags", [])}.get("tier")
        if rtype == "aws_security_group":
            sg = c["ec2"].describe_security_groups(GroupIds=[rid])["SecurityGroups"][0]
            port = 80 if a == "allow_http" else 22
            return any(p.get("FromPort") == port for p in sg["IpPermissions"])
        if rtype == "aws_launch_template":
            if a == "tag_app":
                tags = c["ec2"].describe_tags(Filters=[{"Name": "resource-id", "Values": [rid]}, {"Name": "key", "Values": ["app"]}])["Tags"]
                return tags[0]["Value"] if tags else None
            d = c["ec2"].describe_launch_template_versions(LaunchTemplateId=rid, Versions=["$Latest"])["LaunchTemplateVersions"][0]["LaunchTemplateData"]
            return {"instance_type": d.get("InstanceType"), "http_tokens": d.get("MetadataOptions", {}).get("HttpTokens"),
                    "monitoring": d.get("Monitoring", {}).get("Enabled")}[a]
        if rtype == "aws_s3_bucket":
            if a == "versioning":
                return c["s3"].get_bucket_versioning(Bucket=rid).get("Status", "Suspended")
            if a == "sse":
                return c["s3"].get_bucket_encryption(Bucket=rid)["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"]
            return c["s3"].get_public_access_block(Bucket=rid)["PublicAccessBlockConfiguration"]["BlockPublicAcls"]
        if rtype == "aws_dynamodb_table":
            if a == "pitr":
                return c["dynamodb"].describe_continuous_backups(TableName=rid)["ContinuousBackupsDescription"]["PointInTimeRecoveryDescription"]["PointInTimeRecoveryStatus"] == "ENABLED"
            return c["dynamodb"].describe_table(TableName=rid)["Table"].get("DeletionProtectionEnabled", False)
        if rtype == "aws_iam_role":
            if a in ("max_session", "description"):
                r = c["iam"].get_role(RoleName=rid)["Role"]
                return r["MaxSessionDuration"] if a == "max_session" else r.get("Description")
            doc = c["iam"].get_role_policy(RoleName=rid, PolicyName=a)["PolicyDocument"]
            doc = json.loads(doc) if isinstance(doc, str) else doc
            return "readwrite" if any(x.endswith(":Put*") for x in doc["Statement"][0]["Action"]) else "read"

    def read_resource(self, addr):
        """All live attribute values of one resource with as few describe calls as possible."""
        rtype, rid, c = RESOURCES[addr][1], self.ids.get(addr), self.w.c
        if rid is None:
            return {}
        out = {}
        if rtype in ("aws_vpc", "aws_subnet", "aws_launch_template"):
            tags = {t["Key"]: t["Value"] for t in c["ec2"].describe_tags(
                Filters=[{"Name": "resource-id", "Values": [rid]}])["Tags"]}
        if rtype == "aws_vpc":
            out["enable_dns_hostnames"] = c["ec2"].describe_vpc_attribute(VpcId=rid, Attribute="enableDnsHostnames")["EnableDnsHostnames"]["Value"]
            out["tag_env"] = tags.get("env")
        elif rtype == "aws_subnet":
            out["map_public_ip"] = c["ec2"].describe_subnets(SubnetIds=[rid])["Subnets"][0]["MapPublicIpOnLaunch"]
            out["tag_tier"] = tags.get("tier")
        elif rtype == "aws_security_group":
            sg = c["ec2"].describe_security_groups(GroupIds=[rid])["SecurityGroups"][0]
            ports = {p.get("FromPort") for p in sg["IpPermissions"]}
            out["allow_http"], out["allow_ssh"] = 80 in ports, 22 in ports
        elif rtype == "aws_launch_template":
            d = c["ec2"].describe_launch_template_versions(LaunchTemplateId=rid, Versions=["$Latest"])["LaunchTemplateVersions"][0]["LaunchTemplateData"]
            out.update(instance_type=d.get("InstanceType"), http_tokens=d.get("MetadataOptions", {}).get("HttpTokens"),
                       monitoring=d.get("Monitoring", {}).get("Enabled"), tag_app=tags.get("app"))
        elif rtype == "aws_dynamodb_table":
            out["pitr"] = c["dynamodb"].describe_continuous_backups(TableName=rid)["ContinuousBackupsDescription"]["PointInTimeRecoveryDescription"]["PointInTimeRecoveryStatus"] == "ENABLED"
            out["deletion_protection"] = c["dynamodb"].describe_table(TableName=rid)["Table"].get("DeletionProtectionEnabled", False)
        elif rtype == "aws_iam_role":
            r = c["iam"].get_role(RoleName=rid)["Role"]
            out["max_session"], out["description"] = r["MaxSessionDuration"], r.get("Description")
            for a in ("s3_access", "ddb_access"):
                out[a] = self.read_live(f"{addr}.{a}")
        else:
            for a in ATTRS[rtype]:
                out[a] = self.read_live(f"{addr}.{a}")
        return out
