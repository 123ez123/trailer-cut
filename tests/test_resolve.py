"""模拟媒体池验证参数与防误写逻辑，不连接工作中的工程。"""
import unittest
from unittest.mock import MagicMock
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"skills"/"trailer-cut"/"scripts"))
from assemble import resolve_build


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.r = MagicMock()
        self.p = self.r.GetProjectManager().GetCurrentProject()
        self.p.GetName.return_value = "Test"
        self.p.GetSetting.return_value = "30"
        self.p.GetTimelineCount.return_value = 1
        self.p.GetTimelineByIndex(1).GetName.return_value = "Old"
        self.pool = self.p.GetMediaPool()
        self.t = self.pool.CreateEmptyTimeline.return_value
        self.p.GetCurrentTimeline.return_value = self.t
        self.t.GetName.return_value = "New"
        self.t.GetStartFrame.return_value = 108000
        self.t.GetEndFrame.return_value = 108060
        self.t.GetTrackCount.return_value = 1
        self.pool.ImportMedia.return_value = ["media"]
        self.doc = {"shots":[{"path":Path("scene.mp4"),"in":i+12,"out":i+42,"at":i}
                             for i in [0,30]],"frames":60}

    def test_guard(self):
        for project, name in [("Wrong","New"), ("Test","Old")]:
            with self.assertRaises(ValueError):
                resolve_build(self.r,self.doc,30,[],project,name)
        self.pool.CreateEmptyTimeline.assert_not_called()

    def test_track_mapping(self):
        def add(items):
            item = MagicMock()
            item.GetDuration.return_value = items[0]["endFrame"]-items[0]["startFrame"]
            item.GetStart.return_value = items[0]["recordFrame"]
            return [item]
        self.pool.AppendToTimeline.side_effect = add
        resolve_build(self.r,self.doc,30,[("DX",Path("d.wav")),("MX",Path("m.wav"))],"Test","New")
        args = [call.args[0][0] for call in self.pool.AppendToTimeline.call_args_list]
        self.assertEqual([(x["mediaType"],x["trackIndex"],x["recordFrame"]) for x in args],
                         [(1,1,108000),(1,1,108030),(2,1,108000),(2,2,108000)])
        self.assertEqual(self.pool.ImportMedia.call_count,3)
