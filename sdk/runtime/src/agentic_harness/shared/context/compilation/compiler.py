"""Two-stage governed context compiler."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from datetime import UTC, datetime

from agentic_harness.shared.context.contracts import (
    CompiledContextSection,
    CompiledContextView,
    ContextAuthorizer,
    ContextCompilationEvidence,
    ContextCompilationPlan,
    ContextContentScanner,
    ContextFragment,
)
from agentic_harness.shared.context.evidence import ContextEvidenceHook
from agentic_harness.shared.context.tactics import ContextTactic, builtin_tactics


class ContextCompilationError(ValueError):
    """Compilation failed closed at an authorization or contract boundary."""

    def __init__(self, reason_code: str, detail: str) -> None:
        super().__init__(detail)
        self.reason_code = reason_code


class ContextCompiler:
    """Authorize first, then optimize, then validate the final view."""

    def __init__(
        self,
        *,
        tactics: Iterable[ContextTactic] = (),
        authorizer: ContextAuthorizer | None = None,
        scanner: ContextContentScanner | None = None,
        evidence_hook: ContextEvidenceHook | None = None,
    ) -> None:
        all_tactics = (*builtin_tactics(), *tuple(tactics))
        self._tactics = {tactic.name: tactic for tactic in all_tactics}
        self._authorizer = authorizer
        self._scanner = scanner
        self._evidence_hook = evidence_hook

    def compile(
        self,
        plan: ContextCompilationPlan,
        fragments: Iterable[ContextFragment],
        *,
        now: datetime | None = None,
    ) -> CompiledContextView:
        """Compile an authorized, bounded, deterministic destination view."""

        candidates = tuple(fragments)
        destination = plan.manifest.destination
        if len(candidates) > destination.max_fragments:
            return self._fail(plan, candidates, "fragment_limit_exceeded")
        current_time = now or datetime.now(UTC)
        authorized: list[ContextFragment] = []
        for fragment in candidates:
            reason = self._boundary_rejection(plan, fragment, current_time)
            if reason is not None:
                if plan.fail_closed:
                    return self._fail(plan, candidates, reason)
                continue
            authorized.append(fragment)

        # Security/correctness stage is mandatory and cannot be removed by a profile.
        output = tuple(authorized)
        dropped = len(candidates) - len(output)
        transformed = 0
        for mandatory in ("deduplicate_supersession", "structured_projection"):
            result = self._tactics[mandatory].apply(
                output,
                destination,
                _mandatory_spec(mandatory),
            )
            output = result.fragments
            dropped += result.dropped
            transformed += result.transformed

        # Relevance/efficiency stage is application-selectable and extensible.
        tactic_names: list[str] = ["deduplicate_supersession", "structured_projection"]
        for spec in plan.tactics:
            if not spec.enabled or spec.name in tactic_names:
                continue
            tactic = self._tactics.get(spec.name)
            if tactic is None:
                return self._fail(plan, candidates, "unknown_tactic")
            result = tactic.apply(output, destination, spec)
            output = result.fragments
            dropped += result.dropped
            transformed += result.transformed
            tactic_names.append(spec.name)

        sections, serialized_bytes, estimated_tokens, digest = _render_sections(output)
        if serialized_bytes > destination.max_serialized_bytes:
            return self._fail(plan, candidates, "serialized_bytes_exceeded")
        if estimated_tokens > destination.max_estimated_tokens:
            return self._fail(plan, candidates, "estimated_tokens_exceeded")

        evidence = ContextCompilationEvidence(
            plan_id=plan.plan_id,
            plan_version=plan.version,
            profile=plan.profile,
            destination=destination.component,
            outcome="succeeded",
            input_fragments=len(candidates),
            output_fragments=len(output),
            dropped_fragments=dropped,
            transformed_fragments=transformed,
            output_bytes=serialized_bytes,
            output_tokens=estimated_tokens,
            tactic_names=tuple(tactic_names),
            references=plan.manifest.evidence_references,
        )
        self._emit(evidence)
        return CompiledContextView(
            plan_id=plan.plan_id,
            plan_version=plan.version,
            profile=plan.profile,
            destination=destination.component,
            sections=sections,
            digest=digest,
            serialized_bytes=serialized_bytes,
            estimated_tokens=estimated_tokens,
            evidence=evidence,
        )

    def _boundary_rejection(
        self,
        plan: ContextCompilationPlan,
        fragment: ContextFragment,
        now: datetime,
    ) -> str | None:
        manifest = plan.manifest
        destination = manifest.destination
        if fragment.slot not in destination.allowed_slots:
            return "slot_not_allowed"
        if fragment.source.kind not in manifest.allowed_source_kinds:
            return "source_not_allowed"
        if not destination.accepts_trust(fragment.trust):
            return "insufficient_trust"
        if fragment.valid_until is not None and fragment.valid_until < now:
            return "fragment_expired"
        if not fragment.sensitivity.issubset(destination.allowed_sensitivity):
            return "sensitivity_not_allowed"
        if self._scanner is not None and self._scanner.violations(fragment):
            return "content_scan_failed"
        if manifest.require_authorization:
            if self._authorizer is None:
                return "authorizer_unconfigured"
            if not self._authorizer.authorize(manifest, fragment):
                return "authorization_denied"
        return None

    def _fail(
        self,
        plan: ContextCompilationPlan,
        fragments: tuple[ContextFragment, ...],
        reason_code: str,
    ) -> CompiledContextView:
        evidence = ContextCompilationEvidence(
            plan_id=plan.plan_id,
            plan_version=plan.version,
            profile=plan.profile,
            destination=plan.manifest.destination.component,
            outcome="failed",
            input_fragments=len(fragments),
            output_fragments=0,
            dropped_fragments=0,
            transformed_fragments=0,
            output_bytes=0,
            output_tokens=0,
            tactic_names=tuple(spec.name for spec in plan.tactics if spec.enabled),
            reason_code=reason_code,
            references=plan.manifest.evidence_references,
        )
        self._emit(evidence)
        raise ContextCompilationError(
            reason_code,
            f"context compilation failed closed: {reason_code}",
        )

    def _emit(self, evidence: ContextCompilationEvidence) -> None:
        if self._evidence_hook is None:
            return
        try:
            self._evidence_hook.record(evidence)
        except Exception:  # noqa: BLE001 - evidence is never on the decision path.
            return


def _mandatory_spec(name: str):
    from agentic_harness.shared.context.contracts import ContextTacticSpec

    return ContextTacticSpec(name=name)


def _render_sections(
    fragments: tuple[ContextFragment, ...],
) -> tuple[tuple[CompiledContextSection, ...], int, int, str]:
    by_slot: dict[str, list[ContextFragment]] = {}
    for fragment in fragments:
        by_slot.setdefault(fragment.slot, []).append(fragment)
    sections: list[CompiledContextSection] = []
    for slot, items in by_slot.items():
        values = [item.content for item in items]
        rendered_value = values[0] if len(values) == 1 else values
        text = (
            rendered_value
            if isinstance(rendered_value, str)
            else json.dumps(
                rendered_value,
                default=str,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
        )
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        sections.append(
            CompiledContextSection(
                name=slot,
                text=text,
                fragment_ids=tuple(item.fragment_id for item in items),
                source_kinds=tuple(dict.fromkeys(item.source.kind for item in items)),
                estimated_tokens=max(1, math.ceil(len(text) / 4)),
                digest=digest,
            )
        )
    payload = json.dumps(
        {section.name: section.text for section in sections},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return (
        tuple(sections),
        len(payload.encode("utf-8")),
        max(0, math.ceil(len(payload) / 4)),
        hashlib.sha256(payload.encode("utf-8")).hexdigest(),
    )


__all__ = ["ContextCompilationError", "ContextCompiler"]
