"""ffprobe/ffmpeg 호출. 영상 길이 읽기와 구간 자르기."""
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


def clip_window(start_sec: float, end_sec: float, duration: float, padding: float) -> tuple[float, float]:
    """사건(start_sec~end_sec) 앞뒤 padding초. 영상 시작·끝에 걸리면 실제 남은 구간만."""
    start = max(0.0, start_sec - padding)
    end = min(duration, max(start_sec, end_sec) + padding)
    return round(start, 3), round(end, 3)


def cut_clip(src: Path, dst: Path, start: float, end: float) -> None:
    """[start, end] 구간을 mp4(H.264/AAC)로 저장.

    -c copy는 키프레임 단위로 잘려 시작 시각이 몇 초씩 어긋나므로 다시 인코딩한다.
    faststart를 넣어 앱에서 다 받기 전에 재생이 시작되게 한다.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        settings.ffmpeg_path, "-nostdin", "-y", "-v", "error",
        "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{end - start:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(dst),
    ]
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
