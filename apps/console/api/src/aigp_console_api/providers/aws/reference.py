"""Small AWS reference adoption. Applications replace this adapter through worker ports.

The workload is deterministic digesting, with an SSM release marker and encrypted
SQS data path. It certifies this adoption only, never arbitrary agent systems.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

import boto3
from botocore.exceptions import ClientError

from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.clock import SystemClock
from agentic_harness.governance.evaluation import (
    DatasetManifest,
    EvaluationCase,
    EvaluationRunner,
    ExactMatchEvaluator,
    InMemoryDataset,
    InMemoryTrajectories,
    RegressionBudget,
    TrajectoryEvidence,
    run_suite,
)
from agentic_harness_delivery.ci import (
    ArtifactEvidence,
    CheckEvidence,
    CheckStatus,
    CICheck,
    ReleaseGatePolicy,
    evaluation_evidence_from_suite,
    produce_release_candidate,
)
from agentic_harness_delivery.deployment import (
    AuthorizationContext,
    ChangeApprovalEvidence,
    DeploymentEngine,
    DeploymentReviewIntent,
    DeploymentReviewReceipt,
    DeploymentTarget,
    ReadinessReport,
    ReadinessRequirement,
    ResourceInventory,
    ResourceKind,
    ResourceRef,
    ReviewReference,
    bind_review_intent,
    bind_review_receipt,
    build_deployment_plan,
    plan_digest,
    reviewed_profile,
)
from agentic_harness_delivery.deployment.planning.review import review_digest
from agentic_harness_delivery.deployment.provisioning.cloudformation import (
    CloudFormationInput,
    CloudFormationReviewAdapter,
    CloudFormationReviewedExecutor,
    CloudFormationReviewRequest,
)
from agentic_harness_testing.deployment_contracts import (
    InfrastructureReferenceGraph,
    ReferenceConsumer,
    ReferenceProducer,
    validate_reference_graph,
)
from aigp_console_api.contracts import (
    AgenticSystemManifest,
    ConsoleDeploymentTarget,
    ControlActivation,
    EvidenceProjection,
    HealthProjection,
    ReleaseCandidate,
    ScopeRef,
    WorkerDocument,
    utc_now,
)
from aigp_console_api.demo_mode import DEMO_ISSUER_REF, verify_demo_approval
from aigp_console_api.onboarding import leases
from aigp_console_api.onboarding.hookup_flow import required_tags
from aigp_console_api.operations_contracts import AssetOwnership
from aigp_console_api.services import BuildService
from aigp_console_api.state import state_from_environment
from aigp_console_api.work import ConsoleWorker, load_extension, put_once, record_event

APPLICATION = 'application:reference'
ENVIRONMENT = 'environment:reference'
TARGET_REF = 'target:reference'


def canonical(document):
    """Return the document as compact, key-sorted JSON bytes."""
    return json.dumps(document, sort_keys=True, separators=(',', ':')).encode()


def adoption_factory():
    """Build the reference adoption: its ownership, inventory and agent system."""
    ownership = {APPLICATION: AssetOwnership(project="AIGP", layer="application", purpose="reference",
        source_ref="blueprint:aws-reference-adoption")}
    inventory = ()
    if os.getenv("AIGP_CONSOLE_ONBOARDING_CONFIGURATION") or os.getenv("AIGP_CONSOLE_ONBOARDING_CONFIGURATION_KEY"):
        from aigp_console_api.providers.aws.platform_onboarding import load_configuration
        configuration = load_configuration()
        ownership.update(configuration.application_ownership)
        inventory = configuration.resource_inventory
    profile = ControlProfileManifest(
        profile_id='control:reference', version=1, scope_ref=APPLICATION,
        identity_profile_ref='identity:console@1', policy_profile_refs=('policy:reference@1',),
        contract_profile_refs=('contracts:reference@1',), observability_profile_ref='observability:console@1',
        health_profile_ref='health:reference@1', ci_profile_ref='ci:reference@1',
        cd_profile_ref='cd:reviewed@1', deployment_profile_ref='deployment:reviewed@1',
        evaluation_profile_refs=('evaluation:reference@1',), mode='enforce',
    )
    system = AgenticSystemManifest(
        system_ref='system:reference', version=1, application_ref=APPLICATION,
        environment=ENVIRONMENT, control_profile_ref=profile.ref, control_profile_digest=profile.digest,
        agents=({'agent_ref': 'agent:digest', 'registry_manifest_ref': 'registry:reference-digest@1',
                 'prompt_bundle_ref': 'prompt:deterministic@1', 'context_profile_ref': 'context:bounded@1',
                 'inference_requirement_ref': 'inference:deterministic@1', 'input_contract_ref': 'contract:text@1',
                 'output_contract_ref': 'contract:sha256@1', 'capability_refs': ('tool:sha256@1',),
                 'runtime_requirement_ref': 'runtime:python@1', 'identity_requirement_ref': 'identity:worker@1'},),
        edges=({'edge_ref': 'edge:input-digest', 'source_ref': 'boundary:input', 'target_ref': 'agent:digest',
                'operation': 'digest', 'input_contract_ref': 'contract:text@1', 'output_contract_ref': 'contract:sha256@1',
                'authorization_action': 'reference:digest'},),
        entry_boundaries=('boundary:input',), output_contract_refs=('contract:sha256@1',),
        evaluation_profile_refs=('evaluation:reference@1',), runtime_requirements=('runtime:python@1',),
    )
    domain = os.getenv('AIGP_CONSOLE_SECURITY_DOMAIN', 'security-domain:local')
    scopes = [ScopeRef(scope_type='environment', safe_ref=ENVIRONMENT, display_name='Reference environment',
                       security_domain_ref=domain, environment=ENVIRONMENT),
              ScopeRef(scope_type='application', safe_ref=APPLICATION, display_name='Reference application',
                       parent_ref=ENVIRONMENT, security_domain_ref=domain, environment=ENVIRONMENT)]
    activation = ControlActivation(profile_ref=profile.ref, digest=profile.digest,
        activated_by_ref='bootstrap:reference-adoption', authorization_decision_ref='bootstrap:reference-initialization',
        activated_at=utc_now())
    target = ConsoleDeploymentTarget(target_ref=TARGET_REF, display_name='AIGP reference stack', environment=ENVIRONMENT,
                                     application_ref=APPLICATION, provider='aws', scope_ref=f"aws:aws:{os.getenv('AIGP_CONSOLE_ACCOUNT_ID', '000000000000')}")
    return {'scopes': scopes, 'control_profiles': [profile], 'systems': [system],
            'application_ownership': ownership, 'resources': inventory,
            'control_activations': [activation], 'activation_scopes': {profile.ref: APPLICATION}, 'targets': [target],
            'build_choices': {APPLICATION: {'runtime_refs': ['runtime:python@1'], 'sdk_refs': ['sdk:aigp-python@0.2.1'],
                'orchestration_refs': ['orchestration:reference-digest@1'], 'identity_refs': ['identity:worker@1'],
                'gate_refs': ['ci:reference@1', 'reference.contract'], 'evaluation_profile_refs': ['evaluation:reference@1']}},
            'source_revisions': {'repository': os.environ['AIGP_CONSOLE_SOURCE_REVISION']}
            if os.getenv('AIGP_CONSOLE_SOURCE_REVISION') else {}}


def reference_template(stack_name: str, value: str):
    """Return the reference stack's CloudFormation template for a release value."""
    return {
        'AWSTemplateFormatVersion': '2010-09-09',
        'Description': 'AIGP reference adoption: release marker and encrypted queue data path.',
        'Resources': {
            'ReleaseMarker': {'Type': 'AWS::SSM::Parameter', 'Properties': {
                'Name': f'/aigp/console/{stack_name}/release', 'Type': 'String', 'Value': value,
                'Description': 'AIGP reference signed candidate release marker'}},
            'DataQueue': {'Type': 'AWS::SQS::Queue', 'Properties': {'QueueName': f'{stack_name}-data', 'SqsManagedSseEnabled': True, 'VisibilityTimeout': 45}},
        },
        'Outputs': {'QueueUrl': {'Value': {'Ref': 'DataQueue'}}, 'QueueArn': {'Value': {'Fn::GetAtt': ['DataQueue', 'Arn']}},
                    'ParameterName': {'Value': {'Ref': 'ReleaseMarker'}}},
    }


def run_reference_agent(value: str) -> str:
    """The reference workload: the SHA-256 hex digest of the input."""
    return hashlib.sha256(value.encode()).hexdigest()


def evaluate_reference():
    """Evaluate the reference workload against its fixed digest cases."""
    cases = (EvaluationCase(case_id='empty', input='', expected='e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'),
             EvaluationCase(case_id='abc', input='abc', expected='ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'))
    dataset = InMemoryDataset(DatasetManifest(name='reference-digest', version='1', case_ids=tuple(case.case_id for case in cases)), cases)
    trajectories = InMemoryTrajectories([TrajectoryEvidence(case_id=case.case_id, output=run_reference_agent(case.input)) for case in cases])
    run = EvaluationRunner([ExactMatchEvaluator()]).run(dataset, trajectories, budget=RegressionBudget(max_failure_rate=0, min_mean_score=1))
    return run_suite([run], suite='reference-digest@1')


class KmsApprovalIssuer:
    """Issues approval tokens signed with the Console approval KMS key."""
    def issue(self, document):
        """Sign the approval document with the Console approval key and return the token."""
        key = os.environ['AIGP_CONSOLE_APPROVAL_KEY']
        identity = boto3.client('sts').get_caller_identity()
        envelope = {'decision': document, 'issuer_principal': identity['Arn'],
                    'issuer_authentication_request': identity['ResponseMetadata']['RequestId']}
        response = boto3.client('kms').sign(KeyId=key, Message=hashlib.sha256(canonical(envelope)).digest(),
                                           MessageType='DIGEST', SigningAlgorithm='ECDSA_SHA_256')
        proof = {'envelope': envelope, 'signature': base64.b64encode(response['Signature']).decode(),
                 'sign_request_id': response['ResponseMetadata']['RequestId']}
        return key, canonical(proof).decode()


def approval_issuer_factory():
    """Return the KMS approval issuer."""
    return KmsApprovalIssuer()


def reference_stack_tags(environment):
    """The reference stack's tags, the same as host.py plan_tags gives it: the tag policy's required tags (one rule,
    hookup_flow.required_tags; aigp:environment from the environment data through the Console stack parameter) and the
    descriptive ones. CloudFormation replaces every stack tag on update and propagates them to the release parameter."""
    tags = {"aigp:layer": "application", "aigp:purpose": "reference",
            **required_tags(environment or None, "console-reference")}
    return tuple(CloudFormationInput(key=key, value=value) for key, value in sorted(tags.items()))


class ReferenceWorker:
    """The worker that certifies, plans, deploys and verifies the reference adoption."""
    def __init__(self):
        self.session = boto3.Session()
        self.region = os.environ['AWS_REGION']
        self.account = os.environ['AIGP_CONSOLE_ACCOUNT_ID']
        self.stack_name = os.environ['AIGP_CONSOLE_REFERENCE_STACK']
        self.role_arn = os.environ['AIGP_CONSOLE_REFERENCE_ROLE']
        self.tags = reference_stack_tags(os.environ['AIGP_CONSOLE_ENVIRONMENT'])
        self.bucket = os.environ['AIGP_CONSOLE_MANIFEST_BUCKET']
        self.release_key = os.environ['AIGP_CONSOLE_CANDIDATE_KEY']
        self.approval_key = os.environ['AIGP_CONSOLE_APPROVAL_KEY']

    def client(self, service):
        """Return a boto3 client for the service in the worker's Region."""
        return self.session.client(service, region_name=self.region)

    def target(self):
        """Return the authenticated target; refuse another account."""
        identity = self.client('sts').get_caller_identity()
        if identity['Account'] != self.account:
            raise ValueError('Worker authenticated to the wrong account')
        return DeploymentTarget(provider='aws', scope_ref=f'aws:aws:{self.account}', environment=ENVIRONMENT,
                                regions=(self.region,), principal_ref=identity['Arn'])

    def evidence(self, state, job, category, attributes, outcome='passed'):
        """Record an evidence projection for the job and return its reference."""
        ref = f'evidence:{uuid4()}'
        state.evidence[ref] = EvidenceProjection(evidence_ref=ref, journey_ref=job.journey_ref, category=category,
            outcome=outcome, producer='reference-adoption-worker', observed_at=utc_now(), attributes=attributes)
        record_event(state, job, f'{category}: {outcome}.', ref)
        return ref

    def certify(self, state, job, detail):
        """Certify the reference system from its CI detail; marketplace lineage is refused."""
        if detail.get('marketplace_lineage_snapshot'):
            raise ValueError('Reference CI cannot attest generated application source or marketplace lineage')
        system = state.systems[str(detail['system_ref'])]
        if system.system_ref != 'system:reference' or system.application_ref != APPLICATION:
            raise ValueError('The reference worker is the onboarding starting image (system:reference only); other use cases certify through GenericCertifier')
        if system.digest != detail['system_digest'] or system.control_profile_digest != detail['control_profile_digest']:
            raise ValueError('System inputs changed after CI submission')
        baseline = AgenticSystemManifest.model_validate(adoption_factory()['systems'][0])
        # A different composition requires an adopter-supplied test and worker implementation.
        if any(getattr(system, field) != getattr(baseline, field) for field in (
            "schema_version", "system_ref", "application_ref", "environment", "agents", "edges",
            "entry_boundaries", "output_contract_refs", "evaluation_profile_refs", "runtime_requirements",
        )):
            raise ValueError('Reference CI cannot certify an unsupported composition')
        validation = BuildService(state).validate(system.system_ref)
        if not validation.valid:
            raise ValueError('Active Control binding failed validation')
        profile = state.profiles.get(system.control_profile_ref)
        baseline_profile = ControlProfileManifest.model_validate(adoption_factory()['control_profiles'][0])
        if not profile or any(getattr(profile, field) != getattr(baseline_profile, field)
                              for field in ControlProfileManifest.model_fields
                              if field not in {"profile_id", "version"}):
            raise ValueError('Reference worker cannot certify unsupported governance bindings')
        if not profile or (profile.ci_profile_ref, profile.cd_profile_ref, profile.deployment_profile_ref) != (
            'ci:reference@1', 'cd:reviewed@1', 'deployment:reviewed@1',
        ) or detail['ci_profile_ref'] != profile.ci_profile_ref:
            raise ValueError('Reference worker cannot certify unsupported AIGP profile bindings')
        expected_source = os.environ.get('AIGP_CONSOLE_SOURCE_REVISION')
        if not expected_source or detail.get('source_revision') != expected_source:
            raise ValueError('Reference CI requires its exact configured source revision')
        graph = InfrastructureReferenceGraph(producers=(ReferenceProducer(owner='reference', key='reference.marker'),
                                                       ReferenceProducer(owner='reference', key='reference.queue')),
                                             consumers=(ReferenceConsumer(owner='verification', key='reference.marker'),
                                                        ReferenceConsumer(owner='verification', key='reference.queue')))
        report = validate_reference_graph(graph)
        if not report.passed:
            raise ValueError('Deployment reference graph validation failed')
        suite = evaluate_reference()
        evidence = self.evidence(state, job, 'CI evaluation', suite.model_dump(mode='json'))
        contract_ref = self.evidence(state, job, 'Testing reference contract', asdict(report))
        candidate_ref = f'candidate-{uuid4()}'
        setup_evidence = []
        if detail.get('build_setup_digest'):
            from aigp_console_api.operations_contracts import BuildSetup
            setup = BuildSetup.model_validate(detail['build_setup'])
            if (setup.runtime_ref != 'runtime:python@1' or setup.sdk_ref != 'sdk:aigp-python@0.2.1'
                or setup.orchestration_ref != 'orchestration:reference-digest@1' or setup.identity_ref != 'identity:worker@1'
                or not set(setup.required_gate_refs).issubset({'ci:reference@1', 'reference.contract'})
                or setup.evaluation_profile_refs != ('evaluation:reference@1',)):
                raise ValueError('Reference CI cannot certify unsupported Build delivery choices')
            for ref in setup.required_gate_refs:
                setup_evidence.append(self.evidence(state, job, 'Selected CI gate',
                    {'gate_ref': ref, 'build_setup_digest': setup.digest, 'reference_contract_evidence_ref': contract_ref}))
            for ref in setup.evaluation_profile_refs:
                setup_evidence.append(self.evidence(state, job, 'Selected evaluation',
                    {'evaluation_profile_ref': ref, 'build_setup_digest': setup.digest, 'evaluation_evidence_ref': evidence}))
        if detail.get('owner_configuration_digest'):
            from aigp_console_api.control_configuration import validate_certification_configuration
            validate_certification_configuration(detail.get('owner_configurations'),
                detail['owner_configuration_digest'], system.application_ref)
            setup_evidence.append(self.evidence(state, job, 'Owner configuration schema integrity',
                {'owner_configuration_digest': detail['owner_configuration_digest'],
                 'configuration_effect': 'reviewed-intent-schema', 'provider_applied': False}))
        artifact = {'system': system.model_dump(mode='json'), 'template': reference_template(self.stack_name, candidate_ref),
                    'source_revision': os.environ['AIGP_CONSOLE_SOURCE_REVISION'], 'submitted_source_ref': str(detail['source_revision'])}
        if detail.get('build_setup_digest'):
            artifact['build_setup_digest'] = detail['build_setup_digest']
            artifact['build_setup'] = detail['build_setup']
        if detail.get('owner_configuration_digest'):
            artifact['owner_configuration_digest'] = detail['owner_configuration_digest']
            artifact['owner_configurations'] = detail['owner_configurations']
            artifact['owner_configuration_effect'] = 'reviewed-intent-schema; provider effects are adopter-owned'
        artifact_digest = review_digest(artifact)
        owner = produce_release_candidate(candidate_id=candidate_ref, source_revision=os.environ['AIGP_CONSOLE_SOURCE_REVISION'],
            policy=ReleaseGatePolicy(policy_id=str(detail['ci_profile_ref']), checks=(CICheck(check_id='reference.contract', description='Required reference graph checks'),)),
            artifacts=(ArtifactEvidence(artifact_id='reference-deployable', kind='manifest', digest=artifact_digest, media_type='application/json'),),
            checks=(CheckEvidence(check_id='reference.contract', status=CheckStatus.PASSED, summary='Testing owner validated the reference graph'),),
            evaluation=evaluation_evidence_from_suite(suite))
        payload = {'artifact': artifact, 'owner_candidate': owner.model_dump(mode='json'), 'artifact_digest': artifact_digest}
        signature = self.client('kms').sign(KeyId=self.release_key, Message=hashlib.sha256(canonical(payload)).digest(),
                                           MessageType='DIGEST', SigningAlgorithm='ECDSA_SHA_256')['Signature']
        key = f'candidates/{candidate_ref}.json'
        response = self.client('s3').put_object(Bucket=self.bucket, Key=key, IfNoneMatch='*',
            Body=canonical({'payload': payload, 'signature': base64.b64encode(signature).decode()}), ContentType='application/json')
        object_ref = f"s3://{self.bucket}/{key}?versionId={response['VersionId']}"
        return ReleaseCandidate(candidate_ref=candidate_ref, release_id=candidate_ref, system_ref=system.system_ref,
            system_digest=system.digest, control_profile_ref=system.control_profile_ref, control_profile_digest=system.control_profile_digest,
            source_revision=os.environ['AIGP_CONSOLE_SOURCE_REVISION'], signature_ref=self.release_key, ci_profile_ref=str(detail['ci_profile_ref']),
            state='certified', evidence_refs=(evidence, contract_ref, *setup_evidence), created_at=utc_now(), artifact_ref=object_ref,
            artifact_digest=artifact_digest, build_setup_digest=detail.get('build_setup_digest'))

    def artifact(self, candidate):
        """Return the signed candidate artifact; refuse another signer or a missing artifact."""
        if candidate.signature_ref != self.release_key or not candidate.artifact_ref:
            raise ValueError('Candidate signature authority differs from the configured adopter')
        key = f'candidates/{candidate.candidate_ref}.json'
        prefix = f's3://{self.bucket}/{key}?versionId='
        if not candidate.artifact_ref.startswith(prefix):
            raise ValueError('Candidate artifact does not bind the authorized bucket and exact version')
        version = candidate.artifact_ref.removeprefix(prefix)
        document = json.loads(self.client('s3').get_object(Bucket=self.bucket, Key=key, VersionId=version)['Body'].read())
        payload = document['payload']
        verified = self.client('kms').verify(KeyId=self.release_key, Message=hashlib.sha256(canonical(payload)).digest(),
            MessageType='DIGEST', SigningAlgorithm='ECDSA_SHA_256', Signature=base64.b64decode(document['signature']))
        if not verified['SignatureValid'] or review_digest(payload['artifact']) != candidate.artifact_digest:
            raise ValueError('Candidate signed artifact verification failed')
        from agentic_harness_delivery.ci import ReleaseCandidate as OwnerCandidate
        if payload['artifact'].get('build_setup_digest') != candidate.build_setup_digest:
            raise ValueError('Candidate Build setup is not bound to its signed artifact')
        if payload['artifact'].get('owner_configuration_digest') != candidate.owner_configuration_digest:
            raise ValueError('Candidate owner configuration is not bound to its signed artifact')
        if payload['artifact'].get('marketplace_lineage_snapshot', {}) != candidate.marketplace_lineage_snapshot:
            raise ValueError('Candidate marketplace lineage is not bound to its signed artifact')
        if candidate.owner_configuration_digest:
            from aigp_console_api.control_configuration import validate_certification_configuration
            snapshot = payload['artifact'].get('owner_configurations')
            validate_certification_configuration(snapshot, candidate.owner_configuration_digest, APPLICATION)
            if snapshot != candidate.owner_configuration_snapshot:
                raise ValueError('Candidate owner configuration snapshot differs from its signed artifact')
        if candidate.build_setup_digest is not None:
            from aigp_console_api.contracts import BuildSetupSnapshot
            from aigp_console_api.services import _digest
            snapshot = BuildSetupSnapshot.model_validate(payload['artifact']['build_setup'])
            values = snapshot.model_dump(mode='json', exclude={'version', 'digest', 'updated_at', 'updated_by_ref'})
            if (snapshot.digest != candidate.build_setup_digest or _digest(values) != snapshot.digest
                or snapshot.system_ref != candidate.system_ref
                or (candidate.build_setup_snapshot is not None and snapshot != candidate.build_setup_snapshot)):
                raise ValueError('Candidate Build setup snapshot differs from its signed artifact')
        owner = OwnerCandidate.model_validate(payload['owner_candidate'])
        system = AgenticSystemManifest.model_validate(payload['artifact']['system'])
        if owner.candidate_id != candidate.candidate_ref or owner.source_revision != candidate.source_revision or system.digest != candidate.system_digest or system.control_profile_digest != candidate.control_profile_digest or owner.artifacts[0].digest != candidate.artifact_digest:
            raise ValueError('Candidate projection differs from its signed release')
        return payload['artifact']

    def request(self, artifact):
        """Return the CloudFormation review request for the candidate artifact."""
        return CloudFormationReviewRequest(stack_name=self.stack_name, region=self.region,
            template_body=canonical(artifact['template']).decode(), role_arn=self.role_arn, tags=self.tags)

    def plan(self, request, intent):
        """Return the deployment plan bound to the review intent."""
        resource = ResourceRef(resource_id='reference-stack', kind=ResourceKind.CLOUDFORMATION_STACK, name=self.stack_name,
            region=self.region, config_ref='reference.stack', metadata={'deployment_inputs_digest': request.digest})
        return bind_review_intent(build_deployment_plan(ResourceInventory(application_id=APPLICATION, resources=(resource,))), intent)

    def readiness(self, requirement, target, *, now, state=None, candidate=None):
        """Return the observed result of one readiness check on the target."""
        observed = self.target()
        if requirement.check_id == 'reference:active-control-binding':
            activation = state.activations.get(APPLICATION) if state else None
            passed = bool(candidate and activation and observed == target
                          and activation.profile_ref == candidate.control_profile_ref
                          and activation.digest == candidate.control_profile_digest)
            return ReadinessReport(
                check_id=requirement.check_id, target=target, outcome='passed' if passed else 'failed', observed_at=now,
                evidence=ReviewReference(ref=f'control-activation:{APPLICATION}',
                    digest=review_digest(activation.model_dump(mode='json') if activation else {'missing': True})),
            )
        if requirement.check_id != 'reference:authenticated-stable-stack':
            raise ValueError('Unknown reference readiness requirement')
        stack = self.client('cloudformation').describe_stacks(StackName=self.stack_name)['Stacks'][0]
        passed = observed == target and stack['StackStatus'] in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'} and stack.get('RoleARN') == self.role_arn
        return ReadinessReport(check_id=requirement.check_id, target=target, outcome='passed' if passed else 'failed', observed_at=utc_now(),
            evidence=ReviewReference(ref=stack['StackId'], digest=review_digest({'status': stack['StackStatus'], 'role': stack.get('RoleARN')})))

    def prepare(self, state, review):
        """Prepare the deployment review for the reference target; refuse another target."""
        if review.target_ref != TARGET_REF or review.environment != ENVIRONMENT:
            raise ValueError('Unsupported reference target')
        job = state.jobs[review.job_ref]
        candidate = state.candidates[review.candidate_ref]
        artifact = self.artifact(candidate)
        request = self.request(artifact)
        intent = DeploymentReviewIntent(release=ReviewReference(ref=candidate.artifact_ref, digest=candidate.artifact_digest),
            target=self.target(), verification=ReviewReference(ref='reference:ssm+sqs-roundtrip@1', digest=review_digest({'release': candidate.release_id, 'checks': ['marker', 'queue-roundtrip']})),
            recovery=ReviewReference(ref='reference:reconcile-then-new-review@1', digest=review_digest({'stack': self.stack_name, 'policy': 'retain-failed-evidence;reconcile-before-retry'})),
            requirements=(ReadinessRequirement(check_id='reference:authenticated-stable-stack', max_age_seconds=120),
                          ReadinessRequirement(check_id='reference:active-control-binding', max_age_seconds=120)))
        plan = self.plan(request, intent)
        def journal(baseline, name):
            ref = f'preparation:{review.review_ref}'
            if not put_once(state.worker_documents, ref, WorkerDocument(document_ref=ref, attributes={'baseline': baseline.model_dump(mode='json'), 'change_set_name': name, 'request': request.model_dump(mode='json')})):
                raise ValueError('Preparation already exists and requires reconciliation')
        adapter = CloudFormationReviewAdapter(request, intent.target, session=self.session, record_preparation=journal)
        reports = tuple(self.readiness(requirement, intent.target, now=utc_now(), state=state, candidate=candidate) for requirement in intent.requirements)
        previews = (adapter.prepare(plan.steps[0], now=utc_now()),)
        stamp = utc_now()
        receipt = DeploymentReviewReceipt(receipt_id=review.review_ref, intent_plan_digest=plan_digest(plan), application_id=APPLICATION,
            intent=intent, readiness=reports, previews=previews, created_at=stamp, expires_at=stamp + timedelta(minutes=20))
        bound = bind_review_receipt(plan, receipt, now=stamp)
        evidence = self.evidence(state, job, 'Prepared provider effects', {'plan_digest': plan_digest(bound), 'receipt': receipt.model_dump(mode='json')})
        return review.model_copy(update={'state': 'ready', 'plan_digest': plan_digest(bound), 'expires_at': receipt.expires_at,
                                       'receipt': receipt.model_dump(mode='json'), 'evidence_refs': (*candidate.evidence_refs, evidence)})

    def approval_principal(self, approval, approved_payload):
        """Verify the approval proof; return the principal ARN that recorded it and the request id that proves it."""
        issuer_role = os.environ['AIGP_CONSOLE_APPROVAL_ISSUER_ROLE']
        proof = json.loads(approval.proof)
        if approval.issuer_ref == DEMO_ISSUER_REF:
            # The demo profile's unsigned issuer (hardening.toml); verify_demo_approval refuses it outside demo mode.
            # No KMS signature names a session, so the recorder is the Console API role that stores the approval.
            verify_demo_approval(approval.issuer_ref, proof, approved_payload)
            return issuer_role, approval.authentication_request_ref
        envelope = proof['envelope']
        role_name = issuer_role.rsplit('/', 1)[-1]
        issuer_prefix = f'arn:aws:sts::{self.account}:assumed-role/{role_name}/'
        if envelope['decision'] != approved_payload or not envelope['issuer_principal'].startswith(issuer_prefix) or not envelope['issuer_authentication_request']:
            raise ValueError('Approval is not bound to the authenticated Console issuer and actor')
        if approval.issuer_ref != self.approval_key or not self.client('kms').verify(KeyId=self.approval_key,
            Message=hashlib.sha256(canonical(envelope)).digest(), MessageType='DIGEST',
            SigningAlgorithm='ECDSA_SHA_256', Signature=base64.b64decode(proof['signature']))['SignatureValid']:
            raise ValueError('Approval issuer proof failed')
        return envelope['issuer_principal'], proof['sign_request_id']

    def execute(self, state, review, approval):
        """Execute the approved deployment review."""
        job = state.jobs[review.job_ref]
        receipt = DeploymentReviewReceipt.model_validate(review.receipt)
        candidate = state.candidates[review.candidate_ref]
        artifact = self.artifact(candidate)
        if receipt.intent.release.ref != candidate.artifact_ref or receipt.intent.release.digest != candidate.artifact_digest:
            raise ValueError('Receipt does not bind the signed candidate')
        request = self.request(artifact)
        intent_plan = self.plan(request, receipt.intent)
        plan = bind_review_receipt(intent_plan, receipt, now=utc_now())
        if plan_digest(plan) != review.plan_digest or approval.plan_digest != review.plan_digest:
            raise ValueError('Approved plan changed')
        approved_payload = approval.model_dump(mode='json', exclude={'issuer_ref', 'proof'})
        issuer_arn, approval_request_id = self.approval_principal(approval, approved_payload)
        if approval.expires_at <= utc_now() or approval.review_ref != review.review_ref:
            raise ValueError('Approval is stale or bound to another review')
        adapter = CloudFormationReviewAdapter(request, receipt.intent.target, session=self.session)
        identity = self.client('sts').get_caller_identity()
        owner_approval = ChangeApprovalEvidence(approval_id=approval.approval_ref, change_ref=review.review_ref,
            approved_by_principal_arn=issuer_arn, executor_principal_arn=receipt.intent.target.principal_ref,
            plan_digest=review.plan_digest, account_id=self.account, environment=ENVIRONMENT, application_id=APPLICATION,
            resource_ids=('reference-stack',), approved_at=approval.approved_at, expires_at=approval.expires_at,
            cloudtrail_request_id=approval_request_id, approver_authentication_request_id=approval.authentication_request_ref)
        # This explicit adopter bridge represents the authenticated OIDC actor's signed
        # decision through its trusted AWS issuer. The actor remains in Console evidence.
        context = AuthorizationContext(principal_ref='worker:reference', principal_arn=identity['Arn'], account_id=self.account,
            environment=ENVIRONMENT, change_ref=review.review_ref, authentication_request_id=identity['ResponseMetadata']['RequestId'],
            trace_id=job.journey_ref, workload_ref='reference-adoption', reason='Authenticated Console approval of the exact reviewed plan')
        worker = self
        class Authorizer:
            def authorize(self, action, resource, context):
                return str(action) == 'deploy' and resource.name == worker.stack_name and resource.resource_id == 'reference-stack' and context.account_id == worker.account and context.environment == ENVIRONMENT
        class Evidence:
            def emit(self, event):
                worker.evidence(state, job, 'Delivery lifecycle', asdict(event), outcome=event.status.value)
        class Health:
            def ready(self, resource, context):
                stack = worker.client('cloudformation').describe_stacks(StackName=resource.name)['Stacks'][0]
                if stack['StackStatus'] not in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'}:
                    raise ValueError('Stack did not stabilize')
            def drain(self, resource, context):
                raise ValueError('Reference deployment has no serving traffic drain')
        class Config:
            def resolve(self, reference):
                if reference != 'reference.stack':
                    raise ValueError('Unknown reference')
                return worker.stack_name
        class Iam:
            def delete_role(self, *args):
                raise ValueError('Role deletion is outside reference deployment authority')
        class Approval:
            def verify(self, *args):
                return owner_approval
        class Readiness:
            def check(self, requirement, target, *, now):
                return worker.readiness(requirement, target, now=now, state=state, candidate=candidate)
        # Take the lease only now: a failure above changed no provider state and leaves the target free. From here a
        # change set may run, so a failure keeps the lease until the next attempt finds this review terminal and the
        # stack settled (environment_lease).
        lease = self.environment_lease(state, review)
        result = DeploymentEngine(CloudFormationReviewedExecutor(adapter, receipt), profile=reviewed_profile(),
            authorizer=Authorizer(), evidence=Evidence(), health=Health(), config=Config(), iam=Iam(), approval=Approval(),
            review=receipt, preview=adapter, readiness=Readiness()).execute(plan, context)
        if result.status.value != 'succeeded':
            raise ValueError('Delivery execution did not succeed')
        verified = self.verify_data_path(candidate.release_id)
        verification_ref = self.evidence(state, job, 'Post-deployment data path', verified)
        stamp = utc_now()
        state.health['reference:data-path'] = HealthProjection(
            component_ref='reference:data-path', scope_ref=ENVIRONMENT, status='healthy',
            application_ref=review.application_ref, candidate_ref=review.candidate_ref,
            target_ref=review.target_ref, deployment_ref=review.review_ref,
            facets={'release-marker': 'passed', 'queue-roundtrip': 'passed', 'required-evaluation': 'passed'},
            observed_at=stamp, expires_at=stamp + timedelta(minutes=5),
        )
        adapter.discard(receipt.previews[0])
        leases.release(state.worker_documents, lease)
        return review.model_copy(update={'state': 'verified', 'evidence_refs': (*review.evidence_refs, verification_ref)})

    def environment_lease(self, state, review):
        """T8: an expired lease is freed only after the stack shows no operation in progress."""
        def settled(_lease):
            try:
                status = self.client('cloudformation').describe_stacks(StackName=self.stack_name)['Stacks'][0]['StackStatus']
            except ClientError as error:
                return 'does not exist' in str(error)
            return not status.endswith('_IN_PROGRESS')
        def lease_digest(plan):
            return 'sha256:' + hashlib.sha256(plan.encode()).hexdigest()

        def holder_settled(holder):
            # The holder ended (its review failed or verified) and its stack is not changing; unknown keeps it refused.
            owners = [item for item in state.deployment_reviews.values() if item.target_ref == review.target_ref
                      and item.plan_digest and lease_digest(item.plan_digest) == holder.kit_digest]
            return bool(owners) and all(item.state in {'failed', 'verified'} for item in owners) and settled(holder)
        clock = SystemClock()
        leases.reconcile(state.worker_documents, use_case_ref=review.target_ref, stage=ENVIRONMENT, clock=clock,
                         provider_settled=settled)
        try:
            return leases.acquire(state.worker_documents, use_case_ref=review.target_ref, stage=ENVIRONMENT,
                                  kit_digest=lease_digest(review.plan_digest), release_seq=1, attempt_seq=1,
                                  clock=clock, ttl=timedelta(hours=1), holder_settled=holder_settled)
        except leases.LeaseRefused as error:
            raise ValueError('Target is locked by a running execution or a changing stack; wait for it to finish '
                             'or the stack to settle, then prepare a new review') from error

    def verify_data_path(self, release_id):
        """Check the stack outputs carry the release and its data path works."""
        stack = self.client('cloudformation').describe_stacks(StackName=self.stack_name)['Stacks'][0]
        outputs = {item['OutputKey']: item['OutputValue'] for item in stack['Outputs']}
        value = self.client('ssm').get_parameter(Name=outputs['ParameterName'])['Parameter']['Value']
        if value != release_id:
            raise ValueError('Live release marker differs from the certified release')
        sqs = self.client('sqs')
        attributes = sqs.get_queue_attributes(QueueUrl=outputs['QueueUrl'], AttributeNames=['SqsManagedSseEnabled', 'VisibilityTimeout'])['Attributes']
        if attributes != {'SqsManagedSseEnabled': 'true', 'VisibilityTimeout': '45'}:
            raise ValueError('Live queue configuration differs from reviewed inputs')
        body = json.dumps({'release_id': release_id, 'probe': str(uuid4())})
        sent = sqs.send_message(QueueUrl=outputs['QueueUrl'], MessageBody=body)
        received = sqs.receive_message(QueueUrl=outputs['QueueUrl'], WaitTimeSeconds=10, MaxNumberOfMessages=10)
        matches = [item for item in received.get('Messages', []) if item['Body'] == body and item['MessageId'] == sent['MessageId']]
        if len(matches) != 1:
            raise ValueError('Required live queue roundtrip failed')
        sqs.delete_message(QueueUrl=outputs['QueueUrl'], ReceiptHandle=matches[0]['ReceiptHandle'])
        return {'stack_id': stack['StackId'], 'release_marker': value, 'queue_attributes': attributes,
                'message_id': sent['MessageId'], 'roundtrip': 'passed', 'evaluations': evaluate_reference().model_dump(mode='json')}


def worker_factory():
    """Return the reference worker."""
    return ReferenceWorker()


def _remaining_execution_seconds(context):
    """Bind the provider's real invocation budget, never a configured timeout."""
    getter = getattr(context, "get_remaining_time_in_millis", None)
    if not callable(getter):
        return None

    def remaining():
        milliseconds = getter()
        if type(milliseconds) is not int or milliseconds < 0:
            raise ValueError("Provider execution budget must be nonnegative milliseconds")
        return milliseconds / 1000

    return remaining


def handler(event, context):
    """Lambda entry point for the reference worker."""
    from aigp_console_api.adoption import apply_configured_adoption

    state = state_from_environment()
    apply_configured_adoption(state, seed_persisted=False)
    worker = ConsoleWorker(state, load_extension('AIGP_CONSOLE_WORKER_FACTORY'))
    failed = []
    for record in event['Records']:
        try:
            command = json.loads(record['body'])
            if command["detail-type"] == "aigp.console.onboarding.requested":
                from aigp_console_api.onboarding.executor import (
                    OnboardingExecutor,
                    execution_budget,
                )
                from aigp_console_api.onboarding.service import service_from_environment

                service = service_from_environment(state)
                executor = OnboardingExecutor(service)
                detail = command["detail"]
                if "reconciliation_ref" in detail:
                    from aigp_console_api.onboarding_contracts import ReconciliationOutbox

                    # A delivery/callback cannot invent a reconcile request.
                    requested = service.repository.get(detail["scope_ref"], "reconcile-outbox",
                                                       detail["reconciliation_ref"], ReconciliationOutbox)
                    if (requested is None or requested.operation_ref != detail["operation_ref"]
                            or requested.expected_operation_revision != detail["expected_revision"]
                            or requested.mode != detail["mode"]):
                        raise ValueError("Reconciliation payload lacks its durable request")
                    with execution_budget(_remaining_execution_seconds(context)):
                        executor.reconcile(
                            detail["scope_ref"], detail["operation_ref"],
                            expected_revision=detail["expected_revision"], mode=detail["mode"],
                        )
                else:
                    with execution_budget(_remaining_execution_seconds(context)):
                        executor.run(detail["scope_ref"], detail["operation_ref"])
            else:
                worker.handle(command['detail-type'], command['detail'])
        except Exception:
            logging.getLogger(__name__).exception("Console worker command failed")
            failed.append({'itemIdentifier': record['messageId']})
    return {'batchItemFailures': failed}
