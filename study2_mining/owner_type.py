"""Owner type (Organization/User) for repositories via the GitHub repository-search API (unauthenticated;
repo: qualifiers batched 10 per query; at most 9 requests per minute). usage: python owner_type.py names.txt out.jsonl"""
import sys, json, time, requests
names = [l.strip() for l in open(sys.argv[1]) if l.strip()]
out = open(sys.argv[2], "a", encoding="utf-8")
for i in range(0, len(names), 10):
    batch = names[i:i + 10]
    for attempt in range(5):
        r = requests.get("https://api.github.com/search/repositories",
                         params=dict(q=" ".join("repo:" + n for n in batch), per_page=100), timeout=60)
        if r.status_code == 200: break
        time.sleep(30)
    got = {it["full_name"].lower(): it for it in r.json().get("items", [])} if r.status_code == 200 else {}
    for n in batch:
        it = got.get(n.lower())
        out.write(json.dumps(dict(full_name=n, owner_type=it["owner"]["type"] if it else None,
                                  found=bool(it), http=r.status_code)) + "\n")
    out.flush(); time.sleep(6.7)
print("DONE")
