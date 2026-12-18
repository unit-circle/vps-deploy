import base64
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import textwrap
import traceback
import unittest
from urllib.parse import quote

import yaml


spec = importlib.util.spec_from_file_location('legacy_profiles', Path(__file__).parents[1] / 'scripts/legacy_profiles.py')
profiles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profiles)

IP = '203.0.113.10'
PREVIOUS = '192.0.2.6'
OLD_UUID = '11111111-1111-4111-a111-111111111111'
NODE = dict(ip=IP, uuid='22222222-2222-4222-b222-222222222222', password='test+/word@domain',
            public_key='sample-public-key', short_id='abcd0123', sni='host.example.org',
            flow='xtls-rprx-vision', port=443)
YAML = 'private-profile-name'
URI = 'private-uri-name'
FLOW = """# Keep this exact comment and formatting
proxies:
  - {name: '样例 v', type: vless, server: "203.0.113.10", port: 443, uuid: '11111111-1111-4111-a111-111111111111', network: tcp, tls: true, flow: xtls-rprx-vision, servername: host.example.org, client-fingerprint: chrome, reality-opts: {public-key: sample-public-key, short-id: abcd0123}} # VLESS
  - {name: "样例 h", type: hysteria2, server: 203.0.113.10, port: 443, password: "test+/word@domain", sni: 203.0.113.10}
  - {name: relay, type: http, server: proxy.example.org, port: 80, dialer-proxy: "样例 v"}
  - {name: untouched, type: vless, server: 198.51.100.1, uuid: '11111111-1111-4111-a111-111111111111'}
proxy-groups: [{name: PROXY, type: select, proxies: [relay, "样例 v", "样例 h"]}]
rules: ["MATCH,PROXY"]
"""
V = ('vless://' + OLD_UUID + '@' + IP + ':443?security=reality&encryption=none&type=tcp'
     '&sni=host.example.org&fp=chrome&sid=abcd0123&flow=xtls-rprx-vision&pbk=sample-public-key#test%20V')
H = 'hysteria2://' + quote(NODE['password'], safe='') + '@' + IP + ':443'
OTHER = V.replace(IP, '198.51.100.1')


def inputs(profile=FLOW, v=V, h=H):
    return {YAML: profile.encode(), URI: base64.b64encode(('\r\n'.join((OTHER, v, h, ''))).encode()) + b'\n',
            'empty': b''}


class ProfileTests(unittest.TestCase):
    def check_plan(self, files, previous_ip=None, node=NODE):
        before = copy.deepcopy(files)
        result = profiles.plan(files, node, previous_ip)
        self.assertEqual(files, before)
        self.assertEqual(list(result), list(files))
        self.assertEqual(result['empty'], b'')
        self.assertEqual(profiles.plan(result, node, previous_ip), result)
        self.assertEqual(profiles.plan(result, node), result)
        pair = profiles.resolve(result, node)
        self.assertEqual(pair.keys(), {'vless', 'hysteria2'})
        self.assertEqual(pair['vless']['uuid'], node['uuid'])
        self.assertEqual(pair['hysteria2']['password'], node['password'])
        return result

    def test_flow_minimal_diff_preserves_comments_chain_and_non_targets(self):
        files = inputs()
        result = self.check_plan(files)
        expected = FLOW.replace(OLD_UUID, NODE['uuid'], 1).replace(
            '{public-key:', '{support-x25519mlkem768: true, public-key:')
        self.assertEqual(result[YAML], expected.encode())
        self.assertEqual(result[URI], inputs(v=V.replace(OLD_UUID, NODE['uuid']))[URI])
        with self.assertRaisesRegex(profiles.ProfileError, 'migration'):
            profiles.resolve(files, NODE)

    def test_stale_uri_only_does_not_rewrite_current_yaml_or_other_uris(self):
        profile = FLOW.replace(OLD_UUID, NODE['uuid'], 1).replace(
            '{public-key:', '{support-x25519mlkem768: false, public-key:')
        files = inputs(profile, h=H + '/?#original%20label')
        with self.assertRaisesRegex(profiles.ProfileError, 'migration'):
            profiles.resolve(files, NODE)
        result = self.check_plan(files)
        self.assertEqual(result[YAML], files[YAML])
        expected = base64.b64decode(files[URI]).replace(V.encode(), V.replace(OLD_UUID, NODE['uuid']).encode())
        self.assertEqual(base64.b64decode(result[URI]), expected)
        self.assertIs(profiles.resolve(result, NODE)['vless']['reality-opts'][profiles.FLAG], False)

    def test_block_yaml_preserves_crlf_bom_indentation_and_line_comments(self):
        block = yaml.safe_dump(yaml.safe_load(FLOW), sort_keys=False, allow_unicode=True)
        block = '\ufeff' + block.replace('public-key: sample-public-key', 'public-key: sample-public-key # keep')
        block = block.replace('\n', '\r\n')
        result = self.check_plan(inputs(block, h=H.replace('hysteria2:', 'hy2:') + '/?'))
        expected = block.replace(OLD_UUID, NODE['uuid'], 1).replace(
            '    public-key:', '    support-x25519mlkem768: true\r\n    public-key:')
        self.assertEqual(result[YAML], expected.encode())

    def test_json_remains_json_and_preserves_explicit_false(self):
        for flag in (None, False, True):
            doc = yaml.safe_load(FLOW)
            opts = doc['proxies'][0]['reality-opts']
            if flag is not None:
                opts[profiles.FLAG] = flag
            profile = json.dumps(doc, indent=2)
            result = self.check_plan(inputs(profile, h=H + '?'))
            doc['proxies'][0]['uuid'] = NODE['uuid']
            opts.setdefault(profiles.FLAG, True)
            self.assertEqual(json.loads(result[YAML]), doc)
            if flag is not None:
                self.assertEqual(result[YAML].decode(), profile.replace(OLD_UUID, NODE['uuid'], 1))

    def test_only_explicit_previous_ip_can_move_either_representation(self):
        old_h = H.replace(IP, PREVIOUS) + '/?sni=' + PREVIOUS + '&insecure=0#' + PREVIOUS
        for files in (inputs(FLOW.replace(IP, PREVIOUS)),
                      inputs(v=V.replace(IP, PREVIOUS), h=old_h),
                      inputs(FLOW.replace(IP, PREVIOUS), V.replace(IP, PREVIOUS), old_h)):
            with self.assertRaises(profiles.ProfileError):
                profiles.plan(files, NODE)
            result = self.check_plan(files, PREVIOUS)
            self.assertNotIn(PREVIOUS, result[YAML].decode())
            self.assertIn('@' + IP + ':443', base64.b64decode(result[URI]).decode())
            if b'sni=192' in base64.b64decode(files[URI]):
                self.assertIn('sni=' + IP + '&insecure=0#' + PREVIOUS, base64.b64decode(result[URI]).decode())

    def test_allowed_alternate_server_name_and_short_id_must_match_in_both(self):
        node = dict(NODE, server_names=[NODE['sni'], 'alt.example.org'], short_ids=[NODE['short_id'], 'ffff'])
        def alternate(text):
            return text.replace(NODE['sni'], 'alt.example.org').replace(NODE['short_id'], 'ffff')
        self.check_plan(inputs(alternate(FLOW), alternate(V)), node=node)
        for files in (inputs(alternate(FLOW)), inputs(v=alternate(V)), inputs(v=V.replace('chrome', 'firefox'))):
            with self.assertRaisesRegex(profiles.ProfileError, 'disagree'):
                profiles.plan(files, node)

    def test_wrapped_base64_and_unchanged_uri_bytes(self):
        files = inputs(h=H + '/?insecure=0#test%2B%20')
        files[URI] = ('\r\n'.join(textwrap.wrap(files[URI].decode(), width=76)) + '\r\n').encode()
        result = self.check_plan(files)
        self.assertEqual(result[URI].count(b'\r\n'), files[URI].count(b'\r\n'))
        self.assertEqual(base64.b64decode(result[URI]), base64.b64decode(files[URI]).replace(
            V.encode(), V.replace(OLD_UUID, NODE['uuid']).encode()))

    def test_password_drift_never_rotates_either_format(self):
        for files in (inputs(FLOW.replace(NODE['password'], 'invalid')),
                      inputs(h=H.replace('test', 'bad'))):
            with self.assertRaisesRegex(profiles.ProfileError, 'password mismatch'):
                profiles.plan(files, NODE)

    def test_digest_only_identity_preserves_numeric_strings_and_checks_both_formats(self):
        node = dict(NODE, short_id='00123456')
        password = node.pop('password')
        node['password_sha256'] = hashlib.sha256(password.encode()).hexdigest()
        profile = FLOW.replace(NODE['short_id'], node['short_id']).replace(', sni: ' + IP, '')
        v = V.replace(NODE['short_id'], node['short_id'])
        result = profiles.plan(inputs(profile, v), node)
        pair = profiles.resolve(result, node)
        self.assertEqual(pair['vless']['reality-opts']['short-id'], '00123456')
        self.assertEqual(pair['vless']['uuid'], NODE['uuid'])
        self.assertEqual(pair['hysteria2']['password'], password)
        for digest in ('0' * 64, node['password_sha256'].upper(), 'invalid'):
            with self.assertRaisesRegex(profiles.ProfileError, 'password'):
                profiles.plan(result, dict(node, password_sha256=digest))
        with self.assertRaises(profiles.ProfileError):
            profiles.plan(result, dict(node, password=password))
        with self.assertRaisesRegex(profiles.ProfileError, 'password mismatch'):
            profiles.plan(inputs(profile, v, H.replace('test', 'bad')), node)

    def test_only_trusted_ip_hysteria_without_obfuscation(self):
        for suffix in ('?insecure=1', '?insecure=true', '?obfs=salamander', '?obfs-password=other',
                       '?sni=host.example.org', '?sni=192.0.2.1', '?sni=' + IP + '&sni=' + IP):
            with self.assertRaises(profiles.ProfileError):
                profiles.plan(inputs(h=H + suffix), NODE)
        for option in ('insecure: true', 'skip-cert-verify: true', 'skip-cert-verify: "false"',
                       'obfs: salamander', 'obfs-password: example', 'sni: host.example.org'):
            with self.assertRaises(profiles.ProfileError):
                profiles.plan(inputs(FLOW.replace('sni: ' + IP, option)), NODE)
        self.check_plan(inputs(FLOW.replace('sni: ' + IP, 'skip-cert-verify: false'), h=H + '?insecure=0'))
        self.check_plan(inputs(FLOW.replace('sni: ' + IP, 'sni: ' + PREVIOUS),
                               h=H + '?sni=' + PREVIOUS), PREVIOUS)

    def test_reject_mismatch_duplicate_unknown_or_ambiguous_target(self):
        for before, after in [(NODE['sni'], 'untrusted.example.org'), (NODE['short_id'], 'ffff'),
                              (NODE['public_key'], 'different'), (NODE['flow'], 'wrong'),
                              ('443', '8443'), (OLD_UUID, 'not-a-uuid')]:
            for files in (inputs(FLOW.replace(before, after, 1)), inputs(v=V.replace(before, after, 1))):
                with self.assertRaises(profiles.ProfileError):
                    profiles.plan(files, NODE)
        for files in (
            inputs(v=V + '\n' + V), inputs(h=H + '\n' + H), inputs(h=''),
            inputs(h=H.replace(':443', ':8443')), inputs(v=V.replace('fp=chrome', 'fp=chrome&fp=firefox')),
            inputs(FLOW.replace('type: vless', 'type: vless, type: vless', 1)),
            inputs(FLOW.replace('proxy.example.org', IP)), inputs(FLOW.replace('tls: true', 'tls: false')),
            inputs(FLOW.replace('public-key:', 'support-x25519mlkem768: "false", public-key:')),
            inputs(FLOW.replace('reality-opts: {', 'reality-opts: &opts {') + 'shared: *opts\n'),
            inputs(FLOW + '---\nother: 1\n'), inputs(FLOW.replace('proxies:', 'nodes:', 1)),
            {YAML: FLOW.encode()}, {URI: inputs()[URI]}, dict(inputs(), duplicate=inputs()[URI]),
            dict(inputs(), other=b'not a profile'), dict(inputs(), **{'../unsafe': b''}),
            {YAML: FLOW.encode(), URI: b'Zm9v===='}, {},
        ):
            with self.assertRaises(profiles.ProfileError):
                profiles.plan(files, NODE)

    def test_error_text_and_formatted_tracebacks_hide_input(self):
        for files in (inputs('proxies: [' + H), inputs(v=V.replace(IP, '[bad')),
                      inputs(h=H.replace('test', 'invalid')), dict(inputs(), **{URI: b'\xff'})):
            try:
                profiles.plan(files, NODE)
            except profiles.ProfileError:
                report = traceback.format_exc()
                for secret in (YAML, URI, NODE['password'], OLD_UUID, IP, 'hysteria2://', 'vless://'):
                    self.assertNotIn(secret, report)
            else:
                self.fail('Expected sanitized rejection')


if __name__ == '__main__':
    unittest.main()
