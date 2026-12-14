import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from runner_ssh import grant, revoke


def rule(description='operator'):
    return {'protocolType': {'code': 'TCP'}, 'portRange': '22', 'ipBlock': '8.8.8.8/32', 'accessControlGroupRuleDescription': description}


class RunnerRuleTest(unittest.TestCase):
    def client(self, rules):
        return SimpleNamespace(vpc='155405', acg='431585', rules=Mock(return_value=rules), change=Mock())

    def test_never_grant_broad_network(self):
        client=self.client([])
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):grant(client,Path(temp)/'state','0.0.0.0/0','123-1')
        client.change.assert_not_called()

    def test_existing_operator_rule_is_never_removed(self):
        client=self.client([rule()])
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'state';grant(client,path,'8.8.8.8/32','123-1');state=json.loads(path.read_text())
            self.assertFalse(state['created']);revoke(client,state)
        client.change.assert_not_called()

    def test_cleanup_checks_description_ownership(self):
        client=self.client([rule('another-run')])
        state={'cidr':'8.8.8.8/32','description':'afternote-gha-123-1','created':True,'vpc':'155405','acg':'431585'}
        with self.assertRaises(ValueError):revoke(client,state)
        client.change.assert_not_called()

    def test_owned_rule_can_be_removed(self):
        client=self.client([rule('afternote-gha-123-1')])
        state={'cidr':'8.8.8.8/32','description':'afternote-gha-123-1','created':True,'vpc':'155405','acg':'431585'}
        revoke(client,state);client.change.assert_called_once_with('removeAccessControlGroupInboundRule',state)

    def test_intent_is_saved_even_if_api_response_is_lost(self):
        client=self.client([]);client.change.side_effect=TimeoutError()
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'state'
            with self.assertRaises(TimeoutError):grant(client,path,'8.8.8.8/32','123-1')
            self.assertTrue(json.loads(path.read_text())['created'])


if __name__=='__main__':unittest.main()
