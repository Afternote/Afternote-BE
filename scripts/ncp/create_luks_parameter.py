#!/usr/bin/env python3
"""Explicit future bootstrap command. Creates one SecureString; never overwrites.

Key is generated in memory and sent through the official AWS SDK, not argv/files.
Not run by Terraform, CI, or any installation script.
"""
import secrets

if __name__ == '__main__':
    payload = {'Name': '/afternote/ncp/mysql/luks-key', 'Type': 'SecureString', 'Tier': 'Standard',
               'Value': secrets.token_hex(32), 'Overwrite': False,
               'Description': 'AfterNote DB LUKS2 key: preserve for restore; never rotate implicitly'}
    try:
        import boto3
        boto3.Session(profile_name='afternote-pm', region_name='ap-northeast-2').client('ssm').put_parameter(**payload)
    except Exception as error:
        raise SystemExit('Key registration failed (' + type(error).__name__ + '). Existing parameters are never overwritten.') from None
    print('LUKS SecureString created. Key value was not printed or written locally.')
