"""Publish the public training course without rebuilding or restarting the app."""
import hashlib,json,os,shutil,subprocess,time,urllib.request,zipfile
from pathlib import Path
ROOT=Path('/opt/qazaqmetal');SHARED=ROOT/'shared';CURRENT=ROOT/'current'
ARCHIVE='https://github.com/milaniumkz/krug-club-prototype/releases/download/qmetplus-training-2026-11-30/QMETplus_Training_All.zip'
EXPECTED='6116c0628a93f09ff3eb456b390eedf75a376220f13ef562c3a582aa5103d0c1'
BASE='https://github.com/milaniumkz/krug-club-prototype/releases/download/qmetplus-training-2026-11-30/'
NGINX='''server {
 listen 80;
 server_name _;
 root /usr/share/nginx/html/current;
 index index.html;
 autoindex off;
 sendfile on;
 add_header X-Content-Type-Options nosniff always;
 location / { try_files $uri $uri/ =404; }
 location = /index.html { add_header Cache-Control "no-cache"; }
 location ~ \\.(mp4|zip|pdf|docx)$ { add_header Cache-Control "no-cache"; }
}
'''
SERVICE='''  training:
    image: nginx:1.28-alpine
    restart: unless-stopped
    volumes:
      - /opt/qazaqmetal/shared/training:/usr/share/nginx/html:ro
      - /opt/qazaqmetal/shared/training-nginx.conf:/etc/nginx/conf.d/default.conf:ro
'''
ROUTE=''' redir /training /training/ 308
 handle_path /training/* {
  reverse_proxy training:80
 }
'''
def run(args):return subprocess.run(args,cwd=CURRENT,check=True)
assert CURRENT.is_dir() and (SHARED/'Caddyfile').is_file()
assert shutil.disk_usage(SHARED).free>1024**3,'Need at least 1 GiB free for safe staging'
training=SHARED/'training';releases=training/'releases';releases.mkdir(parents=True,exist_ok=True);training.chmod(0o755);releases.chmod(0o755)
archive=training/'course.zip'
if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest()!=EXPECTED:
 temp=training/'course.zip.download'
 with urllib.request.urlopen(ARCHIVE,timeout=180) as response,temp.open('wb') as output:shutil.copyfileobj(response,output,1024*1024)
 assert hashlib.sha256(temp.read_bytes()).hexdigest()==EXPECTED,'Archive checksum mismatch'
 temp.replace(archive)
release=releases/('20261217-'+EXPECTED[:12]);release.mkdir(exist_ok=True)
with zipfile.ZipFile(archive) as z:
 for item in z.infolist():
  assert Path(item.filename).name==item.filename and not item.is_dir(),'Unexpected archive path'
  dest=release/item.filename
  with z.open(item) as src,dest.open('wb') as out:shutil.copyfileobj(src,out)
manifest=json.loads((release/'manifest.json').read_text());assert manifest['count']==45
assert len(list(release.glob('*.mp4')))==45
for lesson in manifest['lessons']:
 file=release/(lesson['id']+'.mp4');assert hashlib.sha256(file.read_bytes()).hexdigest()==lesson['sha256'],file.name
html=(release/'QMETplus_Video_Catalog.html').read_text().replace(BASE,'/training/').replace('if(v.src!==x.url)','if(v.src!==new URL(x.url,location.href).href)')
html=html.replace('v.play()"','v.play().catch(()=>{})"')
assert BASE not in html and html.count('class="card"')==45
(release/'index.html').write_text(html)
(release/'QMETplus_Video_Catalog.html').write_text(html)
ziplink=release/'QMETplus_Training_All.zip'
if not ziplink.exists():os.link(archive,ziplink)
for path in release.iterdir():path.chmod(0o644)
release.chmod(0o755)
config=SHARED/'Caddyfile';override=SHARED/'compose.production.override.yaml';nginx=SHARED/'training-nginx.conf'
before_config=config.read_text();before_override=override.read_text();before_nginx=nginx.read_text() if nginx.exists() else None
assert before_config.count(' reverse_proxy api:8000 {')==1,'Unexpected existing Caddy routing; preserve it'
assert before_override.startswith('services:\n')
next_config=before_config if 'handle_path /training/*' in before_config else before_config.replace(' reverse_proxy api:8000 {',ROUTE+' reverse_proxy api:8000 {',1)
next_override=before_override if '\n  training:\n' in before_override else before_override+SERVICE
backup=SHARED/'training-deploy-backups'/time.strftime('%Y%m%d-%H%M%S');backup.mkdir(parents=True,exist_ok=True)
(backup/'Caddyfile').write_text(before_config);(backup/'compose.production.override.yaml').write_text(before_override)
link=training/'current';previous=os.readlink(link) if link.is_symlink() else None
assert not link.exists() or link.is_symlink(),'Existing training path preserved'
try:
 tmp=training/'next';tmp.unlink(missing_ok=True);tmp.symlink_to(Path('releases')/release.name,target_is_directory=True);tmp.replace(link)
 nginx.write_text(NGINX);nginx.chmod(0o644);override.write_text(next_override)
 run(['docker','compose','config','--quiet'])
 run(['docker','compose','up','-d','--no-deps','training'])
 run(['docker','compose','exec','-T','training','nginx','-t'])
 config.write_text(next_config)
 run(['docker','compose','exec','-T','edge','caddy','validate','--config','/etc/caddy/Caddyfile','--adapter','caddyfile'])
 run(['docker','compose','exec','-T','edge','caddy','reload','--config','/etc/caddy/Caddyfile','--adapter','caddyfile'])
except Exception:
 config.write_text(before_config)
 if '\n  training:\n' not in before_override:subprocess.run(['docker','compose','stop','training'],cwd=CURRENT,check=False)
 override.write_text(before_override)
 if before_nginx is not None:nginx.write_text(before_nginx)
 link.unlink(missing_ok=True)
 if previous:link.symlink_to(previous,target_is_directory=True)
 subprocess.run(['docker','compose','exec','-T','edge','caddy','reload','--config','/etc/caddy/Caddyfile','--adapter','caddyfile'],cwd=CURRENT,check=False)
 raise
url='https://qazaqmetal.109.235.119.144.sslip.io/training/'
with urllib.request.urlopen(url,timeout=30) as response:assert 'QMET+' in response.read().decode()
for host in ['qazaqmetal','qazaqmetalpartners','qazaqmetaladmin']:
 with urllib.request.urlopen('https://'+host+'.109.235.119.144.sslip.io/api/health',timeout=20) as response:assert json.load(response)=={'status':'ok'}
print(json.dumps({'url':url,'lessons':45,'video_sha256':'all verified','app_portals':'healthy','app_rebuilt':False,'archive_sha256':EXPECTED}),flush=True)
