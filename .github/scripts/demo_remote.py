import base64,hashlib,os,secrets,socket
import paramiko
password=os.environ.pop('DEPLOY_SSH_PASSWORD','')
t=paramiko.Transport(socket.create_connection(('109.235.119.144',22),timeout=15));t.get_security_options().key_types=('ssh-ed25519',);t.start_client(timeout=15)
fp='SHA256:'+base64.b64encode(hashlib.sha256(t.get_remote_server_key().asbytes()).digest()).decode().rstrip('=')
if not secrets.compare_digest(fp,'SHA256:Bt3HkaktjLmWe4tB1pOK9b8gOnHuxp+tvp1hhEDtxp8'):raise SystemExit('Host identity mismatch')
t.auth_password('root',password);password=None
from pathlib import Path
ch = t.open_session()
ch.exec_command('cd /opt/qazaqmetal/current && docker compose exec -T api python -')
ch.sendall(Path('.github/scripts/demo_inventory.py').read_bytes())
ch.shutdown_write()
print(ch.makefile('r').read().decode())
if ch.recv_exit_status():
    raise SystemExit('Inventory failed')
t.close()
