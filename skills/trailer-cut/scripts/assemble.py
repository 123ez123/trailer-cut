"""先校验选镜计划，再按需输出粗剪或在指定达芬奇工程里创建新时间线。"""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import subprocess as sp


def require(ok, message):
    if not ok:
        raise ValueError(message)


def probe(path, stream):
    result = json.loads(sp.check_output(["ffprobe", "-v", "error", "-select_streams", stream,
                                         "-show_streams", "-of", "json", str(path)]))
    require(result["streams"], f"{path.name} 缺少 {stream}")
    return result["streams"][0]


def validate(path):
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    fps = Fraction(str(doc["fps"]))
    require(0 < fps <= 240 and doc["shots"], "帧率或镜头列表无效")
    require(str(doc.get("question") or "").strip(), "请先写明预告要留下的问题")
    media = {}
    total = 0
    for i, shot in enumerate(doc["shots"], 1):
        ident = f"镜头 {i}"
        for key in ("visual", "reason", "sound"):
            require(isinstance(shot.get(key), str) and shot[key].strip(), f"{ident} 缺少 {key}")
        require(shot.get("reviewed") is True, f"{ident} 需要回看原段")
        if shot.get("line"):
            require(shot.get("verified") is True and str(shot.get("speaker") or "").strip(),
                    f"{ident} 台词或说话人未核实")
        src = (path.parent / shot["file"]).resolve(strict=True)
        if src not in media:
            v = probe(src, "V:0")
            require(Fraction(v["avg_frame_rate"]) == fps == Fraction(v["r_frame_rate"]),
                    f"{src.name} 需要先制作同帧率 CFR 副本")
            require(v.get("nb_frames", "").isdigit(), f"{src.name} 缺帧数，请转 CFR MP4")
            media[src] = int(v["nb_frames"])
        a, b = shot["in"], shot["out"]
        require(type(a) is int and type(b) is int and 0 <= a < b <= media[src], f"{ident} 入出帧越界")
        shot["path"], shot["at"] = src, total
        total += b-a
    require(type(doc["frames"]) is int and total == doc["frames"], f"实际组接为 {total} 帧，与计划不符")
    stems = []
    for name, file in doc.get("stems", {}).items():
        src = (path.parent/file).resolve(strict=True)
        audio = probe(src, "a:0")
        require(audio["channels"] == 2 and audio["sample_rate"] == "48000" and src.suffix.lower() == ".wav",
                f"{name} 请提供双声道 48 kHz WAV")
        require(abs(float(audio["duration"])-float(total/fps)) <= .001, f"{name} 音轨时长不符")
        stems.append((name, src))
    return doc, fps, stems


def preview(doc, fps, stems, output):
    require(not output.exists() and not output.is_symlink(), "预览文件已存在，请使用新版本文件名")
    output = output.resolve()
    # 按源帧裁切。缩放后补边，长片用输入端定位，避免从零解码数小时素材
    args, filters, labels = [], [], []
    for i, shot in enumerate(doc["shots"]):
        args += ["-ss", f"{float(shot['in']/fps):.9f}", "-i", str(shot["path"])]
        filters.append(f"[{i}:V:0]trim=end_frame={shot['out']-shot['in']},setpts=PTS-STARTPTS,"
                       f"scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,"
                       f"setsar=1,format=yuv420p[v{i}]")
        labels.append(f"[v{i}]")
    filters.append("".join(labels)+f"concat=n={len(labels)}:v=1:a=0[out]")
    for _, path in stems:
        args.extend(["-i", str(path)])
    maps = ["-map", "[out]"]
    if stems:
        tracks = "".join(f"[{len(labels)+j}:a:0]" for j in range(len(stems)))
        filters.append(tracks+f"amix=inputs={len(stems)}:normalize=0,alimiter=limit=0.85:level=0:latency=1[mix]")
        maps += ["-map", "[mix]", "-c:a", "aac"]
    sp.run(["ffmpeg", "-nostdin", "-v", "error", "-n", *args, "-filter_complex", ";".join(filters),
            *maps, "-r", str(fps), "-c:v", "libx264", "-crf", "19", str(output)], check=True)
    require(int(probe(output, "V:0")["nb_frames"]) == doc["frames"], "粗剪帧数偏差，暂停交付")


def resolve_build(resolve, doc, fps, stems, project_name, timeline_name):
    project = resolve.GetProjectManager().GetCurrentProject()
    require(project and project_name and project.GetName() == project_name, "当前工程与指定名称不符")
    require(abs(float(project.GetSetting("timelineFrameRate"))-float(fps)) < .001, "工程帧率不符")
    names = [project.GetTimelineByIndex(i+1).GetName() for i in range(project.GetTimelineCount())]
    require(timeline_name and timeline_name not in names, "请指定未使用的新时间线名称")
    pool = project.GetMediaPool()
    timeline = pool.CreateEmptyTimeline(timeline_name)
    require(timeline and project.SetCurrentTimeline(timeline), "无法新建或选中时间线")
    cache = {}

    def add(path, media_type, track, start, duration, at):
        if path not in cache:
            imported = pool.ImportMedia([str(path)])
            require(imported and len(imported) == 1, f"导入失败 {path.name}")
            cache[path] = imported[0]
        # 显式指定媒体类型，防止原片混音叠到已分离的声音上
        require(project.GetCurrentTimeline().GetName() == timeline_name, "时间线已切换，停止写入")
        params = dict(mediaPoolItem=cache[path], mediaType=media_type, trackIndex=track,
                      startFrame=start, endFrame=start+duration, recordFrame=timeline.GetStartFrame()+at)
        items = pool.AppendToTimeline([params])
        require(items and len(items) == 1 and items[0].GetDuration() == duration
                and items[0].GetStart() == params["recordFrame"], "实际入点或长度有偏差，保留现场检查 API")
    for row in doc["shots"]:
        add(row["path"], 1, 1, row["in"], row["out"]-row["in"], row["at"])
    for i, (name, path) in enumerate(stems, 1):
        if timeline.GetTrackCount("audio") < i:
            require(timeline.AddTrack("audio", "stereo"), "无法添加音轨")
        require(timeline.SetTrackName("audio", i, name), "音轨命名失败")
        add(path, 2, i, 0, doc["frames"], 0)
    require(timeline.GetEndFrame()-timeline.GetStartFrame() == doc["frames"], "时间线长度不符")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("plan", type=Path)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--preview", type=Path)
    mode.add_argument("--resolve-project")
    ap.add_argument("--timeline")
    a = ap.parse_args()
    doc, fps, stems = validate(a.plan)
    print(doc["frames"], "帧，", len(stems), "条音轨" if stems else "条音轨，画面粗剪无声")
    if a.preview:
        preview(doc, fps, stems, a.preview)
    elif a.resolve_project is not None:
        import DaVinciResolveScript as dvr
        resolve_build(dvr.scriptapp("Resolve"), doc, fps, stems, a.resolve_project, a.timeline)
        print("新时间线已组接，检查后再保存和渲染")


if __name__ == "__main__":
    main()
