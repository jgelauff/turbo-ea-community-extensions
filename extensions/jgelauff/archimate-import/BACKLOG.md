# Backlog — remarks on the ArchiMate® Import extension

Working list of remarks, to be handled together in a next release. Newest remark
at the bottom of its section. Each entry has an id, so it can be referred to in
a commit or a changelog line.

Status: `open` · `in progress` · `done` (move the line to "Done" with the
version that fixed it).

## Remarks from the user

| id | date | remark | status |
|---|---|---|---|
| U-01 | 2026-12-29 | A `ValueStream` in an ArchiMate® model (from another tool: no `tea-*` properties) must map to the card type `BusinessContext` with subtype `valueStream`, but the preview makes it a *conflict*: "Meerdere subtypes voor ValueStream: BusinessContext/valueStream, BusinessContext/customerJourney". Related to B-09 (choosing between candidates). Rule 3 (exact subtype-key match) and rule 4 (suffix match, `TechnologyService` → ITComponent/`service`) confirmed. | done (0.2.0) |

### U-01 — diagnosis

`_choose_card_type()` returns a conflict as soon as an ArchiMate® element type has
more than one candidate in the metamodel. For `ValueStream` both candidates are a
subtype of the same card type: `BusinessContext/valueStream` and
`BusinessContext/customerJourney`. The card type is not in doubt there — only the
subtype is, and one of the two names the element exactly:

- `camel(valueStream)` = `ValueStream` = the element type → pick `valueStream`;
- `camel(customerJourney)` = `CustomerJourney` → does not match.

Proposed rule in `_choose_card_type()` (does not change the genuinely ambiguous
elements — `BusinessActor` → Organization/Provider and `Grouping` →
Platform/TechCategory stay a conflict on the card type):

1. exactly one plain card type (no subtype) → use it (as now: `Capability` →
   BusinessCapability, `BusinessProcess` → BusinessProcess);
2. several plain card types → conflict (as now);
3. only subtypes of **one** card type → pick the one whose subtype key, camel
   cased, equals the element type (`valueStream` → ValueStream);
4. no exact match, but exactly one subtype whose name is a suffix of the element
   type (`service` → TechnologyService) → pick that one;
5. otherwise → conflict with the candidates, as now.

Rule 4 applies as well (confirmed 2026-12-29): `TechnologyService` maps to
`ITComponent` with subtype `service` (the suffix match on `service`), not a
conflict.

Expected result for the ValueStream test file: `ValueStream` → `BusinessContext`
/ `valueStream` (create), and the `Capability` → `ValueStream` Realization
becomes a relationship row instead of a conflict.

## Findings from the maintainer

Things noticed while testing the round-trip with the export extension (0.7.0+).

| id | date | type | remark | status |
|---|---|---|---|---|
| B-01 | 2026-12-29 | bug | A plain export (without *Export card fields as properties*) carries no `tea-alias`, and the preview then proposes to clear the alias of a card that has one (`alias: "APP-A" → ""`). The same holds for every `tea-*` value that is simply absent: absence in a plain export does not mean "empty in Turbo EA". Needs the same treatment as the parent: only change it when the file actually carries the property (a properties export), otherwise leave it. | done (0.2.0) |
| B-02 | 2026-12-29 | bug | A file without `<documentation>` for an element (e.g. an Archi file where the description was emptied) proposes `description: "<old>" → ""`. Decide whether an absent documentation means "clear" or "leave": for a properties export the documentation is always written, so absent = cleared; for a plain export from another tool, absent should probably mean "leave". | done (0.2.0) |
| B-03 | 2026-12-29 | gap | `tea-status` is exported but not imported: an archived card in the file stays as it is (preview says *unchanged*). No way yet to archive/restore from an import. | done (0.2.0) |
| B-04 | 2026-12-29 | gap | `tea-tag` is exported but not imported: tags are lost on a round-trip. | done (0.2.0) |
| B-05 | 2026-12-29 | gap | `tea-stakeholder` is exported (`email=role`) but not imported: stakeholder role assignments are lost on a round-trip. | done (0.2.0) |
| B-06 | 2026-12-29 | gap | `tea-rel-lifecycle-<phase>` is exported but not imported: relation lifecycle dates are lost on a round-trip. | done (0.2.0) |
| B-07 | 2026-12-29 | gap | `tea-parent-label` is exported but not imported. | done (0.2.0) |
| B-08 | 2026-12-29 | wish | A relationship whose endpoint element is not selected in the preview fails at apply time ("Eindpunt niet gevonden (niet geselecteerd of niet aangemaakt)"). Could selecting a relationship auto-select its endpoints, or the preview mark such rows. | done (0.2.0) |
| B-09 | 2026-12-29 | wish | For a pair with several possible relation types (e.g. `Serving` ApplicationComponent–BusinessProcess) the row is a conflict with the candidates in the note; there is no way to choose one in the preview. | done (0.2.0) |
| B-10 | 2026-12-29 | wish | A file from another tool (no `id-<uuid>`, no `tea-*` properties) always creates new cards. Name+type matching to an existing card is not done; decide whether it should be offered (as a conflict row with the existing card, like the sibling-name check). | done (0.2.0) |
| B-11 | 2026-12-29 | minor | The filter chip is one state shared by the *Elements* and *Relationships* tabs: filtering on *conflict* in one tab carries over to the other. | done (0.2.0) |
| B-12 | 2026-12-29 | minor | *Select all* also checks *unchanged* rows (harmless: apply skips them), so the "Apply selected (n)" count includes rows that will not write anything. | done (0.2.0) |
| B-13 | 2026-12-29 | minor | `GET /import/status` is never used by the page. | done (0.2.0) |
| B-14 | 2026-12-29 | i18n | Only English and Dutch bundles exist; the export extension ships 12 languages. Add the other community languages if this is offered to the community repository. | done (0.2.0) |
| B-15 | 2026-12-29 | question | Relation `attributes` are sent wholesale on `update` rows: an attribute that exists on the relation but is not in the file is not cleared (only the file's keys are compared), which matches the card behaviour — confirm this is intended for relations too. | done (0.2.0) |

## Done

| id | version | what |
|---|---|---|
| — | 0.1.3 | Location and Grouping (a `BusinessActor` with the `region` subtype, `Platform`, `TechCategory`) showed up as *changed* (`parent_id → ""`) in a round-trip because the export skips the `hier-` link for them. The parent is now only touched when the file says something about it. |
| — | 0.1.2 | A child whose parent is created in the same import now gets the parent's new card id. |
| — | 0.1.1 | Dangling `parent_id` on a conflict parent, sibling-name conflict (Jira), duplicate in the file, short error text. |
