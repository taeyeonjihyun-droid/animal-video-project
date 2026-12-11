from __future__ import annotations

import argparse
import copy
import json
import math
import re
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy import (
    ImageClip,
    VideoFileClip,
    CompositeVideoClip,
    AudioFileClip,
    CompositeAudioClip,
    vfx,
    afx,
)
from moviepy.video.io.ffmpeg_reader import ffmpeg_parse_infos

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
BATCH_SUMMARY_SCHEMA_VERSION = "1.2"
VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def load_config() -> dict:
    return load_config_from_path(CONFIG_PATH)


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as f:
        return json.load(f)


def load_config_from_path(path: Path) -> dict:
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"설정 파일 최상위는 객체(dict)여야 합니다: {path}")
    return data


def resolve_repo_relative_path(
    path_value: str,
    *,
    base_dir: Path,
    must_exist: bool,
    allow_parent_create: bool = False,
) -> Path:
    raw_path = Path(path_value)
    target = raw_path if raw_path.is_absolute() else (base_dir / raw_path)
    resolved_target = target.resolve()
    resolved_root = ROOT.resolve()
    try:
        resolved_target.relative_to(resolved_root)
    except ValueError:
        raise ValueError("경로는 프로젝트 폴더 내부여야 합니다.")

    if allow_parent_create:
        resolved_target.parent.mkdir(parents=True, exist_ok=True)
    if must_exist and not resolved_target.exists():
        raise ValueError(f"파일을 찾을 수 없습니다: {path_value}")
    return resolved_target


def deep_merge_dict(base: dict, overrides: dict) -> dict:
    merged = copy.deepcopy(base)
    for key, value in overrides.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = deep_merge_dict(merged[key], value)
        else:
            merged[key] = value
    return merged


def with_batch_index_suffix(
    output_path: Path,
    index: int,
    *,
    default_suffix: str = ".mp4",
) -> Path:
    base_output = output_path
    suffix = base_output.suffix or default_suffix
    stem = base_output.stem or "animal_trip"
    return base_output.with_name(f"{stem}_{index:02d}{suffix}")


def validate_output_value(cfg: dict, *, base_dir: Path) -> Path:
    output_value = cfg.get("output", "output/animal_trip.mp4")
    if not isinstance(output_value, str) or not output_value.strip():
        raise ValueError("output은 비어 있지 않은 문자열 경로여야 합니다.")
    output_path = resolve_repo_relative_path(
        output_value,
        base_dir=base_dir,
        must_exist=False,
    )
    if output_path.suffix.lower() != ".mp4":
        raise ValueError("output 파일 확장자는 .mp4여야 합니다.")
    return output_path


def validate_prompt_output_value(cfg: dict, *, base_dir: Path) -> Path:
    output_value = cfg.get("image_prompt_output", "output/scene_image_prompts.json")
    if not isinstance(output_value, str) or not output_value.strip():
        raise ValueError("image_prompt_output은 비어 있지 않은 문자열 경로여야 합니다.")
    output_path = resolve_repo_relative_path(
        output_value,
        base_dir=base_dir,
        must_exist=False,
    )
    if output_path.suffix.lower() != ".json":
        raise ValueError("image_prompt_output 파일 확장자는 .json이어야 합니다.")
    return output_path


def validate_media_path_value(
    path_value: str,
    *,
    base_dir: Path,
    field_name: str,
) -> Path:
    if not isinstance(path_value, str) or not path_value.strip():
        raise ValueError(f"{field_name}은 비어 있지 않은 문자열 경로여야 합니다.")
    path = resolve_repo_relative_path(
        path_value,
        base_dir=base_dir,
        must_exist=True,
    )
    if not path.is_file():
        raise ValueError(f"{field_name}에 파일을 지정하세요: {path_value}")
    return path


def check_number(value: Any, name: str, *, minimum: float = 0) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < minimum):
        raise ValueError(f"{name}에 {minimum} 이상의 숫자를 입력하세요.")


def validate_render_media_paths(
    cfg: dict,
    *,
    base_dir: Path,
) -> dict[str, Any]:
    output_path = validate_output_value(cfg, base_dir=base_dir)
    video = cfg.get("video", {})
    if not isinstance(video, dict):
        raise ValueError("video 설정은 객체여야 합니다.")
    for field in ("width", "height", "fps"):
        if field in video:
            value = video[field]
            if type(value) is not int or value < 1:
                raise ValueError(f"video.{field}에 양의 정수를 입력하세요.")
            if field != "fps" and value % 2:
                raise ValueError(f"video.{field}에 짝수를 입력하세요 (MP4).")
    for field in ("fade_seconds", "crossfade_seconds", "bgm_volume"):
        if field in video:
            check_number(video[field], f"video.{field}")
    bgm_value = cfg.get("bgm", "")
    bgm_path = None
    if bgm_value is not None and not isinstance(bgm_value, str):
        raise ValueError("bgm에 파일 경로를 입력하거나 비워 두세요.")
    if bgm_value and bgm_value.strip():
        bgm_path = validate_media_path_value(
            bgm_value,
            base_dir=base_dir,
            field_name="bgm",
        )

    scenes = cfg.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("scenes에는 1개 이상의 장면이 필요합니다.")

    scene_sources: list[Path] = []
    for index, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            raise ValueError(f"scenes[{index}]는 객체(dict)여야 합니다.")
        source_value = scene.get("source")
        source_path = validate_media_path_value(
            source_value,
            base_dir=base_dir,
            field_name=f"scenes[{index}].source",
        )
        start_value = scene.get("start")
        is_video_source = source_path.suffix.lower() in VIDEO_TYPES
        check_number(scene.get("duration", 7.5), f"{index}번 장면 duration",
                     minimum=1 / video.get("fps", 30))
        check_number(scene.get("zoom", 1.0), f"{index}번 장면 zoom", minimum=1)
        check_number(scene.get("volume", 1.0), f"{index}번 장면 volume")
        if not isinstance(scene.get("caption", ""), str):
            raise ValueError(f"{index}번 장면 caption에 문자열을 입력하세요.")
        if "start" in scene:
            if not is_video_source:
                raise ValueError(f"scenes[{index}].start는 비디오 장면에서만 사용할 수 있습니다.")
            check_number(start_value, f"{index}번 장면 start")
        scene_sources.append(source_path)

    return {
        "output": output_path,
        "bgm": bgm_path,
        "scene_sources": scene_sources,
    }


def slugify_filename_token(value: str) -> str:
    token = re.sub(r"[^0-9A-Za-z가-힣._-]+", "_", value.strip())
    token = token.strip("._")
    return token or "job"


def build_prompt_filename_from_pattern(
    pattern: str,
    *,
    index: int,
    job_name: str,
    config_stem: str,
    default_stem: str,
) -> str:
    try:
        rendered = pattern.format(
            index=index,
            index2=f"{index:02d}",
            job=job_name,
            job_slug=slugify_filename_token(job_name),
            config=config_stem,
            stem=default_stem,
        ).strip()
    except KeyError as exc:
        raise ValueError(
            "prompt_filename_pattern에는 {index}, {index2}, {job}, {job_slug}, {config}, {stem}만 사용할 수 있습니다."
        ) from exc

    if not rendered:
        raise ValueError("prompt_filename_pattern 결과 파일명이 비어 있습니다.")
    if "/" in rendered or "\\" in rendered:
        raise ValueError("prompt_filename_pattern 결과는 파일명만 허용됩니다(경로 구분자 불가).")
    if rendered.startswith("."):
        raise ValueError("prompt_filename_pattern 결과는 숨김 파일명으로 시작할 수 없습니다.")
    return rendered if rendered.lower().endswith(".json") else f"{rendered}.json"


def resolve_summary_report_path(path_value: str, *, base_dir: Path) -> Path:
    report_path = resolve_repo_relative_path(
        path_value,
        base_dir=base_dir,
        must_exist=False,
        allow_parent_create=True,
    )
    if report_path.suffix.lower() != ".json":
        raise ValueError("summary_report 경로는 .json 파일이어야 합니다.")
    return report_path


def write_batch_summary_report(
    *,
    report_path: Path | None,
    mode: str,
    batch_path: Path,
    total_jobs: int,
    success_count: int,
    failure_count: int,
    failed_jobs: list[str],
    retry_successes: list[dict[str, Any]],
    job_results: list[dict[str, Any]],
    stopped_on_failure: bool,
    duration_seconds: float,
) -> None:
    print(
        f"[배치 요약] mode={mode}, total={total_jobs}, success={success_count}, "
        f"failure={failure_count}, duration={duration_seconds:.2f}s"
    )
    if report_path is None:
        return
    payload = {
        "schema_version": BATCH_SUMMARY_SCHEMA_VERSION,
        "mode": mode,
        "batch_file": str(batch_path),
        "total_jobs": total_jobs,
        "success_count": success_count,
        "failure_count": failure_count,
        "failed_jobs": failed_jobs,
        "retry_successes": retry_successes,
        "job_results": job_results,
        "stopped_on_failure": stopped_on_failure,
        "duration_seconds": round(duration_seconds, 3),
        "generated_at": datetime.now(UTC).isoformat(),
    }
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[배치 요약 저장] {report_path}")


def parse_args() -> argparse.Namespace:
    """Parse CLI flags and return an argparse.Namespace for execution mode selection."""
    parser = argparse.ArgumentParser(description="Animal video renderer / scene prompt generator")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--config", help="단일 영상 설정 파일 (기본 config.json)")
    source.add_argument("--shorts", action="store_true", help="assets/shorts의 세로 MP4를 번호순으로 연결합니다.")
    parser.add_argument("--check", action="store_true", help="저장 없이 장면과 음향을 점검합니다.")
    parser.add_argument(
        "--generate-image-prompts",
        action="store_true",
        help="config.json의 scenes를 기반으로 AI 이미지 프롬프트를 생성합니다.",
    )
    parser.add_argument(
        "--prompts-output",
        type=str,
        default=None,
        help="프롬프트 JSON 출력 경로 (프로젝트 내부 경로, 기본: output/scene_image_prompts.json)",
    )
    parser.add_argument(
        "--batch-render",
        action="store_true",
        help="배치 설정 파일을 읽어 여러 편 영상을 순차 렌더링합니다.",
    )
    parser.add_argument(
        "--batch-generate-image-prompts",
        action="store_true",
        help="배치 설정 파일을 읽어 각 작업별 장면 프롬프트 JSON을 순차 생성합니다.",
    )
    parser.add_argument(
        "--batch-file",
        type=str,
        default=None,
        help="배치 설정 JSON 경로 (현재 디렉터리 기준 상대 경로, 프로젝트 내부 파일만 허용, 기본: batch_config.json)",
    )
    parser.add_argument(
        "--retry-failed",
        type=int,
        default=0,
        help="배치 작업 실패 시 job별 재시도 횟수 (기본: 0)",
    )
    parser.add_argument(
        "--summary-report",
        type=str,
        default=None,
        help="배치 실행 요약(JSON) 저장 경로 (batch/batch-prompts 모드에서만 사용)",
    )
    args = parser.parse_args()
    if (args.config or args.check or args.shorts) and (args.batch_render or args.batch_generate_image_prompts):
        parser.error("--config, --check, --shorts는 단일 작업에서만 지원합니다.")
    if args.generate_image_prompts and (args.check or args.shorts):
        parser.error("프롬프트 생성은 --check, --shorts와 함께 사용할 수 없습니다.")
    if args.prompts_output and not args.generate_image_prompts:
        parser.error("--prompts-output는 --generate-image-prompts와 함께 사용해야 합니다.")
    if args.batch_file and not (args.batch_render or args.batch_generate_image_prompts):
        parser.error("--batch-file은 --batch-render 또는 --batch-generate-image-prompts와 함께 사용해야 합니다.")
    if args.batch_render and args.generate_image_prompts:
        parser.error("--batch-render와 --generate-image-prompts는 동시에 사용할 수 없습니다.")
    if args.batch_generate_image_prompts and args.generate_image_prompts:
        parser.error("--batch-generate-image-prompts와 --generate-image-prompts는 동시에 사용할 수 없습니다.")
    if args.batch_generate_image_prompts and args.batch_render:
        parser.error("--batch-generate-image-prompts와 --batch-render는 동시에 사용할 수 없습니다.")
    if args.retry_failed < 0:
        parser.error("--retry-failed는 0 이상의 정수여야 합니다.")
    if args.retry_failed > 0 and not (args.batch_render or args.batch_generate_image_prompts):
        parser.error("--retry-failed는 --batch-render 또는 --batch-generate-image-prompts와 함께 사용해야 합니다.")
    if args.summary_report and not (args.batch_render or args.batch_generate_image_prompts):
        parser.error("--summary-report는 --batch-render 또는 --batch-generate-image-prompts와 함께 사용해야 합니다.")
    return args


def aspect_ratio_label(width: int, height: int) -> str:
    g = math.gcd(width, height)
    return f"{width//g}:{height//g}"


def build_scene_prompt(
    scene: dict,
    scene_index: int,
    total_scenes: int,
    project_title: str,
    subtitle: str,
    width: int,
    height: int,
) -> str:
    prompt = scene.get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        return prompt
    caption = str(scene.get("caption") or "").strip() or str(scene.get("narration") or "").strip()
    source = Path(str(scene.get("source", ""))).stem.replace("_", " ").strip()
    ratio = aspect_ratio_label(width, height)
    details = caption if caption else f"scene concept: {source or f'scene {scene_index}'}"

    context = ""
    if project_title:
        context += f"Story title: {project_title}. "
    if subtitle:
        context += f"Subtitle context: {subtitle}. "
    return (
        f"Korean animation style, bright family-friendly colors, cinematic composition, "
        f"consistent characters (puppy, cat, panda, rabbit), scene {scene_index}/{total_scenes}. "
        f"{context}Visual direction: {details}. "
        f"high detail, clean background separation, soft lighting, no text, no logo, no watermark, "
        f"aspect ratio {ratio} ({width}x{height})."
    )


def generate_image_prompts(output_override: str | None = None) -> None:
    cfg = load_config()
    generate_image_prompts_from_config(
        cfg=cfg,
        output_override=output_override,
    )


def generate_image_prompts_from_config(
    cfg: dict,
    *,
    output_override: str | None = None,
    base_dir: Path = ROOT,
) -> None:
    vcfg = cfg.get("video", {})
    width = int(vcfg.get("width", 1280))
    height = int(vcfg.get("height", 720))
    if width <= 0 or height <= 0:
        raise ValueError("video.width와 video.height는 1 이상의 값이어야 합니다.")

    scenes = cfg.get("scenes", [])
    if not isinstance(scenes, list) or not all(isinstance(scene, dict) for scene in scenes):
        raise ValueError("config.json의 scenes는 장면 객체(dict) 목록(list)이어야 합니다.")
    if not scenes:
        raise ValueError("config.json의 scenes가 비어 있습니다. 최소 1개 장면이 필요합니다.")
    project_title = str(cfg.get("project_title", ""))
    subtitle = str(cfg.get("subtitle", ""))
    total = max(1, len(scenes))

    prompt_items = []
    for i, scene in enumerate(scenes, start=1):
        prompt_items.append(
            {
                "scene_index": i,
                "source": scene.get("source", ""),
                "caption": scene.get("caption", ""),
                "narration": scene.get("narration", ""),
                "duration": scene.get("duration", 7.5),
                "prompt": build_scene_prompt(
                    scene=scene,
                    scene_index=i,
                    total_scenes=total,
                    project_title=project_title,
                    subtitle=subtitle,
                    width=width,
                    height=height,
                ),
                "negative_prompt": scene.get(
                    "negative_prompt",
                    "blurry, low quality, noisy, distorted anatomy, deformed face, extra limbs, text, logo, watermark",
                ),
            }
        )

    selected_output = (
        output_override
        if output_override
        else cfg.get("image_prompt_output", "output/scene_image_prompts.json")
    )
    if not isinstance(selected_output, str) or not selected_output.strip():
        raise ValueError("프롬프트 출력 경로는 비어 있을 수 없습니다.")
    out = validate_prompt_output_value(
        {"image_prompt_output": selected_output},
        base_dir=Path.cwd() if output_override else base_dir,
    )
    out = available_output(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "project_title": project_title,
        "character_reference": cfg.get("character_reference", {}),
        "subtitle": subtitle,
        "aspect_ratio": aspect_ratio_label(width, height),
        "resolution": {"width": width, "height": height},
        "scene_prompt_count": len(prompt_items),
        "scene_prompts": prompt_items,
    }

    with out.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[완료] 장면 프롬프트 저장: {out}")
    print(f"[프롬프트] 총 {len(prompt_items)}개 장면")


def find_font(bold: bool = True) -> str | None:
    candidates = [
        ROOT / "assets/fonts/NanumGothicBold.ttf",
        ROOT / "assets/fonts/NanumGothic.ttf",
        Path("C:/Windows/Fonts/malgunbd.ttf"),
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    if not bold:
        candidates = [p for p in candidates if "Bold" not in p.name and p.name != "malgunbd.ttf"] + candidates
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def load_font(size: int, bold: bool = True):
    path = find_font(bold=bold)
    if path:
        return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def fit_cover(img: Image.Image, size: Tuple[int, int]) -> Image.Image:
    target_w, target_h = size
    src_w, src_h = img.size
    scale = max(target_w / src_w, target_h / src_h)
    new_w = math.ceil(src_w * scale)
    new_h = math.ceil(src_h * scale)
    img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = max(0, (new_w - target_w) // 2)
    top = max(0, (new_h - target_h) // 2)
    return img.crop((left, top, left + target_w, top + target_h))


def caption_overlay(text: str, size: Tuple[int, int]) -> np.ndarray:
    w, h = size
    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    if not text.strip():
        return np.array(overlay)
    draw = ImageDraw.Draw(overlay)
    font = load_font(max(30, int(h * 0.052)))

    max_width = int(w * 0.82)
    words = text.split(" ")
    lines, current = [], ""
    for word in words:
        trial = word if not current else f"{current} {word}"
        bb = draw.textbbox((0,0), trial, font=font, stroke_width=2)
        if bb[2] - bb[0] <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)

    line_h = int(h * 0.072)
    total_h = line_h * len(lines) + int(h * 0.045)
    y0 = h - total_h - int(h * 0.06)

    draw.rounded_rectangle(
        (int(w*0.07), y0, int(w*0.93), h-int(h*0.045)),
        radius=24,
        fill=(0, 0, 0, 150),
    )

    y = y0 + int(h * 0.018)
    for line in lines:
        bb = draw.textbbox((0,0), line, font=font, stroke_width=2)
        tw = bb[2] - bb[0]
        draw.text(
            ((w - tw) / 2, y),
            line,
            font=font,
            fill=(255, 255, 255, 255),
            stroke_width=2,
            stroke_fill=(0,0,0,220),
        )
        y += line_h
    return np.array(overlay)


def title_overlay(title: str, subtitle: str, size: Tuple[int, int]) -> np.ndarray:
    w, h = size
    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    title_font = load_font(max(48, int(h*0.085)))
    sub_font = load_font(max(24, int(h*0.040)), bold=False)

    # 상단 타이틀
    bb = draw.textbbox((0,0), title, font=title_font, stroke_width=3)
    tw = bb[2] - bb[0]
    draw.text(
        ((w-tw)/2, int(h*0.10)),
        title,
        font=title_font,
        fill=(255,255,255,255),
        stroke_width=3,
        stroke_fill=(0,0,0,210),
    )

    bb2 = draw.textbbox((0,0), subtitle, font=sub_font, stroke_width=2)
    sw = bb2[2]-bb2[0]
    draw.text(
        ((w-sw)/2, int(h*0.22)),
        subtitle,
        font=sub_font,
        fill=(255,255,255,245),
        stroke_width=2,
        stroke_fill=(0,0,0,200),
    )
    return np.array(overlay)


def available_output(path: Path, reserved: set[Path] | None = None) -> Path:
    """기존 소스와 결과는 그대로 두고 새 파일 이름을 정한다."""
    candidate = path
    index = 2
    while candidate.exists() or (reserved and candidate in reserved):
        candidate = with_batch_index_suffix(path, index)
        index += 1
    return candidate


def shorts_config(folder: Path) -> dict:
    """로컬에 준비한 세로 영상을 원래 구도와 순서로 연결한다."""
    paths = sorted(
        (p for p in folder.glob("*") if p.is_file() and p.suffix.lower() == ".mp4"),
        key=lambda p: [int(s) if s.isdigit() else s for s in re.split(r"(\d+)", p.name.lower())],
    )
    if not paths:
        raise ValueError("assets/shorts 폴더에 01.mp4, 02.mp4 순서로 세로 영상을 넣어 주세요.")

    scenes = []
    width = 1080
    for path in paths:
        path = validate_media_path_value(str(path), base_dir=ROOT, field_name="shorts")
        info = ffmpeg_parse_infos(str(path))
        if not info.get("video_found") or not info.get("video_duration"):
            raise ValueError(f"영상 길이를 읽을 수 없습니다: {path.name}")
        w, h = info["video_size"]
        if abs(info.get("video_rotation", 0)) in (90, 270):
            w, h = h, w
        if w * 16 != h * 9:
            raise ValueError(f"{path.name}은 {w}×{h}입니다. 화면 잘림을 막기 위해 9:16 원본을 사용하세요.")
        if w < 1080:
            width = 720
        scenes.append({"source": str(path), "duration": info["video_duration"]})
    return {
        "video": {"width": width, "height": width * 16 // 9, "fps": 30,
                  "fade_seconds": 0, "crossfade_seconds": 0},
        "scenes": scenes,
        "output": "output/animal_shorts.mp4",
    }


def make_image_scene(path: Path, duration: float, zoom: float, size: tuple[int, int]):
    with Image.open(path) as source:
        img = fit_cover(source.convert("RGB"), size)
    clip = ImageClip(np.array(img)).with_duration(duration)
    if zoom > 1:
        clip = clip.with_effects([vfx.Resize(lambda t: 1 + (zoom - 1) * min(1, t / duration))])
    return clip


def make_video_scene(source: VideoFileClip, scene: dict, duration: float, size: tuple[int, int]):
    start = scene.get("start", 0)
    if start >= source.duration:
        raise ValueError(f"시작 시각 {start}초가 원본 길이 {source.duration:.2f}초 이상입니다.")
    clip = source.subclipped(start, min(source.duration, start + duration))
    if duration - clip.duration > 1e-6:
        print(f"  [주의] 남은 원본 {clip.duration:.3f}초를 {duration:g}초까지 반복합니다.")
        clip = clip.with_effects([vfx.Loop(duration=duration)])

    if clip.audio is not None:
        volume = scene.get("volume", 1)
        if volume != 1:
            clip = clip.with_effects([afx.MultiplyVolume(volume)])
    else:
        print("  [안내] 원본에 오디오 트랙이 없습니다.")

    if tuple(clip.size) != size:
        scale = max(size[0] / clip.w, size[1] / clip.h)
        clip = clip.resized((math.ceil(clip.w * scale), math.ceil(clip.h * scale)))
    return clip


def compose_video(cfg: dict, paths: dict, resources: ExitStack):
    video = cfg.get("video", {})
    size = (video.get("width", 1280), video.get("height", 720))
    fade = video.get("fade_seconds", 0)
    overlap = video.get("crossfade_seconds", 0)
    timeline = []
    end = previous_duration = 0.0
    sources = paths["scene_sources"]
    print(f"[영상] {size[0]}×{size[1]} / {video.get('fps', 30)} fps / {len(sources)}개 장면")
    if len(set(sources)) < len(sources):
        print(f"[확인] 원본 {len(set(sources))}개를 여러 장면에 사용합니다.")
    for index, (scene, path) in enumerate(zip(cfg["scenes"], sources), 1):
        duration = scene.get("duration", 7.5)
        caption = scene.get("caption", "").strip()
        cross = min(overlap, duration / 2, previous_duration / 2)
        start = end - cross
        print(f"[{index:02d}] {start:.2f} ~ {start + duration:.2f}초  {path.name}")
        is_video = path.suffix.lower() in VIDEO_TYPES
        if is_video:
            source = resources.enter_context(VideoFileClip(str(path)))
            clip = make_video_scene(source, scene, duration, size)
        else:
            clip = make_image_scene(path, duration, scene.get("zoom", 1.04), size)

        clip = clip.with_position("center")
        layers = [clip]
        if caption:
            layers.append(ImageClip(caption_overlay(caption, size)).with_duration(duration))
        if caption or tuple(clip.size) != size or (cross and not is_video):
            clip = CompositeVideoClip(layers, size=size, bg_color=(0, 0, 0)).with_duration(duration)
        if cross > 0:
            clip = clip.with_effects([vfx.CrossFadeIn(cross), afx.AudioFadeIn(cross)])
            timeline[-1] = timeline[-1].with_effects([afx.AudioFadeOut(cross)])
        timeline.append(clip.with_start(start))
        end = start + duration
        previous_duration = duration

    title = cfg.get("project_title", "")
    subtitle = cfg.get("subtitle", "")
    if title or subtitle:
        title_time = min(4.5, end)
        layer = ImageClip(title_overlay(title, subtitle, size)).with_duration(title_time)
        timeline.append(layer.with_effects([vfx.CrossFadeIn(min(0.5, title_time / 3)),
                                            vfx.CrossFadeOut(min(0.7, title_time / 3))]))

    final = CompositeVideoClip(timeline, size=size, bg_color=(0, 0, 0)).with_duration(end)
    if fade:
        # 장면 사이에 검은 프레임이 끼지 않도록 전체 양 끝에만 적용한다.
        edge = min(fade, end / 3)
        final = final.with_effects([vfx.FadeIn(edge), vfx.FadeOut(edge)])
    if paths["bgm"] is not None and video.get("bgm_volume", 0.14) > 0:
        bgm = resources.enter_context(AudioFileClip(str(paths["bgm"])))
        music = bgm.with_effects([
            afx.AudioLoop(duration=end),
            afx.MultiplyVolume(video.get("bgm_volume", 0.14)),
            afx.AudioFadeIn(min(1, end / 3)),
            afx.AudioFadeOut(min(3, end / 3)),
        ])
        final = final.with_audio(CompositeAudioClip([final.audio, music]) if final.audio else music)
        print(f"[배경 음악] {paths['bgm'].name}")
    print(f"[합계] {end:.3f}초 / 오디오 {'있음' if final.audio else '없음'}")
    return final


def build_video() -> Path:
    return build_video_from_config(load_config())


def build_video_from_config(
    cfg: dict,
    *,
    output_base_dir: Path = ROOT,
    output_path: Path | None = None,
    check_only: bool = False,
) -> Path:
    paths = validate_render_media_paths(cfg, base_dir=output_base_dir)
    out = paths["output"]
    if output_path is not None:
        out = validate_output_value({"output": str(output_path)}, base_dir=output_base_dir)
    out = available_output(out)
    with ExitStack() as resources:
        final = resources.enter_context(compose_video(cfg, paths, resources))
        if check_only:
            print(f"[점검 완료] 저장 예정 경로 {out}")
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        print(f"[렌더링 시작] {out}")
        # 중간에 실패한 파일이 완성본으로 남지 않도록 임시 폴더에서 작업한다.
        with TemporaryDirectory(dir=out.parent) as tmp:
            temp_video = Path(tmp) / "render.mp4"
            final.write_videofile(
                str(temp_video),
                fps=cfg.get("video", {}).get("fps", 30),
                codec="libx264",
                audio_codec="aac",
                audio_bitrate="192k",
                temp_audiofile_path=tmp,
                preset="medium",
                threads=4,
                ffmpeg_params=["-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            )
            temp_video.replace(out)
    print(f"[완료] {out}")
    return out


def build_batch_videos(
    batch_file_override: str | None = None,
    *,
    retry_failed: int = 0,
    summary_report_path: str | None = None,
) -> None:
    batch_file = batch_file_override or "batch_config.json"
    batch_path = resolve_repo_relative_path(
        batch_file,
        base_dir=Path.cwd().resolve(),
        must_exist=True,
    )
    batch_cfg = load_json(batch_path)
    if not isinstance(batch_cfg, dict):
        raise ValueError("배치 설정 파일 최상위는 객체(dict)여야 합니다.")
    jobs = batch_cfg.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("배치 설정 파일에는 1개 이상의 jobs 목록이 필요합니다.")
    report_path = (
        resolve_summary_report_path(summary_report_path, base_dir=Path.cwd().resolve())
        if summary_report_path
        else None
    )

    print(f"[배치 시작] {batch_path} / 총 {len(jobs)}개")
    reserved_outputs: set[Path] = set()
    planned_jobs: list[tuple[str, Path, dict, Path, Path]] = []
    for index, job in enumerate(jobs, start=1):
        if not isinstance(job, dict):
            raise ValueError(f"jobs[{index}]는 객체(dict)여야 합니다.")
        config_rel = job.get("config")
        if not isinstance(config_rel, str) or not config_rel.strip():
            raise ValueError(f"jobs[{index}].config는 필수 문자열입니다.")

        config_path = resolve_repo_relative_path(
            config_rel,
            base_dir=batch_path.parent,
            must_exist=True,
        )
        cfg = load_config_from_path(config_path)
        has_overrides = "overrides" in job
        overrides = job.get("overrides", {})
        if has_overrides and not isinstance(overrides, dict):
            raise ValueError(f"jobs[{index}].overrides는 객체(dict)여야 합니다.")
        if isinstance(overrides, dict) and overrides:
            cfg = deep_merge_dict(cfg, overrides)
        base_output = validate_output_value(cfg, base_dir=config_path.parent)
        final_output_value = available_output(base_output, reserved_outputs)
        reserved_outputs.add(final_output_value)
        name = str(job.get("name", f"batch-{index:02d}"))
        planned_jobs.append((name, config_path, cfg, config_path.parent, final_output_value))

    success_count = 0
    failure_count = 0
    failed_jobs: list[str] = []
    retry_successes: list[dict[str, Any]] = []
    job_results: list[dict[str, Any]] = []
    start_time = time.perf_counter()
    last_error: Exception | None = None
    for index, (name, config_path, cfg, output_base_dir, final_output_value) in enumerate(planned_jobs, start=1):
        try:
            cfg["output"] = str(final_output_value.relative_to(output_base_dir))
        except ValueError:
            cfg["output"] = str(final_output_value)
        print(f"[배치 작업 {index}/{len(jobs)}] {name} ({config_path})")
        print(f"[배치 출력 예정] {final_output_value}")
        max_attempts = retry_failed + 1
        attempts_used = 0
        for attempt in range(1, max_attempts + 1):
            attempts_used = attempt
            print(f"[배치 시도] {name} attempt {attempt}/{max_attempts}")
            try:
                build_video_from_config(cfg, output_base_dir=output_base_dir, output_path=final_output_value)
                if attempt > 1:
                    retry_successes.append({
                        "job": name,
                        "succeeded_on_attempt": attempt,
                    })
                job_results.append({
                    "job": name,
                    "status": "success",
                    "attempts_used": attempts_used,
                    "max_attempts": max_attempts,
                    "retried": attempts_used > 1,
                    "succeeded_on_attempt": attempts_used,
                    "output_path": str(final_output_value),
                    "error": None,
                })
                break
            except Exception as exc:
                if attempt >= max_attempts:
                    last_error = exc
                    failure_count += 1
                    failed_jobs.append(name)
                    job_results.append({
                        "job": name,
                        "status": "failure",
                        "attempts_used": attempts_used,
                        "max_attempts": max_attempts,
                        "retried": max_attempts > 1,
                        "succeeded_on_attempt": None,
                        "output_path": str(final_output_value),
                        "error": str(exc),
                    })
                    break
                print(f"[배치 재시도] {name}: {exc}")
        if last_error is not None:
            break
        print(f"[배치 출력] {final_output_value}")
        success_count += 1
    duration_seconds = time.perf_counter() - start_time
    write_batch_summary_report(
        report_path=report_path,
        mode="batch-render",
        batch_path=batch_path,
        total_jobs=len(jobs),
        success_count=success_count,
        failure_count=failure_count,
        failed_jobs=failed_jobs,
        retry_successes=retry_successes,
        job_results=job_results,
        stopped_on_failure=last_error is not None,
        duration_seconds=duration_seconds,
    )
    if last_error is not None:
        raise last_error
    print("[배치 완료] 모든 영상 렌더링이 끝났습니다.")


def build_batch_image_prompts(
    batch_file_override: str | None = None,
    *,
    retry_failed: int = 0,
    summary_report_path: str | None = None,
) -> None:
    batch_file = batch_file_override or "batch_config.json"
    batch_path = resolve_repo_relative_path(
        batch_file,
        base_dir=Path.cwd().resolve(),
        must_exist=True,
    )
    batch_cfg = load_json(batch_path)
    if not isinstance(batch_cfg, dict):
        raise ValueError("배치 설정 파일 최상위는 객체(dict)여야 합니다.")
    jobs = batch_cfg.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("배치 설정 파일에는 1개 이상의 jobs 목록이 필요합니다.")
    report_path = (
        resolve_summary_report_path(summary_report_path, base_dir=Path.cwd().resolve())
        if summary_report_path
        else None
    )
    filename_pattern = batch_cfg.get("prompt_filename_pattern")
    if filename_pattern is not None and (not isinstance(filename_pattern, str) or not filename_pattern.strip()):
        raise ValueError("prompt_filename_pattern은 비어 있지 않은 문자열이어야 합니다.")

    print(f"[배치 프롬프트 시작] {batch_path} / 총 {len(jobs)}개")
    reserved_outputs: set[Path] = set()
    planned_jobs: list[tuple[str, Path, dict, Path, Path]] = []
    for index, job in enumerate(jobs, start=1):
        if not isinstance(job, dict):
            raise ValueError(f"jobs[{index}]는 객체(dict)여야 합니다.")
        config_rel = job.get("config")
        if not isinstance(config_rel, str) or not config_rel.strip():
            raise ValueError(f"jobs[{index}].config는 필수 문자열입니다.")

        config_path = resolve_repo_relative_path(
            config_rel,
            base_dir=batch_path.parent,
            must_exist=True,
        )
        cfg = load_config_from_path(config_path)
        has_overrides = "overrides" in job
        overrides = job.get("overrides", {})
        if has_overrides and not isinstance(overrides, dict):
            raise ValueError(f"jobs[{index}].overrides는 객체(dict)여야 합니다.")
        if isinstance(overrides, dict) and overrides:
            cfg = deep_merge_dict(cfg, overrides)
        base_output = validate_prompt_output_value(cfg, base_dir=config_path.parent)
        if filename_pattern:
            custom_name = build_prompt_filename_from_pattern(
                filename_pattern,
                index=index,
                job_name=str(job.get("name", f"batch-{index:02d}")),
                config_stem=config_path.stem,
                default_stem=base_output.stem or "scene_image_prompts",
            )
            desired_output_base = base_output.with_name(custom_name)
        else:
            desired_output_base = base_output
        final_output_value = available_output(desired_output_base, reserved_outputs)
        reserved_outputs.add(final_output_value)
        name = str(job.get("name", f"batch-{index:02d}"))
        planned_jobs.append((name, config_path, cfg, config_path.parent, final_output_value))

    success_count = 0
    failure_count = 0
    failed_jobs: list[str] = []
    retry_successes: list[dict[str, Any]] = []
    job_results: list[dict[str, Any]] = []
    start_time = time.perf_counter()
    last_error: Exception | None = None
    for index, (name, config_path, cfg, output_base_dir, final_output_value) in enumerate(planned_jobs, start=1):
        try:
            cfg["image_prompt_output"] = str(final_output_value.relative_to(output_base_dir))
        except ValueError:
            cfg["image_prompt_output"] = str(final_output_value)
        print(f"[배치 프롬프트 작업 {index}/{len(jobs)}] {name} ({config_path})")
        print(f"[배치 프롬프트 출력 예정] {final_output_value}")
        max_attempts = retry_failed + 1
        attempts_used = 0
        for attempt in range(1, max_attempts + 1):
            attempts_used = attempt
            print(f"[배치 프롬프트 시도] {name} attempt {attempt}/{max_attempts}")
            try:
                generate_image_prompts_from_config(cfg, output_override=str(final_output_value))
                if attempt > 1:
                    retry_successes.append({
                        "job": name,
                        "succeeded_on_attempt": attempt,
                    })
                job_results.append({
                    "job": name,
                    "status": "success",
                    "attempts_used": attempts_used,
                    "max_attempts": max_attempts,
                    "retried": attempts_used > 1,
                    "succeeded_on_attempt": attempts_used,
                    "output_path": str(final_output_value),
                    "error": None,
                })
                break
            except Exception as exc:
                if attempt >= max_attempts:
                    last_error = exc
                    failure_count += 1
                    failed_jobs.append(name)
                    job_results.append({
                        "job": name,
                        "status": "failure",
                        "attempts_used": attempts_used,
                        "max_attempts": max_attempts,
                        "retried": max_attempts > 1,
                        "succeeded_on_attempt": None,
                        "output_path": str(final_output_value),
                        "error": str(exc),
                    })
                    break
                print(f"[배치 프롬프트 재시도] {name}: {exc}")
        if last_error is not None:
            break
        print(f"[배치 프롬프트 출력] {final_output_value}")
        success_count += 1
    duration_seconds = time.perf_counter() - start_time
    write_batch_summary_report(
        report_path=report_path,
        mode="batch-prompts",
        batch_path=batch_path,
        total_jobs=len(jobs),
        success_count=success_count,
        failure_count=failure_count,
        failed_jobs=failed_jobs,
        retry_successes=retry_successes,
        job_results=job_results,
        stopped_on_failure=last_error is not None,
        duration_seconds=duration_seconds,
    )
    if last_error is not None:
        raise last_error
    print("[배치 프롬프트 완료] 모든 프롬프트 생성이 끝났습니다.")


def main():
    args = parse_args()
    if args.batch_render:
        build_batch_videos(
            args.batch_file,
            retry_failed=args.retry_failed,
            summary_report_path=args.summary_report,
        )
    elif args.batch_generate_image_prompts:
        build_batch_image_prompts(
            args.batch_file,
            retry_failed=args.retry_failed,
            summary_report_path=args.summary_report,
        )
    else:
        config_path = CONFIG_PATH
        if args.config:
            config_path = resolve_repo_relative_path(args.config, base_dir=Path.cwd(), must_exist=True)
        cfg = shorts_config(ROOT / "assets/shorts") if args.shorts else load_config_from_path(config_path)
        if args.generate_image_prompts:
            generate_image_prompts_from_config(
                cfg, output_override=args.prompts_output, base_dir=config_path.parent,
            )
        else:
            build_video_from_config(cfg, output_base_dir=config_path.parent, check_only=args.check)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(f"[오류] {exc}") from exc
