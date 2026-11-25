"""Course deployer entry point used by .github/workflows/gitops.yml (reference implementation).

It executes through the testbed's Deployer (testbed/emu.py), which issues one boto3 call per
changed attribute of modules/*/plan.json.  It has been exercised only against the moto
emulator (--emulate); pointing it at a real AWS account is untested.

  python tools/deploy.py plan  [--state .deploy-state.json]
  python tools/deploy.py apply --emulate [--state .deploy-state.json]
  python tools/deploy.py drift --emulate [--report drift-report.json]
Set TESTBED_PATH to the directory that contains the `testbed` package.
"""
import argparse, glob, json, os, sys


def declared(root="."):
    d = {}
    for f in sorted(glob.glob(os.path.join(root, "modules", "*", "plan.json"))):
        x = json.load(open(f))
        x.pop("~end", None)
        d.update(x)
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "apply", "drift"])
    ap.add_argument("--sha", default=os.environ.get("GITHUB_SHA", "local"))
    ap.add_argument("--state", default=".deploy-state.json")
    ap.add_argument("--report", default="drift-report.json")
    ap.add_argument("--emulate", action="store_true", help="run against moto (mock_aws) in-process")
    ap.add_argument("--namespace", default="team")
    a = ap.parse_args()
    want = declared()
    state = json.load(open(a.state)) if os.path.exists(a.state) else {"values": {}}
    if a.cmd == "plan":
        ch = {k: v for k, v in want.items() if json.dumps(state["values"].get(k)) != json.dumps(v)}
        print(json.dumps({"sha": a.sha, "changes": ch}, indent=1))
        return
    if not a.emulate:
        sys.exit("apply/drift are wired only to the emulator here; pass --emulate")
    sys.path.insert(0, os.environ.get("TESTBED_PATH", os.path.join(os.path.dirname(__file__), "..", "..")))
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
    import boto3
    from moto import mock_aws
    from testbed import emu
    with mock_aws():
        rec = emu.TrailRecorder()
        world = emu.AwsWorld(rec, boto3.session.Session())
        dep = emu.Deployer(world, a.namespace)
        n = dep.apply(want)
        if a.cmd == "apply":
            json.dump({"sha": a.sha, "values": dep.state, "ids": dep.ids}, open(a.state, "w"), indent=1, default=str)
            print(f"applied {n} changes; {sum(not e['readOnly'] for e in rec.events)} write events recorded")
        else:
            findings = []
            for k, v in sorted(want.items()):
                addr = k.rsplit(".", 1)[0]
                if k.endswith(".__resource__") or addr not in dep.ids:
                    continue
                live = dep.read_resource(addr).get(k.rsplit(".", 1)[1])
                if json.dumps(live) != json.dumps(v):
                    findings.append({"key": k, "declared": v, "live": live})
            json.dump({"sha": a.sha, "findings": findings}, open(a.report, "w"), indent=1)
            print(f"drift findings: {len(findings)}")


if __name__ == "__main__":
    main()
