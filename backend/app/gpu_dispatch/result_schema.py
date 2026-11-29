"""Wire contract for the bounded CPU-side v4 review result."""
import json
import math
import re


MAX_BODY = 8 * 1024 ** 2
MAX_FRAMES = 72_000


def require(test):
    if not test:
        raise ValueError("invalid_result")


def integer(value):
    return type(value) is int and 0 <= value <= MAX_FRAMES


def number(value):
    return type(value) in (float, int) and abs(value) <= 10_000_000 and math.isfinite(value)


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[\w-]{1,128}", value) is not None


def fields(obj, keys):
    return isinstance(obj, dict) and set(obj) == set(keys.split())


def vector(value, length, predicate=number):
    return isinstance(value, list) and len(value) == length and all(predicate(x) for x in value)


def line(value):
    return vector(value, 2, lambda point: vector(point, 2))


def frame_ids(value, n):
    return isinstance(value, list) and all(integer(i) and i < n for i in value)


def validate_event(e, upload_id, n):
    require(fields(e, "video_id scene_id track_id kind type status start_sec end_sec reason crossing "
                      "v4_evidence lane governing_signal observed_signals"))
    require(e["video_id"] == upload_id and integer(e["scene_id"]) and e["scene_id"] > 0 and identifier(e["track_id"]))
    require(e["kind"] == "red_light_review" and e["type"] == "RED_LIGHT"
            and e["status"] in ("UNDETERMINED", "SUSPECTED") and identifier(e["reason"]) and identifier(e["lane"]))
    require(number(e["start_sec"]) and number(e["end_sec"]) and 0 <= e["start_sec"] <= e["end_sec"] <= 1200)
    crossing = e["crossing"]
    require(fields(crossing, "frame_range time_range_sec measurement front_crossing_time_sec timing_source "
                             "registered_support_frames bracket_observations"))
    require(vector(crossing["frame_range"], 2, integer) and crossing["frame_range"][0] <= crossing["frame_range"][1] < n
            and crossing["time_range_sec"] == [e["start_sec"], e["end_sec"]] and crossing["front_crossing_time_sec"] is None
            and crossing["measurement"] == "bounding_box_bottom_center" and identifier(crossing["timing_source"])
            and integer(crossing["registered_support_frames"]))
    anchors = crossing["bracket_observations"]
    require(isinstance(anchors, list) and len(anchors) == 2)
    for anchor, i, t in zip(anchors, crossing["frame_range"], crossing["time_range_sec"]):
        require(fields(anchor, "frame_index time_sec box proxy_xy registered_points") and anchor["frame_index"] == i
                and anchor["time_sec"] == t and vector(anchor["box"], 4) and vector(anchor["proxy_xy"], 2)
                and line(anchor["registered_points"]))
    v = e["v4_evidence"]
    require(fields(v, "model status support_frames before_proxy_frames after_proxy_frames two_sided matches")
            and v["model"] == "v4" and v["status"] == "corroborated_paint" and type(v["two_sided"]) is bool
            and frame_ids(v["before_proxy_frames"], n) and frame_ids(v["after_proxy_frames"], n)
            and isinstance(v["matches"], list) and integer(v["support_frames"]) and v["support_frames"] == len(v["matches"]))
    for match in v["matches"]:
        require(fields(match, "frame_index time_sec learned_points registered_points proxy_xy signed_proxy_distance_px "
                              "max_geometry_error_px visible_sample_points_of_7")
                and integer(match["frame_index"]) and match["frame_index"] < n and number(match["time_sec"])
                and line(match["learned_points"]) and line(match["registered_points"]) and vector(match["proxy_xy"], 2)
                and number(match["signed_proxy_distance_px"]) and number(match["max_geometry_error_px"])
                and integer(match["visible_sample_points_of_7"]) and match["visible_sample_points_of_7"] <= 7)
    g = e["governing_signal"]
    require(fields(g, "status movement_id head_id state red_at_proxy_crossing") and g["status"] in
            ("unassigned", "reviewer_mapped", "mapped_head_not_seen", "ambiguous", "unresolved_across_interval")
            and all(g[k] is None or identifier(g[k]) for k in ("movement_id", "head_id"))
            and g["state"] in (None, "red", "yellow", "green") and type(g["red_at_proxy_crossing"]) in (bool, type(None)))
    if g["status"] == "reviewer_mapped":
        require(g["head_id"] and g["movement_id"] and g["state"] is not None
                and g["red_at_proxy_crossing"] is (g["state"] == "red"))
    else:
        require(all(g[k] is None for k in ("movement_id", "head_id", "state", "red_at_proxy_crossing")))
    require((e["status"] == "SUSPECTED") == (g["red_at_proxy_crossing"] is True))
    require(isinstance(e["observed_signals"], list))
    for h in e["observed_signals"]:
        require(fields(h, "head_id color_frames first_box missing_frames") and identifier(h["head_id"])
                and vector(h["first_box"], 4) and frame_ids(h["missing_frames"], n)
                and isinstance(h["color_frames"], dict) and h["color_frames"].keys() <= {"unknown","red","green","yellow"}
                and all(frame_ids(fs, n) for fs in h["color_frames"].values()))


def canonical_result(result, upload_id, digest):
    required = "video_id source_sha256 frames fps device events"
    require(fields(result, required) or fields(result, required + " last_frame_time_sec"))
    n = result["frames"]
    require(result["video_id"] == upload_id and result["source_sha256"] == digest and integer(n) and n > 0)
    require(number(result["fps"]) and 0 < result["fps"] <= 60 and isinstance(result["device"], str)
            and re.fullmatch(r"cpu|cuda(?::[0-9]{1,3})?", result["device"]))
    if "last_frame_time_sec" in result:
        require(number(result["last_frame_time_sec"]) and 0 <= result["last_frame_time_sec"] <= 1200)
    require(isinstance(result["events"], list) and len(result["events"]) <= n)
    for event in result["events"]:
        validate_event(event, upload_id, n)
        if "last_frame_time_sec" in result:
            require(event["end_sec"] <= result["last_frame_time_sec"] + 1e-6)
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    require(len(raw) <= MAX_BODY)
    return raw
