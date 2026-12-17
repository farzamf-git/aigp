# Architecture

`agentic-harness` is a metadata, composition, and validation layer above the
capability packages:

```text
agentic_harness/
├── capabilities.py   catalog and dependency vocabulary
├── profiles.py       dependency closure and profile selection
├── adoption.py       application and progressive evidence
├── integrations.py   typed, lazy cross-Harness adapters
├── execution.py      journey execution context
├── composition.py    application-owned composition root
├── catalog.py        compatibility facade
└── models.py         compatibility facade
```

`HarnessApplication` binds one immutable profile to a consumer and validates
that its imports are installed. `HarnessComposition` records wiring evidence
and required adapters without importing concrete capability implementations.

The package owns no service construction, global container, credentials,
network calls, business logic, or application policy.

## The call stack

`build_profile` resolves a dependency-complete capability selection;
`HarnessApplication.require_ready` validates that the selected profile is actually
installed. Pure metadata — no AWS, no injected services.

```text
build_profile(*selections, name=None) -> HarnessProfile
├─ selected = {c.name for c in CAPABILITIES if c.required}   # seed with required core
├─ for selection in (selections or ("core",)):
│  ├─ [== "full"]                 -> selected.update(CAPABILITY_BY_NAME)
│  ├─ [in PROFILE_GROUPS]         -> selected.update(domain group)
│  ├─ [in CAPABILITY_BY_NAME]     -> selected.add(selection)
│  └─ else -> raise ValueError("Unknown AIGP capability or profile group")
├─ _include_dependencies(selected)                          # transitive closure over c.dependencies
├─ capabilities = tuple(c for c in CAPABILITIES if c.name in selected)   # canonical order
└─ HarnessProfile(name, capabilities)
   └─ _validate_dependency_closure   # duplicate names / missing deps -> raise ValueError

HarnessApplication.require_ready() -> None
├─ unavailable = self.unavailable_imports()                 # find_spec(c.import_name) is None per capability
└─ [unavailable] -> raise RuntimeError("AIGP profile is not fully installed; missing imports: ...")

capabilities_for(names) -> tuple[HarnessCapability, ...]     # unknown -> raise ValueError; canonical order
```

## Integration and execution path

```text
application composition root
  ├─ selects HarnessProfile
  ├─ advances CapabilityAdoption evidence
  ├─ declares IntegrationDefinition edges
  ├─ registers lazy concrete adapters
  └─ opens HarnessExecutionScope
         ├─ captures trusted identity
         ├─ projects privacy-safe evidence
         ├─ binds application journey adapters
         └─ restores every context on exit
```

Compatibility imports from `agentic_harness.catalog`,
`agentic_harness.models`, and the package root remain supported. New internal
code should import from the ownership module that defines the concept.
