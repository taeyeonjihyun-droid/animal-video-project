# 상어와 동물 친구들 · 영상 편집기

준비한 이미지와 영상을 순서대로 연결해 MP4로 저장합니다. 처음이라면 **20초 미리보기**부터 실행해 보세요. 저장소의 10초 영상 두 편과 원래 소리를 사용합니다. AI 생성 서비스에 접속하거나 크레딧을 쓰지 않습니다.

## Windows에서 시작하기

1. GitHub에서 사용할 브랜치를 선택하고 **Code → Download ZIP**을 누릅니다.
2. ZIP의 **압축을 모두 풀고** `main.py`가 있는 폴더를 엽니다.
3. **`run_windows.cmd`를 더블클릭**합니다. Python 3.11 이상이 필요하며 3.12를 권장합니다. 첫 실행은 인터넷으로 필요한 패키지를 받아 프로젝트 안의 `.venv`에 설치합니다.
4. **1**을 눌러 미리보기를 만듭니다. 끝나면 `output` 폴더가 열립니다. 다시 실행하면 기존 결과를 보존하고 `_02`, `_03` 순서로 저장합니다.

| 번호 | 작업 | 결과 |
| --- | --- | --- |
| **1** | 상어와 친구들 미리보기 | 20초 가로 영상, 1280×720, 원음 포함 |
| **2** | 내 세로 영상 합치기 | 9:16 쇼츠, 원음 유지 |
| **3** | 스토리보드 점검 | 파일과 장면 순서, 예상 시간, 소리 유무를 화면에 표시 |
| **4** | 8개 장면의 프롬프트 내보내기 | 대본, 캐릭터 설명, 장면별 프롬프트와 제외할 요소를 담은 JSON |
| **5** | 스토리보드 영상 만들기 | 8초씩 8장면, 총 64초 가로 영상 |
| **0** | 프로그램 종료 | |

**현재 5번은 구성을 확인하는 초안입니다.** `config.json`의 8개 장면에 그림 3장을 반복해서 사용합니다. 배경음 파일은 소리가 매우 작습니다. 장면별 새 이미지나 동영상을 준비한 뒤 아래 방법으로 연결하세요. 내레이션 문장은 대본에만 들어가며 음성으로 자동 변환되지 않습니다.

## 세로 쇼츠 만들기

1. 폴더 안에서 `assets` → `shorts`를 엽니다. 비어 있는 것이 정상입니다.
2. 편집할 **세로 9:16 MP4**만 넣습니다. 재생 순서에 맞게 `01.mp4`, `02.mp4`, `03.mp4`로 이름을 정하세요. 지난 작업에 썼던 클립은 다른 폴더로 옮겨 주세요.
3. `run_windows.cmd`에서 **2**를 누릅니다. `output/animal_shorts.mp4`를 확인하세요.

원본을 자르거나 흐린 배경을 덧붙이지 않습니다. 비율이 맞지 않으면 해당 파일 이름과 해상도를 표시하고 멈춥니다. 전부 1080×1920 이상이면 1080×1920으로, 그 외에는 720×1280으로 저장합니다. 출력은 30fps이며 추가 자막과 배경음악은 없습니다. 원본의 무음 구간은 그대로 유지됩니다.

`assets/shorts`의 개인 영상과 `output`의 결과물은 Git 추적에서 기본 제외합니다. 이 저장소는 공개되어 있으니 개인 영상은 PC에서만 편집하세요.

## 장면 직접 바꾸기

`preview.json`은 20초 예제이고 `config.json`은 64초 초안입니다. 원본 설정을 복사해 `my_video.json`으로 저장한 뒤 `scenes` 안의 장면을 원하는 순서로 배치하세요. 예를 들어 다음 장면은 1초 지점부터 8초를 사용합니다.

```json
{
  "source": "assets/clips/01.mp4",
  "start": 1,
  "duration": 8,
  "volume": 1.0,
  "caption": ""
}
```

- `source`에 실제 파일 경로를 적으세요. 경로는 해당 JSON이 있는 폴더 기준입니다. 설정과 결과는 프로젝트 폴더 안에 두세요.
- `duration`은 초 단위입니다. 지정한 길이보다 원본이 짧으면 경고 후 반복 재생합니다. 이미지에서는 `start`를 빼고 `zoom`을 1 이상으로 지정합니다.
- `volume`은 영상별 원음 배율입니다. 1은 그대로, 0.5는 절반, 0은 무음입니다. 배경음악을 빼려면 최상위의 `bgm`을 빈 문자열로 두세요.
- `caption`을 비우면 자막과 배경 띠가 표시되지 않습니다. `prompt`가 비어 있으면 자막, 내레이션, 파일명 순서로 참고해 기본 문장을 만듭니다.
- `video.fade_seconds`는 처음과 마지막의 페이드 길이입니다. `video.crossfade_seconds`는 장면 사이의 겹치는 시간입니다. 둘 다 0이면 바로 연결되며 각 장면의 시간이 그대로 더해집니다.
- 직접 만든 설정에서는 원본과 출력의 비율이 다르면 가운데를 기준으로 잘립니다. 세로 원본만 합칠 때는 메뉴 **2**를 사용하세요.

## 명령 프롬프트에서 직접 실행하기

프로젝트 폴더에서 실행하세요. 이미 Windows 메뉴로 설치했다면 두 번째 줄부터 실행하면 됩니다.

```bat
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python main.py --config preview.json --check
python main.py --config preview.json
```

| 목적 | 명령 |
| --- | --- |
| 내 설정 점검 후 합성 | `python main.py --config my_video.json --check`로 확인한 뒤 `--check`를 빼고 실행 |
| 세로 영상 순서 확인 | `python main.py --shorts --check` |
| 세로 영상 합성 | `python main.py --shorts` |
| 스토리보드 합성 | `python main.py` |
| 프롬프트 내보내기 | `python main.py --generate-image-prompts` |
| 코드 테스트 | `python -m unittest discover -s tests` |

`--check`는 영상 파일을 만들지 않고 소스 및 구성 정보를 확인합니다. 전체 재생 검사는 완성된 영상에서 진행하세요. 프롬프트의 저장 위치는 `image_prompt_output`이나 `--prompts-output output/my_prompts.json`으로 정할 수 있습니다.

## GitHub Actions로 실행하기

1. **Actions → Render animal video → Run workflow**를 엽니다.
2. 사용할 브랜치와 설정을 고릅니다. `preview.json`은 20초 영상이고 `config.json`은 64초 스토리보드입니다.
3. `render`는 MP4, `prompts`는 JSON, `both`는 둘 다 만듭니다. `check`는 입력만 점검합니다.
4. 실행이 끝나면 **Artifacts**에서 `rendered-animal-video` 또는 `scene-image-prompts`를 받습니다. 보관 기간은 7일입니다.

Actions에서는 선택한 브랜치에 올린 파일만 사용합니다. 프로젝트의 개인 영상 폴더는 PC 전용입니다.

## 여러 편을 한꺼번에 만들기

PC에서 아래 내용을 `batch_config.json`으로 저장합니다.

```json
{
  "prompt_filename_pattern": "{index2}_{job_slug}_prompts.json",
  "jobs": [
    {"name": "preview", "config": "preview.json"},
    {"name": "storyboard", "config": "config.json", "overrides": {"output": "output/board.mp4"}}
  ]
}
```

```bat
python main.py --batch-generate-image-prompts --batch-file batch_config.json
python main.py --batch-render --batch-file batch_config.json --retry-failed 1 --summary-report output/batch_summary.json
```

- `jobs[].config`는 배치 파일 위치 기준입니다. `overrides`로 해당 작업의 설정을 바꿀 수 있습니다.
- 프롬프트 파일 이름에는 `{index}`, `{index2}`, `{job}`, `{job_slug}`, `{config}`, `{stem}`을 사용할 수 있습니다.
- 재시도가 모두 실패하면 다음 작업으로 넘어가지 않고 중단합니다. 요약 JSON(버전 1.2)의 `job_results`에서 작업별 성공 여부, 시도 횟수, 경로와 오류를 확인할 수 있습니다. 같은 이름의 요약 파일은 갱신됩니다.

공개할 때는 직접 제작했거나 사용 허락을 받은 영상과 음원만 사용하세요.
