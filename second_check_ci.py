#!/usr/bin/env python3
"""CI-side second check (二檢) for one uploaded YouTube video.

Runs inside GitHub Actions (muse-secondcheck.yml). Reads manifest.json:
  {key, video_id, expected_duration_s|null}
Downloads the public video with yt-dlp (no login), then applies the
objective ruler available remotely: duration, streams, 12-point frame
non-black, per-point audio energy + full-track mean volume. Writes
result.json in cwd; the workflow uploads it to the presigned PUT URL.

Verdicts: PASS / FAIL / DATA_GAP (download failed -> work account must
pull it locally; never silently dropped, per 联动规则 三).
"""
import json
import random
import subprocess
import sys
import time


def run(cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, timeout=timeout)


def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-show_entries", "stream=codec_type,codec_name,width,height,duration",
             "-of", "json", path], timeout=120)
    return json.loads(r.stdout)


def frame_luma(path, t, w=32):
    r = run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", path,
             "-frames:v", "1", "-vf", "scale=%d:-1" % w,
             "-f", "rawvideo", "-pix_fmt", "gray", "-"], timeout=120)
    d = r.stdout
    return (sum(d) / len(d)) if d else None


def volume_db(path, t, window=10.0, audio_only=False):
    cmd = ["ffmpeg", "-v", "info", "-ss", str(t), "-i", path, "-t", str(window),
           "-vn", "-af", "volumedetect", "-f", "null", "-"]
    r = run(cmd, timeout=180)
    for line in r.stderr.decode(errors="replace").splitlines():
        if "mean_volume" in line:
            try:
                return float(line.rsplit(":", 1)[1].strip().replace("dB", ""))
            except Exception:
                return None
    return None


def main():
    t0 = time.time()
    man = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "manifest.json"))
    row = {"key": man.get("key"), "video_id": man.get("video_id"),
           "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    url = "https://www.youtube.com/watch?v=%s" % man["video_id"]
    # YouTube blocks the default web client from datacenter IPs ("Sign in
    # to confirm you're not a bot", seen on the first smoke run). Public
    # videos usually still serve the tv/android player clients without any
    # login or cookies -- try them in order, first success wins.
    import os
    dl = None
    attempts = [("default", False), ("tv", False), ("android", False),
                ("web_safari", False), ("ios", False),
                ("tv+impersonate", True), ("android+impersonate", True),
                ("web_safari+impersonate", True)]
    for client, impersonate in attempts:
        cmd = ["python3", "-m", "yt_dlp", "-f",
               "bv*[height<=720]+ba/b[height<=720]/b",
               "--merge-output-format", "mp4", "-o", "video.mp4", url]
        base_client = client.split("+")[0]
        if base_client != "default":
            cmd += ["--extractor-args", "youtube:player_client=%s" % base_client]
        if impersonate:
            cmd += ["--impersonate", "chrome"]
        dl = run(cmd, timeout=1200)
        if dl.returncode == 0 and os.path.isfile("video.mp4"):
            row["download_client"] = client
            break
        try:
            os.remove("video.mp4")
        except Exception:
            pass
    if dl is None or dl.returncode != 0 or not os.path.isfile("video.mp4"):
        row["verdict"] = "DATA_GAP"
        row["reason"] = "yt-dlp download failed rc=%s tail=%s" % (
            dl.returncode, dl.stderr.decode(errors="replace")[-300:])
        row["total_s"] = round(time.time() - t0, 1)
        json.dump(row, open("result.json", "w"))
        print(json.dumps(row, ensure_ascii=False))
        return
    cp = probe("video.mp4")
    dur = float(cp["format"]["duration"])
    row["duration_s"] = round(dur, 3)
    vs = [s for s in cp["streams"] if s["codec_type"] == "video"]
    as_ = [s for s in cp["streams"] if s["codec_type"] == "audio"]
    row["video_stream"] = bool(vs)
    row["audio_present"] = bool(as_)
    row["res"] = [vs[0]["width"], vs[0]["height"]] if vs else None
    reasons = []
    exp = man.get("expected_duration_s")
    if exp:
        row["expected_duration_s"] = exp
        if abs(dur - float(exp)) > 5.0:
            reasons.append("duration differs from expected by %.1fs" % abs(dur - float(exp)))
    if not vs:
        reasons.append("no video stream")
    if not as_:
        reasons.append("no audio stream")
    pts = [0.5, max(0.5, dur - 2.0)] + [round(dur * i / 10.0, 2) for i in range(1, 9)]
    rng = random.Random(man.get("video_id", "seed"))
    pts += [round(dur * rng.uniform(0.05, 0.95), 2) for _ in range(2)]
    points, silent = [], 0
    for t in pts:
        t = min(t, max(0.5, dur - 0.6))
        luma = frame_luma("video.mp4", t)
        vol = volume_db("video.mp4", t)
        p = {"t_s": t, "luma": round(luma, 1) if luma is not None else None,
             "nonblack": (luma is not None and luma >= 10),
             "mean_volume_db": vol}
        if not p["nonblack"]:
            reasons.append("black/unreadable frame at t=%.1f" % t)
        if vol is None or vol <= -55.0:
            silent += 1
        points.append(p)
    row["points"] = points
    row["silent_points"] = silent
    if as_ and silent >= len(pts):
        reasons.append("all sampled points silent")
    full_vol = volume_db("video.mp4", 0, window=dur) if as_ else None
    row["full_mean_volume_db"] = full_vol
    if as_ and (full_vol is None or full_vol <= -55.0):
        reasons.append("full-track audio silent (mean %s dB)" % full_vol)
    row["reasons"] = reasons
    row["verdict"] = "FAIL" if reasons else "PASS"
    row["total_s"] = round(time.time() - t0, 1)
    json.dump(row, open("result.json", "w"))
    print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
