import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('nodes', Path(__file__).parents[1] / 'scripts/vps-nodes.py')
nodes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nodes)


def snapshot(host='203.0.113.10'):
    return {'proxies':[
        {'name':'VPS-VLESS','type':'vless','server':host,'port':443,'uuid':'test-uuid',
         'tls':True,'reality-opts':{'public-key':'fixture-public','short-id':'abcd'}},
        {'name':'VPS-HY2','type':'hysteria2','server':host,'port':443,'password':'fixture-password','fingerprint':'f'*64}]}


class SubscriptionTests(unittest.TestCase):
    def test_reality_defaults_preserve_explicit_settings(self):
        doc = snapshot()
        opts = doc['proxies'][0]['reality-opts']
        opts['custom'] = 'keep'
        normalized = nodes.validate(doc)
        result = normalized['proxies'][0]['reality-opts']
        self.assertIs(result['support-x25519mlkem768'], True)
        self.assertEqual(result['custom'], 'keep')
        self.assertNotIn('support-x25519mlkem768', opts)
        self.assertEqual(normalized['proxies'][1], doc['proxies'][1])
        opts['support-x25519mlkem768'] = False
        self.assertEqual(nodes.validate(doc), doc)

    def test_snapshot_migration_is_staged_once_and_preserves_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'local-nodes.json'
            original = dict(snapshot(), description='local')
            path.write_bytes(nodes.encode(original))
            changes = {}
            normalized = nodes.read_snapshot(path, changes)
            self.assertEqual(nodes.load(path), original)
            self.assertEqual(json.loads(changes[path]), dict(normalized, description='local'))
            path.write_bytes(changes[path])
            changes.clear()
            self.assertEqual(nodes.read_snapshot(path, changes), normalized)
            self.assertEqual(changes, {})

    def test_rebuild_keeps_selector_and_custom_config(self):
        custom = {'name':'Other', 'type':'http', 'server':'example.invalid', 'port':3128}
        group = {'name':'Custom', 'type':'select', 'proxies':['Other', 'DIRECT']}
        for first in ('Auto / local', 'VPS-VLESS', 'VPS-HY2', 'Custom', 'DIRECT'):
            with self.subTest(first=first):
                choices = ['Auto / local', 'VPS-VLESS', 'VPS-HY2', 'Custom', 'Other', 'DIRECT']
                choices.remove(first)
                choices.insert(0, first)
                selector = {'name':'PROXY', 'type':'select', 'proxies':choices, 'icon':'custom'}
                base = dict(snapshot(), rules=['MATCH,Custom'])
                base['proxies'].append(custom)
                base['proxy-groups'] = [selector, group]
                local = nodes.validate(snapshot())
                before = copy.deepcopy(base)
                result = nodes.combine(base, local, {})
                self.assertEqual(base, before)
                self.assertEqual(result['proxy-groups'][0], selector)
                self.assertIn(group, result['proxy-groups'])
                self.assertIn(custom, result['proxies'])
                self.assertEqual(result['rules'], ['MATCH,Custom'])
                self.assertEqual(nodes.combine(result, local, {}), result)

    def test_direct_only_default_survives_first_rebuild(self):
        base = {'proxy-groups':[{'name':'PROXY','type':'select','proxies':['DIRECT']}]}
        result = nodes.combine(base, nodes.validate(snapshot()), {})
        self.assertEqual(result['proxy-groups'][0]['proxies'][0], 'DIRECT')

    def test_replace_and_remove_drop_only_previous_source_nodes(self):
        local = nodes.validate(snapshot())
        old = {'tokyo': nodes.validate(snapshot('198.51.100.20'))}
        base = nodes.combine({}, local, old)
        self.assertEqual(base['proxy-groups'][0]['proxies'][0], 'Auto / local')
        new = copy.deepcopy(old)
        new['tokyo']['proxies'][0]['name'] = 'Renamed'
        published = nodes.combine(base, local, new, old)
        self.assertNotIn('[tokyo] VPS-VLESS', str(published))
        self.assertIn('[tokyo] Renamed', published['proxy-groups'][0]['proxies'])
        self.assertEqual(nodes.combine(published, local, {}, new), nodes.combine({}, local, {}))


@unittest.skipUnless(os.name == 'posix', 'Aggregation locking and ownership tests require POSIX')
class NodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / 'state'
        self.state.mkdir()
        self.pub = self.root / 'published.yaml'
        self.base = {**snapshot(), 'proxy-groups':[{'name':'PROXY','type':'select',
                     'proxies':['VPS-VLESS','VPS-HY2','DIRECT']}], 'rules':['MATCH,PROXY']}
        (self.state / 'clash.yaml').write_bytes(nodes.encode(self.base))
        (self.state / 'local-nodes.json').write_bytes(nodes.encode(snapshot()))
        (self.state / 'subscription.txt').write_text('http://example.invalid/private-token/clash.yaml\n')
        self.pub.write_bytes(nodes.encode(self.base))
        self.pub.chmod(0o640)
        self.patchers = [patch.object(nodes,'STATE',self.state),patch.object(nodes,'PUBLISHED',self.pub),patch.object(os,'geteuid',return_value=0)]
        for p in self.patchers:p.start()

    def tearDown(self):
        for p in reversed(self.patchers):p.stop()
        self.tmp.cleanup()

    def run_command(self, *args):
        nodes.run(nodes.parser().parse_args(args))

    def test_import_replace_remove_and_native_export(self):
        remote = self.root / 'remote.json'
        remote.write_bytes(nodes.encode(snapshot('198.51.100.20')))
        self.run_command('import','tokyo',str(remote))
        first = json.loads(self.pub.read_text())
        self.assertEqual(len(first['proxies']),4)
        for index in (0, 2):
            self.assertIs(first['proxies'][index]['reality-opts']['support-x25519mlkem768'], True)
        stored = nodes.load(self.state / 'sources' / 'tokyo.json')
        self.assertIs(stored['proxies'][0]['reality-opts']['support-x25519mlkem768'], True)
        self.assertTrue(first['proxies'][2]['name'].startswith('[tokyo]'))
        self.assertEqual(stat.S_IMODE(self.pub.stat().st_mode),0o640)
        self.assertEqual(first['rules'],self.base['rules'])
        self.assertEqual(first['proxy-groups'][0]['proxies'][-1],'DIRECT')
        auto = first['proxy-groups'][2]
        self.assertEqual(auto, nodes.fallback('Auto / tokyo', ['[tokyo] VPS-HY2', '[tokyo] VPS-VLESS']))
        self.assertEqual(first['proxy-groups'][1]['name'], 'Auto / local')
        self.run_command('import','tokyo',str(remote))
        self.assertEqual(len(json.loads(self.pub.read_text())['proxies']),4)
        self.assertEqual(first, json.loads(self.pub.read_text()))
        exp = self.root / 'export.json'
        self.run_command('export',str(exp))
        self.assertEqual(nodes.load(exp), nodes.validate(snapshot()))
        self.assertEqual(stat.S_IMODE(exp.stat().st_mode),0o600)
        self.run_command('remove','tokyo')
        self.assertEqual(len(json.loads(self.pub.read_text())['proxies']),2)
        self.assertNotIn('Auto / tokyo', self.pub.read_text())
        self.assertIn('private-token',(self.state / 'subscription.txt').read_text())

    def test_rebuild_migrates_old_snapshots_and_rolls_back_failed_publish(self):
        local_path = self.state / 'local-nodes.json'
        remote_path = self.state / 'sources' / 'tokyo.json'
        remote_path.parent.mkdir()
        remote_path.write_bytes(nodes.encode(snapshot('198.51.100.20')))
        original = {p:p.read_bytes() for p in (local_path, remote_path, self.state / 'clash.yaml', self.pub)}
        replace = os.replace
        def fail_publication(source, target):
            if target == self.pub:
                raise OSError('simulated failure')
            replace(source, target)
        with patch.object(os, 'replace', side_effect=fail_publication):
            with self.assertRaises(OSError):
                self.run_command('rebuild')
        self.assertEqual({p:p.read_bytes() for p in original}, original)
        self.run_command('rebuild')
        self.assertEqual(nodes.load(local_path), nodes.validate(snapshot()))
        self.assertEqual(nodes.load(remote_path), nodes.validate(snapshot('198.51.100.20')))
        self.assertEqual(self.pub.read_bytes(), (self.state / 'clash.yaml').read_bytes())

    def test_url_missing_when_https_is_pending(self):
        (self.state / 'subscription.txt').unlink()
        with self.assertRaisesRegex(ValueError, 'No subscription URL'):
            self.run_command('url')

    def test_only_pair_nodes_with_same_source_and_host(self):
        local = snapshot()
        local['proxies'][0]['server'] = '203.0.113.9'
        custom = {'name':'My group', 'type':'select', 'proxies':['DIRECT']}
        self.base['proxy-groups'].append(custom)
        merged = nodes.combine(self.base, local, {})
        self.assertEqual(merged['proxy-groups'][1:], [custom])
        self.assertEqual(merged['rules'], self.base['rules'])
        custom['name'] = 'Auto / local'
        with self.assertRaises(ValueError):
            nodes.combine(self.base, snapshot(), {})

    def test_bad_import_does_not_modify_published_file(self):
        before = self.pub.read_bytes()
        bad = self.root / 'bad.json'
        bad.write_text('{"proxies": [{"name":"bad"}]}')
        with self.assertRaises(ValueError):self.run_command('import','tokyo',str(bad))
        self.assertEqual(before,self.pub.read_bytes())

    def test_source_path_traversal_rejected(self):
        with self.assertRaises(ValueError):self.run_command('import','../outside',str(self.pub))

    def test_duplicate_names_rejected(self):
        doc = snapshot()
        doc['proxies'][1]['name']=doc['proxies'][0]['name']
        with self.assertRaises(ValueError):nodes.validate(doc)

    def test_foreign_rules_are_ignored(self):
        doc = snapshot()
        doc['rules']=['MATCH,DIRECT']
        self.assertEqual(set(nodes.validate(doc)),{'proxies'})

    def test_export_cannot_overwrite_configs(self):
        before=self.pub.read_bytes()
        with self.assertRaises(ValueError):self.run_command('export',str(self.pub))
        self.assertEqual(before,self.pub.read_bytes())

    def test_transaction_rolls_back_partial_publish(self):
        one=self.state/'one';two=self.state/'two'
        one.write_bytes(b'old-one');two.write_bytes(b'old-two')
        original=os.replace
        calls=0
        def flaky(a,b):
            nonlocal calls
            calls+=1
            if calls==2:raise OSError('simulated write failure')
            return original(a,b)
        with patch.object(os,'replace',side_effect=flaky):
            with self.assertRaises(OSError):nodes.transaction({one:b'new-one',two:b'new-two'})
        self.assertEqual(one.read_bytes(),b'old-one')
        self.assertEqual(two.read_bytes(),b'old-two')


if __name__ == '__main__':unittest.main()
