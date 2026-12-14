#!/usr/bin/env python3
"""Grant/revoke only this GitHub runner's temporary TCP/22 rule. No whole-rule rewrite."""
import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request


class Client:
    def __init__(self):
        self.access, self.secret = os.environ['NCP_ACCESS_KEY'], os.environ['NCP_SECRET_KEY']
        self.vpc, self.acg = os.environ['NCP_VPC_NO'], os.environ['NCP_APP_ACG_NO']
        if not self.vpc.isdigit() or not self.acg.isdigit():
            raise ValueError('Numeric VPC/ACG IDs required')

    def call(self, action, **params):
        if action not in {'getAccessControlGroupList', 'getAccessControlGroupRuleList', 'addAccessControlGroupInboundRule', 'removeAccessControlGroupInboundRule'}:
            raise ValueError('Unsupported operation')
        query = urllib.parse.urlencode({'regionCode': 'KR', 'responseFormatType': 'json', 'vpcNo': self.vpc, **params})
        path = '/vserver/v2/' + action + '?' + query
        stamp = str(int(time.time() * 1000))
        signature = base64.b64encode(hmac.new(self.secret.encode(), f'GET {path}\n{stamp}\n{self.access}'.encode(), hashlib.sha256).digest()).decode()
        request = urllib.request.Request('https://ncloud.apigw.ntruss.com' + path, headers={
            'x-ncp-apigw-timestamp': stamp, 'x-ncp-iam-access-key': self.access, 'x-ncp-apigw-signature-v2': signature})
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.load(response)[action + 'Response']
        if str(result['returnCode']) != '0':
            raise ValueError('NCP operation rejected')
        return result

    def validate(self):
        groups = self.call('getAccessControlGroupList', **{'accessControlGroupNoList.1': self.acg}).get('accessControlGroupList', [])
        if len(groups) != 1 or groups[0]['accessControlGroupName'] != 'afternote-app' or str(groups[0]['vpcNo']) != self.vpc:
            raise ValueError('Refuse a non-app ACG')

    def rules(self):
        return self.call('getAccessControlGroupRuleList', accessControlGroupNo=self.acg, accessControlGroupRuleTypeCode='INBND').get('accessControlGroupRuleList', [])

    def change(self, action, state):
        self.call(action, accessControlGroupNo=self.acg, **{
            'accessControlGroupRuleList.1.protocolTypeCode': 'TCP',
            'accessControlGroupRuleList.1.ipBlock': state['cidr'],
            'accessControlGroupRuleList.1.portRange': '22',
            'accessControlGroupRuleList.1.accessControlGroupRuleDescription': state['description']})


def matching(rule, cidr):
    return rule.get('protocolType', {}).get('code') == 'TCP' and rule.get('portRange') == '22' and rule.get('ipBlock') == cidr


def grant(client, state_file, cidr, owner):
    network = ipaddress.ip_network(cidr)
    if network.version != 4 or network.prefixlen != 32 or not network.network_address.is_global:
        raise ValueError('Only a public IPv4 /32 is allowed')
    if not re.fullmatch(r'[0-9]+-[0-9]+', owner):
        raise ValueError('Use numeric GitHub run ID and attempt')
    existing = any(matching(rule, cidr) for rule in client.rules())
    state = {'cidr': cidr, 'description': 'afternote-gha-' + owner, 'created': not existing, 'vpc': client.vpc, 'acg': client.acg}
    # Persist intent before mutation, so always-cleanup also handles lost API responses.
    with state_file.open('x') as file:
        os.chmod(state_file, 0o600)
        json.dump(state, file)
    if not existing:
        client.change('addAccessControlGroupInboundRule', state)


def revoke(client, state):
    if not state['created']:
        return
    if state['vpc'] != client.vpc or state['acg'] != client.acg:
        raise ValueError('Cleanup target mismatch')
    for rule in client.rules():
        if matching(rule, state['cidr']):
            if rule.get('accessControlGroupRuleDescription') != state['description']:
                raise ValueError('Refuse to delete a rule owned by someone else')
            client.change('removeAccessControlGroupInboundRule', state)
            return


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['open', 'close'])
    parser.add_argument('--state', required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'close' and not args.state.exists():
            raise SystemExit(0)
        client = Client()
        client.validate()
        if args.action == 'open':
            with urllib.request.urlopen('https://checkip.amazonaws.com', timeout=10) as response:
                cidr = str(ipaddress.IPv4Address(response.read().decode().strip())) + '/32'
            grant(client, args.state, cidr, os.environ['GITHUB_RUN_ID'] + '-' + os.environ['GITHUB_RUN_ATTEMPT'])
            print('Runner-specific SSH access prepared.')
        else:
            revoke(client, json.loads(args.state.read_text()))
            args.state.unlink()
            print('Runner-specific SSH cleanup completed.')
    except Exception as error:
        raise SystemExit('Runner SSH operation failed (' + type(error).__name__ + '); check the app ACG without exposing API credentials.') from None
