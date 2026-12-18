"""Plan a targeted legacy subscription repair in memory, without changing URLs."""
import base64
import hashlib
import hmac
import ipaddress
import re
from urllib.parse import parse_qsl, unquote, urlsplit

import yaml


FLAG = 'support-x25519mlkem768'
UUID = re.compile(r'[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}')
PAIR = {'vless', 'hysteria2'}


class ProfileError(ValueError):
    """Only constant messages are safe to show to the operator."""


def _require(condition, message='Unsupported or ambiguous legacy subscription layout'):
    if not condition:
        raise ProfileError(message)


def _identity(node, key, sid, sni, flow, fingerprint):
    _require(key == node['public_key'] and flow == node['flow'] and fingerprint
             and sid in node.get('short_ids', [node['short_id']])
             and sni in node.get('server_names', [node['sni']]),
             'VLESS REALITY identity mismatch. Check public key, short ID, SNI and flow')
    return key, sid, sni, flow, fingerprint


def _password(node, value):
    actual = hashlib.sha256(value.encode('utf-8')).hexdigest()
    expected = node['password_sha256'] if 'password_sha256' in node else hashlib.sha256(
        node['password'].encode('utf-8')).hexdigest()
    _require(value and hmac.compare_digest(actual, expected),
             'Hysteria2 password mismatch. Review credentials before migration')


def _trusted_ip(options, hosts, *, uri=False):
    for key, field in options.items():
        normalized = key.casefold().replace('-', '').replace('_', '')
        _require(not normalized.startswith('obfs'), 'Hysteria2 obfuscation is not supported')
        if normalized in ('insecure', 'skipcertverify', 'allowinsecure'):
            value = field if uri else _scalar(field)
            _require(value.lower() in ('false', '0') and (uri or field.style is None),
                     'Hysteria2 must verify the server certificate')
        if normalized in ('sni', 'servername'):
            value = field if uri else _scalar(field)
            _require(key == 'sni' and value in hosts, 'Expected the Hysteria2 server IP as SNI')


def _record(found, kind, port, node):
    _require(kind in PAIR and kind not in found, 'Duplicate or unsupported target node')
    _require(port == str(node['port']), 'Target node port mismatch')
    found[kind] = None


class _Loader(yaml.SafeLoader):
    """Keep scalar spelling (including numeric short IDs) and source offsets."""

    def compose_node(self, parent, index):
        event = self.peek_event()
        _require(not event.anchor and not event.tag, 'YAML aliases, anchors and tags are not supported')
        return super().compose_node(parent, index)

    def compose_mapping_node(self, anchor):
        mapping = super().compose_mapping_node(anchor)
        keys = set()
        for key, field in mapping.value:
            _require(isinstance(key, yaml.ScalarNode) and key.value and key.value != '<<')
            _require(key.value not in keys, 'Duplicate YAML key')
            keys.add(key.value)
            if (key.value in ('name', 'uuid', 'password', 'short-id', 'public-key', 'servername', 'sni')
                    and isinstance(field, yaml.ScalarNode)):
                field.tag = self.DEFAULT_SCALAR_TAG
        return mapping


def _fields(mapping):
    _require(isinstance(mapping, yaml.MappingNode))
    return {key.value: value for key, value in mapping.value}


def _scalar(field):
    _require(isinstance(field, yaml.ScalarNode) and field.style in (None, "'", '"') and field.value)
    return field.value


def _replace(edits, field, value):
    if _scalar(field) != value:
        # Only canonical UUIDs and IPv4 addresses reach this function.
        quote = field.style or ''
        edits.append((field.start_mark.index, field.end_mark.index, quote + value + quote))


def _yaml(text, node, hosts):
    root = _fields(yaml.compose(text, Loader=_Loader))
    proxies = root['proxies']
    _require(isinstance(proxies, yaml.SequenceNode))
    found, names, edits = {}, set(), []
    for entry in proxies.value:
        fields = _fields(entry)
        name = _scalar(fields['name'])
        _require(name not in names, 'Duplicate YAML node name')
        names.add(name)
        host = _scalar(fields['server'])
        if host not in hosts:
            continue
        kind = _scalar(fields['type'])
        _record(found, kind, _scalar(fields['port']), node)
        _replace(edits, fields['server'], node['ip'])
        if kind == 'hysteria2':
            _password(node, _scalar(fields['password']))
            _trusted_ip(fields, hosts)
            if 'sni' in fields:
                _replace(edits, fields['sni'], node['ip'])
            continue
        _require(fields['tls'].style is None and _scalar(fields['tls']).lower() == 'true')
        _require('network' not in fields or _scalar(fields['network']) == 'tcp')
        options = fields['reality-opts']
        reality = _fields(options)
        found[kind] = _identity(node, _scalar(reality['public-key']), _scalar(reality['short-id']),
                                _scalar(fields['servername']), _scalar(fields['flow']),
                                _scalar(fields['client-fingerprint']))
        _require(UUID.fullmatch(_scalar(fields['uuid'])), 'Invalid VLESS UUID')
        _replace(edits, fields['uuid'], node['uuid'])
        if FLAG in reality:
            flag = reality[FLAG]
            _require(_scalar(flag).lower() in ('true', 'false') and flag.style is None,
                     'REALITY compatibility flag must be boolean')
        else:
            # Insert before the first key, preserving trailing comments, commas and JSON syntax.
            first = options.value[0][0]
            mark = first.start_mark
            key = '"' + FLAG + '"' if first.style == '"' else FLAG
            newline = '\r\n' if '\r\n' in text else '\n'
            separator = ', ' if options.flow_style else newline + ' ' * mark.column
            edits.append((mark.index, mark.index, key + ': true' + separator))
    _require(found.keys() == PAIR, 'Expected exactly one target VLESS and Hysteria2 pair in YAML')
    for start, end, replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text, found['vless']


def _uri(line, node, hosts, found):
    _require(not re.search(r'[\x00-\x1f]', line))
    uri = urlsplit(line)
    _require(uri.scheme and uri.hostname)
    if uri.hostname not in hosts:
        return line
    _require(uri.scheme in ('vless', 'hysteria2', 'hy2'))
    kind = 'hysteria2' if uri.scheme == 'hy2' else uri.scheme
    _record(found, kind, str(uri.port), node)
    _require(uri.path in ('', '/') and uri.netloc.count('@') == 1)
    credential, endpoint = uri.netloc.split('@')
    _require(endpoint == uri.hostname + ':' + str(uri.port))
    prefix = uri.scheme + '://'
    _require(line.startswith(prefix + uri.netloc) and not re.search(r'%(?![a-fA-F0-9]{2})', uri.netloc + uri.query))
    suffix = line[len(prefix) + len(uri.netloc):]
    pairs = parse_qsl(uri.query, keep_blank_values=True, errors='strict', max_num_fields=64)
    params = dict(pairs)
    _require(len({key.casefold() for key in params}) == len(pairs), 'Duplicate target URI parameter')
    if kind == 'vless':
        _require(params['security'] == 'reality' and params.get('type', 'tcp') == 'tcp'
                 and params.get('encryption', 'none') == 'none')
        found[kind] = _identity(node, params['pbk'], params['sid'], params['sni'], params['flow'], params['fp'])
        _require(UUID.fullmatch(credential), 'Invalid VLESS UUID')
        credential = node['uuid']
    else:
        _password(node, unquote(credential, errors='strict'))
        _trusted_ip(params, hosts, uri=True)
        if 'sni' in params and params['sni'] != node['ip']:
            target, delimiter, fragment = suffix.partition('#')
            target, count = re.subn(r'([?&]sni=)' + re.escape(params['sni']) + r'(?=&|$)',
                                    lambda m: m[1] + node['ip'], target)
            _require(count == 1)
            suffix = target + delimiter + fragment
    return prefix + credential + '@' + node['ip'] + ':' + str(uri.port) + suffix


def _base64(text, node, hosts):
    # Preserve the exact wrapper on a no-op, including line breaks and padding style.
    encoded = text.replace('\r', '').replace('\n', '')
    _require(re.fullmatch(r'[a-zA-Z0-9+/_-]+={0,2}', encoded))
    alt = b'-_' if '-' in encoded or '_' in encoded else None
    padded = encoded + '=' * (-len(encoded) % 4)
    raw = base64.b64decode(padded, altchars=alt, validate=True)
    _require(base64.b64encode(raw, altchars=alt).decode() == padded)
    lines = re.split(r'(\r\n|\n|\r)', raw.decode('utf-8'))
    found = {}
    for i in range(0, len(lines), 2):
        if lines[i]:
            lines[i] = _uri(lines[i], node, hosts, found)
    _require(found.keys() == PAIR, 'Expected exactly one target VLESS and Hysteria2 pair in Base64')
    updated = ''.join(lines).encode()
    if updated == raw:
        return text, found['vless']
    result = base64.b64encode(updated, altchars=alt).decode()
    if not encoded.endswith('=') and padded != encoded:
        result = result.rstrip('=')
    # Keep original wrapping wherever possible, including the final newline.
    pieces = re.split(r'(\r\n|\n|\r)', text)
    slots = [i for i in range(0, len(pieces), 2) if pieces[i]]
    offset = 0
    for i in slots:
        end = len(result) if i == slots[-1] else offset + len(pieces[i])
        pieces[i] = result[offset:end]
        offset = end
    return ''.join(pieces), found['vless']


def _validated(files, node, previous_ip):
    try:
        _require(isinstance(files, dict) and isinstance(node, dict))
        for key in ('ip', 'uuid', 'public_key', 'short_id', 'sni', 'flow'):
            _require(isinstance(node[key], str) and node[key], 'Invalid server identity')
        _require(('password' in node) != ('password_sha256' in node), 'Expected one Hysteria2 password verifier')
        if 'password_sha256' in node:
            _require(re.fullmatch(r'[a-f0-9]{64}', node['password_sha256']), 'Invalid password digest')
        else:
            _require(isinstance(node['password'], str) and node['password'], 'Invalid Hysteria2 password')
        _require(UUID.fullmatch(node['uuid']) and node['flow'] == 'xtls-rprx-vision', 'Invalid server identity')
        _require(type(node['port']) is int and 0 < node['port'] < 65536, 'Invalid server port')
        for key in ('server_names', 'short_ids'):
            if key in node:
                _require(isinstance(node[key], list) and all(isinstance(s, str) for s in node[key]),
                         'Invalid server identity list')
        hosts = {node['ip']}
        if previous_ip is not None:
            hosts.add(previous_ip)
        for host in hosts:
            _require(isinstance(host, str) and str(ipaddress.IPv4Address(host)) == host)
        result, seen = {}, {}
        for name, raw in files.items():
            _require(isinstance(name, str) and name not in ('', '.', '..')
                     and not re.search(r'[/\\:\x00-\x1f]', name), 'Invalid subscription file name')
            _require(isinstance(raw, bytes) and len(raw) <= 2 * 1024 * 1024)
            if not raw:
                result[name] = raw
                continue
            text = raw.decode('utf-8')
            transform = _yaml if ':' in text else _base64
            _require(transform not in seen, 'Duplicate subscription format')
            updated, signature = transform(text, node, hosts)
            seen[transform] = signature
            if updated != text:
                _require(transform(updated, node, {node['ip']}) == (updated, signature),
                         'Subscription verification failed')
            if transform is _yaml:
                profile = updated
            result[name] = updated.encode('utf-8')
        _require(seen.keys() == {_yaml, _base64}, 'Expected one YAML and one Base64 subscription')
        _require(seen[_yaml] == seen[_base64], 'VLESS YAML and URI parameters disagree')
        return result, profile
    except ProfileError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, yaml.YAMLError):
        # Parser diagnostics can embed an entire URL, a line of credentials or an input key.
        raise ProfileError('Invalid legacy subscription or server identity') from None


def plan(files: dict[str, bytes], node: dict, previous_ip=None) -> dict[str, bytes]:
    """Validate both representations before returning any changes. Never open file names."""
    return _validated(files, node, previous_ip)[0]


def resolve(files: dict[str, bytes], node: dict) -> dict:
    """Return the published pair only if the original bytes already pass all checks."""
    checked, profile = _validated(files, node, None)
    _require(checked == files, 'Subscription still requires migration')
    try:
        selected = {p['type']: p for p in yaml.load(profile, Loader=_Loader)['proxies']
                    if p['server'] == node['ip']}
        _require(selected.keys() == PAIR, 'Could not resolve published nodes')
        return selected
    except ProfileError:
        raise
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, yaml.YAMLError):
        raise ProfileError('Cannot decode published YAML nodes') from None
