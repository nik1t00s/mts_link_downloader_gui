"""Synthetic MTS-style API and media on loopback; no real recordings."""
from functools import partial
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

def create_media(root):
    root.mkdir(parents=True,exist_ok=True)
    def encode(args):subprocess.run(['ffmpeg','-v','error',*args],cwd=root,capture_output=True,check=True,creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
    for name,color in [('v1','blue'),('v2','green')]:encode(['-f','lavfi','-i',f'color={color}:size=320x180:rate=24','-t','2','-c:v','libx264','-preset','ultrafast',str(root/f'{name}.mp4')])
    for name,freq,duration in [('a1',440,1),('a2',880,3)]:encode(['-f','lavfi','-i',f'sine=frequency={freq}:sample_rate=48000','-t',str(duration),'-c:a','aac',str(root/f'{name}.m4a')])
    encode(['-i',str(root/'v1.mp4'),'-i',str(root/'a1.m4a'),'-c','copy',str(root/'ready.mp4')])
    encode(['-i',str(root/'v1.mp4'),'-c','copy','-f','hls','-hls_time','1','-hls_list_size','0',str(root/'stream.m3u8')])
    (root/'slow.mp4').write_bytes((root/'v1.mp4').read_bytes()+b'\0'*3*1024*1024)
    return root

class Handler(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if '/record' in self.path and ('eventsessions/' in self.path or 'event-sessions/' in self.path):
            match=re.search(r'(?:eventsessions|event-sessions)/(\d+)',self.path);record=match[1] if match else '404'
            if record=='401':self.send_error(401);return
            if record=='404':self.send_error(404);return
            base=f'http://127.0.0.1:{self.server.server_port}'
            def source(file,kind,at=0):return {'url':base+'/'+file,'hlsUrl':base+'/'+file if file.endswith('.m3u8') else None,'stream':{kind:{}},'time':at}
            video=[source('v1.mp4','screensharing',0),source('v2.mp4','screensharing',2)]
            audio=[source('a1.m4a','conference',0),source('a2.m4a','conference',1)]
            # The existing API exposes audio via MP4/HLS; use MP4 extension with AAC contents.
            for item in audio:item['url']=item['url'].replace('.m4a','.mp4')
            datasets={'101':video+audio,'102':video,'103':video+[audio[0]],'104':audio,'105':[{'url':base+'/ready.mp4'}],'107':[{'hlsUrl':base+'/stream.m3u8'}],'999':[source('slow.mp4','screensharing')]}
            data={'name':'Встреча команды · тестовая запись','isViewAllowed':record!='403','sources':datasets.get(record,[])}
            content=json.dumps(data,ensure_ascii=False).encode();self.send_response(200);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(content)));self.end_headers();self.wfile.write(content);return
        if self.path.startswith('/a1.mp4'):self.path=self.path.replace('a1.mp4','a1.m4a')
        if self.path.startswith('/a2.mp4'):self.path=self.path.replace('a2.mp4','a2.m4a')
        if self.path.startswith('/slow.mp4'):
            file=Path(self.directory)/'slow.mp4';self.send_response(200);self.send_header('Content-Type','video/mp4');self.send_header('Content-Length',str(file.stat().st_size));self.end_headers()
            try:
                with file.open('rb') as stream:
                    while block:=stream.read(16384):self.wfile.write(block);self.wfile.flush();time.sleep(.03)
            except OSError:pass
            return
        try:super().do_GET()
        except OSError:pass
def start_server(root):
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,directory=str(root)));threading.Thread(target=server.serve_forever,daemon=True).start();return server
if __name__=='__main__':
    server=start_server(create_media(Path(sys.argv[1])));print(json.dumps({'port':server.server_port}),flush=True)
    try:
        for line in sys.stdin:
            if json.loads(line).get('stop'):break
    finally:server.shutdown();server.server_close()
