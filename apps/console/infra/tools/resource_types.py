"""The resource types each IAM action authorizes, from a pinned slice of the AWS service reference (IAM module).

An action whose required resource types are several (AppConfig CreateHostedConfigurationVersion: application* and
configurationprofile*) is authorized on each of them, so a grant must name an ARN of every one (np, 2026-11-12: the
control bundle outbox held the configuration profile ARN only and got AccessDenied on the application). The other
listed types are alternatives (Bedrock InvokeModel on a model or a profile; TagResource on any taggable type): a
grant names at least one. ``iam-catalog/service-reference.json`` holds, for every action our templates and IAM
manifests name, the resource types the service reference JSON lists, the ones the Service Authorization Reference
marks required (``*``), and each type's ARN formats. Users: the hermetic gate (tests/unit/test_iam_resource_types.py)
and deploy_preflight's live simulation (:func:`expand_targets`).

Refresh (the only network use): ``uv run python apps/console/infra/tools/resource_types.py --refresh``. The file is
generated: entries for services the service reference index does not list (agent-registry) live in
``iam-catalog/service-reference-overlay.json``, which the refresh merges in (:func:`with_overlay`).
"""
from __future__ import annotations

import fnmatch
import functools
import json
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SLICE = ROOT / "apps/console/infra/iam-catalog/service-reference.json"
OVERLAY = ROOT / "apps/console/infra/iam-catalog/service-reference-overlay.json"
EXCEPTIONS = ROOT / "apps/console/infra/iam-catalog/resource-type-exceptions.yaml"
SOURCE = "https://servicereference.us-east-1.amazonaws.com/v1/{service}/{service}.json"
INDEX = "https://servicereference.us-east-1.amazonaws.com/"
SAR = "https://docs.aws.amazon.com/service-authorization/latest/reference/"
SAR_INDEX = SAR + "reference_policies_actions-resources-contextkeys.html"
# Where the actions we grant or simulate are named: templates, the IAM catalog, the AIGP IAM manifests.
ACTION_SOURCES = ("apps/console/infra/templates/*.yaml", "apps/console/infra/iam-catalog/*.yaml",
                  "blueprints/delivery/iam/manifests/**/*.yaml")
ACTION = re.compile(r"\b([a-z0-9-]+):([A-Z][A-Za-z0-9*]*)")
VARIABLE = re.compile(r"\$\{([^}]+)\}")


@functools.cache
def load(path: Path = SLICE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def resource_types(action: str, reference: Mapping | None = None) -> tuple[str, ...] | None:
    """The resource types ``action`` lists (``()``: only ``*``); ``None`` when the slice does not know the action."""
    found = (reference or load())["actions"].get(action)
    return None if found is None else tuple(found)


def required_types(action: str, reference: Mapping | None = None) -> tuple[str, ...]:
    """The types the Service Authorization Reference marks required (``*``): each one is authorized on the call."""
    return tuple((reference or load())["required"].get(action, ()))


def expand(action: str, reference: Mapping | None = None) -> list[str]:
    """A granted action pattern (a trailing ``*``) as the slice's actions it matches."""
    if "*" not in action and "?" not in action:
        return [action]
    return sorted(name for name in (reference or load())["actions"] if fnmatch.fnmatchcase(name, action))


def formats(action: str, resource_type: str, reference: Mapping | None = None) -> list[str]:
    return list((reference or load())["resources"].get(f"{action.split(':', 1)[0]}:{resource_type}", ()))


# Format variables that may hold "/" (an S3 key, a log group name, a secret name such as a/b/c); ids are one segment.
FREE_FORM = re.compile(r"Name|Path|Prefix|Key$|^SecretId$")
# A token is one character class, once or repeated (``*``). ANY: any character; SEGMENT: not ``/`` or ``:``.
ANY, SEGMENT = "any", "segment"


def _tokens(text: str, variable) -> tuple[tuple[str, bool], ...]:
    tokens: list[tuple[str, bool]] = []
    for part in re.split(r"(\$\{[^}]+\}|\*|\?)", text):
        if part == "*":
            tokens.append((ANY, True))
        elif part == "?":
            tokens.append((ANY, False))
        elif part.startswith("${"):
            cls = variable(part[2:-1])
            tokens += [(cls, False), (cls, True)] if cls != ANY else [(ANY, True)]
        else:
            tokens += [("=" + char, False) for char in part]
    return tuple(tokens)


def _compatible(one: str, other: str) -> bool:
    if ANY in (one, other):
        return True
    if one == SEGMENT or other == SEGMENT:
        literal = other if one == SEGMENT else one
        return literal == SEGMENT or literal[1:] not in "/:"
    return one == other


def _intersect(left: tuple, right: tuple) -> bool:
    @functools.cache
    def step(i: int, j: int) -> bool:
        if i == len(left) and j == len(right):
            return True
        if i < len(left) and left[i][1] and step(i + 1, j):
            return True
        if j < len(right) and right[j][1] and step(i, j + 1):
            return True
        if i < len(left) and j < len(right) and _compatible(left[i][0], right[j][0]):
            after = (i if left[i][1] else i + 1, j if right[j][1] else j + 1)
            return after != (i, j) and step(*after)
        return False

    return step(0, 0)


def pattern_matches(pattern: str, arn_format: str) -> bool:
    """Can the policy Resource ``pattern`` (CloudFormation ``${...}`` tokens kept) name an ARN of ``arn_format``?
    In the pattern ``*`` spans anything (IAM) and so does a token that is an ARN (``${Bucket.Arn}``, ``${KeyArn}``);
    any other token is one value without ``/`` or ``:``. In the format a name or path (``${ObjectName}``,
    ``${LogGroupName}``) may hold ``/``; an id is one segment."""
    policy = _tokens(pattern, lambda name: ANY if "." in name or name.endswith(("Arn", "Arns")) else SEGMENT)
    arn = _tokens(arn_format, lambda name: ANY if FREE_FORM.search(name) else SEGMENT)
    return _intersect(policy, arn)


def applies(action: str, arn: str, reference: Mapping | None = None) -> bool:
    """Can ``arn`` be a resource of ``action``? A statement grants several actions on several ARNs; each action is
    authorized only on its own types (GetMemory on a runtime ARN is not a call). Unknown actions: yes."""
    types = resource_types(action, reference)
    if not types:
        return True
    return any(pattern_matches(arn, form) for kind in types for form in formats(action, kind, reference))


def _words(name: str) -> list[str]:
    return [word.lower() for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+", name)]


# RequestInterceptorLambdaArn and CustomInterceptorVersionArns name Lambda functions (a version ARN is a function's).
SYNONYMS = {"lambda": "function", "version": "function"}


def name_matches(names: Iterable[str], resource_type: str) -> bool:
    """An opaque ARN (``Ref: UseCaseKeyArn``, ``GetAtt: Table.StreamArn``) names ``resource_type`` when the last words
    of its names spell it (``UseCaseKey`` -> key, ``EventBus`` -> event-bus) or its last word ends it
    (``CatalogProfile`` -> inference-profile, ``CustomInterceptorVersion`` -> function version)."""
    wanted = re.sub(r"[^a-z0-9]", "", resource_type.lower())
    for name in names:
        words = _words(name)
        while words and words[-1] in ("arn", "arns", "id", "ids"):
            words.pop()
        if not words:
            continue
        words[-1] = SYNONYMS.get(words[-1], words[-1])
        last = words[-1][:-1] if words[-1].endswith("s") and len(words[-1]) > 3 else words[-1]
        if wanted in {"".join(words[index:]) for index in range(len(words))} or wanted.endswith((words[-1], last)):
            return True
    return False


def _arn_variables(arn: str, arn_format: str) -> dict[str, str] | None:
    names = VARIABLE.findall(arn_format)
    regex, count = "", 0
    for part in re.split(r"(\$\{[^}]+\})", arn_format):
        if part.startswith("${"):
            count += 1
            regex += f"(?P<v{count}>.+)" if count == len(names) else f"(?P<v{count}>[^/:]+)"
        else:
            regex += re.escape(part)
    match = re.fullmatch(regex, arn)
    if match is None:
        return None
    return {name: match.group(f"v{index}") for index, name in enumerate(names, 1)}


@functools.cache
def one_of_actions(path: Path = EXCEPTIONS) -> frozenset[str]:
    import yaml

    return frozenset(row["action"] for row in yaml.safe_load(path.read_text(encoding="utf-8")).get("one_of") or ())


def companion_arns(action: str, arn: str, reference: Mapping | None = None) -> list[str]:
    """The ARNs of the other resource types ``action`` lists that ``arn`` determines: for a configuration profile ARN
    and CreateHostedConfigurationVersion, its application's ARN. A type whose ARN needs a value ``arn`` does not
    carry (a deployment strategy) is not derived: the caller names that one itself."""
    if action in one_of_actions():
        return []  # its required types are alternatives: the named one is enough (the IAM module's one_of list)
    types = required_types(action, reference)
    known: dict[str, str] = {}
    # The longest format first: a parent's shorter format also matches a child ARN (token-vault/${TokenVaultId} reads
    # a provider ARN's whole tail as the vault id), so the child's own variables win.
    for arn_format in sorted((item for resource_type in types for item in formats(action, resource_type, reference)),
                             key=len, reverse=True):
        for name, value in (_arn_variables(arn, arn_format) or {}).items():
            known.setdefault(name, value)
    if not known:
        return []
    found = []
    for resource_type in types:
        for arn_format in formats(action, resource_type, reference):
            names = VARIABLE.findall(arn_format)
            if names and all(name in known for name in names):
                value = VARIABLE.sub(lambda match: known[match.group(1)], arn_format)
                if value != arn and value not in found:
                    found.append(value)
    return found


def expand_targets(actions: Iterable[str], target: str, reference: Mapping | None = None) -> dict[str, list[str]]:
    """``{target: actions}`` plus, per companion ARN, the actions that also need it (simulate each on each)."""
    actions = sorted(actions)
    targets: dict[str, list[str]] = {target: actions}
    if target == "*" or "*" in target:
        return targets
    for action in actions:
        for other in companion_arns(action, target, reference):
            targets.setdefault(other, []).append(action)
    return targets


# --- refresh (network) ------------------------------------------------------------------------------------------------

def named_actions(root: Path = ROOT) -> set[str]:
    found: set[str] = set()
    for pattern in ACTION_SOURCES:
        for path in sorted(root.glob(pattern)):
            found.update(f"{service}:{name}" for service, name in ACTION.findall(path.read_text(encoding="utf-8")))
    return found


def sar_required(page: str) -> dict[str, list[str]]:
    """Action -> the resource types its Service Authorization Reference row marks required (``application*``)."""
    found: dict[str, list[str]] = {}
    parts = re.split(r'<span id="list_[a-z0-9-]+-action-([A-Za-z0-9]+)"></span>', page)
    for name, body in zip(parts[1::2], parts[2::2]):
        body = body.split("</tbody>", 1)[0]
        found[name] = sorted({resource for resource in re.findall(r'-resource-[^"]*">([^<]+)\*</a>', body)})
    return found


def build_slice(named: Iterable[str], fetch, fetch_text) -> dict:
    """The slice for ``named`` (``fetch(url) -> parsed JSON``, ``fetch_text(url) -> str``); names that are not
    actions (condition keys) drop."""
    by_service: dict[str, set[str]] = {}
    for action in named:
        service, name = action.split(":", 1)
        by_service.setdefault(service, set()).add(name)
    services = {item["service"] for item in fetch(INDEX)}
    pages = {prefix: page for page, text in re.findall(r'href="(?:\./)?(list_[a-z0-9-]+\.html)"[^>]*>\s*([^<]+)<',
                                                         fetch_text(SAR_INDEX))
             for prefix in re.findall(r"\(([a-z0-9-]+)\)", text)}
    actions: dict[str, list[str]] = {}
    required: dict[str, list[str]] = {}
    resources: dict[str, list[str]] = {}
    for service in sorted(set(by_service) & services):
        body = fetch(SOURCE.format(service=service))
        if service not in pages:
            raise RuntimeError(f"{service}: no Service Authorization Reference page, so no required resource types")
        marked = sar_required(fetch_text(SAR + pages[service]))
        formats_by_type = {item["Name"]: list(item.get("ARNFormats", ())) for item in body.get("Resources", ())}
        for item in body.get("Actions", ()):
            if any(fnmatch.fnmatchcase(item["Name"], name) for name in by_service[service]):
                key = f"{service}:{item['Name']}"
                listed = sorted({resource["Name"] for resource in item.get("Resources", ())})
                actions[key] = listed
                if [name for name in marked.get(item["Name"], ()) if name in listed]:
                    required[key] = [name for name in marked[item["Name"]] if name in listed]
                for resource_type in listed:
                    resources[f"{service}:{resource_type}"] = formats_by_type.get(resource_type, [])
    return {"_about": "Pinned slice of the AWS service reference (" + INDEX + ") and the Service Authorization "
            "Reference (" + SAR + "): per action our templates and IAM manifests name, the resource types it lists "
            "(actions) and the ones marked required (required); per type, its ARN formats. Refresh with "
            "apps/console/infra/tools/resource_types.py --refresh.",
            "actions": dict(sorted(actions.items())), "required": dict(sorted(required.items())),
            "resources": dict(sorted(resources.items()))}


def with_overlay(reference: dict, overlay: Mapping) -> dict:
    """``reference`` plus the hand-maintained ``overlay`` entries; a key both hold is a stale overlay entry (fails)."""
    merged = dict(reference)
    for section in ("actions", "required", "resources"):
        stale = sorted(set(reference[section]) & set(overlay.get(section, {})))
        if stale:
            raise RuntimeError(f"{OVERLAY.name}: the service reference now returns {stale}; remove them there")
        merged[section] = dict(sorted({**reference[section], **overlay.get(section, {})}.items()))
    return merged


def main(argv: list[str]) -> int:
    if argv != ["--refresh"]:
        print(__doc__)
        return 2
    import urllib.request

    def fetch_text(url: str) -> str:
        with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed AWS https endpoints
            return response.read().decode("utf-8")

    reference = build_slice(named_actions(), lambda url: json.loads(fetch_text(url)), fetch_text)
    reference = with_overlay(reference, json.loads(OVERLAY.read_text(encoding="utf-8")))
    SLICE.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {SLICE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
