# Launch plan

Lead with a concrete coding workflow: a lesson from one session becomes a warning
before a later edit repeats the mistake. The initial audience is developers using
Claude Code, Codex and Cursor on an ongoing project.

## Positioning

**One sentence:** Nevertwice keeps project lessons across sessions and surfaces
past mistakes before your coding agent repeats them.

**Supporting reasons:** readable Markdown under Git, no core Python dependencies,
local storage, native Claude Code hooks, MCP for other clients, and bounded context.
Explain that cloud extraction is selected automatically when a supported key is
present; `NEVERTWICE_CLOUD=none` is the explicit local extraction setting.

Use "attention-native" in the technical explanation after showing the workflow.
The opening should tell a developer what changes in their next session.
"Your agent never makes the same mistake twice" is too strong: guards can miss,
fire incorrectly, or be ignored. "Zero tokens" describes an idle guard's context
payload; session-start context, recall, extraction and embeddings have their own costs.

Compare specific versions and configurations when evidence permits. The completed Q8.1 comparison does not establish a universal winner; native budgets
differ and one pass does not measure real coding mistakes prevented. See the
[release review](RELEASE_REVIEW.md) and [benchmark report](BENCHMARKS.md).

## A1 — Make first use demonstrable

Record `python examples/guard_demo.py --check`, followed by a real pair of sessions
on a disposable project: record a project-specific mistake, start a fresh session,
show the warning, then show the corrected edit passing. Explain which steps are
deterministic and which use a model. Use the existing [demo guide](DEMO.md).

Show installation, backend selection, the first remembered lesson and uninstall.
Link each agent to its actual integration recipe: Claude Code has native hooks;
Codex session capture uses the watch daemon; Cursor can use MCP. These are distinct
integration paths, not interchangeable "zero configuration" promises.

## A2 — Close the evidence gap

The [Q8.1 QA/Physics matrix](remeasurement-2026-10-30/README.md) is now complete,
including all five systems and all retained errors/costs. General superiority is
INCONCLUSIVE. It uses public data and a post-observation timeout amendment, so the
separate coding trial below remains necessary. Do not repeat the same public QA
matrix merely to chase a favorable headline.

Freeze the repaired engine and evaluation protocol before collecting confirmation
data. Keep S1/S4 development cases as regressions. Select unseen conversations and
repositories, include simple text/BM25 and linter baselines, and preserve failed runs.
Use the same reader, budgets and transport accounting across comparable arms;
document settings that a competitor does not support rather than silently adapting it.

Evaluate the product's central promise on coding sessions: repeated mistakes,
false alarms, overrides, harmful interventions, time to the first useful lesson,
and context cost. Retrieval QA alone does not measure mistake prevention. Predefine
the primary outcome, independent unit, analysis, sample size and stopping rule.
Use a separate judge or human adjudication for contested cases. Report uncertainty
at the conversation/project level where questions share a history.

Publish a portable bundle of selected question IDs, corpus hashes, arm pins,
configuration, per-question answers and verdicts, usage rows, and the exact engine
revision. Remove secrets and machine/account metadata. A narrative report or a hash
of a machine-local file cannot replace a publicly available reproduction bundle.
Do not present an inspected artifact as a newly repeated experiment.

## A3 — Run a focused adoption pilot

Recruit developers who already use coding agents on a persistent codebase.
Ask them to install it on a disposable copy first, then opt into their own project.
Collect feedback by consent; the product's no-telemetry promise stays intact.
Record setup failures, useful lessons, misses and noisy warnings, including cases
where a linter or a checked-in project instruction was the better tool.

Prepare three publication drafts: a short workflow demo, an implementation post
about Markdown/Git and guards, and a reproducible evaluation post after confirmation.
Start with the relevant developer communities and integration discussions. Broader
launches should link a working onboarding path and the current limitations.
Post from the maintainer's account only after reviewing the actual copy and evidence.

Automatic coding-agent memory is already a competitive feature: Mem0 documents
capture and recall plugins for Claude Code, Codex and Cursor in its
[official release notes](https://docs.mem0.ai/changelog/highlights). Lead with the
specific inspectable workflow and its trade-offs, rather than claiming competitors
only offer a library. This is a positioning inference, not a new comparative measurement.

### Developer-preview draft

> I built Nevertwice to keep project lessons across coding-agent sessions. It stores
> editable Markdown under Git, recalls relevant evidence, and can turn past mistakes
> into guard warnings before a later edit repeats them.
>
> The repository includes a deterministic, offline demo: record a mistake, distil a
> guard, flag a repeat, then let the corrected action pass. That demonstrates the
> mechanism; a real two-session project walkthrough is the next demonstration.
>
> Claude Code uses native hooks, Codex capture uses the watch daemon, and Cursor can
> connect through MCP. Model work has its own cost; an idle guard adds no context text.
> The repository reports a completed five-system QA/Physics comparison with explicit
> uncertainty and no universal winner. Independent real coding-task validation is still
> pending. I am looking for feedback on setup failures, useful warnings and noise.
>
> Code and setup: https://github.com/DonPlaton/nevertwice

### Implementation-post outline

Show the session-to-note-to-guard flow, then open the Markdown source and Git diff.
Explain budgeted recall, confidence/role boundaries and the reason raw episode
evidence also needs durable storage. Demonstrate deletion/rebuild and a false alarm
being overridden. Close with the cases a linter handles better and the current limits.

### Evaluation-post outline

Publish after confirmation: the predeclared question, frozen versions/configuration,
unseen data, independent unit, baselines and budgets; then per-project outcomes,
uncertainty, failures and portable raw artifacts. Distinguish repeated mistakes
prevented from QA correctness and writer prompt tokens from total cost. Until that
run exists, this remains an outline, not a results announcement.

## Public assets

The current [comparison figure](remeasurement-2026-10-30/README.md) shows all twelve
paired effects and simultaneous intervals, including negative and inconclusive
effects. Reproduce it from its exported source JSON with
`python tools/plot_remeasurement.py --analysis docs/remeasurement-2026-10-30/source-data.json --output-dir figure-replay`.
It preserves recorded statistics; it does not rerun models or replace historical scores.

`banner.png` and `social-preview.png` use coordinated editorial covers: warm paper,
dark typography, an orange marker and a path leaving a loop. It communicates the
product mechanism without a performance guarantee. The images were generated with
the built-in image generator; the SVG diagrams are deterministic code. The architecture
and four-frame demo use the same restrained accent and label costs/backends explicitly.

The scoreboard reads the historical comparison table in
`research/v3/REPORT-V3-STAGE-D-RU.md`. Regenerate it with
`python tools/make_diagrams.py --write`; the check mode remains
`python tools/make_diagrams.py`. It separates answer correctness, token overlap and
writer prompt tokens, and carries the sample scope and historical status on the image.

To use the cover as GitHub's link card, select `docs/social-preview.jpg` in the
repository's social-preview settings. Committing this file alone does not update
that setting. Keep the account avatar/logo independent of a repository cover.
The JPEG is an upload-sized encoding of the generated PNG, with the same composition;
it meets [GitHub's documented size and format guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/customizing-your-repositorys-social-media-preview).

### Cover generation prompt

Built-in `image_gen` mode, opaque background. Final prompt:

> Create a finished premium editorial GitHub repository banner for the open-source
> AI coding-agent memory project 'Nevertwice'. Wide landscape 2:1 composition,
> clean off-white paper (#F5F2EA), near-black typography and one restrained
> burnt-orange accent (#BA4D26). The image must be sharp and professionally typeset
> with lots of breathing room. Exact readable text: large 'Nevertwice'; beneath
> it 'Memory that acts before mistakes repeat.'; a small technical line 'AI coding
> agents / Markdown + Git / Zero core dependencies'. On the right, a memorable
> minimalist sculptural illustration: a thin black continuous path makes a loop,
> then encounters a small orange marker and bends forward into a clean straight
> trajectory; subtle ink-and-paper or machined ceramic depth, precise and
> architectural, the metaphor is experience changing the next action. Keep the
> left 60 percent calm for the words and the right 40 percent for the illustration.
> No gradients, neon glow, brains, network nodes, generic AI robots, fake interface
> screenshots, charts, percentages, medals, winner claims, guarantees, padlock
> icons, or additional text. Strong readability at 880px wide. Brand feels like a
> serious independent developer tool, beautifully made. All typography fully
> inside safe margins of 8 percent. Render one final banner with no mockup frame.

The social-preview variant used the generated banner as the edit reference with:

> Make a GitHub social preview version of this Nevertwice banner. Preserve the exact
> same wording, hierarchy, black serif wordmark and loop-to-forward-arrow illustration
> with the small orange marker. Keep the 2:1 landscape layout and safe margins. Change
> only the paper surface to a completely FLAT SOLID off-white #F5F2EA, with no paper
> grain or noise anywhere; simplify the sculpture to crisp flat black ink and a flat
> orange accent, no shadows or texture. This should be extremely clean, easily
> compressed, beautifully typeset, and readable at thumbnail size. Target 1280 by
> 640 pixels. All exact text must remain: 'Nevertwice'; 'Memory that acts before
> mistakes repeat.'; 'AI coding agents / Markdown + Git / Zero core dependencies'.
> No new words or elements.

## Publication gate

Before broad promotion: pass the repaired tree's required tests and clean package
checks, resolve any remaining platform-specific failures, publish the reviewed
patch release, and verify the PyPI artifact itself. Update release status in the
roadmap using current distribution evidence. The confirmation benchmark may follow
a limited developer preview; a universal superiority claim must wait for it.
