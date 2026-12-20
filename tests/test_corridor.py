"""Cutting a road route into segments: distances, order, coordinates, edge cases."""
import unittest

from fakes import CITIES

from kabniklein import corridor, routing


def line(a, b, steps):
    """[[lon, lat], ...] from city a to city b, like Amazon Location's LineString."""
    (lat1, lon1), (lat2, lon2) = CITIES[a], CITIES[b]
    return [[lon1 + (lon2 - lon1) * i / steps, lat1 + (lat2 - lat1) * i / steps] for i in range(steps + 1)]


class HaversineTest(unittest.TestCase):
    def test_known_distances(self):
        # one degree of latitude is ~111.2 km; Delhi-Lucknow is ~417 km in a straight line
        self.assertAlmostEqual(corridor.haversine_km([77, 26], [77, 27]), 111.2, delta=0.2)
        d = corridor.haversine_km([CITIES["delhi"][1], CITIES["delhi"][0]], [CITIES["lucknow"][1], CITIES["lucknow"][0]])
        self.assertAlmostEqual(d, 417, delta=5)

    def test_symmetric_and_zero(self):
        a, b = [77.2, 28.6], [80.9, 26.8]
        self.assertAlmostEqual(corridor.haversine_km(a, b), corridor.haversine_km(b, a))
        self.assertEqual(corridor.haversine_km(a, a), 0)


class BuildTest(unittest.TestCase):
    def test_segments_are_about_25_km_and_cover_the_route(self):
        built = corridor.build(line("delhi", "lucknow", 400), "D → L", 70)
        segs = built["segments"]
        self.assertEqual(built["segment_km"], 25)
        self.assertEqual(segs[0]["km_start"], 0)
        self.assertEqual(segs[-1]["km_end"], built["total_km"])
        for a, b in zip(segs, segs[1:]):
            self.assertEqual(a["km_end"], b["km_start"])  # no gaps, no overlaps
        for s in segs:
            self.assertTrue(12.5 <= s["km_end"] - s["km_start"] <= 37.5, s)
        self.assertEqual([s["id"] for s in segs], list(range(len(segs))))

    def test_short_tail_is_folded_into_the_last_segment(self):
        built = corridor.build([[77.0, 26.0 + i * 0.001] for i in range(301)], "A → B", 70)  # ~33 km
        self.assertEqual(len(built["segments"]), 1)
        self.assertAlmostEqual(built["segments"][0]["km_end"], 33.4, delta=0.2)

    def test_paths_and_points_are_lat_lon_and_follow_the_direction_of_travel(self):
        coords = line("delhi", "lucknow", 400)
        built = corridor.build(coords, "D → L", 70)
        first, last = built["segments"][0], built["segments"][-1]
        self.assertEqual(first["path"][0], [round(coords[0][1], 4), round(coords[0][0], 4)])
        self.assertEqual(last["path"][-1], [round(coords[-1][1], 4), round(coords[-1][0], 4)])
        for s in built["segments"]:
            self.assertTrue(20 < s["lat"] < 30 and 75 < s["lon"] < 82, s)  # lat/lon not swapped
        # going east: each forecast point is further east than the last
        lons = [s["lon"] for s in built["segments"]]
        self.assertEqual(lons, sorted(lons))

    def test_forecast_point_is_the_middle_of_its_segment(self):
        built = corridor.build([[77.0, 26.0 + i * 0.01] for i in range(301)], "A → B", 70)
        for s in built["segments"]:
            km_mid = (s["km_start"] + s["km_end"]) / 2
            self.assertAlmostEqual(corridor.haversine_km([77.0, 26.0], [s["lon"], s["lat"]]), km_mid, delta=0.1)

    def test_segment_path_ends_touch(self):
        built = corridor.build(line("chandigarh", "delhi", 300), "C → D", 70)
        for a, b in zip(built["segments"], built["segments"][1:]):
            self.assertEqual(a["path"][-1], b["path"][0])

    def test_long_routes_use_longer_segments_but_at_most_40(self):
        built = corridor.build(line("amritsar", "chennai", 2400), "A → C", 70)
        self.assertGreater(built["total_km"], 2000)
        self.assertGreater(built["segment_km"], 25)
        self.assertLessEqual(len(built["segments"]), 41)
        for km in (100, 999, 1000, 1001, 1600, 2500):
            self.assertLessEqual(km / corridor.segment_length_for(km), 40.5)

    def test_duplicate_points_do_not_break_interpolation(self):
        coords = [[77.0, 26.0], [77.0, 26.0], [77.0, 26.5], [77.0, 26.5], [77.0, 27.0]]
        built = corridor.build(coords, "A → B", 70)
        self.assertAlmostEqual(built["total_km"], 111.2, delta=0.2)
        self.assertTrue(all(isinstance(s["lat"], float) for s in built["segments"]))

    def test_empty_or_single_point_geometry_gives_no_segments(self):
        self.assertEqual(corridor.build([[77.0, 26.0]], "A → B", 70)["segments"], [])
        self.assertEqual(corridor.build([[77.0, 26.0], [77.0, 26.0]], "A → B", 70)["segments"], [])

    def test_namer_names_each_segment_and_failures_fall_back(self):
        built = corridor.build(line("delhi", "agra", 200), "D → A", 70, namer=lambda pts: [None, "Mathura"] + [None] * 20)
        self.assertEqual(built["segments"][0]["name"], "km 0")
        self.assertEqual(built["segments"][1]["name"], "Mathura")


class PointParsingTest(unittest.TestCase):
    def test_points_and_place_names(self):
        self.assertEqual(routing.parse_point("28.6139,77.2090"), (28.6139, 77.209))
        self.assertIsNone(routing.parse_point("Kanpur"))
        self.assertIsNone(routing.parse_point(""))
        self.assertIsNone(routing.parse_point(None))
        self.assertIsNone(routing.parse_point("28.6,77.2,5"))
        self.assertIsNone(routing.parse_point("NH 19, km 28,77"))

    def test_outside_india(self):
        for text in ("51.5,-0.12", "0,0", "-28.6,77.2", "40.7,-74.0"):
            with self.assertRaises(routing.PlaceNotFound, msg=text):
                routing.parse_point(text)

    def test_is_point_does_not_raise(self):
        self.assertTrue(routing.is_point("51.5,-0.12"))
        self.assertFalse(routing.is_point("Delhi"))


if __name__ == "__main__":
    unittest.main()
