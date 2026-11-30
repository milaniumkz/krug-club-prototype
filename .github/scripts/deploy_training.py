"""GitHub runner only: existing owner-confirmed SSH identity, no app/data changes."""
import base64,hashlib,json,os,secrets,socket,time
from pathlib import Path
import paramiko
HOST='109.235.119.144';EXPECTED='SHA256:Bt3HkaktjLmWe4tB1pOK9b8gOnHuxp+tvp1hhEDtxp8'
password=os.environ.pop('DEPLOY_SSH_PASSWORD')
transport=paramiko.Transport(socket.create_connection((HOST,22),timeout=20));transport.get_security_options().key_types=('ssh-ed25519',);transport.start_client(timeout=20);transport.set_keepalive(30)
fingerprint='SHA256:'+base64.b64encode(hashlib.sha256(transport.get_remote_server_key().asbytes()).digest()).decode().rstrip('=')
if not secrets.compare_digest(fingerprint,EXPECTED):transport.close();raise SystemExit('SSH key changed; password not sent')
transport.auth_password('root',password);password=None;sftp=paramiko.SFTPClient.from_transport(transport)
try:
 sftp.put('.github/scripts/deploy_training_remote.py','/opt/qazaqmetal/incoming/deploy_training_remote.py')
 channel=transport.open_session(timeout=30);channel.settimeout(1200);channel.exec_command('python3 /opt/qazaqmetal/incoming/deploy_training_remote.py');channel.shutdown_write()
 while True:
  if channel.recv_ready():print(channel.recv(65536).decode(errors='replace'),end='',flush=True)
  if channel.recv_stderr_ready():print(channel.recv_stderr(65536).decode(errors='replace'),end='',flush=True)
  if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():break
  time.sleep(.1)
 code=channel.recv_exit_status();assert code==0,f'Training publication failed: {code}'
finally:sftp.close();transport.close()
