"""KMS-4: a catalog names only the platform key and the use cases' keys; any other key ARN is refused before a KMS call."""

import pytest

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.providers.aws.catalog_lookups import (
    AwsCatalogLookups,
    CatalogKeyNotKnown,
    catalog_key_arns,
)

PLATFORM_KEY = "arn:aws:kms:us-west-2:111122223333:key/00000000-0000-0000-0000-000000000001"
OTHER_KEY = "arn:aws:kms:us-west-2:111122223333:key/00000000-0000-0000-0000-000000000002"


@shaped("kms")
class Kms:
    def __init__(self):
        self.described = []

    def describe_key(self, KeyId):  # noqa: N803
        self.described.append(KeyId)


def test_only_the_configured_catalog_key_is_described():
    kms = Kms()
    lookups = AwsCatalogLookups(client_factory=lambda service, region: kms,
                                key_arns=catalog_key_arns({"AIGP_CONSOLE_CATALOG_KEY_ARNS": PLATFORM_KEY}))
    assert lookups.describe(PLATFORM_KEY).arn == PLATFORM_KEY
    with pytest.raises(CatalogKeyNotKnown):
        lookups.describe(OTHER_KEY)
    assert kms.described == [PLATFORM_KEY]


def test_no_configured_catalog_key_refuses_every_key():
    lookups = AwsCatalogLookups(client_factory=lambda service, region: pytest.fail("no KMS call"),
                                key_arns=catalog_key_arns({"AIGP_CONSOLE_CATALOG_KEY_ARNS": ""}))
    with pytest.raises(CatalogKeyNotKnown):
        lookups.describe(PLATFORM_KEY)


def test_a_use_case_key_in_the_derived_set_is_described_and_an_unknown_key_is_refused():
    use_case_key = OTHER_KEY.replace("0002", "0003")
    kms = Kms()
    lookups = AwsCatalogLookups(client_factory=lambda service, region: kms, key_arns=catalog_key_arns(
        {"AIGP_CONSOLE_CATALOG_KEY_ARNS": f"{PLATFORM_KEY},{use_case_key}"}))
    assert lookups.describe(use_case_key).arn == use_case_key
    with pytest.raises(CatalogKeyNotKnown):
        lookups.describe(OTHER_KEY)
    assert kms.described == [use_case_key]
