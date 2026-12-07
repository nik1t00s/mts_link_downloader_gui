"""Desktop service. Each metadata/download operation runs in an owned child."""
from __future__ import annotations
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import threading
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.downloader import download_record,validate_record_url,ffmpeg_available,redact_text,redact_url,_parse_mts_record_url
import yt_dlp.version

class Cancelled(Exception):pass

def kill_owned(process):
    if process.poll() is not None:return
    if os.name=='nt':subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=8)
    else:process.kill()
    try:process.wait(timeout=8)
    except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)

def commit_file(source,output):
    source=Path(source);output=Path(output)
    for index in range(10000):
        name=source.name if not index else f'{source.stem} ({index+1}){source.suffix}';final=output/name
        try:descriptor=os.open(final,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        except FileExistsError:continue
        os.close(descriptor)
        try:os.replace(source,final)
        except BaseException:final.unlink(missing_ok=True);raise
        return final
    raise ValueError('Не удалось подобрать свободное имя результата.')

class Operation:
    def __init__(self):self.cancelled=threading.Event();self.lock=threading.Lock();self.process=None
    def cancel(self):
        self.cancelled.set()
        with self.lock:
            if self.process:kill_owned(self.process)
    def run(self,params,stage,callback):
        if self.cancelled.is_set():raise Cancelled()
        specification=stage/'task.json';specification.write_text(json.dumps(params,ensure_ascii=False),encoding='utf-8')
        args=[sys.executable,*([] if getattr(sys,'frozen',False) else ['-u',str(Path(__file__).resolve())]),'--task-file',str(specification)]
        with self.lock:
            if self.cancelled.is_set():raise Cancelled()
            self.process=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf-8',errors='replace',creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        stderr=[]
        def drain():
            for line in self.process.stderr:stderr.append(line[-1000:]);stderr[:]=stderr[-10:]
        reader=threading.Thread(target=drain,daemon=True);reader.start();result=None;failure=''
        try:
            for line in self.process.stdout:
                try:event=json.loads(line)
                except ValueError:continue
                if event.get('result') is not None:result=event['result']
                elif event.get('error'):failure=event['error']
                else:callback(event)
            code=self.process.wait(timeout=5);reader.join(1)
            if self.cancelled.is_set():raise Cancelled()
            if code or failure or result is None:raise ValueError(failure or 'Загрузчик не завершил задачу. '+''.join(stderr)[-1200:])
            return result
        finally:
            with self.lock:
                if self.process.poll() is None:kill_owned(self.process)
                self.process.stdout.close();self.process.stderr.close()

class Service:
    def __init__(self,profile,output,send):
        self.profile=Path(profile).resolve();self.profile.mkdir(parents=True,exist_ok=True);self.send=send;self.lock=threading.RLock();self.revision=0;self.jobs=[];self.thread=None;self.operation=None;self.stopping=False;self.queue_status='idle';self.warning='';self.preferences={'output':str(Path(output).resolve()),'theme':'light'};self.preferences_file=self.profile/'preferences.json'
        if self.preferences_file.exists():
            try:self.preferences.update(self.validate_preferences(json.loads(self.preferences_file.read_text(encoding='utf-8'))))
            except (ValueError,OSError):self.warning='Не удалось прочитать настройки. Используются значения по умолчанию.'
    def validate_preferences(self,value):
        if not isinstance(value,dict) or set(value)-{'theme','output'}:raise ValueError('Неизвестная настройка.')
        if 'theme' in value and value['theme'] not in ['light','dark']:raise ValueError('Неизвестная тема.')
        if 'output' in value and (not isinstance(value['output'],str) or not Path(value['output']).is_absolute()):raise ValueError('Нужен полный путь папки.')
        return value
    def configure(self,patch):
        with self.lock:
            next_settings={**self.preferences,**self.validate_preferences(patch)};temp=self.preferences_file.with_suffix('.tmp');temp.write_text(json.dumps(next_settings,ensure_ascii=False),encoding='utf-8');os.replace(temp,self.preferences_file);self.preferences=next_settings
        return self.bootstrap()
    def snapshot(self):
        with self.lock:return json.loads(json.dumps({'revision':self.revision,'jobs':self.jobs,'queue_status':self.queue_status,'warning':self.warning},ensure_ascii=False))
    def emit(self):
        with self.lock:self.revision+=1;snapshot=self.snapshot()
        self.send({'event':'snapshot','payload':snapshot})
    def bootstrap(self):return {'preferences':dict(self.preferences),'snapshot':self.snapshot(),'health':{'ffmpeg':ffmpeg_available(),'ffprobe':bool(shutil.which('ffprobe')),'yt_dlp':yt_dlp.version.__version__,'bundled':bool(getattr(sys,'frozen',False))}}
    def add(self,params):
        urls=params.get('urls')
        if not isinstance(urls,list) or not 1<=len(urls)<=20:raise ValueError('Добавьте от 1 до 20 ссылок за один раз.')
        for url in urls:validate_record_url(url)
        with self.lock:
            if len(self.jobs)+len(urls)>50:raise ValueError('В очереди не больше 50 записей. Уберите завершённые задачи.')
            for url in urls:
                parsed=_parse_mts_record_url(url.strip()) or {}
                self.jobs.append({'id':str(uuid.uuid4()),'url':url.strip(),'display_url':redact_url(url.strip()),'title':f"Запись {parsed.get('session_id','MTS Link')}",'save_dir':self.preferences['output'],'status':'queued','phase':'queued','progress':0,'details':'','error':'','outputs':[],'size':0,'logs':[],'video_tracks':None,'audio_tracks':None,'sources_count':None})
        self.emit();return self.snapshot()
    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():raise ValueError('Очередь уже выполняется.')
            if not any(job['status']=='queued' for job in self.jobs):raise ValueError('В очереди нет ожидающих записей.')
            self.stopping=False;self.queue_status='running';self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
        self.emit();return self.snapshot()
    def run(self):
        try:
            while True:
                with self.lock:
                    if self.stopping:break
                    job=next((item for item in self.jobs if item['status']=='queued'),None)
                    if not job:break
                    job.update(status='running',phase='information');self.operation=Operation();operation=self.operation
                self.emit();last_emit=[0.0]
                def callback(event):
                    with self.lock:
                        if event.get('phase'):job['phase']=event['phase']
                        if event.get('status')=='downloading':job['phase']='downloading'
                        if 'percent' in event:job['progress']=min(99,round(float(event['percent']),1))
                        if event.get('title'):job['title']=event['title']
                        for key in ['sources_count','video_tracks','audio_tracks']:
                            if key in event:job[key]=event[key]
                        if event.get('message'):
                            message=redact_text(str(event['message']),job['url']);job['details']=message;job['logs']=(job['logs']+[message])[-150:]
                        if event.get('speed'):job['details']=f"{int(event['speed']/1024)} КБ/с"+(f" · осталось {int(event['eta'])} с" if event.get('eta') is not None else '')
                    now=time.monotonic()
                    if event.get('message') or now-last_emit[0]>=.15:last_emit[0]=now;self.emit()
                committed=[]
                try:
                    output=Path(job['save_dir']);output.mkdir(parents=True,exist_ok=True)
                    with tempfile.TemporaryDirectory(prefix='.mtslink-',dir=output) as directory:
                        stage=Path(directory);result=operation.run({'url':job['url'],'save_dir':str(stage)},stage,callback)
                        paths=[Path(value).resolve() for value in result['file_paths']]
                        if not paths or any(file.parent!=stage.resolve() or not file.is_file() for file in paths):raise ValueError('Результат не принадлежит текущей задаче.')
                        with self.lock:
                            if operation.cancelled.is_set():raise Cancelled()
                            try:
                                for file in paths:committed.append(commit_file(file,output))
                            except BaseException:
                                for file in committed:file.unlink(missing_ok=True)
                                raise
                            job.update(status='success',phase='done',progress=100,outputs=[str(file) for file in committed],title=result['title'],size=sum(file.stat().st_size for file in committed),details='Запись сохранена')
                except Cancelled:
                    with self.lock:job.update(status='cancelled',phase='cancelled',details='Загрузка остановлена')
                except Exception as error:
                    with self.lock:job.update(status='error',phase='error',error=redact_text(str(error),job['url']));job['logs']=(job['logs']+[job['error']])[-150:]
                finally:
                    with self.lock:self.operation=None
                    self.emit()
        finally:
            with self.lock:self.queue_status='stopped' if self.stopping else 'completed'
            self.emit()
    def cancel(self):
        with self.lock:
            if self.queue_status not in ['running','stopping'] or not self.thread or not self.thread.is_alive():return self.snapshot()
            self.stopping=True;self.queue_status='stopping';operation=self.operation
        if operation:operation.cancel()
        self.emit();return self.snapshot()
    def modify(self,method,job_id):
        with self.lock:
            job=next((item for item in self.jobs if item['id']==job_id),None)
            if not job:raise ValueError('Задача не найдена.')
            if job['status']=='running':raise ValueError('Сначала остановите загрузку.')
            if method=='remove':self.jobs.remove(job)
            elif job['status'] in ['error','cancelled']:job.update(status='queued',phase='queued',progress=0,error='',details='',logs=[])
            else:raise ValueError('Повтор доступен после ошибки или отмены.')
        self.emit();return self.snapshot()
    def shutdown(self):
        with self.lock:self.stopping=True;operation=self.operation
        if operation:operation.cancel()
        if self.thread and self.thread.is_alive():self.thread.join(10)
        return True
    def handle(self,method,params):
        if method=='bootstrap':return self.bootstrap()
        if method=='snapshot':return self.snapshot()
        if method=='configure':return self.configure(params)
        if method=='add':return self.add(params)
        if method=='start':return self.start()
        if method=='cancel':return self.cancel()
        if method in ['retry','remove']:return self.modify(method,params.get('id'))
        if method=='clear':
            with self.lock:self.jobs=[job for job in self.jobs if job['status'] not in ['success','error','cancelled']]
            self.emit();return self.snapshot()
        if method=='shutdown':return self.shutdown()
        raise ValueError('Неизвестная команда.')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--profile-dir');parser.add_argument('--output-dir');parser.add_argument('--task-file');args=parser.parse_args();sys.stdin.reconfigure(encoding='utf-8');sys.stdout.reconfigure(encoding='utf-8');lock=threading.Lock()
    def send(value):
        with lock:
            try:print(json.dumps(value,ensure_ascii=False,allow_nan=False),flush=True)
            except (BrokenPipeError,OSError):pass
    if args.task_file:
        task=json.loads(Path(args.task_file).read_text(encoding='utf-8'))
        try:
            result=download_record(task['url'],task['save_dir'],send);send({'result':{'file_paths':[str(file) for file in result.file_paths],'title':result.title}})
        except Exception as error:send({'error':redact_text(str(error),task['url'])});sys.exit(1)
        return
    if not args.profile_dir or not args.output_dir:parser.error('Нужен профиль и папка результатов.')
    service=Service(args.profile_dir,args.output_dir,send)
    try:
        for line in sys.stdin:
            request=None
            try:
                request=json.loads(line);result=service.handle(request['method'],request.get('params') or {});send({'id':request['id'],'result':result})
                if request['method']=='shutdown':break
            except Exception as error:send({'id':request.get('id') if isinstance(request,dict) else None,'error':str(error)})
    finally:service.shutdown()
if __name__=='__main__':main()
