# Design principles

These principles guide every decision in Scanarr: interface, behaviour, code, documentation and releases. When two options both work, choose the one that follows them. Each principle states the rule, the reason, and the reference it builds on.

## 1. The user stays in control

**Rule.** Nothing irreversible happens without the user's action. Every change to user files can be undone or recovered.
**Why.** People trust an app with their files only when they can see and reverse what it does. A wrong guess that the user approved is a small problem. A wrong guess applied silently is a big one.
**In practice.** Review before Organize. Undo in History. Recycle instead of delete. Backups before updates.
**Reference.** Nielsen's heuristics: *User control and freedom*, *Error prevention*.

## 2. Every control works

**Rule.** No placeholder buttons, no dead links, no settings without an effect. A control that can't apply right now is disabled, not hidden, and not removed.
**Why.** A button that does nothing teaches users to distrust every button. Disabled controls show what is possible and when.
**In practice.** Each button maps to an endpoint covered by a test. If an action only applies in some states, it is disabled outside them.
**Reference.** Apple HIG: *Feedback*. Nielsen: *Consistency and standards*.

## 3. Show state, don't explain it

**Rule.** The interface shows the current state: status, counts, time, progress. It doesn't describe how the app works internally.
**Why.** Users act on state. Explanations of internals are for developers, add reading time, and go stale.
**In practice.** "Updated 2m ago", not "Counts from the index; reading them doesn't wake the HDD". Statuses (Pending, Fetching, Returned, Fix) replace paragraphs.
**Reference.** Nielsen: *Visibility of system status*, *Aesthetic and minimalist design*.

## 4. Say less

**Rule.** Labels are short and in sentence case. Helper text appears only where a mistake is likely, and is one line. No teaching tone, no reassurance, no "this lets you".
**Why.** Every extra word competes with the one that matters. A professional tool assumes a capable user.
**In practice.**
- Label: verb or noun (*Organize*, *Send back*, *API key*).
- Helper text: what to enter or where to find it (*qBittorrent → Options → Web UI → API Key*).
- Errors: what happened, then what to do (*qBittorrent unavailable. Check Settings → Apps.*).
- Not in UI copy: "simply", "just", "automatically by itself", "don't worry", internal design notes, the word "we".

**Reference.** Microsoft Writing Style Guide, Apple HIG *Writing*, Material *Writing*.

## 5. Consistency over novelty

**Rule.** The same thing looks and behaves the same everywhere: tabs, toolbars, selection, colours, wording.
**Why.** Users learn a pattern once. Every exception costs attention and creates support questions.
**In practice.** Shared theme variables. Grouped toolbars on every page. Ctrl/Shift selection in every list. One name per concept (Unsorted, Collection, Organize), used identically in the UI and the docs.
**Reference.** Nielsen: *Consistency and standards*.

## 6. Feel like software, not a web page

**Rule.** The app updates live, responds immediately and keeps its layout stable.
**Why.** Reloads and layout jumps break flow and make the app feel fragile.
**In practice.** Server-sent events for live data. Skeleton placeholders while loading. Optimistic updates where safe. No full-page reloads.
**Reference.** Google RAIL model (respond within 100 ms).

## 7. Safe by default

**Rule.** Defaults protect the user's files, disks, network and privacy. Riskier options need an explicit choice.
**Why.** Most users never change defaults, so the defaults are the product.
**In practice.** *Ask me first* is the default. Fake-file guard on. Free-space checks. No seeding. Secrets never logged. Least-privilege containers.
**Reference.** OWASP ASVS, Secure by Default (CISA).

## 8. Respect the hardware

**Rule.** Don't wake disks, poll networks or use memory without need.
**Why.** NAS and home-server users care about noise, power and drive life.
**In practice.** Read from the SSD index. Touch the HDD only when a download finishes or the user acts on the library. Back off on retries.

## 9. Fail clearly and recover automatically

**Rule.** Errors are specific and actionable. Recoverable failures heal without the user; unrecoverable ones stop safely and say why.
**Why.** "Internal Server Error" gives the user nothing to act on. Silent failure is worse.
**In practice.** API errors map to 4xx with a message. Damaged databases restore from backup. Failed updates roll back. Missing folders pause downloads instead of filling the system disk.
**Reference.** Nielsen: *Help users recognize, diagnose and recover from errors*.

## 10. Tested end to end

**Rule.** Each user-facing flow has a test that drives it the way the UI does.
**Why.** Unit tests miss wiring bugs. The bugs users actually hit sit between the page, the API and the file system.
**In practice.**
- Unit tests for naming and detection logic.
- An endpoint testbench that walks every flow over HTTP with the same config the page sends.
- A parse check on the page scripts.
- Browser screenshots for visual changes.
- CI runs everything on each pull request, and a release can't publish if tests fail.

**Reference.** Test pyramid (Fowler).

## 11. One page, one purpose

**Rule.** Each document does one job.

| Document | Job | Style |
|---|---|---|
| README | What it is, key features, where to go next | Overview, tables |
| INSTALL | Get it running | Numbered imperative steps |
| TROUBLESHOOTING | Fix a specific problem | **Symptom** → cause → fix, one paragraph each |
| CHANGELOG | What changed per version | Added / Changed / Fixed, one line per change |
| CONTRIBUTING | Build, test, release | Commands and checklists |
| DESIGN-PRINCIPLES | Why things are the way they are | Rule, reason, practice |

**Why.** Mixed documents are hard to scan and hard to maintain.
**Reference.** Diátaxis, Google developer documentation style guide.

## 12. Show the flow before building it

**Rule.** Design changes start as a visual: a mockup for screens, a flow diagram for processes. Build after agreement.
**Why.** A picture finds disagreements in minutes. Code finds them in days.
**In practice.** Flow diagrams use one shape per meaning: rounded for states, rectangles for actions, diamonds for decisions. Arrows are labelled with the trigger. Each diagram covers one flow, left to right or top to bottom.
**Reference.** BPMN and UML activity diagram conventions, simplified.

## 13. Release like a product

**Rule.** Every release has a version, a changelog entry and passing CI, and can be rolled back.
**Why.** Users decide whether to update from the changelog. Rollback makes updating safe.
**In practice.** Semantic versioning (MAJOR.MINOR.PATCH). Changelog entries written for users, not developers. Images tagged by version and `latest`. In-app update with backup and automatic rollback.
**Reference.** Semantic Versioning 2.0.0, Keep a Changelog 1.1.0.

---

## Copy checklist

Use before merging any UI or docs change.

- [ ] Each label is 1–3 words, in sentence case
- [ ] Helper text is one line and only where needed
- [ ] No internal details (how indexing, polling or caching works)
- [ ] No teaching or demo tone ("you can now…", "simply…", "this lets you…")
- [ ] Terms match the UI exactly (Unsorted, Collection, Organize, History)
- [ ] Errors say what happened and what to do
- [ ] Every control does something; inapplicable ones are disabled
- [ ] Docs steps are imperative and numbered
