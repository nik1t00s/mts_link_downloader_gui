from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlparse, unquote

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError as YtDlpDownloadError


ProgressCallback = Callable[[dict], None]


class DownloaderError(Exception):
    """User-facing download error."""


@dataclass(frozen=True)
class MediaSource:
    url: str
    label: str
    kind: str
    start_time: float | None = None


@dataclass(frozen=True)
class DownloadResult:
    file_paths: list[Path]
    title: str

    @property
    def file_path(self) -> Path:
        return self.file_paths[0]


INVALID_FILENAME_CHARS = '<>:"/\\|?*'
MTS_API_BASE = "https://events.webinar.ru/api"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def validate_record_url(url: str) -> None:
    if not isinstance(url,str) or not url.strip():
        raise DownloaderError("Ссылка пустая. Вставьте ссылку на запись MTS Link.")

    if len(url)>8192 or any(ord(ch)<32 for ch in url):raise DownloaderError("Некорректная ссылка.")
    try:
        parsed = urlparse(url.strip());port=parsed.port
    except ValueError:raise DownloaderError("Некорректный адрес или порт.")
    if parsed.username or parsed.password:raise DownloaderError("Ссылка не должна содержать логин и пароль.")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise DownloaderError("Ссылка выглядит некорректно. Проверьте, что она начинается с http:// или https://.")

    host = (parsed.hostname or "").lower()
    if not any(host == domain or host.endswith("." + domain) for domain in ("mts-link.ru", "webinar.ru")):
        raise DownloaderError("Это не похоже на ссылку MTS Link / МТС Линк.")


def validate_output_dir(output_dir: str | Path) -> Path:
    if not str(output_dir).strip():
        raise DownloaderError("Папка для сохранения не выбрана.")

    path = Path(output_dir).expanduser()
    if not path.exists() or not path.is_dir():
        raise DownloaderError("Выбранная папка не существует.")

    try:
        with tempfile.TemporaryFile(dir=path) as test_file:
            test_file.write(b"ok")
    except OSError as exc:
        raise DownloaderError("Нет прав на запись в выбранную папку.") from exc

    return path


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def sanitize_filename(name: str) -> str:
    cleaned = "".join("_" if ch in INVALID_FILENAME_CHARS or ord(ch)<32 else ch for ch in name)
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.rstrip(". ")
    cleaned=cleaned[:160].rstrip(". ")
    if re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?",cleaned):cleaned="_"+cleaned
    return cleaned or fallback_title()


def fallback_title() -> str:
    return "mts_link_record_" + datetime.now().strftime("%Y%m%d_%H%M%S")


def unique_stem(directory,stem):
    names={file.name for file in directory.iterdir()}
    for index in range(10000):
        candidate=stem if not index else f'{stem}_{index}'
        if not any(name.startswith(candidate+'.') for name in names):return candidate
    raise DownloaderError('Не удалось подобрать свободное имя файла.')

def redact_url(url):
    parsed=_parse_mts_record_url(url)
    if parsed:return 'https://'+(urlparse(url).hostname or 'mts-link.ru')+'/record-new/'+parsed['session_id']+'/…'
    parts=urlparse(url);return parts.scheme+'://'+(parts.hostname or '')+parts.path.split('/record/')[0]+('/record/…' if '/record/' in parts.path else '')

def redact_text(message,url=''):
    parsed=_parse_mts_record_url(url) or {}
    if parsed.get('access_token'):message=message.replace(parsed['access_token'],'[токен]')
    return re.sub(r'https?://[^\s]+','[ссылка]',message)[:2000]

def _is_probably_auth_error(message: str) -> bool:
    lowered = message.lower()
    markers = (
        "login",
        "sign in",
        "signin",
        "auth",
        "authorization",
        "authorized",
        "403",
        "401",
        "forbidden",
        "private",
        "cookies",
    )
    return any(marker in lowered for marker in markers)


def _has_streaming_format(info: dict) -> bool:
    protocol = str(info.get("protocol") or "").lower()
    if "m3u8" in protocol:
        return True

    for fmt in info.get("formats") or []:
        fmt_protocol = str(fmt.get("protocol") or "").lower()
        fmt_url = str(fmt.get("url") or "").lower()
        if "m3u8" in fmt_protocol or ".m3u8" in fmt_url:
            return True
    return False


def _build_progress_hook(callback: ProgressCallback | None) -> Callable[[dict], None]:
    def hook(status: dict) -> None:
        if callback is None:
            return

        payload = {"status": status.get("status", "unknown")}
        total = status.get("total_bytes") or status.get("total_bytes_estimate")
        downloaded = status.get("downloaded_bytes")
        if total and downloaded is not None:
            payload["percent"] = max(0.0, min(100.0, downloaded * 100 / total))
        if status.get("speed"):
            payload["speed"] = status["speed"]
        if status.get("eta") is not None:
            payload["eta"] = status["eta"]
        if status.get("filename"):
            payload["filename"] = status["filename"]
        callback(payload)

    return hook


def _parse_mts_record_url(url: str) -> dict[str, str] | None:
    parsed = urlparse(url)
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if parts and parts[0] in {"new", "j"}:
        parts = parts[1:]

    if "record-new" not in parts:
        return None

    index = parts.index("record-new")
    if len(parts) <= index + 1:
        return None

    result = {"session_id": parts[index + 1]}
    tail = parts[index + 2 :]
    if tail[:1] == ["record-file"] and len(tail) >= 2:
        result["record_file_id"] = tail[1]
        if len(tail) >= 3:
            result["access_token"] = tail[2]
    elif tail:
        result["access_token"] = tail[0]

    query = parse_qs(parsed.query)
    for key in ("recordAccessToken", "accessToken"):
        if query.get(key):
            result["access_token"] = query[key][0]
            break

    for key in ['session_id','record_file_id']:
        if key in result and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',result[key]):raise DownloaderError('Некорректный идентификатор записи.')
    if result.get('access_token') and not any(query.get(key) for key in ['recordAccessToken','accessToken']):result['access_token']=unquote(result['access_token'])
    return result


def _api_json(endpoint: str, referer: str, params: dict[str, str] | None = None) -> dict:
    base=MTS_API_BASE
    override=os.environ.get("MTS_LINK_TEST_API")
    if override:
        parsed_override=urlparse(override)
        if parsed_override.scheme!="http" or parsed_override.hostname not in {"127.0.0.1","localhost"} or parsed_override.username:raise DownloaderError("Тестовый API разрешён только на loopback.")
        base=override.rstrip("/")
    url = f"{base}{endpoint}"
    if params:
        url = f"{url}?{urlencode(params)}"

    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Origin": "https://my.mts-link.ru",
            "Referer": referer,
            "User-Agent": USER_AGENT,
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            content=response.read(8*1024*1024+1)
            if len(content)>8*1024*1024:raise DownloaderError("Ответ API слишком большой.")
            value=json.loads(content.decode(charset,errors="replace"))
            if not isinstance(value,dict):raise DownloaderError("API вернул неожиданные данные записи.")
            return value
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            raise DownloaderError("Нет доступа к записи. Возможно, нужна авторизация в MTS Link.") from exc
        if exc.code == 404:
            raise DownloaderError("Запись не найдена или больше недоступна по этой ссылке.") from exc
        raise DownloaderError(f"API MTS Link вернул ошибку HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise DownloaderError("Не удалось подключиться к MTS Link. Проверьте интернет-соединение.") from exc
    except json.JSONDecodeError as exc:
        raise DownloaderError("MTS Link вернул неожиданный ответ без данных записи.") from exc


def _iter_dicts(value: object):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_dicts(child)


def _extract_media_sources(record: dict) -> list[MediaSource]:
    sources: list[MediaSource] = []
    seen: set[str] = set()

    for item in _iter_dicts(record):
        candidate = None
        hls_url = item.get("hlsUrl")
        direct_url = item.get("url")

        if isinstance(direct_url, str) and ".mp4" in direct_url.lower():
            candidate = direct_url
        elif isinstance(hls_url, str) and ".m3u8" in hls_url.lower():
            candidate = hls_url
        elif isinstance(direct_url, str) and ".m3u8" in direct_url.lower():
            candidate = direct_url

        if not candidate or candidate in seen:
            continue

        seen.add(candidate)
        stream = item.get("stream") if isinstance(item.get("stream"), dict) else {}
        if "screensharing" in stream:
            kind = "video"
        elif "conference" in stream:
            kind = "audio"
        else:
            kind = "unknown"

        label = str(item.get("type") or item.get("mediaType") or item.get("id") or f"media_{len(sources) + 1}")
        start_time = item.get("time")
        sources.append(
            MediaSource(
                url=candidate,
                label=sanitize_filename(label),
                kind=kind,
                start_time=float(start_time) if type(start_time) in (int,float) and math.isfinite(start_time) else None,
            )
        )

    return sources


def _extract_mts_link_info(url: str) -> tuple[str, list[MediaSource], dict[str, str]] | None:
    parsed = _parse_mts_record_url(url)
    if not parsed:
        return None

    params = {}
    if parsed.get("access_token"):
        params["recordAccessToken"] = parsed["access_token"]

    if parsed.get("record_file_id"):
        endpoint = f"/event-sessions/{parsed['session_id']}/record-files/{parsed['record_file_id']}/flow"
    else:
        endpoint = f"/eventsessions/{parsed['session_id']}/record"

    record = _api_json(endpoint, referer=url, params=params)
    if record.get("isViewAllowed") is False or record.get("isViewable") is False:
        raise DownloaderError("Запись есть, но просмотр запрещен для текущего доступа.")

    title = sanitize_filename(str(record.get("name") or fallback_title()))
    sources = _extract_media_sources(record)
    if not sources:
        raise DownloaderError("Видео в данных записи не найдено. Возможно, запись еще обрабатывается или доступ закрыт.")

    headers = {
        "Referer": url,
        "Origin": "https://my.mts-link.ru",
        "User-Agent": USER_AGENT,
    }
    return title, sources, headers


def _download_with_ytdlp(
    media_url: str,
    directory: Path,
    title: str,
    headers: dict[str, str] | None,
    progress_callback: ProgressCallback | None,
) -> Path:
    base_opts = {
        "logger": type("QuietLogger",(),{"debug":lambda *args:None,"warning":lambda *args:None,"error":lambda *args:None})(),
        "cachedir": False,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 2,
        "fragment_retries": 2,
        "http_headers": headers or {},
    }

    with YoutubeDL(base_opts) as ydl:
        info = ydl.extract_info(media_url, download=False)

    if not info:
        raise DownloaderError("Видео на странице не найдено.")

    if _has_streaming_format(info) and not ffmpeg_available():
        raise DownloaderError("Видео доступно как поток .m3u8, но ffmpeg не найден. Установите ffmpeg и добавьте его в PATH.")

    safe_stem = unique_stem(directory, sanitize_filename(title))
    download_opts = {
        **base_opts,
        "outtmpl": str(directory / (safe_stem.replace("%","%%")+".%(ext)s")),
        "windowsfilenames": True,
        "restrictfilenames": False,
        "merge_output_format": "mp4",
        "progress_hooks": [_build_progress_hook(progress_callback)],
        "format": "bv*+ba/best/bestaudio/bestvideo",
        "continuedl": True,
        "overwrites": False,
    }

    with YoutubeDL(download_opts) as download_ydl:
        downloaded_info = download_ydl.extract_info(media_url, download=True)
        final_path = Path(download_ydl.prepare_filename(downloaded_info))

    if not final_path.exists():
        candidates = [file for file in directory.iterdir() if file.name.startswith(safe_stem+".") and file.suffix.lower() in {".mp4",".m4a",".mp3",".webm",".mkv",".ts",".ogg"}]
        if len(candidates)==1:
            final_path = candidates[0]
        else:
            raise DownloaderError("Скачивание завершилось, но итоговый файл не найден.")

    return final_path


def _source_sort_key(source: MediaSource) -> tuple[float, str]:
    start_time = source.start_time if source.start_time is not None else float("inf")
    return start_time, source.label


def _probe_media(path: Path) -> dict:
    tool=shutil.which('ffprobe')
    if not tool:raise DownloaderError('Для сборки дорожек нужен FFprobe из комплекта FFmpeg в PATH.')
    result=subprocess.run([tool,'-v','error','-show_streams','-show_format','-of','json',str(path)],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    if result.returncode:raise DownloaderError('Не удалось прочитать загруженную дорожку.')
    try:return json.loads(result.stdout)
    except ValueError:raise DownloaderError('Некорректные сведения о дорожке.')

def _run_ffmpeg(command,output_path):
    result=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',errors='replace',creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    if result.returncode:raise DownloaderError('FFmpeg не смог собрать запись: '+(result.stderr or '')[-1500:])
    if not output_path.is_file() or not output_path.stat().st_size:raise DownloaderError('FFmpeg не создал готовый файл.')
    return output_path

def _merge_video_and_audio(video_path,audio_paths,output_path,video_start,audio_starts,progress_callback):
    if not ffmpeg_available():raise DownloaderError('Для сборки видео и звука нужен FFmpeg в PATH.')
    if not audio_paths or len(audio_paths)!=len(audio_starts):raise DownloaderError('Некорректный список аудиодорожек.')
    info=_probe_media(video_path)
    try:duration=float(info['format']['duration'])
    except (KeyError,ValueError,TypeError):raise DownloaderError('Не удалось определить длительность видео.')
    if not math.isfinite(duration) or duration<=0:raise DownloaderError('Некорректная длительность видео.')
    command=[shutil.which('ffmpeg'),'-n','-hide_banner','-loglevel','error','-i',str(video_path)]
    offsets=[(start-video_start) if start is not None and video_start is not None else 0 for start in audio_starts]
    if len(audio_paths)==1:
        offset=offsets[0]
        if offset<-.05:command+=['-ss',f'{abs(offset):.6f}']
        elif offset>.05:command+=['-itsoffset',f'{offset:.6f}']
        command+=['-i',str(audio_paths[0]),'-map','0:v:0','-map','1:a:0','-c','copy','-t',f'{duration:.6f}','-movflags','+faststart',str(output_path)]
        message='Объединяем видео и звук без перекодирования.'
    else:
        filters=[]
        for index,(audio,offset) in enumerate(zip(audio_paths,offsets),1):
            command+=['-i',str(audio)]
            trim=max(0,-offset);delay=round(max(0,offset)*1000)
            filters.append(f'[{index}:a:0]atrim=start={trim:.6f},asetpts=PTS-STARTPTS,adelay={delay}:all=1[a{index}]')
        inputs=''.join(f'[a{index}]' for index in range(1,len(audio_paths)+1))
        filters.append(f'{inputs}amix=inputs={len(audio_paths)}:duration=longest:normalize=1:dropout_transition=0,apad[aout]')
        command+=['-filter_complex',';'.join(filters),'-map','0:v:0','-map','[aout]','-c:v','copy','-c:a','aac','-b:a','192k','-t',f'{duration:.6f}','-movflags','+faststart',str(output_path)]
        message=f'Сводим {len(audio_paths)} аудиодорожки с учётом времени начала.'
    if progress_callback:progress_callback({'status':'log','phase':'assembling','message':message})
    return _run_ffmpeg(command,output_path)

def _concat_video_segments(video_paths,output_path,progress_callback):
    if len(video_paths)==1:return video_paths[0]
    if not video_paths:raise DownloaderError('Видеофрагменты не найдены.')
    if not ffmpeg_available():raise DownloaderError('Для склейки видео нужен FFmpeg в PATH.')
    streams=[next((item for item in _probe_media(file)['streams'] if item['codec_type']=='video'),None) for file in video_paths]
    if any(item is None for item in streams):raise DownloaderError('Один из видеофрагментов не содержит видео.')
    keys=['codec_name','width','height','pix_fmt','time_base','avg_frame_rate']
    compatible=all(all(item.get(key)==streams[0].get(key) for key in keys) for item in streams[1:])
    listing=output_path.with_suffix('.concat.txt')
    listing.write_text('\n'.join("file '"+file.resolve().as_posix().replace("'","'\\''")+"'" for file in video_paths),encoding='utf-8')
    command=[shutil.which('ffmpeg'),'-n','-hide_banner','-loglevel','error','-f','concat','-safe','0','-i',str(listing)]
    if compatible:command+=['-c','copy']
    else:
        width=streams[0]['width']//2*2;height=streams[0]['height']//2*2
        command+=['-vf',f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1','-c:v','libx264','-preset','veryfast','-crf','20','-c:a','aac']
    command+=['-movflags','+faststart',str(output_path)]
    if progress_callback:progress_callback({'status':'log','phase':'assembling','message':f'Склеиваем {len(video_paths)} видеофрагмента.'})
    try:return _run_ffmpeg(command,output_path)
    finally:listing.unlink(missing_ok=True)


def _download_mts_sources(
    title: str,
    sources: list[MediaSource],
    headers: dict[str, str],
    directory: Path,
    progress_callback: ProgressCallback | None,
) -> list[Path]:
    video_sources = sorted([source for source in sources if source.kind == "video"], key=_source_sort_key)
    audio_sources = sorted([source for source in sources if source.kind == "audio"], key=_source_sort_key)

    if video_sources and audio_sources:
        selected_video_sources = video_sources
        selected_audio_sources = audio_sources
        final_path = directory / f"{unique_stem(directory, title)}.mp4"

        with tempfile.TemporaryDirectory(prefix="mts_link_", dir=directory) as temp_dir_name:
            temp_dir = Path(temp_dir_name)
            video_paths = []
            for index, video_source in enumerate(selected_video_sources, start=1):
                if progress_callback:
                    progress_callback(
                        {
                            "status": "log",
                            "message": f"Скачиваю видеофрагмент {index} из {len(selected_video_sources)}...",
                        }
                    )
                video_paths.append(
                    _download_with_ytdlp(video_source.url, temp_dir, f"video_{index}", headers, progress_callback)
                )
            video_path = _concat_video_segments(video_paths, temp_dir / "video_joined.mp4", progress_callback)

            audio_paths = []
            for index, audio_source in enumerate(selected_audio_sources, start=1):
                if progress_callback:
                    progress_callback(
                        {
                            "status": "log",
                            "message": f"Скачиваю аудиодорожку {index} из {len(selected_audio_sources)}...",
                        }
                    )
                audio_paths.append(
                    _download_with_ytdlp(audio_source.url, temp_dir, f"audio_{index}", headers, progress_callback)
                )

            return [
                _merge_video_and_audio(
                    video_path,
                    audio_paths,
                    final_path,
                    selected_video_sources[0].start_time,
                    [source.start_time for source in selected_audio_sources],
                    progress_callback,
                )
            ]

    if video_sources:
        if progress_callback:
            progress_callback({"status": "log", "message": "Аудиодорожка не найдена, скачиваю только видео."})
        with tempfile.TemporaryDirectory(prefix='mts_video_',dir=directory) as temp:
            paths=[_download_with_ytdlp(source.url,Path(temp),f'video_{index}',headers,progress_callback) for index,source in enumerate(video_sources)]
            merged=_concat_video_segments(paths,Path(temp)/'joined.mp4',progress_callback)
            result=directory/f'{unique_stem(directory,title)}{merged.suffix}';shutil.move(merged,result)
            return [result]

    if audio_sources:
        if progress_callback:
            progress_callback({"status": "log", "message": "Видеодорожка не найдена. Сохраняем аудиодорожки отдельно."})
        return [_download_with_ytdlp(source.url,directory,f"{title}_{index+1}",headers,progress_callback) for index,source in enumerate(audio_sources)]

    paths = []
    for index, source in enumerate(sources, start=1):
        file_title = title if len(sources) == 1 else f"{title}_{index}_{source.label}"
        paths.append(_download_with_ytdlp(source.url, directory, file_title, headers, progress_callback))
    return paths


def download_record(url: str, output_dir: str | Path, progress_callback: ProgressCallback | None = None) -> DownloadResult:
    url = url.strip()
    validate_record_url(url)
    directory = validate_output_dir(output_dir)

    if progress_callback:
        progress_callback({"status": "log", "message": "Получаю информацию о записи..."})

    try:
        mts_info = _extract_mts_link_info(url)
        if mts_info:
            title, sources, headers = mts_info
            if progress_callback:
                progress_callback({"status": "log", "message": f"Найдено медиа-потоков: {len(sources)}."})
            if progress_callback:progress_callback({"status":"log","phase":"downloading","title":title,"sources_count":len(sources),"video_tracks":sum(source.kind=="video" for source in sources),"audio_tracks":sum(source.kind=="audio" for source in sources),"message":"Дорожки записи найдены."})
            paths = _download_mts_sources(title, sources, headers, directory, progress_callback)
            return DownloadResult(file_paths=paths, title=title)

        title = fallback_title()
        path = _download_with_ytdlp(url, directory, title, None, progress_callback)
        return DownloadResult(file_paths=[path], title=title)
    except DownloaderError:
        raise
    except YtDlpDownloadError as exc:
        message = str(exc)
        if _is_probably_auth_error(message):
            raise DownloaderError(
                "Запись недоступна без авторизации. Откройте ссылку в браузере и проверьте доступ; "
                "приложение не обходит авторизацию и не использует cookies автоматически."
            ) from exc
        if "unsupported url" in message.lower():
            raise DownloaderError("Не удалось распознать ссылку как запись MTS Link и yt-dlp тоже не поддержал этот URL.") from exc
        if "unable to download webpage" in message.lower() or "urlopen error" in message.lower():
            raise DownloaderError("Не удалось открыть страницу записи. Проверьте интернет-соединение и ссылку.") from exc
        raise DownloaderError(f"Скачивание не удалось: {message}") from exc
    except FileNotFoundError as exc:
        raise DownloaderError("ffmpeg не найден. Установите ffmpeg и добавьте его в PATH.") from exc
    except Exception as exc:
        raise DownloaderError(f"Скачивание не удалось: {exc}") from exc
