import copy
from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from gtfs_import import build, write_validated

TODAY=date(2026,12,24)
FILES={
 "agency.txt":"agency_name,agency_url,agency_timezone\nTest,https://example.org,Asia/Ho_Chi_Minh\n",
 "stops.txt":"stop_id,stop_name,stop_lat,stop_lon\na,A,10.77,106.70\nb,B,10.78,106.71\nc,C,10.79,106.72\n",
 "routes.txt":"route_id,route_type,route_short_name,route_long_name\nr,3,TEST,Fixture\n",
 "trips.txt":"route_id,service_id,trip_id,direction_id,trip_headsign\nr,s,t0,0,C\nr,s,t1,1,A\n",
 "stop_times.txt":"trip_id,stop_id,stop_sequence,arrival_time,departure_time,pickup_type,drop_off_type\nt0,b,2,08:05:00,08:05:00,0,0\nt0,a,1,08:00:00,08:00:00,0,1\nt0,c,3,08:10:00,08:10:00,1,0\nt1,c,1,09:00:00,09:00:00,0,1\nt1,b,2,09:05:00,09:05:00,0,0\nt1,a,3,09:10:00,09:10:00,1,0\n",
 "calendar.txt":"service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\ns,1,1,1,1,1,1,1,20261201,20270131\n",
}
def blob(overrides=None):
    f=dict(FILES);f.update(overrides or {})
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w") as z:
        for k,v in f.items(): z.writestr(k,v)
    return out.getvalue()
def fixture(overrides=None):
    return build(blob(overrides),"https://example.org/test.zip","fixture-only","Tests",TODAY,min_routes=1,min_stops=3,min_bus_routes=1)

class Tests(unittest.TestCase):
    def test_direction_and_boarding(self):
        s=fixture()
        self.assertEqual(s["coverage"]["patterns"],2)
        self.assertEqual([x["id"] for x in s["patterns"][0]["stops"]],["a","b","c"])
        self.assertEqual([x["id"] for x in s["patterns"][1]["stops"]],["c","b","a"])
        self.assertFalse(s["patterns"][0]["stops"][-1]["pickup"])
        self.assertEqual(len(s["valid_service_dates"]),14)
    def test_expired(self):
        with self.assertRaisesRegex(ValueError,"active service"):
            fixture({"calendar.txt":FILES["calendar.txt"].replace("20270131","20261220")})
    def test_broken_reference(self):
        with self.assertRaisesRegex(ValueError,"Broken stop_time"):
            fixture({"stop_times.txt":FILES["stop_times.txt"].replace("t0,c,3","t0,z,3")})
    def test_bad_coords(self):
        with self.assertRaisesRegex(ValueError,"coordinate"):
            fixture({"stops.txt":FILES["stops.txt"].replace("10.77,106.70","50,20")})
    def test_duplicate_sequence(self):
        with self.assertRaisesRegex(ValueError,"sequence"):
            fixture({"stop_times.txt":FILES["stop_times.txt"].replace("t0,b,2","t0,b,1")})
    def test_exception(self):
        with self.assertRaisesRegex(ValueError,"active service"):
            fixture({"calendar_dates.txt":"service_id,date,exception_type\ns,20261225,2\n"})
    def test_keep_last_valid(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"network.json"
            original=fixture()
            self.assertTrue(write_validated(original,p))
            self.assertFalse(write_validated(original,p))
            invalid=copy.deepcopy(original);invalid["coverage"]["stops"]=1;invalid["sha256"]="different"
            with self.assertRaisesRegex(ValueError,"Coverage dropped"):
                write_validated(invalid,p)
            self.assertEqual(json.loads(p.read_text()),original)

if __name__=="__main__": unittest.main()
