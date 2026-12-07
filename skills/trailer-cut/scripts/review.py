"""检查音量走势、掉音、时长和锁画。只读源文件，在标准输出返回 JSON。"""
import argparse
import array
import json
import math
from pathlib import Path
import re
import subprocess as sp
import sys


def run(*args):
    return sp.check_output(["ffmpeg", "-nostdin", "-v", "error", *map(str, args)])


def picture(path):
    # 比对压缩视频流，不受音轨和容器元数据影响
    return run("-i", path, "-map", "0:V:0", "-c:v", "copy", "-f", "hash", "-").decode().strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("file", type=Path)
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--window", type=float, default=.5)
    ap.add_argument("--drop", type=float, default=10)
    ap.add_argument("--quiet-db", type=float, help="合并列出窗口 RMS 低于该 dBFS 值的连续区间")
    ap.add_argument("--audio", type=int, default=0)
    ap.add_argument("--expect-silent", action="store_true", help="要求无音轨的画面粗剪")
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--duration", type=float)
    ap.add_argument("--tolerance", type=float, default=.05)
    a = ap.parse_args()
    if a.quiet_db is not None and not -120 < a.quiet_db <= 0:
        ap.error("--quiet-db 须大于 -120 且不高于 0 dBFS")
    path = a.file.resolve(strict=True)
    info = json.loads(sp.check_output(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                                       "-of", "json", str(path)]))
    length = float(info["format"]["duration"])
    end = a.end if a.end is not None else length
    if not (0 <= a.start < end <= length + .001 and .05 <= a.window <= 30 and a.drop > 0
            and a.audio >= 0 and a.tolerance >= 0):
        ap.error("检查范围或阈值无效")
    out = {"duration": length, "streams": [{k: s.get(k) for k in
           ("codec_type", "codec_name", "start_time", "duration", "avg_frame_rate", "nb_frames")}
           for s in info["streams"]], "errors": [], "listen_at": []}
    if a.duration is not None and abs(length-a.duration) > a.tolerance:
        out["errors"].append("duration")
    if a.lock:
        old = a.lock.resolve(strict=True)
        out["video_stream_equal"] = picture(path) == picture(old)
        if not out["video_stream_equal"]:
            out["errors"].append("video_changed")
    has_audio = any(s["codec_type"] == "audio" for s in info["streams"])
    if a.expect_silent:
        if has_audio:
            out["errors"].append("unexpected_audio")
    elif not has_audio:
        out["errors"].append("no_audio")
    else:
        # 以固定窗口对双声道分别取平方后求均值，避免左右声道反相抵消
        track = ["-ss", str(a.start), "-i", str(path), "-t", str(end-a.start),
                 "-map", f"0:a:{a.audio}", "-vn"]
        step = round(16000*a.window)
        rows = []
        if a.quiet_db is not None:
            out["quiet_intervals"] = []
            quiet_power = 10 ** (a.quiet_db / 10)
        quiet_start = None
        with sp.Popen(["ffmpeg", "-nostdin", "-v", "error", *track, "-ac", "2", "-ar", "16000",
                       "-f", "s16le", "-"], stdout=sp.PIPE) as proc:
            while True:
                data = proc.stdout.read(step*4)
                if not data:
                    break
                block = array.array("h", data)
                if sys.byteorder != "little":
                    block.byteswap()
                power = sum(x*x for x in block)/len(block)/(32768**2)
                db = round(10*math.log10(max(1e-12, power)), 2)
                t = round(a.start+len(rows)*step/16000, 5)
                if a.quiet_db is not None:
                    if power < quiet_power:
                        if quiet_start is None:
                            quiet_start = t
                    elif quiet_start is not None:
                        out["quiet_intervals"].append([quiet_start, t])
                        quiet_start = None
                    decoded_end = a.start + (len(rows)*step + len(block)//2)/16000
                # 只把显著回落列为试听点，音乐休止本身并非错误
                if len(data) >= step*3 and (db < -55 or
                        (rows and max(x[1] for x in rows[-max(1, round(2/a.window)):])-db >= a.drop)):
                    out["listen_at"].append(t)
                rows.append([t, db])
            if proc.wait() or not rows:
                raise SystemExit("音轨解码失败，确认轨道序号及时间范围")
        if quiet_start is not None:
            out["quiet_intervals"].append([quiet_start, round(decoded_end, 5)])
        out["time_rms_dbfs"] = rows
        r = sp.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", *track, "-af",
                    "ebur128=peak=true", "-f", "null", "-"], stderr=sp.PIPE, check=True)
        summary = r.stderr.decode(errors="replace").split("Summary:")[-1]
        for name, key in [("LUFS", "I"), ("true_peak_dbtp", "Peak")]:
            match = re.search(r"\b"+key+r":\s*(-?[\d.]+)", summary)
            out[name] = float(match[1]) if match else None
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return int(bool(out["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
