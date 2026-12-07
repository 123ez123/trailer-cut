"""只用 FFmpeg 生成的图形与测试音，不需要下载电影或 API 凭据。"""
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

S = Path(__file__).resolve().parents[1]/"skills"/"trailer-cut"/"scripts"
sys.path.insert(0, str(S))
import assemble


def ff(*args):
    sp.run(["ffmpeg", "-v", "error", *args], check=True)


def tool(name, *args, fail=False):
    p = sp.run([sys.executable, str(S/(name+".py")), *map(str, args)],
               capture_output=True, text=True)
    if (p.returncode == 0) == fail:
        raise AssertionError(p.stderr + p.stdout)
    return p.stdout


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.d = Path(self.tmp.name)
        self.src = d/"视频 sample.mp4"
        ff("-f","lavfi","-i","testsrc2=s=160x90:r=30:d=4","-c:v","libx264",str(self.src))
        ff("-f","lavfi","-i","sine=frequency=440:duration=2:sample_rate=48000",
           "-af","volume=0:enable='between(t,0.45,1.1)'","-ac","2",str(d/"a.wav"))
        self.doc = dict(question="门后有什么", fps=30, frames=60, stems={"MX":"a.wav"},
                        shots=[{"file":self.src.name,"in":n,"out":n+30,"visual":"动作",
                                "reason":"反应","sound":"测试音","reviewed":True} for n in [60,0]])
        self.plan = d/"plan.json"
        self.plan.write_text(json.dumps(self.doc), encoding="utf8")

    def test_index(self):
        srt = self.d/"test.srt"
        srt.write_text("1\n00:00:00,100 --> 00:00:01,300\n跨界句\n\n2\n00:00:03,000 --> 00:00:03,500\n范围外\n",encoding="utf8")
        tool("scan",self.src,self.d/"sheet","--start",1,"--end",3,"--gap",.1,"--srt",srt)
        data = json.loads((self.d/"sheet/index.json").read_text(encoding="utf8"))
        self.assertEqual([s["text"] for s in data["subtitles"]],["跨界句"])
        self.assertEqual(data["audio_streams"],0)
        self.assertEqual(data["frames"][16]["page"],2)
        self.assertTrue(all(1 <= x["seconds"] < 3 for x in data["frames"]))
        tool("scan",self.src,self.d/"sheet",fail=True)

    def test_preview_audio_and_lock(self):
        out = self.d/"preview.mp4"
        tool("assemble",self.plan,"--preview",out)
        a = json.loads(tool("review",out,"--duration",2,"--lock",out))
        self.assertIn(.5,a["listen_at"])
        self.assertEqual(json.loads(tool("review",out,"--expect-silent",fail=True))["errors"],["unexpected_audio"])
        self.assertTrue(a["video_stream_equal"])
        self.assertIsNotNone(a["LUFS"])
        b = json.loads(tool("review",out,"--duration",3,"--lock",self.src,fail=True))
        self.assertEqual(b["errors"],["duration","video_changed"])
        before = out.read_bytes()
        tool("assemble",self.plan,"--preview",out,fail=True)
        self.assertEqual(before, out.read_bytes())

    def test_unverified_line_and_bounds(self):
        row = self.doc["shots"][0]
        row.update(line="等等",speaker="甲")
        self.plan.write_text(json.dumps(self.doc))
        with self.assertRaisesRegex(ValueError,"台词"):
            assemble.validate(self.plan)
        row.update(verified=True)
        row["out"]=121
        self.plan.write_text(json.dumps(self.doc))
        with self.assertRaisesRegex(ValueError,"越界"):
            assemble.validate(self.plan)

    def test_silent(self):
        del self.doc["stems"]
        self.plan.write_text(json.dumps(self.doc))
        out = self.d/"silent.mp4"
        tool("assemble",self.plan,"--preview",out)
        self.assertEqual(json.loads(tool("review",out,"--expect-silent","--duration",2))["errors"],[])
        self.assertEqual(json.loads(tool("review",out,fail=True))["errors"],["no_audio"])

    def test_quiet_intervals_report_absolute_times_and_partial_last_window(self):
        from array import array
        import wave
        path = self.d / "stereo.wav"
        # Anti-phase stereo represents audible signal; a mono downmix would falsely report silence.
        samples = array("h")
        for duration, value in [(0.15, 0), (0.10, 10000), (0.075, 0)]:
            samples.extend([value, -value] * round(16000 * duration))
        if sys.byteorder != "little":
            samples.byteswap()
        with wave.open(str(path), "wb") as f:
            f.setparams((2, 2, 16000, 0, "NONE", ""))
            f.writeframes(samples.tobytes())
        report = json.loads(tool("review", path, "--start", ".05", "--window", ".05", "--quiet-db", "-70"))
        self.assertEqual(report["quiet_intervals"], [[.05, .15], [.25, .325]])
        self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
