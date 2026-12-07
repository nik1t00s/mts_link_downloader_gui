import array
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from unittest.mock import patch
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from worker import Service
from app.downloader import download_record,validate_record_url,DownloaderError,sanitize_filename,unique_stem,_extract_media_sources,_merge_video_and_audio,_concat_video_segments,redact_text,redact_url
from record_fixture import create_media,start_server

@pytest.fixture(autouse=True)
def local_proxy(monkeypatch):monkeypatch.setenv('NO_PROXY','127.0.0.1,localhost')
@pytest.fixture(scope='module')
def media(tmp_path_factory):
    if not shutil.which('ffmpeg'):pytest.skip('FFmpeg needed')
    root=create_media(tmp_path_factory.mktemp('mts-media'));server=start_server(root)
    yield root,f'http://127.0.0.1:{server.server_port}'
    server.shutdown();server.server_close()
@pytest.fixture
def api(media,monkeypatch):monkeypatch.setenv('MTS_LINK_TEST_API',media[1]);return media
def url(record=101):return f'https://events.webinar.ru/record-new/{record}/test-token-secret'
def probe(path):return json.loads(subprocess.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],check=True,capture_output=True,text=True).stdout)

@pytest.mark.parametrize('record',[101,102,103,104,105,107])
def test_real_record_paths(api,tmp_path,record):
    events=[];result=download_record(url(record),tmp_path,events.append)
    assert result.file_paths and all(file.is_file() and file.stat().st_size for file in result.file_paths)
    if record in [101,102,103]:assert abs(float(probe(result.file_path)['format']['duration'])-4)<.1
    if record==102:assert all(item['codec_type']=='video' for item in probe(result.file_path)['streams'])
    if record in [101,103]:assert {item['codec_type'] for item in probe(result.file_path)['streams']}=={'video','audio'}
    if record==104:assert len(result.file_paths)==2

def tone(path,start,frequency):
    result=subprocess.run(['ffmpeg','-v','error','-ss',str(start),'-i',str(path),'-t','0.3','-ac','1','-ar','8000','-f','f32le','pipe:1'],check=True,capture_output=True)
    values=array.array('f');values.frombytes(result.stdout);return 2*abs(sum(value*complex(math.cos(2*math.pi*frequency*i/8000),-math.sin(2*math.pi*frequency*i/8000)) for i,value in enumerate(values)))/len(values)
def test_mixed_audio_respects_start_time_and_preserves_full_video(api,tmp_path):
    result=download_record(url(),tmp_path)
    assert tone(result.file_path,.2,440)>.02
    assert tone(result.file_path,.2,880)<.003
    assert tone(result.file_path,1.3,880)>.02

@pytest.mark.parametrize('record',[401,403,404])
def test_access_errors_are_reported(api,tmp_path,record):
    with pytest.raises(DownloaderError):download_record(url(record),tmp_path)

@pytest.mark.parametrize('value',['https://user:pass@webinar.ru/record/1','https://webinar.ru:99999/record/1','https://webinar.ru/\nrecord/1',None])
def test_additional_bad_urls(value):
    with pytest.raises(DownloaderError):validate_record_url(value)

def test_literal_filename_and_reserved_names(tmp_path):
    (tmp_path/'[meeting].mp4').write_bytes(b'keep')
    assert unique_stem(tmp_path,'[meeting]')=='[meeting]_1'
    assert sanitize_filename('CON')=='_CON' and len(sanitize_filename('я'*300))<=160

def test_nonfinite_timestamp_not_used():
    sources=_extract_media_sources({'url':'https://cdn.example/clip.mp4','time':float('nan')})
    assert sources[0].start_time is None

def test_token_is_hidden():
    assert 'test-token-secret' not in redact_url(url())
    assert 'test-token-secret' not in redact_text('Error '+url()+' test-token-secret',url())

def test_concat_handles_apostrophes_and_spaces(media,tmp_path):
    files=[]
    for index in range(2):
        file=tmp_path/f"фрагмент '{index}.mp4";shutil.copyfile(media[0]/f'v{index+1}.mp4',file);files.append(file)
    result=_concat_video_segments(files,tmp_path/'joined.mp4',None);assert float(probe(result)['format']['duration'])>3.9

def test_batch_validation_is_atomic(tmp_path):
    service=Service(tmp_path/'profile',tmp_path/'out',lambda *args:None)
    with pytest.raises(DownloaderError):service.add({'urls':[url(),'https://evil.test/record/1']})
    assert service.jobs==[]

def test_real_queue_continues_after_error_and_preserves_existing_file(api,tmp_path):
    output=tmp_path/'output';output.mkdir();foreign=output/'foreign.mp4';foreign.write_bytes(b'original')
    service=Service(tmp_path/'profile',output,lambda *args:None);service.add({'urls':[url(401),url(103),url(103)]});service.start();service.thread.join(45)
    assert [job['status'] for job in service.jobs]==['error','success','success']
    assert service.jobs[1]['outputs']!=service.jobs[2]['outputs'] and foreign.read_bytes()==b'original'
    assert not list(output.glob('.mtslink-*'))

def test_cancel_owned_download_cleans_stage(api,tmp_path):
    output=tmp_path/'output';service=Service(tmp_path/'profile',output,lambda *args:None);service.add({'urls':[url(999)]});service.start();deadline=time.time()+10
    while time.time()<deadline and (not service.operation or not service.operation.process):time.sleep(.02)
    assert service.operation and service.operation.process;process=service.operation.process;service.cancel();service.thread.join(10)
    assert not service.thread.is_alive() and process.poll() is not None and service.jobs[0]['status']=='cancelled'
    assert not list(output.iterdir())

def test_cancel_completed_queue_is_noop(tmp_path):
    service=Service(tmp_path/'profile',tmp_path/'out',lambda *args:None);assert service.cancel()['queue_status']=='idle'
    service.queue_status='completed';service.thread=threading.current_thread();assert service.cancel()['queue_status']=='completed'

def test_remote_test_override_not_allowed(monkeypatch):
    from app.downloader import _api_json
    monkeypatch.setenv('MTS_LINK_TEST_API','http://external.example/api')
    with pytest.raises(DownloaderError):_api_json('/eventsessions/1/record',url())


def test_encoded_record_file_token_and_query_override():
    from app.downloader import _parse_mts_record_url
    parsed=_parse_mts_record_url('https://events.webinar.ru/record-new/123/record-file/456/abc%2Fdef%3D')
    assert parsed=={'session_id':'123','record_file_id':'456','access_token':'abc/def='}
    assert _parse_mts_record_url('https://events.webinar.ru/record-new/123/pathToken?recordAccessToken=query%2Btoken')['access_token']=='query+token'

def test_percent_name_download(media,tmp_path):
    from app.downloader import _download_with_ytdlp
    result=_download_with_ytdlp(media[1]+'/ready.mp4',tmp_path,'50% [meeting]',None,None)
    assert result.name=='50% [meeting].mp4' and result.stat().st_size>0

def test_concat_normalizes_changed_resolution(media,tmp_path):
    second=tmp_path/'small.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=red:size=160x90:rate=24','-t','2','-c:v','libx264','-preset','ultrafast',str(second)],capture_output=True,check=True)
    result=_concat_video_segments([media[0]/'v1.mp4',second],tmp_path/'joined.mp4',None)
    report=probe(result);video=next(item for item in report['streams'] if item['codec_type']=='video')
    assert (video['width'],video['height'])==(320,180) and float(report['format']['duration'])>3.9
