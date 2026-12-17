"""BLD-1 writes the kit's IAM analysis report; BLD-4's Build Review reads it unchanged."""

from agentic_harness_delivery.deployment.hookup_kit import KitIamCheck, KitIamFinding, KitIamReport
from aigp_console_api.build_review import IamAnalysisReport, IamCheck, iam_results


def test_the_kit_report_parses_as_the_build_review_report_and_keeps_its_disposition():
    assert {item.value for item in KitIamCheck} == {item.value for item in IamCheck}
    report = KitIamReport(
        subject_digest="sha256:" + "a" * 64,
        checks_run=(KitIamCheck.VALIDATE_POLICY, KitIamCheck.PERMISSIONS_BOUNDARY, KitIamCheck.ACCESS_NOT_GRANTED,
                    KitIamCheck.EXTERNAL_ACCESS),
        denied_actions=("iam:CreateUser",),
        findings=(KitIamFinding(check=KitIamCheck.EXTERNAL_ACCESS, resource_ref="RuntimeRole", issue_code="public"),),
    )
    console = IamAnalysisReport.model_validate(report.model_dump(mode="json"))
    blocking = {item.rule_id: item.blocking for item in iam_results(console, "report") if item.status.value == "missing"}
    assert blocking == {"iam:external_access": False}
    assert not report.blocking("report") and report.blocking("block")
