"""Weekly job: finds land cleared in the last 60 days, checks it, and rewrites detections.json."""
import datetime as dt
import json
import os
import sys
import time

import ee

PROJECT = os.environ["EE_PROJECT"]
key = json.loads(os.environ["EE_KEY"])
ee.Initialize(ee.ServiceAccountCredentials(key["client_email"], key_data=json.dumps(key)), project=PROJECT)

today = dt.date.today()
a_end = today - dt.timedelta(days=2)          # 2-day delay before anything is shown
a_start = a_end - dt.timedelta(days=60)
b_end = a_end - dt.timedelta(days=365)        # same season last year, so rain and dry months match
b_start = a_start - dt.timedelta(days=365)
iso = lambda d: d.isoformat()

region = ee.FeatureCollection("FAO/GAUL/2015/level0").filter(ee.Filter.eq("ADM0_NAME", "Ghana"))


def prep(img):
    scl = img.select("SCL")
    ok = scl.neq(3).And(scl.neq(8)).And(scl.neq(9)).And(scl.neq(10)).And(scl.neq(11))
    return img.select(["B4", "B8"]).updateMask(ok).divide(10000)


def collection(start, end):
    return (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(region)
            .filterDate(iso(start), iso(end)).filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 60)))


after_col, before_col = collection(a_start, a_end), collection(b_start, b_end)
if after_col.size().getInfo() < 5 or before_col.size().getInfo() < 5:
    print("Too few clear satellite images this week. Keeping the old file.")
    sys.exit(0)

after = after_col.map(prep).median().clip(region)
before = before_col.map(prep).median().clip(region)
ndvi_b = before.normalizedDifference(["B8", "B4"])
ndvi_a = after.normalizedDifference(["B8", "B4"])
cleared = ndvi_b.gt(0.6).And(ndvi_a.lt(0.3)).And(ndvi_a.subtract(ndvi_b).lt(-0.3)).selfMask()
big = cleared.updateMask(cleared.connectedPixelCount(400, True).gte(300))

lc = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").rename("landcover")
water = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0).rename("water")
burned = (ee.ImageCollection("MODIS/061/MCD64A1").filterDate(iso(today - dt.timedelta(days=90)), iso(today + dt.timedelta(days=1)))
          .select("BurnDate").max().gt(0).unmask(0).rename("burned"))

polys = big.reduceToVectors(geometry=region, scale=10, geometryType="polygon", eightConnected=True,
                            maxPixels=1e13, tileScale=4)


def add_geo(f):
    c = f.geometry().centroid(10).coordinates()
    return f.set({"hectares": f.geometry().area(10).divide(10000), "lon": c.get(0), "lat": c.get(1)})


polys = polys.map(add_geo).filter(ee.Filter.gte("hectares", 3))
with_lc = lc.reduceRegions(collection=polys, reducer=ee.Reducer.mode(), scale=30, tileScale=4) \
    .map(lambda f: f.set("landcover", f.get("mode")))
both = water.addBands(burned).reduceRegions(collection=with_lc, reducer=ee.Reducer.max(), scale=30, tileScale=4)
# an export needs a geometry, so each patch becomes a point at its centre
both = both.map(lambda f: ee.Feature(
    ee.Geometry.Point([f.get("lon"), f.get("lat")]),
    f.toDictionary(["lat", "lon", "hectares", "landcover", "water", "burned"])))

asset = f"projects/{PROJECT}/assets/galamsey_latest"
try:
    ee.data.deleteAsset(asset)
except Exception:
    pass
task = ee.batch.Export.table.toAsset(collection=both, description="weekly_detect", assetId=asset)
task.start()
deadline = time.time() + 5 * 3600
while True:
    state = task.status()["state"]
    print("Export state:", state, flush=True)
    if state == "COMPLETED":
        break
    if state in ("FAILED", "CANCELLED") or time.time() > deadline:
        print(task.status())
        sys.exit(1)
    time.sleep(90)

feats = ee.FeatureCollection(asset).limit(5000).getInfo()["features"]
KEEP = {10, 20, 60, 80, 90, 95}
FIX = {9: 10, 19: 20, 29: 30}
new = []
for f in feats:
    p = f["properties"]
    lcv = int(p.get("landcover") or 0)
    lcv = FIX.get(lcv, lcv)
    if lcv in KEEP and not p.get("burned") and (p.get("water") or 0) <= 20 and p["hectares"] >= 3:
        new.append([round(p["lat"], 4), round(p["lon"], 4), round(p["hectares"], 1)])

# keep the date each patch was first seen
try:
    old = json.load(open("detections.json"))["points"]
except Exception:
    old = []
cells = {}
for o in old:
    cells.setdefault((round(o[0] * 200), round(o[1] * 200)), []).append(o)


def find_old(lat, lon):
    cx, cy = round(lat * 200), round(lon * 200)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for o in cells.get((cx + dx, cy + dy), []):
                if abs(o[0] - lat) < 0.003 and abs(o[1] - lon) < 0.003:
                    return o
    return None


out, used = [], set()
for lat, lon, ha in new:
    o = find_old(lat, lon)
    if o:
        used.add(id(o))
    out.append([lat, lon, ha, o[3] if o else iso(today), iso(today)])
for o in old:   # patches missed this week (cloud gaps) stay for 60 days
    if id(o) not in used and (today - dt.date.fromisoformat(o[4])).days <= 60:
        out.append(o)
out.sort(key=lambda r: -r[2])
json.dump({"updated": iso(today), "points": out}, open("detections.json", "w"), separators=(",", ":"))
print(f"Wrote {len(out)} detections ({len(new)} from this week's scan).")
