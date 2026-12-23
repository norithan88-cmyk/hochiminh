#!/usr/bin/env python3
"""Validate an authorized GTFS ZIP and atomically publish a direction-aware, 14-day topology snapshot.

No fare, transfer, trip time or live operation claims are inferred. Requires Python 3.10+,
stdlib only. Public redistribution must first be explicitly approved by the provider.
"""
import argparse
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import zipfile
from zoneinfo import ZoneInfo

MAX_ZIP = 50 * 1024 * 1024
MAX_EXPANDED = 300 * 1024 * 1024
WINDOW = 14
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
REQUIRED = {
    "agency.txt": {"agency_name", "agency_url", "agency_timezone"},
    "stops.txt": {"stop_id", "stop_name", "stop_lat", "stop_lon"},
    "routes.txt": {"route_id", "route_type", "route_short_name", "route_long_name"},
    "trips.txt": {"route_id", "service_id", "trip_id"},
    "stop_times.txt": {"trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time"},
    "calendar.txt": {"service_id", "start_date", "end_date", *WEEKDAYS},
    "calendar_dates.txt": {"service_id", "date", "exception_type"},
}

def fail(msg):
    raise ValueError(msg)

def parse_day(value):
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except (TypeError, ValueError):
        fail("Invalid GTFS service date: " + str(value))

def https_url(value):
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        fail("Provide a public HTTPS URL without login, query token, or fragment.")
    return value

def download(url):
    url = https_url(url)
    req = Request(url, headers={"User-Agent": "hochiminh-navi-transit-import/2.0 (weekly GTFS cache)"})
    with urlopen(req, timeout=60) as response:
        https_url(response.geturl())
        if int(response.headers.get("Content-Length") or 0) > MAX_ZIP:
            fail("GTFS ZIP exceeds 50 MiB")
        data = response.read(MAX_ZIP + 1)
    if len(data) > MAX_ZIP:
        fail("GTFS ZIP exceeds 50 MiB")
    return data

def open_zip(blob):
    if len(blob) > MAX_ZIP:
        fail("GTFS ZIP exceeds 50 MiB")
    z = zipfile.ZipFile(io.BytesIO(blob))
    names = [i.filename for i in z.infolist() if not i.is_dir()]
    if len(set(names)) != len(names) or any("/" in n or "\\" in n for n in names):
        fail("Use a standard GTFS ZIP with unique files at ZIP root")
    if sum(i.file_size for i in z.infolist()) > MAX_EXPANDED:
        fail("Expanded data exceeds 300 MiB")
    if not {"agency.txt","stops.txt","routes.txt","trips.txt","stop_times.txt"}.issubset(names):
        fail("Required GTFS files missing")
    if "calendar.txt" not in names and "calendar_dates.txt" not in names:
        fail("No service calendars")
    return z

def rows(z, filename):
    if filename not in z.namelist():
        return
    with z.open(filename) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as text:
        reader = csv.DictReader(text)
        if reader.fieldnames is None or not REQUIRED[filename].issubset(reader.fieldnames):
            fail("Missing fields in " + filename)
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                fail("Malformed CSV row in " + filename)
            yield {k: v.strip() for k, v in row.items()}

def unique(items, k, name):
    out = {}
    for r in items:
        ident = r[k]
        if not ident or ident in out:
            fail("Empty or duplicate ID in " + name)
        out[ident] = r
    return out

def service_map(z, start):
    dates = [start + timedelta(days=i) for i in range(WINDOW)]
    services = {}
    for service, r in unique(rows(z,"calendar.txt"),"service_id","calendar.txt").items():
        a, b = parse_day(r["start_date"]), parse_day(r["end_date"])
        if a > b or any(r[w] not in ("0","1") for w in WEEKDAYS):
            fail("Invalid weekly calendar: " + service)
        services[service] = {d for d in dates if a <= d <= b and r[WEEKDAYS[d.weekday()]] == "1"}
    exceptions = set()
    for r in rows(z,"calendar_dates.txt"):
        d, service, kind = parse_day(r["date"]), r["service_id"], r["exception_type"]
        if not service or kind not in ("1","2") or (service,d) in exceptions:
            fail("Invalid/duplicate calendar exception")
        exceptions.add((service,d))
        active = services.setdefault(service,set())
        if d not in dates:
            continue
        if kind == "1": active.add(d)
        else: active.discard(d)
    return services, dates

def stop_flag(value):
    # 2/3 require advance arrangements; not offered by this topology.
    if value not in ("","0","1","2","3"):
        fail("Invalid pickup/drop_off_type")
    return value in ("","0")

def build(blob, source, license_name, attribution, asof=None, min_routes=5, min_stops=25, min_bus_routes=3):
    if not all(isinstance(v,str) and v.strip() for v in (source, license_name, attribution)):
        fail("Source, redistribution license and attribution are required")
    today = asof or datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
    with open_zip(blob) as z:
        agencies = list(rows(z,"agency.txt"))
        if not agencies or any(a["agency_timezone"] != "Asia/Ho_Chi_Minh" for a in agencies):
            fail("Agency timezone must be Asia/Ho_Chi_Minh")
        stops = unique(rows(z,"stops.txt"),"stop_id","stops.txt")
        raw_routes = unique(rows(z,"routes.txt"),"route_id","routes.txt")
        routes = {}
        for rid,r in raw_routes.items():
            try: typ = int(r["route_type"])
            except ValueError: fail("Invalid route_type")
            if typ in (1,3,401,402) or 700 <= typ <= 799:
                label = r["route_short_name"] or r["route_long_name"]
                if not label: fail("Unnamed route")
                routes[rid] = {"id":rid,"name":label,"kind":"metro" if typ in (1,401,402) else "bus"}
        services, dates = service_map(z,today)
        trips = unique(rows(z,"trips.txt"),"trip_id","trips.txt")
        active = {}
        for tid,r in trips.items():
            rid, svc = r["route_id"],r["service_id"]
            if rid not in raw_routes or svc not in services:
                fail("Broken trip route/service reference")
            if rid in routes and services[svc]:
                active[tid] = r
        sequences = {tid:[] for tid in active}
        for r in rows(z,"stop_times.txt"):
            tid, sid = r["trip_id"],r["stop_id"]
            if tid not in trips or sid not in stops:
                fail("Broken stop_time trip/stop reference")
            if tid not in active:
                continue
            try:
                sequence = int(r["stop_sequence"])
                if sequence < 0: raise ValueError
            except ValueError:
                fail("Invalid stop_sequence")
            sequences[tid].append((sequence,sid,stop_flag(r.get("pickup_type","")),stop_flag(r.get("drop_off_type",""))))
        patterns = {}
        used_stops, used_routes, service_days = set(),set(),set()
        for tid,seq in sequences.items():
            seq.sort(key=lambda v:v[0])
            if len(seq) < 2 or len({x[0] for x in seq}) != len(seq):
                fail("Invalid/duplicate stop sequence for active trip: " + tid)
            # Do not reverse or collapse directional sequences.
            trip = active[tid]
            direction = trip.get("direction_id","")
            if direction not in ("","0","1"): fail("Invalid direction_id")
            points = tuple((sid,pickup,dropoff) for _,sid,pickup,dropoff in seq)
            if len({x[0] for x in points}) < 2:
                fail("Trip has fewer than two unique stops")
            key = (trip["route_id"],direction,trip.get("trip_headsign",""),points)
            patterns.setdefault(key,set()).update(services[trip["service_id"]])
            used_routes.add(trip["route_id"])
            used_stops.update(x[0] for x in points)
            service_days.update(services[trip["service_id"]])
        if not set(dates[:7]).issubset(service_days):
            fail("Feed does not contain active service on each of the next seven days")
        bus_count = sum(routes[rid]["kind"]=="bus" for rid in used_routes)
        if len(used_routes)<min_routes or len(used_stops)<min_stops or bus_count<min_bus_routes:
            fail("Route/stop coverage below minimum")
        stop_data = {}
        for sid in sorted(used_stops):
            r = stops[sid]
            try: lat,lon = float(r["stop_lat"]),float(r["stop_lon"])
            except (TypeError,ValueError): fail("Missing/invalid coordinate: " + sid)
            # Generous southern Vietnam guard, not a claim of city boundaries.
            if not math.isfinite(lat+lon) or not 9<=lat<=12 or not 105<=lon<=109 or not r["stop_name"]:
                fail("Missing name or coordinate outside expected southern Vietnam region: " + sid)
            if r.get("location_type","") not in ("","0"):
                fail("Non-boarding stop in active trip: " + sid)
            stop_data[sid] = {"name":r["stop_name"],"lat":lat,"lon":lon}
        out_patterns=[]
        for (rid,direction,headsign,points),days in sorted(patterns.items()):
            out_patterns.append({"route_id":rid,"direction":direction,"headsign":headsign,
                "stops":[{"id":sid,"pickup":p,"dropoff":d} for sid,p,d in points],
                "dates":[d.isoformat() for d in sorted(days)]})
        return {"schema":1,"source":source,"license":license_name,"attribution":attribution,
                "sha256":hashlib.sha256(blob).hexdigest(),"imported_at":datetime.now(timezone.utc).isoformat(),
                "timezone":"Asia/Ho_Chi_Minh","window_start":today.isoformat(),"window_end":dates[-1].isoformat(),
                "valid_service_dates":[d.isoformat() for d in sorted(service_days)],
                "coverage":{"routes":len(used_routes),"bus_routes":bus_count,"stops":len(used_stops),"patterns":len(patterns)},
                "routes":{rid:routes[rid] for rid in sorted(used_routes)},"stops":stop_data,"patterns":out_patterns,
                "limitations":"Direction-aware topology only. No fares, departure times, walking connectors, vehicle positions or guaranteed operations. GTFS transfers are not imported."}

def write_validated(snapshot, destination):
    destination = Path(destination)
    if destination.exists():
        old=json.loads(destination.read_text(encoding="utf-8"))
        for key in ("routes","stops","bus_routes"):
            if snapshot["coverage"][key] < old["coverage"][key]*0.7:
                fail("Coverage dropped over 30%; retain previous snapshot pending manual review: " + key)
        if snapshot["sha256"]==old["sha256"] and snapshot["window_start"]==old["window_start"]:
            print("Identical feed and window; no change")
            return False
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=destination.parent,delete=False) as f:
        tmp=Path(f.name)
        try:
            json.dump(snapshot,f,ensure_ascii=False,separators=(",",":"))
            f.write("\n");f.flush();os.fsync(f.fileno())
        except Exception:
            tmp.unlink(missing_ok=True);raise
    try: os.replace(tmp,destination)
    finally: tmp.unlink(missing_ok=True)
    return True

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file",type=Path,help="Local authorized GTFS ZIP; no automatic upload")
    parser.add_argument("--output",type=Path,default=Path("transit/data/gtfs-network.json"))
    args=parser.parse_args()
    if os.environ.get("HCMC_GTFS_REUSE_APPROVED")!="yes":
        fail("No explicit redistribution approval; import stopped")
    url=https_url(os.environ["HCMC_GTFS_URL"])
    license_name=os.environ.get("HCMC_GTFS_LICENSE","").strip()
    attribution=os.environ.get("HCMC_GTFS_ATTRIBUTION","").strip()
    if not license_name or not attribution:
        fail("Set license and attribution before the data fetch")
    blob=args.file.read_bytes() if args.file else download(url)
    snapshot=build(blob,url,license_name,attribution)
    if write_validated(snapshot,args.output):
        print("Validated topology:",snapshot["coverage"],"window:",snapshot["window_start"],snapshot["window_end"])

if __name__=="__main__":
    main()
