"""生成素材索引。只提取证据，不从文件名推测镜头含义。"""
import argparse
import json
import math
from pathlib import Path
import re
import subprocess as sp


def subtitles(text):
    # 兼容常见 SRT 和带小时的 WebVTT 时间戳，保留多行台词
    def seconds(t):
        h, m, s = t.replace(",", ".").split(":")
        return 3600 * int(h) + 60 * int(m) + float(s)

    stamp = r"(\d+:\d\d:\d\d[.,]\d+)"
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.splitlines()
        for i, line in enumerate(lines):
            match = re.search(stamp + r"\s*-->\s*" + stamp, line)
            if match:
                start, end = map(seconds, match.groups())
                if end > start:
                    yield dict(start=start, end=end, text=" ".join(lines[i+1:]))
                break


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--srt", type=Path)
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--gap", type=float, default=4)
    ap.add_argument("--threshold", type=float, default=.30)
    a = ap.parse_args()
    src = str(a.source.resolve(strict=True))
    meta = json.loads(sp.check_output(["ffprobe", "-v", "error", "-show_format",
                                       "-show_streams", "-of", "json", src]))
    video = next(s for s in meta["streams"] if s["codec_type"] == "video"
                 and not s.get("disposition", {}).get("attached_pic"))
    duration = float(meta["format"].get("duration") or video["duration"])
    end = duration if a.end is None else a.end
    if not (0 <= a.start < end <= duration + .001 and .1 <= a.gap < math.inf
            and 0 <= a.threshold <= 1):
        ap.error("请检查有效时间范围、采样间隔及阈值")
    entries = []
    if a.srt:
        entries = list(subtitles(a.srt.read_text(encoding="utf-8-sig")))
        if not entries:
            ap.error("字幕无法解析，请先转为 UTF-8 SRT")
    a.out.mkdir(parents=True, exist_ok=False)
    # 保留频繁切换和长镜头里的代表帧。用实际解码时间对应图格，不能用采样序号推算时间。
    select = f"isnan(prev_selected_t)+gt(scene,{a.threshold})+gte(t-prev_selected_t,{a.gap})"
    filters = ("scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2,"
               f"setsar=1,select='{select}',showinfo,tile=4x4:padding=2")
    cmd = ["ffmpeg", "-nostdin", "-nostats", "-ss", str(a.start), "-t", str(end-a.start),
           "-i", src, "-map", "0:V:0", "-an", "-vf", filters, "-fps_mode", "vfr",
           "-q:v", "3", "sheet-%04d.jpg"]
    frames, log = [], []
    with sp.Popen(cmd, cwd=a.out, stderr=sp.PIPE, text=True, errors="replace") as p:
        for line in p.stderr:
            log = (log + [line])[-10:]
            m = re.search(r"Parsed_showinfo.*?\bn:\s*\d+.*?pts_time:\s*([-+.\deE]+)", line)
            if m:
                i = len(frames)
                frames.append(dict(page=i//16+1, cell=i%16+1,
                                   seconds=round(float(m[1])+a.start, 6)))
        if p.wait() or not frames:
            raise SystemExit("取帧失败 " + "".join(log))
    if len(list(a.out.glob("sheet-*.jpg"))) != math.ceil(len(frames)/16):
        raise SystemExit("联系表页数与时间索引不一致，请勿使用")
    result = dict(source=a.source.name, start=a.start, end=end, fps=video["avg_frame_rate"],
                  audio_streams=sum(s["codec_type"] == "audio" for s in meta["streams"]),
                  frames=frames, subtitles=[x for x in entries if x["end"] > a.start and x["start"] < end])
    (a.out/"index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(len(frames), "个画面，", len(result["subtitles"]), "条字幕，待查看及复核")


if __name__ == "__main__":
    main()
