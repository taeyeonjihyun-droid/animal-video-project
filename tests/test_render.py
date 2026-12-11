import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import numpy as np
from moviepy import AudioClip, ColorClip, VideoFileClip
from PIL import Image

import main


class RenderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=main.ROOT)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        Image.new("RGB", (96, 54), "red").save(self.root / "a.png")
        Image.new("RGB", (96, 54), "blue").save(self.root / "b.png")
        self.cfg = {
            "video": {"width": 96, "height": 54, "fps": 10},
            "scenes": [{"source": "a.png", "duration": 1, "zoom": 1, "caption": "  "},
                       {"source": "b.png", "duration": 1, "zoom": 1}],
            "output": "output/test.mp4",
        }

    def test_export_preserves_script_and_characters(self):
        cfg = main.load_config()
        main.generate_image_prompts_from_config(cfg, base_dir=self.root)
        data = json.loads((self.root / cfg["image_prompt_output"]).read_text(encoding="utf-8"))
        self.assertEqual(data["character_reference"], cfg["character_reference"])
        self.assertEqual(data["scene_prompt_count"], len(cfg["scenes"]))
        for src, result in zip(cfg["scenes"], data["scene_prompts"], strict=True):
            for field in ("prompt", "negative_prompt", "narration", "source", "duration"):
                self.assertEqual(result[field], src[field])

    def test_prompt_fallback_and_overwrite_protection(self):
        original = self.root / "script.json"
        original.write_text("saved", encoding="utf-8")
        self.cfg["scenes"][0]["narration"] = "강가에서 만나요"
        self.cfg["scenes"][0]["negative_prompt"] = ""
        main.generate_image_prompts_from_config(self.cfg, output_override=str(original))
        self.assertEqual(original.read_text(), "saved")
        data = json.loads((self.root / "script_02.json").read_text(encoding="utf-8"))
        self.assertIn("강가에서 만나요", data["scene_prompts"][0]["prompt"])
        self.assertEqual(data["scene_prompts"][0]["negative_prompt"], "")
        with self.assertRaises(ValueError):
            main.generate_image_prompts_from_config(self.cfg, output_override=str(self.root / "a.png"))

    def test_bad_values_rejected_before_encoding(self):
        for field, bad in (("duration", 0), ("duration", True), ("duration", float("nan")),
                           ("zoom", -1), ("volume", -1), ("caption", 3)):
            with self.subTest(field=field, value=bad), self.assertRaises(ValueError):
                cfg = main.deep_merge_dict(self.cfg, {})
                cfg["scenes"][0][field] = bad
                main.validate_render_media_paths(cfg, base_dir=self.root)
        for field, bad in (("width", 101), ("height", 0), ("fps", False), ("fade_seconds", -1)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                cfg = main.deep_merge_dict(self.cfg, {"video": {field: bad}})
                main.validate_render_media_paths(cfg, base_dir=self.root)

    def compose(self, cfg):
        resources = ExitStack()
        self.addCleanup(resources.close)
        paths = main.validate_render_media_paths(cfg, base_dir=self.root)
        return resources.enter_context(main.compose_video(cfg, paths, resources))

    def test_no_caption_band_or_dark_internal_cut(self):
        self.cfg["video"]["fade_seconds"] = 0.3
        clip = self.compose(self.cfg)
        self.assertFalse(main.caption_overlay("  ", (96, 54))[:, :, 3].any())
        self.assertTrue(np.all(clip.get_frame(0.99)[:, :, 0] == 255))
        self.assertTrue(np.all(clip.get_frame(1.00)[:, :, 2] == 255))
        self.assertEqual(clip.duration, 2)

    def test_crossfade_blends_without_dipping_to_black(self):
        self.cfg["video"].update(fade_seconds=0.2, crossfade_seconds=0.4)
        clip = self.compose(self.cfg)
        self.assertAlmostEqual(clip.duration, 1.6)
        np.testing.assert_allclose(clip.get_frame(0.8)[20, 30], (128, 0, 128), atol=2)

    def test_check_mode_does_not_create_output(self):
        path = main.build_video_from_config(self.cfg, output_base_dir=self.root, check_only=True)
        self.assertFalse(path.parent.exists())

    def test_failed_encode_preserves_earlier_mp4_and_removes_temp_files(self):
        original = self.root / self.cfg["output"]
        original.parent.mkdir()
        original.write_bytes(b"original")
        with patch.object(main.CompositeVideoClip, "write_videofile", side_effect=OSError("encode")):
            with self.assertRaises(OSError):
                main.build_video_from_config(self.cfg, output_base_dir=self.root)
        self.assertEqual(original.read_bytes(), b"original")
        self.assertEqual(list(original.parent.iterdir()), [original])

    def test_shorts_rejects_empty_folder_and_horizontal_video(self):
        with self.assertRaisesRegex(ValueError, "01.mp4"):
            main.shorts_config(self.root)
        (self.root / "x.mp4").touch()
        info = {"video_found": True, "video_duration": 8, "video_size": (1280, 720)}
        with patch("main.ffmpeg_parse_infos", return_value=info):
            with self.assertRaisesRegex(ValueError, "9:16"):
                main.shorts_config(self.root)

    def test_real_shorts_keep_order_portrait_frames_and_sound(self):
        for number, color in ((10, (0, 0, 255)), (2, (255, 0, 0))):
            sound = AudioClip(lambda t: 0.2 * np.sin(2 * np.pi * 440 * t), duration=0.5, fps=44100)
            video = ColorClip((90, 160), color=color, duration=0.5).with_audio(sound)
            video.write_videofile(str(self.root / f"{number}.mp4"), fps=30, codec="libx264",
                                  audio_codec="aac", temp_audiofile_path=str(self.root), logger=None)
        cfg = main.shorts_config(self.root)
        self.assertEqual([Path(s["source"]).name for s in cfg["scenes"]], ["2.mp4", "10.mp4"])
        out = main.build_video_from_config(cfg, output_base_dir=self.root)
        with VideoFileClip(str(out)) as clip:
            self.assertEqual(tuple(clip.size), (720, 1280))
            self.assertAlmostEqual(clip.duration, 1, delta=0.05)
            for t, channel in [(0.1, 0), (0.9, 2)]:
                self.assertGreater(clip.get_frame(t)[:, :, channel].min(), 220)
                self.assertGreater(abs(clip.audio.get_frame(t + 0.001)[0]), 0.03)


if __name__ == "__main__":
    unittest.main()
