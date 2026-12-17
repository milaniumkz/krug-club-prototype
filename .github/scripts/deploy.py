"""GitHub runner deploy: verify the user-confirmed SSH key BEFORE password auth."""
import base64,hashlib,json,os,secrets,socket,time,urllib.request
from pathlib import Path
import paramiko
import subprocess, zipfile
HOST='109.235.119.144';DOMAIN='qazaqmetal.109.235.119.144.sslip.io'
EXPECTED='SHA256:Bt3HkaktjLmWe4tB1pOK9b8gOnHuxp+tvp1hhEDtxp8'
password=os.environ.pop('DEPLOY_SSH_PASSWORD','')
key_path=os.environ.get('DEPLOY_KEY_FILE','')
if not password and not key_path:raise SystemExit('Configure a deployment SSH key or password')
subprocess.run(['bash', '.github/scripts/build_release.sh'], check=True)
web = Path('platform/client/build/web')
project = Path('project.zip')
tracked = subprocess.check_output(['git', 'ls-files', '-z', 'platform/server', 'platform/deploy',
    'platform/legal', 'platform/compose.yaml', 'platform/compose.push.yaml', 'platform/.dockerignore',
    'platform/scripts/backup.sh', 'platform/scripts/restore.sh']).decode().strip('\0').split('\0')
with zipfile.ZipFile(project, 'w', zipfile.ZIP_DEFLATED) as archive:
    for name in tracked:
        archive.write(name, 'qazaqmetal/' + name)
    for path in web.rglob('*'):
        if path.is_file():
            archive.write(path, 'qazaqmetal/platform/web/' + path.relative_to(web).as_posix())
sha = hashlib.sha256(project.read_bytes()).hexdigest()
transport=paramiko.Transport(socket.create_connection((HOST,22),timeout=20))
transport.get_security_options().key_types=('ssh-ed25519',)
transport.start_client(timeout=20)
transport.set_keepalive(30)
fingerprint='SHA256:'+base64.b64encode(hashlib.sha256(transport.get_remote_server_key().asbytes()).digest()).decode().rstrip('=')
if not secrets.compare_digest(fingerprint,EXPECTED):
    transport.close();raise SystemExit('SSH host key changed; password was NOT sent')
print('SSH key matches the fingerprint confirmed by the server owner.',flush=True)
if key_path:
    transport.auth_publickey('root',paramiko.Ed25519Key.from_private_key_file(key_path))
else:
    transport.auth_password('root',password)
password=None
sftp=paramiko.SFTPClient.from_transport(transport)
sftp.get_channel().settimeout(45)
def command(value,stdin=None,timeout=2400):
    channel=transport.open_session(timeout=30);channel.settimeout(timeout);channel.exec_command(value)
    if stdin is not None:channel.sendall(stdin)
    channel.shutdown_write()
    out=[]
    while True:
        if channel.recv_ready():
            data=channel.recv(65536).decode(errors='replace');out.append(data);print(data,end='',flush=True)
        if channel.recv_stderr_ready():print(channel.recv_stderr(65536).decode(errors='replace'),end='',flush=True)
        if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():break
        time.sleep(.1)
    status=channel.recv_exit_status();channel.close()
    if status:raise RuntimeError(f'Remote command failed with exit code {status}')
    return ''.join(out)
try:
    command('install -d -m 700 /opt/qazaqmetal/incoming')
    sftp.put(str(project), '/opt/qazaqmetal/incoming/project.zip')
    command("echo '"+sha+"  /opt/qazaqmetal/incoming/project.zip' | sha256sum --check --status")
    sftp.put('.github/scripts/provision.py','/opt/qazaqmetal/incoming/provision.py')
    command('python3 /opt/qazaqmetal/incoming/provision.py ' + sha)
    # Wait for public ACME certificate; no TLS bypass.
    for attempt in range(60):
        try:
            with urllib.request.urlopen('https://'+DOMAIN+'/api/health',timeout=15) as response:
                health=json.load(response)
            if health=={'status':'ok'}:break
        except Exception as e:
            if attempt%6==0:print('Waiting for HTTPS certificate:',type(e).__name__,flush=True)
            time.sleep(5)
    else:raise RuntimeError('Public HTTPS did not become healthy')
    for portal in ('qazaqmetalpartners.109.235.119.144.sslip.io','qazaqmetaladmin.109.235.119.144.sslip.io'):
        for attempt in range(40):
            try:
                with urllib.request.urlopen('https://'+portal+'/api/health',timeout=15) as response:
                    assert json.load(response)=={'status':'ok'}
                break
            except Exception:
                time.sleep(3)
        else:raise RuntimeError('Role portal HTTPS not healthy: '+portal)
    with urllib.request.urlopen('https://'+portal+'/main.dart.js',timeout=60) as response:
        if hashlib.sha256(response.read()).digest() != hashlib.sha256((web/'main.dart.js').read_bytes()).digest():
            raise RuntimeError('The admin portal is not serving this web build')
    Path('deployment-output').mkdir(exist_ok=True)
    Path('deployment-output/verification.json').write_text(json.dumps(
        {'sha256':sha, 'https':'verified','health':health,'web':'verified'}, indent=2))
    print('DEPLOYMENT VERIFIED: https://'+DOMAIN,flush=True)
finally:
    sftp.close();transport.close()
