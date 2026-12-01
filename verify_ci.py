#!/usr/bin/env python3
"""TEST A - heavy video check inside GitHub Actions.

Reads manifest.json {key, video_url, expected_duration, expected_md5,
expected_size}. Downloads the video, then runs the heavy core of the
production verify (verify_release.py L1+L2 plus full audio decode):
  L1 size + MD5 vs manifest
  L2 ffprobe duration/res + FULL decode (video+audio) must be clean
  L2b duration vs expected (+/-3 s)
  L3lite full audio-track framemd5 extraction (frame count + first/last)
Writes result.json in cwd. No reference master / sent dub in this bundle,
so production L3 (vs sent dub), L4 (SSIM vs master) and L5 (ASR) are NOT
covered here; they are recorded as not-run in the result.
"""
import hashlib, json, os, re, subprocess, sys, time

MD5_RE = re.compile(r"\b[0-9a-f]{32}\b")

def run(cmd, timeout=2400):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    man = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "manifest.json"))
    key = man["key"]
    out = {"key": key, "runner": "github-actions", "stages": {}}
    t_all = time.time()

    t = time.time()
    for attempt in range(6):
        r = subprocess.run(["curl", "-sS", "-C", "-", "-o", "video.mp4",
                            man["video_url"]], capture_output=True, text=True,
                           timeout=1200)
        if os.path.exists("video.mp4") and \
           os.path.getsize("video.mp4") == man["expected_size"]:
            break
    out["stages"]["download_s"] = round(time.time() - t, 1)
    size = os.path.getsize("video.mp4")
    md5 = md5_of("video.mp4")
    out["L1"] = {"size": size, "md5": md5,
                 "size_ok": size == man["expected_size"],
                 "md5_ok": md5 == man["expected_md5"]}

    t = time.time()
    r = run(["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type,width,height,r_frame_rate",
             "-show_entries", "format=duration", "-of", "json", "video.mp4"])
    info = json.loads(r.stdout)
    dur = float(info["format"]["duration"])
    vst = [s for s in info["streams"] if s["codec_type"] == "video"][0]
    out["probe"] = {"duration": round(dur, 2), "width": vst["width"],
                    "height": vst["height"], "fps": vst["r_frame_rate"]}
    out["duration_ok"] = abs(dur - man["expected_duration"]) <= 3.0
    dec = run(["ffmpeg", "-v", "error", "-i", "video.mp4", "-f", "null", "-"],
              timeout=2400)
    err = dec.stderr.strip()
    out["L2"] = {"decode_rc": dec.returncode, "clean": dec.returncode == 0 and err == "",
                 "decode_err": err[:400]}
    out["stages"]["probe_decode_s"] = round(time.time() - t, 1)

    t = time.time()
    r = run(["ffmpeg", "-v", "error", "-i", "video.mp4", "-map", "0:a",
             "-f", "framemd5", "-"], timeout=2400)
    frames = [MD5_RE.search(l).group(0) for l in r.stdout.splitlines()
              if MD5_RE.search(l) and not l.startswith("#")]
    out["L3lite"] = {"audio_frames": len(frames),
                     "first": frames[0] if frames else None,
                     "last": frames[-1] if frames else None}
    out["stages"]["framemd5_s"] = round(time.time() - t, 1)

    out["not_run"] = ["L3 vs sent dub (no reference in bundle)",
                      "L4 SSIM vs master (no master in bundle)",
                      "L5 ASR head/tail (not ported)"]
    out["verdict"] = "PASS" if (out["L1"]["size_ok"] and out["L1"]["md5_ok"]
                                and out["duration_ok"] and out["L2"]["clean"]
                                and len(frames) > 0) else "FAIL"
    out["total_s"] = round(time.time() - t_all, 1)
    with open("result.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False))

if __name__ == "__main__":
    main()
