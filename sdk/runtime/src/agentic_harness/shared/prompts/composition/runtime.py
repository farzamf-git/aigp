"""Runtime prompt assembly over an already-authorized context view."""

from __future__ import annotations

import hashlib
from typing import Protocol, runtime_checkable

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.prompts.artifacts.models import PromptArtifact
from agentic_harness.shared.prompts.composition.budgets import PromptBudgetPolicy


@runtime_checkable
class RuntimeContextSection(Protocol):
    """Structural view of one compiled context slot."""

    name: str
    text: str
    estimated_tokens: int


@runtime_checkable
class RuntimeContextView(Protocol):
    """Structural view implemented by the Context Compiler result."""

    sections: tuple[RuntimeContextSection, ...]
    view_ref: str
    digest: str


class PromptSlotSpec(ImmutableSchema):
    """Declare where one compiled context slot belongs."""

    context_slot: str = Field(min_length=1, max_length=128)
    marker: str | None = Field(default=None, min_length=1, max_length=256)
    heading: str | None = Field(default=None, min_length=1, max_length=256)
    required: bool = True
    append_if_missing: bool = False


class CompiledPrompt(ImmutableSchema):
    """Immutable runtime prompt with a stable cacheable prefix."""

    name: str
    version: str
    text: str = Field(repr=False)
    sha256: str
    source_prompt_ref: str
    context_view_ref: str
    context_digest: str
    cacheable_prefix: str = Field(repr=False)
    dynamic_context: str = Field(repr=False)
    slot_names: tuple[str, ...]
    estimated_tokens: int = Field(ge=0)


def compile_runtime_prompt(
    prompt: PromptArtifact,
    context: RuntimeContextView,
    slots: tuple[PromptSlotSpec, ...],
    *,
    separator: str = "\n\n",
    quality_policy: PromptBudgetPolicy | None = None,
) -> CompiledPrompt:
    """Insert authorized context into declared slots and check the final text.

    The static prompt remains the ``cacheable_prefix``. Dynamic identity and
    context are always kept after that prefix unless the prompt explicitly
    declares a marker.
    """

    section_by_name = {section.name: section for section in context.sections}
    text = prompt.text
    appended: list[str] = []
    rendered_names: list[str] = []
    for slot in slots:
        section = section_by_name.get(slot.context_slot)
        if section is None:
            if slot.required:
                raise ValueError(f"required compiled context slot is missing: {slot.context_slot}")
            continue
        rendered = section.text
        if slot.heading:
            rendered = f"{slot.heading}\n{rendered}"
        marker = slot.marker or f"{{{{context:{slot.context_slot}}}}}"
        if marker in text:
            text = text.replace(marker, rendered)
        elif slot.append_if_missing:
            appended.append(rendered)
        else:
            raise ValueError(
                f"prompt {prompt.ref} does not declare marker {marker!r} "
                f"for context slot {slot.context_slot!r}"
            )
        rendered_names.append(slot.context_slot)
    if appended:
        text = separator.join((text, *appended))
    if quality_policy is not None:
        quality_policy.enforce(text)
    dynamic_context = separator.join(
        section_by_name[name].text for name in rendered_names if name in section_by_name
    )
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return CompiledPrompt(
        name=prompt.name,
        version=prompt.version,
        text=text,
        sha256=digest,
        source_prompt_ref=prompt.ref,
        context_view_ref=context.view_ref,
        context_digest=context.digest,
        cacheable_prefix=prompt.text,
        dynamic_context=dynamic_context,
        slot_names=tuple(rendered_names),
        estimated_tokens=max(1, (len(text) + 3) // 4),
    )


__all__ = [
    "CompiledPrompt",
    "PromptSlotSpec",
    "RuntimeContextSection",
    "RuntimeContextView",
    "compile_runtime_prompt",
]
