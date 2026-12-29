# ArchiMate® Export — developer notes

Technical notes for maintainers of the Turbo EA extension `local-jgelauff--archimate-export`.
The user guide is in [README.md](README.md).

## Files

- `extension.json` — manifest (key, capabilities, grants, permissions, entrypoints)
- `backend/` — Python package `turbo_ext_local_archimate_export` with the
  FastAPI router and the XML builder
- `frontend/entry.js` — UI page with a download button (React/MUI from
  `window.TurboEA.sdk`)
- `frontend/i18n.js` — translation bundles and helpers
- `frontend/en.js` — English strings (source language)
- `frontend/nl.js` — Dutch strings
- `wheels/` — the built `py3-none-any` wheel lands here
- `dist/` — the signed bundle (`.teax`)
- `CHANGELOG.md` — release notes for Turbo EA

## Languages

The extension's own texts are English. `frontend/nl.js` holds the Dutch
strings. The UI follows Turbo EA's own language setting through
`useTranslation()` (react-i18next from the host app: `i18n.language`, e.g.
`en`, `nl`, `de`). Since 0.6.1 there is no language picker on the page any
more: the extension always takes Turbo EA's language. The bundles cover the
built-in Turbo EA locales (de, fr, es, it, pt, zh, ru, da, ar) and the two
community languages Dutch (nl) and Swedish (sv); every bundle has the same
keys and the fallback for an unknown language is English.

## Architecture (after source-code research)

The SDK bridge `ctx.data.get_card_types()` / `get_relation_types()` does **not**
return the ArchiMate® mapping: `data_service._card_type_to_dict()` has no
`archimate_element` and `_relation_type_to_dict()` has no
`archimate_relationship` / `archimate_inverse`. The core endpoints
`GET /api/v1/metamodel/types` and `/api/v1/metamodel/relation-types` do
(`metamodel._serialize_type` / `_serialize_relation_type`).

Therefore:

1. The UI fetches `/metamodel/types` and `/metamodel/relation-types` with the
   `api` client (the user's session, so allowed) and POSTs them to the
   extension route.
2. The extension reads cards and relations through `ctx.data` (grant
   `core.cards.read`) and builds the XML.

The mapping values are **kebab-case ids** from the ArchiMate® 4 library
(`services/archimate.py`), for example `application-component`, `serving`,
`association-directed`. The exchange format uses CamelCase `xsi:type` names;
`_camel()` translates that, and `association-directed` → `Association`.

Fields in the metamodel:

- card type: `archimate_element` (kebab id or `null`);
- subtype: `subtypes[i].archimate_element` (wins over the card type);
- relation type: `archimate_relationship` + `archimate_inverse` (bool: the
  ArchiMate® source is the relation's target).

## Publisher name (required for this key)

The extension key is `local-jgelauff--archimate-export`: the shape
`local-<publisher>--<name>` is reserved for a **named** publisher. Such a bundle
only installs when the operator also lists the key by name:

```
EXTENSION_LOCAL_PUBLIC_KEYS=jgelauff=<public key>
```

An unnamed entry (just the key) trusts only plain `local-<name>` extensions and
refuses this bundle. Signing keys are kept locally and are not part of this
repository.

## Build and install

1. **Key pair** (once) with `scripts/extension-tools/teax.py` from the
   Turbo EA repository. Put the public key in `EXTENSION_LOCAL_PUBLIC_KEYS` on
   the Turbo EA server and restart the backend (use `docker compose up -d
   backend`; `restart` does not reload `.env`).
2. **Lint**: `python scripts/extension-tools/teax.py lint .`
3. **Wheel**: `pip wheel --no-deps -w wheels ./backend`
4. **Pack and sign**: `python scripts/extension-tools/teax.py pack . --key-file signing.key --out dist/local-jgelauff--archimate-export-0.3.0.teax`
5. **Upload**: Admin → Extensions → Installed → Install from file… (or POST
   `/api/v1/admin/extensions/install`), then apply, then restart the backend.
6. **Grant the permission** `ext.local-jgelauff--archimate-export.export` to the
   roles that may export (Admin → Users & Roles).

## Still to check

- **Schema**: Archi reads ArchiMate® 3.x; Turbo EA maps to ArchiMate® 4. Test
  with a small model in Archi whether the newer schemaLocation is needed.

## Diagrams as views (since 0.5.0)

The page has an optional checkbox **Export diagrams as views**. When set, the
frontend fetches `GET /diagrams` and every `GET /diagrams/{id}` with the signed-in
user's session (the SDK has no diagrams bridge, so there is no
`core.diagrams.read` grant to ask for) and posts the payloads along. The backend
adds `<views><diagrams>` to the exchange file:

- a DrawIO page becomes one `<view xsi:type="Diagram">`; a multi-page diagram
  becomes one view per page;
- a card cell (`<object cardId="…">`) becomes `<node xsi:type="Element">` with
  `elementRef="id-<uuid>"`; a card that is not in the export (hidden type,
  archived) is skipped and counted in the report;
- a relation line (`<object relationType="…">`) becomes a
  `<connection xsi:type="Relationship">` with `relationshipRef`, matched on
  `(relationType, sourceCardId, targetCardId)`. When the matched relation type
  has `archimate_inverse`, the connection is emitted in the ArchiMate® direction
  (the `<relationships>` section was already inverted). A drawn line with no
  matching stored relation becomes `<connection xsi:type="Line">` with the
  drawn label as its `<label>`;
- free shapes (layer boxes, plain rectangles) become
  `<node xsi:type="Container">` with their text as `<label>`;
- coordinates are flattened to absolute top-left integers (the exchange XSD
  wants non-negative ints); `x`/`y` at 0 clamp, sizes round to ≥ 1;
- `notation: "archimate"` (the on-screen ArchiMate® notation flag) does not gate
  the export by itself; the second checkbox **Only diagrams in ArchiMate®
  notation** filters on it.

Validated with `xmllint` against the official ArchiMate® 3.1 XSDs
(`archimate3_Diagram.xsd`); the XML with and without views validates. Note the
XSD has no `name` **attribute** on `<view>` — the view name is a child element.

## ArchiMate® shapes without a card (since 0.5.1)

A diagram can contain draw.io ArchiMate® stencil shapes that have no Turbo EA
card behind them (the GPP Woo diagram is the example: Product, Stuurgroep,
Projectgroep, Implementatieoverleg). The cell then has no `cardId`; the style
carries the element:

```
shape=mxgraph.archimate4.element;appType=product;archiDomain=business;
```

By default such a shape is a plain `<node xsi:type="Container">` with its text
as `<label>` (the 0.5.0 behaviour). With the third checkbox **ArchiMate® shapes
without a card as elements** the backend reads the stencil and makes it a real
element:

- the element type comes from `appType` plus `archiDomain` (the domain decides
  e.g. `collab` → `BusinessCollaboration` / `ApplicationCollaboration` /
  `TechnologyCollaboration`, `interface` → `ApplicationInterface` /
  `BusinessInterface` / `TechnologyInterface`); the ArchiMate® 3 stencil shape
  names (`mxgraph.archimate3.component`, …) are recognised too;
- the element gets a synthetic identifier `shape-<diagram>-p<page>-<cell>` in
  `<elements>`, with the shape's text as its `<name>`, so the view node is an
  `xsi:type="Element"` with an `elementRef` and shows the right ArchiMate®
  symbol;
- a `appType=generic` box, a layer box or a plain text label stays a
  Container;
- the report counts them in `views.loose_archimate`.

The option only does something when **Export diagrams as views** is on; the
default export is unchanged. The synthetic elements are part of the model in
the file but do not exist in Turbo EA, so importing the file into Archi adds
them as new elements.

## Card link property (since 0.6.0)

Every exported element carries a property with the link to its card in
Turbo EA:

```xml
<propertyDefinitions>
  <propertyDefinition identifier="prop-turboea-card" type="string">
    <name>Turbo EA card</name>
  </propertyDefinition>
</propertyDefinitions>
...
<element identifier="id-<uuid>" xsi:type="ApplicationComponent">
  <name>Openzaak</name>
  <properties>
    <property propertyDefinitionRef="prop-turboea-card">
      <value>https://ea.example/cards/<uuid></value>
    </property>
  </properties>
</element>
```

The base URL is the origin the extension page is loaded from
(`window.location.origin`), sent by the frontend as `base_url`; without it the
value is the relative path `/cards/<card-id>`. Synthetic elements made from a
loose ArchiMate® stencil (the 0.5.1 option) have no card behind them and
therefore no card link. In Archi the property is **Properties** → *Turbo EA
card*: select an element, open Properties, and the link is the value (copy it
into a browser). `card_link_property` can be turned off in the request body for
an export without the property; the page always sends it as true.

## Re-import properties and hierarchy (since 0.7.0)

Two request flags, both `False` by default so the plain export is unchanged:

- `export_properties` — every element gets `_card_property_pairs(...)` added to its
  `<properties>` (after the card link): `tea-card-type`, `tea-subtype`, `tea-status`,
  `tea-alias`, `tea-parent`, `tea-parent-label`, `tea-lifecycle-<phase>` (the five
  phases), one `tea-attr-<field key>` per non-derived card field (typed per the
  metamodel field type: `number`, `currency`, `boolean`, `date`, else `string`; a
  multiple select is several `<value>` children), `tea-tag` (tag names, one value
  each) and `tea-stakeholder` (`<email>=<role>`). Every relationship gets
  `tea-relation-type`, `tea-rel-attr-<field key>` for its own attributes and
  `tea-rel-lifecycle-<phase>`. The model gets `tea-export-version`.
- `export_hierarchy` — `parent_id` becomes an ArchiMate `Aggregation`
  relationship (parent -> child; `Composition` when the parent element is a
  `WorkPackage`), identifier `hier-<parent>-<child>`, ordered root-to-leaf on
  `(hierarchyLevel, name)`. Skipped: a pair that closes a parent cycle, a pair
  that already has an Aggregation/Composition from the relations (either way
  round), and a pair that involves a `Grouping` element. The report's `hierarchy` block also compares the
  stored `attributes.hierarchyLevel` with the depth of the parent chain
  (`level_mismatch`).

Details:

- All property definitions are collected in `_PropDefs` while building and written
  once into `<propertyDefinitions>` (with the card link definition) at the end —
  the XSD puts `propertyDefinitions` after `elements`/`relationships`/`views`.
- The property identifiers are stable and prefix-filterable (`tea-` for Turbo EA
  data, `prop-turboea-card` for the card link). `tea-attr-` keys are the field keys
  of the card type (unique across types in current Turbo EA; a field key on two
  types shares one definition, named after the first type's label).
- `hierarchyLevel` and `capabilityLevel` are never exported as properties: they
  are read-only derived (`app/services/hierarchy.py`) and `update_card`/`create_card`
  refuse them with the "read-only field" validation; an import derives the depth
  from `parent_id` instead. The value is used only for ordering and for the
  mismatch count.
- The hierarchy relationship is the card's hierarchy, not a relation: the
  `archimate_inverse` flag of a relation type does not apply to it.
- Test harness: `scratch-views/test_v070.py` builds the four combinations from the
  saved payloads; all four validate against the ArchiMate 3.1 XSDs
  (`archimate3_Model.xsd` + `archimate3_Diagram.xsd`, with `xml.xsd` local).

## Relationship matrix check (since 0.8.0)

The metamodel can map a relation to an ArchiMate® relationship that the standard
does not allow between the element types the cards map to (for example
`relAppToBizCtx` → Serving with a BusinessContext that has the `valueStream`
subtype, which is a ValueStream; or `relAppToITC` with `archimate_inverse` and an
ITComponent that has the `aiModel` subtype, which is an Artifact). Archi's model
checker (*Illegal relation*) rejects those.

`archimate_matrix.py` is a small module that carries Archi's relationship matrix
(`com.archimatetool.model/model/relationships.xml`, version 3.2, the same table
`RelationshipsMatrix` / `InvalidRelationsChecker` use):

- `_CONCEPTS` — the 62 ArchiMate concept names (columns, in order);
- `_ROWS` — one string per source concept, the 62 cells in `_CONCEPTS` order
  separated by a space; each cell is the set of key letters, `-` means no
  relationship allowed for the pair;
- `KEY_TO_RELATIONSHIP` — the key letters (`a` Access, `c` Composition,
  `f` Flow, `g` Aggregation, `i` Assignment, `n` Influence, `o` Association,
  `r` Realization, `s` Specialization, `t` Triggering, `v` Serving);
- `is_valid(source_type, target_type, relationship)` — the check; unknown
  types or names are not valid;
- `fallback_relationship(...)` — `Association` when the pair allows it (every
  element pair does), else `None`.

In `build_model`:

- every relationship is checked after the optional `archimate_inverse` swap,
  using the element types of the two cards (`exported_type`); when the
  configured relationship is not valid and `Association` is, the relationship
  is written as `Association` (same source/target/identifier, name and
  properties unchanged) and counted; when no relationship is allowed for the
  pair at all it is left out and counted as skipped;
- the report gets an `invalid_relationships` block: `count`, `replaced`,
  `skipped`, and `detail` (per original relationship, replacement and element
  types, sorted by count). Only present when something was changed;
- the hierarchy export checks the Aggregation/Composition too; an invalid one
  is skipped and the report's `hierarchy.skipped_detail.invalid_relationship`
  counts it (next to `grouping`, `cycle`, …). It is not turned into an
  Association: the hierarchy means "part of";
- the page shows the count in the report line (`report.invalidRelationships`,
  `report.asAssociation`).

To update the table when Archi changes `relationships.xml`, regenerate `_ROWS`
from the `source`/`target` elements of that file (`relations` attribute, `-`
for a missing value) with the same `_CONCEPTS` order.

Test harness: `scratch-views/test_v080_matrix.py` rebuilds a model from the
0.7.2 export Archi complained about (`turbo-ea-archimate-exchange(17).xml`),
checks that no written relationship is invalid and that the report counts match;
the output validates against the ArchiMate 3.1 XSDs (`archimate3_Diagram.xsd`).
