"""Exercise generated artifacts without installing services or contacting a VPS."""
import ast
import hashlib
import json
import os
import runpy
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import yaml

SCRIPT = (Path(__file__).parents[1] / 'deploy-vps.sh').read_text(encoding='utf-8')
GIT_ROOT = Path(shutil.which('git') or '/usr/bin/git').parent.parent
BASH = str(GIT_ROOT/'bin/bash.exe') if os.name == 'nt' else 'bash'
OPENSSL = str(GIT_ROOT/'mingw64/bin/openssl.exe') if os.name == 'nt' else 'openssl'
CHILD_ENV = {**os.environ, 'PYTHONUTF8':'1',
             'PATH':str(Path(OPENSSL).parent) + os.pathsep + os.environ.get('PATH', '')}


def block(tag):
    return SCRIPT.split("<<'" + tag + "'\n", 1)[1].split('\n' + tag + '\n', 1)[0]


class DeployTests(unittest.TestCase):
    def test_syntax_and_regressions(self):
        subprocess.run([BASH,'-n',str(Path(__file__).parents[1] / 'deploy-vps.sh')],check=True)
        subprocess.run([BASH,'-n',str(Path(__file__).parents[1] / 'bootstrap.sh')],check=True)
        for tag in ['CHECK_IP','CHECK_NAME','CHECK_PORTS','GENERATE','RECORD_VERSION','SUB_SERVER','VERIFY']:
            ast.parse(block(tag))
        self.assertIn('WorkingDirectory=/var/lib/vps-hy', SCRIPT)
        self.assertIn('StateDirectory=vps-hy', SCRIPT)
        self.assertIn('bash "$work/xray-install.sh" install --without-geodata', SCRIPT)
        self.assertNotIn('install -u vps-xray', SCRIPT)

    def bash(self, fragment, body, directory):
        return subprocess.run([BASH, '-c', 'set -euo pipefail\n' + fragment + '\n' + body],
                              cwd=directory, capture_output=True, text=True, encoding='utf-8')

    def test_checked_assets_and_both_architectures(self):
        helpers = SCRIPT[SCRIPT.index('fetch_verified()'):SCRIPT.index('show_subscription()')]
        with tempfile.TemporaryDirectory() as td:
            digest = hashlib.sha256(b'asset').hexdigest()
            result = self.bash(helpers, '''
curl() { printf asset > "${!#}"; }
fetch_verified https://example.org/a good ''' + digest + '''
if fetch_verified https://example.org/b bad ''' + '0'*64 + '''; then exit 10; fi
work=.
fetch_verified() { [[ $3 =~ ^[0-9a-f]{64}$ ]]; echo "$1"; touch "$2"; }
uname() { echo x86_64; }
asset_platform
fetch_nodes
uname() { echo aarch64; }
asset_platform
fetch_nodes
''', td)
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in ('Xray-linux-64.zip', 'Xray-linux-arm64-v8a.zip',
                         'hysteria-linux-amd64', 'hysteria-linux-arm64'):
                self.assertIn(name, result.stdout)

    def test_caddy_install_extracts_just_the_binary_and_cleans_staging(self):
        helpers = SCRIPT[SCRIPT.index('install_caddy()'):SCRIPT.index('show_subscription()')]
        with tempfile.TemporaryDirectory() as td:
            result = self.bash(helpers.replace('/usr/local/bin/', 'bin/'), '''
mkdir src bin
printf '#!/bin/sh\\nexit 0\\n' > src/caddy
arch=amd64
caddy_sha=fixture
fetch_verified() { tar -czf "$2" -C src caddy; }
install_caddy
fetch_verified() { return 1; }
install_caddy
''', td)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr.strip(), '')
            self.assertEqual([f.name for f in (Path(td)/'bin').iterdir()], ['caddy'])
            self.assertEqual((Path(td)/'bin/caddy').read_bytes(), b'#!/bin/sh\nexit 0\n')

    def test_rerun_checks_each_service_before_advertising_subscription(self):
        fragment = SCRIPT[SCRIPT.index('  for unit in xray'):SCRIPT.index('for path in /usr/local/etc')]
        fragment = fragment.split('  if [[ -f /root/vps-nodes/.network-pending')[0]
        with tempfile.TemporaryDirectory() as td:
            result = self.bash('''
systemctl() { [[ "$3" != hysteria-server ]]; }
die() { echo "$*" >&2; exit 1; }
''', fragment, td)
            self.assertEqual(result.returncode, 1)
            self.assertIn('hysteria-server', result.stderr)

    def test_post_install_retries_only_pending_steps_without_exposing_http(self):
        helpers = SCRIPT[SCRIPT.index('show_subscription()'):SCRIPT.index('confirm_apply()')]
        helpers = helpers.replace('/root/vps-nodes', 'state').replace('/usr/local/sbin/', '')
        with tempfile.TemporaryDirectory() as td:
            state = Path(td)/'state'
            state.mkdir()
            for name in ('.network-pending', '.ip-https-pending'):
                (state/name).touch()
            stubs = '''
asset_platform() { :; }
install_caddy() { :; }
sysctl() { echo "reno cubic bbr"; }
vps-manage() { echo "$@"; }
vps-ip-https() { return 1; }
'''
            failed = self.bash(helpers, stubs + 'finish_install', td)
            self.assertEqual(failed.returncode, 2, failed.stderr)
            self.assertIn('network --bbr --apply', failed.stdout)
            self.assertFalse((state/'.network-pending').exists())
            self.assertTrue((state/'.ip-https-pending').exists())
            self.assertFalse((state/'subscription.txt').exists())
            retry = self.bash(helpers, stubs + '''
vps-ip-https() { echo "verified" > state/subscription.txt; }
finish_install
''', td)
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertNotIn('network --', retry.stdout)
            self.assertFalse((state/'.ip-https-pending').exists())
            self.assertNotIn('verified', retry.stdout)

    def test_bootstrap_stages_all_installed_tools_at_one_revision(self):
        bootstrap = (Path(__file__).parents[1]/'bootstrap.sh').read_text(encoding='utf-8')
        loop = bootstrap.split('files=(', 2)[2].split(')', 1)[0]
        with tempfile.TemporaryDirectory() as td:
            result = self.bash('', 'printf "%s\\n" ' + loop, td)
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in ('nodes', 'manage', 'stability', 'ip-https', 'tune'):
                self.assertIn(f'scripts/vps-{name}.py', result.stdout.splitlines())
                self.assertIn(f'project_file scripts/vps-{name}.py', SCRIPT)
                self.assertIn(f'/usr/local/sbin/vps-{name}', SCRIPT)

    def test_generated_pairs_and_subscription_service(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for name in ['root/vps-nodes','etc/hysteria','etc/vps-sub','usr/local/etc/xray']:
                (root/name).mkdir(parents=True)
            subprocess.run([OPENSSL,'req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                '-subj','/CN=vps-node.local','-keyout',str(root/'etc/hysteria/server.key'),
                '-out',str(root/'etc/hysteria/server.crt')],check=True,capture_output=True)
            def remap(code):
                for path in ['/root/vps-nodes','/etc/hysteria','/etc/vps-sub','/usr/local/etc/xray']:
                    code=code.replace(path,(root/path.lstrip('/')).as_posix())
                return code
            for label in ['PublicKey','Public key','Password','Password (PublicKey)']:
                fixture='PrivateKey: '+'A'*43+'\n'+label+': '+'B'*43+'\nHash32: '+'C'*43+'\n'
                prelude="import subprocess\noriginal=subprocess.check_output\ndef fake(args, **kwargs):\n    if args[0]=='/usr/local/bin/xray': return "+repr(fixture)+"\n    return original(args, **kwargs)\nsubprocess.check_output=fake\n"
                subprocess.run([sys.executable,'-c',prelude+remap(block('GENERATE'))],check=True,
                    env={**CHILD_ENV,'VPS_PUBLIC_IP':'203.0.113.10','VPS_NODE_NAME':'Tokyo 日本'})
                config=json.loads((root/'etc/vps-sub/clash.yaml').read_text(encoding='utf-8'))
                native=json.loads((root/'root/vps-nodes/local-nodes.json').read_text(encoding='utf-8'))
                xray=json.loads((root/'usr/local/etc/xray/config.json').read_text(encoding='utf-8'))
                hy2=json.loads((root/'etc/hysteria/config.yaml').read_text(encoding='utf-8'))
                self.assertEqual(xray['outbounds'],[{'protocol':'freedom','tag':'direct',
                    'streamSettings':{'sockopt':{'domainStrategy':'ForceIPv4'}}}])
                self.assertEqual(hy2['outbounds'],[{'name':'direct','type':'direct','direct':{'mode':'4'}}])
                self.assertEqual(native['proxies'],config['proxies'])
                selector, auto = config['proxy-groups']
                self.assertEqual(selector['proxies'], ['Auto / local', 'Tokyo 日本-VLESS', 'Tokyo 日本-HY2', 'DIRECT'])
                self.assertIs(config['proxies'][0]['reality-opts']['support-x25519mlkem768'], True)
                self.assertEqual(auto['type'], 'fallback')
                self.assertEqual(auto['proxies'], [n['name'] for n in reversed(config['proxies'])])
                self.assertEqual(auto['expected-status'], '204')
                self.assertEqual(auto['interval'], 60)
                self.assertEqual(auto['timeout'], 4000)
                self.assertEqual(config['proxies'][0]['name'],'Tokyo 日本-VLESS')
                self.assertEqual(config['proxies'][0]['uuid'],xray['inbounds'][0]['settings']['clients'][0]['id'])
                self.assertEqual(config['proxies'][0]['reality-opts']['public-key'],'B'*43)
                self.assertEqual(len(config['proxies'][1]['fingerprint']),64)
                self.assertNotIn('privateKey',json.dumps(config))
                self.assertIn('%E6%97%A5%E6%9C%AC',(root/'root/vps-nodes/links.txt').read_text(encoding='utf-8'))
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            settings_path=root/'etc/vps-sub/settings.json'
            settings=json.loads(settings_path.read_text(encoding='utf-8'))
            self.assertEqual(settings['listen'], '127.0.0.1')
            self.assertFalse((root/'root/vps-nodes/subscription.txt').exists())
            module = Path(__file__).parents[1]/'scripts/mobile.py'
            mobile = runpy.run_path(str(module))
            code = mobile['patch_backend'](block('SUB_SERVER'))
            self.assertEqual(mobile['patch_backend'](code), code)
            code=remap(code).replace('/opt/vps-sub/mobile.py',module.as_posix()).replace(",8080),Handler)",f",{port}),Handler)")
            proc=subprocess.Popen([sys.executable,'-c',code],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=CHILD_ENV)
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                token=json.loads(settings_path.read_text(encoding='utf-8'))['token']
                url=f'http://127.0.0.1:{port}/{token}/clash.yaml'
                for attempt in range(40):
                    try:
                        with opener.open(url,timeout=1) as response:
                            self.assertEqual(response.read(),(root/'root/vps-nodes/clash.yaml').read_bytes())
                        break
                    except OSError:time.sleep(.05)
                else:self.fail('Subscription server failed to start')
                route = mobile['mobile_path'](token)
                phone = f'http://127.0.0.1:{port}' + route
                with opener.open(phone) as response:
                    self.assertEqual(response.headers.get_content_type(),'text/yaml')
                    self.assertEqual(yaml.safe_load(response.read()),config)
                with opener.open(urllib.request.Request(phone,method='HEAD')) as response:
                    self.assertEqual(response.status,200)
                    self.assertEqual(response.read(),b'')
                with self.assertRaises(urllib.error.HTTPError) as wrong:
                    opener.open(url.replace('clash.yaml','clash-meta.yaml'))
                self.assertEqual(wrong.exception.code,404)
                config['rules'].insert(0,'DOMAIN,example.org,DIRECT')
                (root/'etc/vps-sub/clash.yaml').write_bytes(json.dumps(config).encode())
                with opener.open(phone) as response:
                    self.assertEqual(yaml.safe_load(response.read()),config)
                with opener.open(urllib.request.Request(url,method='HEAD')) as response:
                    self.assertEqual(response.read(),b'')
                with opener.open(urllib.request.Request(url, headers={
                    'X-Forwarded-For':'192.0.2.10, 198.51.100.4'})) as response:
                    self.assertEqual(response.status, 200)
                    response.read()
                for route in ['/','/settings.json','/../settings.json','/'+token+'/clash.yaml?x=1']:
                    with self.assertRaises(urllib.error.HTTPError) as result:
                        opener.open(f'http://127.0.0.1:{port}'+route)
                    self.assertEqual(result.exception.code,404)
                # File replacement is seen by the next GET without restarting the service.
                updated=json.dumps({'proxies':[]}).encode()
                (root/'etc/vps-sub/clash.yaml').write_bytes(updated)
                with opener.open(url) as response:self.assertEqual(response.read(),updated)
            finally:
                proc.terminate();proc.wait(timeout=3)
                stdout,stderr=proc.communicate()
                self.assertEqual(stderr,b'')
                self.assertIn(b'subscription GET 200 source=198.51.100.4', stdout)
                self.assertNotIn(b'192.0.2.10', stdout)
                self.assertNotIn(token.encode(), stdout)
                self.assertNotIn(route.encode(), stdout)


if __name__=='__main__':unittest.main()
