# Kusama Design System PRD

## 1. Purpose

This document defines the visual and interaction system for Kusama, an agent-native data analysis and machine-learning studio. It translates the approved AMOLED-black, boxy, terminal-inspired direction into implementation rules for the product UI.

The system should feel precise, technical, restrained, and operational. It should borrow the density and hierarchy of Palantir-style data tools while using Kusama's own dot-matrix construction language.

## 2. Visual References

Primary concept references:

- [Dataset Explorer](design/references/kusama-dataset-explorer.png)
- [Agent Analysis Workspace](design/references/kusama-agent-analysis.png)

The references establish direction, not pixel-perfect specifications. Generated text, icons, spacing, and component behavior must be replaced with accessible production components.

## 3. Design Principles

### 3.1 Instrument, Not Decoration

Every visible element should communicate state, hierarchy, affordance, or structure. Dot matrices, registration marks, terminal coordinates, and system readouts are allowed only where they reinforce meaning.

### 3.2 Boxy and Deliberate

- Square corners by default
- One-pixel borders and dividers
- Panels align to a shared grid
- No floating rounded cards
- No cards nested inside cards
- Controls use stable dimensions and do not shift with content

### 3.3 AMOLED Black With Functional Color

Black is the canvas, not the entire hierarchy. Surface elevation comes from borders and small changes in neutral luminance. Lavender identifies selection and primary action. Cyan, green, amber, and red communicate specific system states.

### 3.4 Dense but Readable

Kusama is a repeated-use operational tool. It should favor information density, scanning, comparison, and fast actions without reducing body text below accessible sizes.

### 3.5 Terminal-Inspired, Not Terminal-Constrained

Monospace typography is for data, code, metadata, logs, and technical labels. Product names, page titles, explanations, and long-form content use a clean sans-serif face.

### 3.6 Reproducibility Is Visible

Dataset versions, run IDs, model versions, environment state, timestamps, costs, and provenance should be easy to inspect without dominating the primary task.

## 4. Brand Direction

### 4.1 Personality

- Precise
- Experimental
- Quietly technical
- Serious without feeling corporate
- Built for operators rather than spectators

### 4.2 Wordmark

`KUSAMA` appears in uppercase with generous but non-negative letter spacing. The wordmark must be a strong first-viewport signal in the application shell.

Do not imitate the exact typography or identity of the visual reference. Kusama requires an original wordmark and icon.

### 4.3 Product Mark

The mark should be constructible on a small square dot matrix, ideally 7x7 or 9x9. It may suggest:

- Connected data nodes
- A branching experiment
- A model ensemble
- A stylized `K`

The mark must remain identifiable at 16, 20, 24, and 32 pixels.

## 5. Color System

### 5.1 Neutral Tokens

```css
--black:            #000000;
--surface-0:        #000000;
--surface-1:        #050505;
--surface-2:        #090909;
--surface-3:        #0e0e0f;
--surface-hover:    #141416;
--border-subtle:    #202023;
--border-default:   #343438;
--border-strong:    #555158;
--text-primary:     #f1f0ed;
--text-secondary:   #aaa7a3;
--text-muted:       #747177;
--text-disabled:    #4b494d;
```

Surfaces should remain visibly black. Avoid blue-black, navy, brown-black, and large gray slabs.

### 5.2 Accent Tokens

```css
--lavender:         #b985ff;
--lavender-strong:  #cda6ff;
--lavender-muted:   #735196;
--cyan:             #62c7df;
--green:            #83cc72;
--amber:            #d9a45b;
--red:              #e06d72;
```

### 5.3 Semantic Usage

- Lavender: current selection, primary action, agent activity
- Cyan: informational state, data operation, comparison series
- Green: success, connected, healthy, completed
- Amber: warning, partial data, pending approval, cost notice
- Red: destructive action, failure, invalid data
- Neutral: inactive, queued, unavailable, secondary content

Do not color entire panels for status. Use a border segment, icon, label, dot, or compact status cell.

### 5.4 Charts

Default categorical sequence:

```text
lavender -> cyan -> amber -> green -> muted red -> neutral gray
```

Charts must not rely on hue alone. Pair color with line style, point shape, texture, label, or direct annotation.

## 6. Typography

### 6.1 Font Roles

- UI sans: Geist Sans or Inter
- Technical mono: Geist Mono or IBM Plex Mono
- No display serif in the application

### 6.2 Scale

```text
Page title:       24px / 32px, 600
Section title:    16px / 24px, 600
Panel title:      13px / 20px, 600
Body:             14px / 21px, 400
Compact body:     13px / 19px, 400
Table body:       12px / 18px, 400 mono or sans by content
Metadata:         11px / 16px, 500 mono
Micro label:      10px / 14px, 600 mono uppercase
```

Text must not scale with viewport width. Letter spacing is `0` except the brand wordmark and short uppercase micro labels, which may use modest positive tracking.

### 6.3 Rules

- Long explanations use sans-serif.
- Identifiers, values, timestamps, logs, code, and metrics use monospace.
- Uppercase is reserved for micro labels and status instrumentation.
- Do not render paragraphs in all caps or monospace.

## 7. Spatial System

### 7.1 Grid

Use a 4px base unit.

```text
4px   micro gap
8px   compact component gap
12px  control padding
16px  standard panel padding
24px  major grouping gap
32px  page-level breathing room
```

### 7.2 Shell Dimensions

```text
Top command bar:       52px
Primary icon rail:     56px
Navigation panel:      240-280px, resizable
Inspector panel:       300-360px, resizable
Bottom execution dock: 220-320px, resizable
Compact control:       28px
Default control:       32px
Prominent action:      36px
```

### 7.3 Borders and Radius

```css
--radius-none: 0;
--radius-control: 2px;
--radius-popover: 4px;
--border-width: 1px;
```

Large panels and tables use square corners. A 2-4px radius is acceptable only for small controls, menus, tooltips, and accessibility affordances.

## 8. Application Shell

### 8.1 Top Command Bar

Contains:

- Kusama wordmark
- Project or resource breadcrumb
- Environment and region state
- Global command/search input
- Run status summary
- Notifications and account menu

The bar remains fixed and uses a single bottom border.

### 8.2 Primary Rail

Use familiar Lucide icons where available. Dot-matrix icons are appropriate for Kusama-specific concepts such as datasets, analyses, experiments, and model ensembles.

Each icon button requires:

- Stable 40x40 interaction target
- Visible selected state
- Tooltip
- Accessible label
- Keyboard focus ring

### 8.3 Resource Navigation

The resource tree supports:

- Expand/collapse
- Selection
- Context menus
- Drag resizing
- Type-specific icons
- Compact status indicators

Avoid decorative indentation lines unless they materially improve hierarchy.

## 9. Iconography and Dot-Matrix Language

### 9.1 Standard Icons

Use Lucide for common actions:

- Search
- Add
- Delete
- Download
- Settings
- More menu
- Expand
- Run
- Stop
- Refresh
- Filter
- Sort

Do not redraw familiar symbols as custom SVGs.

### 9.2 Kusama Matrix Icons

Create a small original set for domain concepts:

- Dataset grid
- Analysis spark
- Transformation graph
- Training nodes
- Model ensemble
- Deployment pulse
- Lineage branch
- Agent plan

Construction rules:

- 16x16, 20x20, or 24x24 canvas
- Dots align to whole pixels
- Minimum 1.5px perceived stroke/dot weight
- One color at rest
- Accent color only when selected or active
- No animation except active processing states

### 9.3 Matrix Illustrations

Larger dot-matrix diagrams are allowed for empty states, lineage, ensemble structure, and run topology. They must visualize the actual object or state, not act as arbitrary decoration.

## 10. Component Requirements

### 10.1 Buttons

- Primary: lavender fill, black text
- Secondary: black surface, default border, primary text
- Ghost: transparent, icon or text, visible hover
- Destructive: red border/text; filled only in final confirmation
- Icon buttons use symbols instead of text where the action is familiar
- Loading state must not resize the button

### 10.2 Inputs

- 32px default height
- Black background and clear one-pixel border
- Visible label outside the field
- Lavender focus border plus accessible focus ring
- Validation uses text and icon, not color alone
- Search inputs include search icon and clear action

### 10.3 Tabs

Tabs are compact text controls separated by space or border. The active tab uses lavender text and a 1-2px underline or border. Avoid pill-shaped segmented controls for page navigation.

### 10.4 Tables

Tables are first-class product surfaces.

- Sticky header and optional sticky identifier column
- Virtualized rows for large previews
- 32px default row height
- Clear row selection and keyboard focus
- Right-aligned numeric values
- Monospace identifiers and measurements
- Sort icon appears without changing header width
- Column resize handles
- Truncation with tooltip or expandable cell
- Empty, loading, partial, and error states

### 10.5 Panels

Panels are layout regions, not floating cards.

- One border defines each region
- Headers are 36-40px tall
- Header actions align right
- Panels can be resized, collapsed, or docked when appropriate
- Avoid placing bordered cards inside bordered panels unless representing repeated entities

### 10.6 Status

Statuses use compact mono labels with a dot or icon:

```text
queued     neutral
running    lavender or cyan
blocked    amber
failed     red
completed  green
canceled   muted neutral
```

### 10.7 Dialogs and Drawers

- Use dialogs for focused confirmation or short configuration
- Use right drawers for object inspection and metadata
- Use full-page workflows for training configuration
- Avoid multi-step forms inside small modals

### 10.8 Tooltips

Tooltips explain unfamiliar icons and abbreviated technical values. They should be compact, black, bordered, and never contain essential-only information.

## 11. Data Visualization

### 11.1 Style

- Black plotting area continuous with the parent surface
- Subtle neutral grid lines
- Direct labels where practical
- Compact mono axes and legends
- Lavender is the primary series, not every series
- No gradients, 3D charts, shadows, or excessive animation

### 11.2 Supported Patterns

- Line and area-free trend charts
- Vertical and horizontal bars
- Histograms
- Scatter plots
- Box plots
- Confusion matrices
- Calibration curves
- ROC and precision-recall curves
- Feature importance bars
- Missingness matrices
- Lineage and ensemble diagrams

### 11.3 Interaction

- Hover inspection
- Zoom where analytically useful
- Series visibility toggles
- Download data or image
- Link chart marks back to source rows when feasible
- Keyboard-readable summaries for accessibility

## 12. Page Patterns

### 12.1 Dataset Explorer

Layout:

```text
top command bar
primary rail | resource tree | dataset table | health inspector
                          bottom SQL console and results
```

Required states:

- Uploading
- Profiling
- Ready
- Partially profiled
- Unsupported schema
- Empty dataset
- Version comparison
- SQL query running, complete, failed, or canceled

### 12.2 Agent Analysis Workspace

Layout:

```text
top command bar
primary rail | project tree | conversation and plan | result canvas
                            bottom execution and provenance dock
```

The conversation should expose the execution plan without displaying chain-of-thought. Show concise steps, tool calls, approvals, status, and outputs.

Result tabs:

- Results
- Code
- Artifacts
- Provenance

### 12.3 Model Studio

Layout:

```text
top command bar
primary rail | workflow navigation | training or experiment workspace | inspector
```

Training configuration uses full-width sections for:

- Inputs
- Split and target
- Metric and preset
- Time and compute limits
- Review and confirmation

Experiment view includes:

- Run timeline and live logs
- Metric scorecards
- Model leaderboard
- Confusion matrix
- ROC/PR or calibration plots
- Feature importance
- Selected model inspector
- Register model action

Do not place every metric in a separate decorative card. Group related metrics into aligned table rows or unframed score bands.

### 12.4 Deployment View

Include:

- Active model version
- Endpoint and status
- Input/output schema
- Request playground
- Usage, errors, and latency
- Version promotion and rollback history

## 13. Motion

Motion is functional and restrained.

- 100-160ms hover and selection transitions
- 160-220ms panel expansion
- No spring or elastic motion
- Running state may animate a dot sequence or matrix scan at low intensity
- Respect `prefers-reduced-motion`
- Charts should not replay entrance animations on every update

## 14. Accessibility

- Meet WCAG 2.2 AA contrast requirements
- Minimum 12px for dense table content and 14px for body text
- Minimum 40x40 pointer target for icon-only navigation actions
- Full keyboard support for navigation, tabs, grids, dialogs, and menus
- Visible focus indicators on all interactive elements
- Status never communicated by color alone
- Charts include text summaries and accessible data tables where practical
- Resizable panels must be keyboard operable
- Do not allow terminal texture to reduce text contrast

## 15. Responsive Behavior

Kusama is desktop-first but must remain coherent on tablets and phones.

### Desktop, 1280px and above

- Full rail, navigation panel, main workspace, and optional inspector
- Resizable split panes

### Compact desktop/tablet, 768-1279px

- Navigation panel collapses to an overlay
- Inspector becomes a drawer
- Bottom docks remain resizable
- Tables scroll horizontally without compressing columns into unreadability

### Mobile, below 768px

- Single active surface at a time
- Rail becomes bottom navigation or menu
- Dataset table uses focused column inspection
- Analysis alternates between Chat and Results tabs
- Complex model configuration remains functional but is not the primary target

## 16. Implementation Direction

### Foundation

- Tailwind CSS variables for semantic tokens
- shadcn/ui primitives, restyled rather than forked unnecessarily
- Radix behavior through shadcn components
- Lucide icons for standard actions
- TanStack Table and virtualization for datasets and leaderboards
- Plotly for analytical charts
- `react-resizable-panels` only if native CSS resizing is insufficient

### Rules

- Components consume semantic tokens, never raw hex values outside token files.
- Dark mode is the product default; a light theme is not part of the MVP.
- Do not add a theme abstraction beyond what is necessary for semantic tokens.
- Domain matrix icons should live in one small package or directory.
- Use CSS texture sparingly and disable it behind dense tables and code.
- Monaco is deferred until code editing is required; use read-only highlighted code first.

## 17. Design-System Deliverables

1. Semantic color and typography tokens
2. Application shell
3. Buttons, inputs, menus, tabs, tooltips, and dialogs
4. Virtualized data grid
5. Status and progress primitives
6. Resizable panel system
7. Chart theme and accessible chart wrapper
8. Log viewer and code viewer
9. Kusama domain icon set
10. Dataset Explorer reference page
11. Agent Analysis reference page
12. Model Studio reference page
13. Responsive and keyboard QA matrix

## 18. Acceptance Criteria

The Kusama design system is ready for initial product implementation when:

1. Dataset Explorer and Agent Analysis can be reproduced from shared components without page-specific color or spacing hacks.
2. A Model Studio screen can display training progress, metrics, plots, and model metadata without nested-card clutter.
3. All primary workflows are keyboard operable.
4. Text and controls meet WCAG AA contrast.
5. Tables remain stable under loading, sorting, selection, and long values.
6. The interface remains recognizably Kusama without decorative illustrations.
7. AMOLED black remains the dominant canvas while borders, surfaces, and text provide clear hierarchy.
8. Dot-matrix elements describe real concepts and never obstruct operational content.
9. Desktop layouts work at 1280x720, 1440x900, and 1920x1080 without overlap.
10. Compact layouts remain usable at 768px and mobile workflows remain navigable at 390px.

## 19. Non-Goals

- A marketing-site design system
- A general-purpose light theme
- Skeuomorphic terminal emulation
- Retro pixel-art styling
- Excessive animation or neon cyberpunk visuals
- Custom replacements for every familiar icon
- Decorative cards for every metric
- Exact replication of Conifer, Palantir, or any other product
