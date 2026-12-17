"""System inference profiles cannot carry tags; only application profiles are asked for them (live np 500)."""

from botocore.exceptions import ClientError

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.providers.aws.catalog_lookups import AwsCatalogLookups

SYSTEM = "arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-haiku-5-5"
APPLICATION = "arn:aws:bedrock:us-west-2:111122223333:application-inference-profile/abc123"


@shaped("bedrock")
class Bedrock:
    def get_inference_profile(self, inferenceProfileIdentifier):  # noqa: N803
        return {"models": [{"modelArn": "arn:aws:bedrock:us-west-2::foundation-model/m"}]}

    def list_tags_for_resource(self, resourceARN):  # noqa: N803
        if "/us." in resourceARN:  # what AWS answers for a system profile
            raise ClientError({"Error": {"Code": "ValidationException", "Message": "The provided ARN is invalid."}},
                              "ListTagsForResource")
        return {"tags": [{"key": "aigp:use-case", "value": "probe"}]}


def test_system_profile_has_no_tags_and_application_profile_reads_them():
    lookups = AwsCatalogLookups(client_factory=lambda service, region: Bedrock())
    assert lookups.describe(SYSTEM).tags == {}
    assert lookups.describe(APPLICATION).tags == {"aigp:use-case": "probe"}
