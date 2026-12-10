"""ffprobe/ffmpeg 호출. 영상 길이 읽기와 구간 자르기(여러 영상을 이어 자르기 포함)."""
import json
import shutil
import subprocess
from pathlib import Path

from app.config import settings


class MediaError(Exception):
    pass


def probe_duration(path: Path) -> float:
    """영상 길이(초). 읽을 수 없는 파일이면 MediaError."""
    try:
        out = subprocess.run(
            [settings.ffprobe_path, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, check=True, stdin=subprocess.DEVNULL,
        ).stdout.strip()
        return float(out)
    except FileNotFoundError as e:
        raise MediaError(f"ffprobe를 찾을 수 없음 ({settings.ffprobe_path})") from e
    except (subprocess.CalledProcessError, ValueError) as e:
        raise MediaError("영상 길이를 읽을 수 없음 (손상되었거나 영상이 아닌 파일)") from e
    except subprocess.TimeoutExpired as e:
        raise MediaError("ffprobe 시간 초과 (60초)") from e
    except OSError as e:
        raise MediaError(f"ffprobe 실행 실패: {e}") from e


def probe_streams(path: Path) -> tuple[int | None, int | None, bool]:
    """(가로, 세로, 소리 있음). 이어 붙일 조각들의 형식을 맞추는 데 쓴다."""
    try:
        out = subprocess.run(
            [settings.ffprobe_path, "-v", "error", "-show_entries", "stream=codec_type,width,height",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, check=True, stdin=subprocess.DEVNULL,
        ).stdout
        streams = json.loads(out).get("streams", [])
    except FileNotFoundError as e:
        raise MediaError(f"ffprobe를 찾을 수 없음 ({settings.ffprobe_path})") from e
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, OSError) as e:
        raise MediaError(f"영상 정보를 읽을 수 없음: {path.name}") from e
    video = next((st for st in streams if st.get("codec_type") == "video"), {})
    audio = any(st.get("codec_type") == "audio" for st in streams)
    return video.get("width"), video.get("height"), audio


def _run_ffmpeg(cmd: list[str]) -> None:
    try:
        subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=600, check=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError as e:
        raise MediaError(f"ffmpeg를 찾을 수 없음 ({settings.ffmpeg_path})") from e
    except subprocess.CalledProcessError as e:
        raise MediaError(f"ffmpeg 실패: {(e.stderr or '').strip()[-300:]}") from e
    except subprocess.TimeoutExpired as e:
        raise MediaError("ffmpeg 시간 초과 (10분)") from e
    except OSError as e:
        raise MediaError(f"ffmpeg 실행 실패: {e}") from e


MAX_CLIP_WIDTH = 1920


def cut_clip(src: Path, dst: Path, start: float, end: float, *, size: tuple[int, int] | None = None,
             audio: bool = True) -> None:
    """[start, end] 구간을 mp4(H.264/AAC)로 저장.

    -c copy는 키프레임 단위로 잘려 시작 시각이 몇 초씩 어긋나므로 다시 인코딩한다.
    faststart를 넣어 앱에서 다 받기 전에 재생이 시작되게 한다.
    size를 주면 그 크기로 맞추고, audio=False면 소리를 뺀다 (이어 붙일 조각끼리 형식을 맞출 때).
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [settings.ffmpeg_path, "-nostdin", "-y", "-v", "error",
           "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{end - start:.3f}"]
    # 휴대폰에서도 바로 재생되게 가로 최대 1920(1080p), H.264 High@4.1, 최대 8Mbps로 맞춘다.
    # (1440p 원본을 그대로 두면 High@5.0·약 20Mbps·1분에 140MB가 되어 휴대폰에서 재생이 멈췄다)
    vf = [f"scale={size[0]}:{size[1]}"] if size else []
    vf.append(f"scale='min(iw,{MAX_CLIP_WIDTH})':-2")
    cmd += ["-vf", ",".join(vf)]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "8M", "-bufsize", "16M",
            "-profile:v", "high", "-level:v", "4.1", "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"] if audio else ["-an"]
    cmd += ["-movflags", "+faststart", str(dst)]
    _run_ffmpeg(cmd)


def cut_pieces(pieces: list[tuple[Path, float, float]], dst: Path) -> None:
    """여러 원본의 구간 [(원본, 시작, 끝), ...]을 시간 순서대로 이어 붙여 mp4 하나로 저장.

    조각마다 같은 형식으로 정확히 잘라 둔 뒤(cut_clip), 다시 인코딩 없이 이어 붙인다.
    해상도가 다르면 첫 조각에 맞추고, 소리가 없는 원본이 하나라도 있으면 소리를 뺀다.
    """
    if len(pieces) == 1:
        src, start, end = pieces[0]
        cut_clip(src, dst, start, end)
        return
    infos = [probe_streams(src) for src, _, _ in pieces]
    first = infos[0][:2]
    same_size = all(i[:2] == first for i in infos) or None in first
    audio = all(i[2] for i in infos)
    work = dst.parent / f".{dst.stem}_parts"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    try:
        lines = []
        for n, (src, start, end) in enumerate(pieces):
            part = work / f"{n}.mp4"
            cut_clip(src, part, start, end, size=None if same_size else first, audio=audio)
            lines.append("file '" + part.resolve().as_posix().replace("'", "'\\''") + "'")
        listing = work / "list.txt"
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        dst.parent.mkdir(parents=True, exist_ok=True)
        _run_ffmpeg([settings.ffmpeg_path, "-nostdin", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                     "-i", str(listing), "-c", "copy", "-movflags", "+faststart", str(dst)])
    finally:
        shutil.rmtree(work, ignore_errors=True)
