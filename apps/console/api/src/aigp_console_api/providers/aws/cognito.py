"""Cognito hosting adapter: access-token claims from administrator-owned attributes.

This module is the one definition of the pre-token attribute contract. The trigger below refuses a
token unless the user has ``custom:provider_tenant_id`` equal to the trigger's
``AIGP_CONSOLE_TENANT_ID`` (``aigp-console``, console.yaml ``TenantId``) and, when present,
``custom:scope_refs`` as a JSON list of strings. ``custom:provider_tenant_id`` is immutable, so every
user-creation path sets both at ``AdminCreateUser`` through ``pre_token_attributes`` and checks with
``require_pre_token_attributes`` before calling Cognito.
"""
import json
import os

TENANT_ATTRIBUTE = 'custom:provider_tenant_id'
SCOPES_ATTRIBUTE = 'custom:scope_refs'
CONSOLE_TENANT_ID = 'aigp-console'  # console.yaml TenantId default; the deployed trigger's env value


def pre_token_attributes(scopes=(), tenant=CONSOLE_TENANT_ID) -> list[dict]:
    """The AdminCreateUser attributes the trigger needs; shared-pool users get scopes from groups (``[]``)."""
    return [{'Name': TENANT_ATTRIBUTE, 'Value': tenant}, {'Name': SCOPES_ATTRIBUTE, 'Value': json.dumps(list(scopes))}]


def require_pre_token_attributes(user_attributes, tenant=CONSOLE_TENANT_ID) -> None:
    """Refuse an AdminCreateUser attribute list the trigger would reject; the tenant cannot be fixed later."""
    attributes = {row.get('Name'): row.get('Value') for row in user_attributes or []}
    try:
        scopes = json.loads(attributes[SCOPES_ATTRIBUTE])
    except (KeyError, TypeError, ValueError):
        scopes = None
    if (attributes.get(TENANT_ATTRIBUTE) != tenant or not isinstance(scopes, list)
            or not all(isinstance(scope, str) for scope in scopes)):
        raise ValueError(f'AdminCreateUser refused: set {TENANT_ATTRIBUTE}={tenant} and {SCOPES_ATTRIBUTE} '
                         '(JSON list) at creation; the tenant is immutable and sign-in fails without it')


def handler(event, context):
    if str(event.get('version')) != '2':
        raise ValueError('The Console requires a V2 access-token trigger')
    attributes = event['request']['userAttributes']
    tenant = attributes.get(TENANT_ATTRIBUTE)
    scopes = json.loads(attributes.get(SCOPES_ATTRIBUTE, '[]'))
    if tenant != os.environ['AIGP_CONSOLE_TENANT_ID'] or not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
        raise ValueError('User has no administrator-assigned Console tenant and scopes')
    event['response'] = {'claimsAndScopeOverrideDetails': {
        'accessTokenGeneration': {'claimsToAddOrOverride': {'tenant_id': tenant, 'aigp:scope_refs': scopes}},
    }}
    return event
