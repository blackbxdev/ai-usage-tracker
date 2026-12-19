import json
import os
import socket
import sys
from pathlib import Path

command, flag, *args = sys.argv[1:]
assert flag == '--user'
home = Path.home()
unit = home / 'config/systemd/user/ai-usage-tracker.service'
fields = dict(line.split('=', 1) for line in unit.read_text().splitlines() if '=' in line)
with (home / 'commands').open('a') as log:
    print(command, *args, file=log)

if command == '/usr/bin/systemd-run' or args[0] in ('stop', 'start'):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(15)
        client.connect('\0' + os.environ['MANAGER_SOCKET'])
        client.send(json.dumps([command, *args]).encode())
        raise SystemExit(0 if client.recv(16) == b'ok' else 1)
elif args[0] == 'show':
    if '--value' in args:
        drops = sorted(unit.with_suffix('.service.d').glob('*.conf'))
        fields.update(FragmentPath=str(unit), DropInPaths=' '.join(map(str, drops)),
                      ActiveState=os.getenv('FAKE_STATE', 'inactive'), MainPID=str(os.getppid()))
        print(fields[args[2]])
    else:
        print('ActiveState=active')
        print('StatusText=' + (home / 'ready').read_text())
elif args != ['daemon-reload']:
    raise SystemExit(1)
