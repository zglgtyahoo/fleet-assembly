import json, os, sys, urllib.request

url = os.environ.get("MANIFEST_URL")
if not url:
    print("MANIFEST_URL not set")
    sys.exit(1)

with urllib.request.urlopen(url, timeout=60) as r:
    manifest = json.load(r)

job = manifest.get("job")
if not job:
    print("no job in manifest")
    sys.exit(0)

with open("job.env", "w") as f:
    f.write('SET_KEY="%s"\n' % job["set_key"])
    f.write('BUNDLE_URL="%s"\n' % job["bundle_url"])
    f.write('RESULT_PUT_URL="%s"\n' % job["result_put_url"])
print("job fetched:", job["set_key"])
