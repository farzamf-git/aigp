---
name: AIGP Enterprise Console
description: Governed operations in the established AWS Console and COA Cloudscape world.
colors:
  action: "#0972d3"
  action-text: "#034b8c"
  action-soft: "#f2f8fd"
  control: "#6741ae"
  control-soft: "#f1ebfb"
  control-border: "#c8b5e7"
  build: "#006b70"
  build-soft: "#e9f5f5"
  build-border: "#9acbd0"
  execute: "#9f4c08"
  execute-soft: "#fff2e5"
  execute-border: "#e6bc90"
  fleet: "#165da4"
  fleet-soft: "#eaf2fc"
  fleet-border: "#a6c3e5"
  releases: "#4d5497"
  releases-soft: "#eeeffa"
  releases-border: "#b9bde2"
  aws-header: "#ff9900"
  canvas: "#f2f3f3"
  summary: "#f1f3f3"
  surface: "#ffffff"
  text: "#161d26"
  operations-text: "#16191f"
  text-secondary: "#414d5c"
  text-muted: "#5f6b7a"
  divider: "#d5dbdb"
  diagram-line: "#9ba7b6"
typography:
  body:
    fontFamily: '"Open Sans", system-ui, sans-serif'
  workbench-title:
    fontFamily: '"Open Sans", system-ui, sans-serif'
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1.25
  inspector-title:
    fontFamily: '"Open Sans", system-ui, sans-serif'
    fontSize: "18px"
    fontWeight: 700
  detail-title:
    fontFamily: '"Open Sans", system-ui, sans-serif'
    fontSize: "16px"
    fontWeight: 700
  group-title:
    fontFamily: '"Open Sans", system-ui, sans-serif'
    fontSize: "15px"
    fontWeight: 700
    lineHeight: 1.4
  stage-label:
    fontFamily: '"Open Sans", system-ui, sans-serif'
    fontSize: "13px"
    fontWeight: 700
  reference:
    fontFamily: '"SFMono-Regular", Consolas, "Liberation Mono", monospace'
    fontSize: "12px"
    lineHeight: 1.65
rounded:
  architecture: "2px"
  note: "4px"
  compact: "6px"
  selected: "8px"
  relationship: "12px"
  studio: "16px"
spacing:
  compact: "8px"
  related: "12px"
  inset: "16px"
  body: "20px"
  workspace: "24px"
  section: "32px"
components:
  capability-selected:
    backgroundColor: "{colors.control-soft}"
    textColor: "{colors.control}"
    rounded: "{rounded.selected}"
    padding: "9px 10px"
  architecture-group:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.operations-text}"
    rounded: "{rounded.architecture}"
    padding: "18px 16px"
  architecture-group-selected:
    backgroundColor: "{colors.action-soft}"
    textColor: "{colors.operations-text}"
    rounded: "{rounded.architecture}"
    padding: "18px 16px"
  build-stage-selected:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.action-text}"
    typography: "{typography.stage-label}"
    padding: "12px 18px"
  role-tag:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.compact}"
    padding: "4px 10px"
  configuration-studio:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.studio}"
  configuration-heading:
    textColor: "{colors.surface}"
    padding: "18px 20px"
  configuration-editor:
    typography: "{typography.reference}"
  operations-inspector:
    backgroundColor: "{colors.surface}"
    padding: "24px"
---

# Design System: AIGP Enterprise Console

## Overview

**Creative North Star: "An inspectable enterprise agent lifecycle"**

The established Cloudscape interface and the user's AWS Console / COA direction
are the visual authority. Navy chrome, white workspaces, Open Sans, standard
blue actions, restrained plane accents, and familiar tables and drawers make a
dense operational interface readable. Color identifies workspace ownership;
observed status and configuration intent remain visibly distinct.

Lead with the task and the selected relationship. Reveal its instance facts,
editable configuration, and evidence progressively. Preserve native Cloudscape
behavior for actions, tabs, fields, menus, accessibility, and cabinet layering.
The 2026-10-20 extension preserves this built world: destination choice precedes
dashboard selection; visual configuration precedes schema and lineage detail;
inherited infrastructure and editable workload connections remain distinct.
Page composition, lifecycle rules, and dated evidence live in the enterprise
surface brief.

**Key Characteristics:**

- Familiar Cloudscape controls and compact navigation.
- Neutral operational surfaces with restrained plane accents.
- Selected relationships followed by focused details.
- Explicit provenance, observation freshness, and unknown state.

## Colors

The frontmatter captures reused values from `PlaneTheme.css`, the global styles,
and the operations and workbench styles. Native control and semantic status
colors remain owned by Cloudscape.

### Primary

- **Operational Blue** (`action`, `action-text`, `action-soft`): links, selection,
  keyboard focus, stage indicators, and native action vocabulary.

### Secondary

- **Control Violet**: universal bindings, control ownership, and locked inheritance.
- **Build Teal**: composition, selected agents, and the generated configuration heading.
- **Execute Amber**: reviewed delivery relationships and Executor wayfinding
  (the `console-operator` role today).
- **Fleet Blue**: resource inspection and fleet relationships.
- **Release Indigo**: SDK distribution and agent release context.
- **AWS Orange**: the existing narrow header detail.

Each plane uses its recorded soft surface and border alongside its accent.
These colors are navigation and ownership cues, not health signals.

The five personas (Owner (platform), Control, Build, Execute and Super user)
each see their own menu groups. Observability sits under Execute; Owner
(platform) and Super user have no accent of their own. The HTML mock-ups on
[platform planes](docs/platform-planes.html) show the screens the Console
follows (option B). See also
[the plan](docs/ROADMAP.md).

### Neutral

- **Canvas and Summary**: muted workspace background and count/provenance bands.
- **White Surface**: tables, inspectors, forms, and architecture groups.
- **Ink, Secondary Ink, and Muted Ink**: headings, supporting copy, and fact labels.
- **Divider and Diagram Line**: bounded records and composition relationships.

**The Evidence Color Rule.** Plane color identifies ownership and workflow.
Only an actual result may carry success, failure, or completion styling.

## Typography

Open Sans remains the interface face. Cloudscape owns page title and native
control scales. The extracted workbench, inspector, detail, group, and stage
roles express the custom hierarchy without a second display font.

Use the existing monospace role for generated configuration. Supporting facts
and provenance use compact text with readable line height; long references wrap.
Topology node and operation labels retain their source base sizes (14px and
13px). Narrow textareas use the existing mobile override (16px). Counts and
times use tabular numerals. Explanatory workbench prose stays within the observed
reading measure (65ch).

## Layout

Use the Cloudscape application shell: compact top and left navigation,
breadcrumbs, one authorized workspace selector, central task content, and
resizable right cabinets. The measured workspace bar limits its scope selector
(430px). Welcome destinations use two columns and collapse to one at the existing
narrow viewport breakpoint (700px).

Operational workspaces use a summary band, native tabs, a six-group architecture,
an instance table, and an optional inspector after the user chooses a dashboard.
The dashboard chooser is a grid of labeled destination cards (the prototype's
panels), with no automatic dashboard or architecture-group selection. The
observation summary is a row of stat panels. Charts use the dataviz categorical
slots in fixed order, never the plane colours. The architecture starts with three
columns. Its own container reduces to two columns (650px), then one (400px).
When the operations container narrows (1050px), the inspector follows the list
and stops being sticky. On wider surfaces it has a minimum column width (320px)
and a bounded scroll region.

Workbenches pair a capability or composition area with generated configuration.
At narrow container widths, configuration follows the visual editor. Stage
navigation scrolls horizontally with explicit previous/next controls; keep the
focused stage visible. Tables, wrapped references, and cabinets retain a usable
reading order. Use the extracted spacing rhythm for related controls, surface
insets, workspaces, and larger section gaps.

Owner configuration uses expandable field groups beside editable JSON, with the
existing two-column field grid and 24px workspace gap. At the agent-studio
container's 1000px breakpoint JSON follows the fields; at 700px fields become one
column. The topology switches to a vertical arrangement below its measured
800px container width. Fit initialized nodes once for the system/layout, then
preserve the user's arrangement, zoom, and pan.

## Elevation & Depth

Depth comes from neutral surface changes, fine borders, soft plane bands, and
selected outlines. Architecture groups remain flat. Selected topology nodes
retain the existing small shadow (`0 2px 6px #006b701f`); Cloudscape owns overlay,
navigation, menu, and drawer elevation. No additional decorative depth is needed.

## Shapes

Architecture groups have near-square corners; compact tags, selected bindings,
relationship strips, and editor studios use the recorded radius scale. Keep
Cloudscape's native rounded action and container shapes. Numbered circles
communicate workflow order. Provider service icons identify actual provider
instances; abstract capability groups use the neutral resource glyph.

## Components

### Actions, tabs, and navigation

Use native Cloudscape buttons and tabs for common actions. Custom stage controls
use a compact label, minimum source height (48px), blue selected underline, hover
surface, disabled treatment, and visible keyboard outline. The current stage is
an interaction position, not certification evidence.

Compact navigation (B0 shell, after the Console prototype in docs/platform-planes.html)
puts the Assistant under Start, then groups destinations by owning persona: Owner
(platform), Control, Build and Execute. The super user sees every group. Each item
pairs a plane colour dot with its label; access guidance stays as the accessible
description. A scope footer names the selected use case and environment. Selection
keeps the blue surface and an inset blue marker. A full-width profile strip
(amber demo, green production, with a "Why?" popover) sits above the dark top
bar and its orange rule. Each persona sees only the groups it holds; dashboard
choice then reveals the relevant work. Activities and permissioned Maintenance
belong to the dashboard workspace.

### Architecture groups and instance links

Keep group labels, available capability counts, and registered/configured
instance counts together. Selected and hovered groups use the pale blue surface
and blue border. Instance links reveal facts and signals in a bounded inspector.
Relationship lines describe composition; they do not imply observed traffic.

### Role tags and workspace context

Role tags use a white surface with the relevant plane border and text. Role and
scope are readable together; a tag does not replace action-specific permission
checks. Selection and pending actions remain explicit.

### Configuration studios and inputs

Plane-colored editor headings sit above white fields. Visual controls and valid
focused/full JSON share state. Invalid text remains editable, with an error,
and blocks dependent submission. Locked inherited bindings remain inspectable.
Editable starter files use a labeled file selector and textarea; bound JSON
files are edited through their governed setup or composition controls.

Current parameters use a readable recorded-value table. Configure parameters
use grouped native inputs and a neutral JSON inset, followed by SDK schema and
Binding and lineage tabs. Keep missing values explicit. The compact `?` help
explains the selected tab's contents. Apply acknowledges recorded certification
intent; provider application needs its own evidence. Identity directory facts
and membership are scoped read-only details, with observation time and incomplete
read states.

Universal controls are typed tabs in the prototype's order (Identity to AIGP best
practices). Each tab shows its profile bindings, owner configurations and the
published bundle head as tables, ARNs in monospace with a format badge and an
explicit "Region and existence not checked" badge, and beside them the JSON
editor of the same value. The bundle head is read only.

### Editable topology

Lead with the inherited gateway spine, then entry boundaries, agents, tool /
capability bindings, and authorized routes. The gateway keeps the violet
inherited treatment and a noneditable connection. Workload nodes expose visible
ports. Dashed violet edges mean inherited integration, dashed teal edges mean
capability binding, and directed blue edges mean manifest routes. Labels explain
each relationship; these lines do not assert provider traffic or execution.

The palette adds an agent, entry boundary, or registered tool / capability
reference. Selection opens the corresponding configuration. Dragging nodes
changes the local view; connecting valid workload ports changes the draft
manifest. Empty gateway configuration stays visible as an explicit requirement.

### Inspectors, signals, and cabinets

Fact labels precede values. Costs show source and time window; status shows
provenance and freshness. Events, Traces, Logs, and Evidence reveal the selected
resource's bounded records, with adjacent help for each signal type. Show metadata
appropriate to the resource kind; configured bindings have different facts from
deployed instances. A full Observability link preserves the resource selection.
Architecture, Guides, Lineage, owner detail, and the helper reuse the resizable
Cloudscape cabinet pattern. Help proposals are visible editor input reviewed
before the ordinary guarded Apply action.

**The Inspect Before Detail Rule.** Lead with the selected relationship, then
offer source references and full configuration as progressive detail.

Keyboard focus, descriptive labels, pending states, safe recovery, and accessible
empty/error states belong to each component. Reduced motion preserves the
existing no-animation and nonanimated scrolling behavior.

## Do's and Don'ts

- **Do** preserve Cloudscape controls, Open Sans, navy chrome, and its orange detail.
- **Do** pair plane colors with labels and visible selected states.
- **Do** preserve invalid configuration text, unfinished edits, and user-adjusted topology views.
- **Do** distinguish current observation, immutable evidence, and unknown state.
- **Do** show configuration intent, provider application, and runtime observation as separately evidenced facts.
- **Do** expose focused visual controls before complete schema, JSON, and lineage detail.
- **Don't** turn catalog availability or composition examples into adoption or runtime claims.
- **Don't** show current validation or certification completion from a historical candidate.
- **Don't** replace familiar controls or the established palette with a new visual world.
