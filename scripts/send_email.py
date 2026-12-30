import json, os, sys, urllib.request, urllib.error

KEY = os.environ.get("BREVO_KEY", "").strip()
LIST_ID = os.environ.get("BREVO_LIST_ID", "").strip()
SENDER = os.environ.get("BREVO_SENDER", "").strip()
SITE = "https://ghanasocialu.github.io/StopGalamseyNow/"
DRY = "--dry" in sys.argv

if not DRY and not (KEY and LIST_ID and SENDER):
    print("Brevo secrets not set, skipping email.")
    sys.exit(0)

d = json.load(open("detections.json"))
updated = d["updated"]
pts = d["points"]
new = [p for p in pts if p[3] == updated]
total_ha = sum(p[2] for p in pts)
new_ha = sum(p[2] for p in new)
top = sorted(new, key=lambda p: -p[2])[:5]

rows = ""
for p in top:
    link = "https://www.google.com/maps?q=%.5f,%.5f" % (p[0], p[1])
    rows += '<li>%.1f hectares &ndash; <a href="%s">open in Maps</a></li>' % (p[2], link)
if not rows:
    rows = "<li>No new patches this week.</li>"

html = """<div style="font-family:Georgia,serif;max-width:560px;margin:auto;color:#111">
<h2>Stop Galamsey Now &ndash; weekly summary</h2>
<p>Updated %s.</p>
<p><b>%d new</b> satellite-detected land changes this week (about %d hectares).<br>
<b>%d</b> patches on the map in total (about %d hectares).</p>
<p>Largest new patches:</p><ul>%s</ul>
<p><a href="%s">Open the full map</a></p>
<p style="font-size:13px;color:#555">Automated satellite detections, not verified findings.
Please do not visit these sites. Report them to the authorities.</p>
<p style="font-size:12px;color:#777"><a href="{{ unsubscribe }}">Unsubscribe</a></p>
</div>""" % (updated, len(new), round(new_ha), len(pts), round(total_ha), rows, SITE)

if DRY:
    print(html)
    sys.exit(0)

def call(method, path, body=None):
    req = urllib.request.Request(
        "https://api.brevo.com/v3" + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"api-key": KEY, "content-type": "application/json", "accept": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            t = r.read().decode()
            return json.loads(t) if t else {}
    except urllib.error.HTTPError as e:
        print("Brevo error", e.code, e.read().decode())
        sys.exit(1)

c = call("POST", "/emailCampaigns", {
    "name": "Weekly summary " + updated,
    "subject": "Stop Galamsey Now: weekly summary, " + updated,
    "sender": {"name": "Stop Galamsey Now", "email": SENDER},
    "htmlContent": html,
    "recipients": {"listIds": [int(LIST_ID)]},
})
cid = c["id"]
call("POST", "/emailCampaigns/%d/sendNow" % cid)
print("Campaign sent:", cid)
