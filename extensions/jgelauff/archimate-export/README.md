# ArchiMate® Export for Turbo EA

This extension adds a page **ArchiMate® Export** (under Admin) to Turbo EA. It writes the
repository to a single XML file in The Open Group's *ArchiMate® Model Exchange File Format*,
which you can open in Archi and other ArchiMate® tools.

The export follows the ArchiMate® mapping that already exists in your metamodel: each card
type has an ArchiMate® element type and each relation type an ArchiMate® relationship (set in
Admin → Metamodel). Cards of a type without a mapping are skipped and listed in the report.
Every exported element carries a property with a link back to the card in Turbo EA.

## Install

The extension is published in the Turbo EA community extensions library and the bundle is
signed with the publisher's own key. An instance only installs it once its operator trusts
that key.

1. On the server, add the publisher's public key to `.env`:

   ```
   EXTENSION_LOCAL_PUBLIC_KEYS=jgelauff=u6lO4xGZnahrG/jVEcnqWJcRe8sCYogBFQ2WzqaI5Qg=
   ```

   If the variable already holds keys, add this one after a comma. Restart the backend so
   the new setting is read (`docker compose up -d backend`).
2. In Turbo EA open **Admin → Extensions → Community**, pick **ArchiMate® Export** and
   install it. On an instance without access to the community list, download the `.teax`
   bundle from the release page and use **Admin → Extensions → Installed → Install from
   file**.
3. Give the permission `ext.local-jgelauff--archimate-export.export` to the roles that may
   export (Admin → Users & Roles). Users without it do not see the page.
4. Reload the page. **ArchiMate® Export** is in the Admin menu (the user menu, under Settings).

## Using the page

The page has six checkboxes and a **Download XML** button. All are off by default, so the
plain export contains the elements and relationships only.

| Option | What it does |
|---|---|
| Include archived cards | Also exports cards that are archived. |
| Export diagrams as views | Adds every Turbo EA diagram as an ArchiMate® view, so the drawings come along with the model. A diagram with more than one page gives one view per page. |
| Only diagrams in ArchiMate® notation | Limits the views to diagrams that are drawn in ArchiMate® notation. Only available when diagrams are exported. |
| Create ArchiMate® elements in the export for ArchiMate® shapes in diagrams without a link to Turbo EA cards | For diagrams that contain ArchiMate® shapes that are not linked to a card: the shape becomes a real ArchiMate® element in the model instead of a grouped box. Only available when diagrams are exported. |
| Export card fields as properties | Every element and relationship also carries the card's fields, lifecycle dates, tags and stakeholder roles as ArchiMate® properties, so a model can be rebuilt from the file (see below). |
| Export the card hierarchy as aggregation relationships | The card hierarchy (parent and child cards) is added to the model as ArchiMate® Aggregation relationships. |

After the download the page shows a short report: how many elements and relationships were
written, how many cards were skipped and why (card types or relation types without an
ArchiMate® mapping), how many relationships were written as Association because the
metamodel's relationship is not allowed between the ArchiMate® element types the cards map
to, and, when diagrams are included, how many views, nodes, connections
and loose lines the file holds. With the hierarchy option it also shows how many hierarchy
links were written and skipped and how many cards carry a hierarchy level that disagrees
with the depth of their parent chain.

### Relationship types the ArchiMate® standard does not allow

The mapping of the metamodel is followed, but the ArchiMate® standard does not allow every
relationship between every pair of element types. Turbo EA can express more than the
standard: the relation type `relAppToBizCtx` is a Serving relationship for a BusinessContext,
which is a Business Function by default, but a BusinessContext with the *valueStream*
subtype is exported as an ArchiMate® Value Stream, and no Serving relationship exists from
an Application Component to a Value Stream. The same holds for an ITComponent with the
*aiModel* subtype (an Artifact): the Serving relationship towards the application cannot be
written, because ArchiMate® has no Serving from an Artifact. Archi's model checker reports
these as *Illegal relation*.

The export therefore checks every relationship against the ArchiMate® relationship matrix
(the same table Archi uses) before writing it:

- the relationship is written as usual when the matrix allows it for the two element types;
- otherwise it is written as **Association**, the one relationship the standard allows
  between all elements, and counted in the report; the file keeps the relationship with
  its original name, properties and relation type, so nothing is lost;
- a hierarchy link (the *Export the card hierarchy as aggregation relationships* option)
  whose Aggregation/Composition is not allowed between the two element types is left out
  rather than turned into an Association: the hierarchy says "part of", and an Association
  would say the opposite. Such links are counted under *skipped* in the report, just like a
  Grouping link. The most common case is an Organization with a region subtype: the card is
  an ArchiMate® Location, and a Business Actor may not aggregate a Location.

The report counts the changed relationships (by original relationship and element types)
and the page shows the total. The element and relationship types themselves are not
changed: the file still says what the metamodel says.

### Diagrams as views

A drawing in Turbo EA is a diagram of shapes and lines. When it was made by placing cards
on the canvas, the export can link every shape back to its card and every line to the
relationship it represents:

- a card on the canvas becomes an element node that refers to the exported element, so it
  shows with its ArchiMate® symbol in Archi;
- a line between two cards becomes a relationship connection. Its direction follows the
  ArchiMate® direction of the relationship (the relation type's "inverse" setting is taken
  into account);
- a line that does not correspond to a stored relationship in the repository is kept as a
  plain line with its label, so nothing is lost from the drawing;
- a shape without a card (a layer box, a text label, a plain rectangle) is kept as a group
  with its text as label.

Diagrams in which the shapes are not linked to cards — for example a drawing built from
free ArchiMate® stencils such as Product or Business Collaboration — show up as group boxes
unless the fourth option is on. With that option the stencil is recognised and each such
shape becomes a real element of the model, with its own type and the text on the shape as
its name. Those elements are only part of the export file: they do not exist in Turbo EA,
so importing the file into Archi adds them as new elements. Leave the option off if the
file should contain the repository and nothing more.

### Link back to the card

Every element that comes from a card gets the property **Turbo EA card** with the URL of
that card on your instance (for example `https://turbo.example/cards/<id>`). In Archi you
find it on an element under **Properties**; copy the value into a browser to open the card.
The URL is built from the address the Turbo EA page was opened on, so it works for any
host name. Elements that come from loose ArchiMate® shapes (the fourth option) have no card
and therefore no link property.

### Card fields as properties

With **Export card fields as properties** on, every element that comes from a card carries
the values needed to rebuild the card from the file, as properties under the element's
**Properties** in Archi. Property names are prefixed `tea-`:

- `tea-card-type`, `tea-subtype` — the Turbo EA card type key and subtype key (the ArchiMate®
  symbol alone does not say which card type a shape is: Organization and Provider are both
  an ArchiMate® Business Actor);
- `tea-status`, `tea-alias`, `tea-parent`, `tea-parent-label`;
- `tea-lifecycle-plan`, `tea-lifecycle-phaseIn`, `tea-lifecycle-active`,
  `tea-lifecycle-phaseOut`, `tea-lifecycle-endOfLife` — the lifecycle dates as `YYYY-MM-DD`;
- `tea-attr-<field key>` — every field of the card type with a value. A text, URL or single
  select field is a string, a number or percentage is a number, a cost is a currency, a
  boolean is `true`/`false`, a date is `YYYY-MM-DD`; a multiple select field gives one
  property with several values. The property's display name is the field's label from the
  metamodel;
- `tea-tag` — one value per tag; `tea-stakeholder` — `<e-mail>=<role>` per stakeholder.

Relationships carry `tea-relation-type`, their own attributes as `tea-rel-attr-<field key>`
(a relation type has its own field list, for example the usage type or the CRUD flags) and
their lifecycle dates as `tea-rel-lifecycle-<phase>`. The model itself carries
`tea-export-version` with the extension version that wrote the file.

The read-only derived fields (`hierarchyLevel`, `capabilityLevel`) are left out: Turbo EA
recomputes them from the parent link. Every property is declared once in the file's
property definitions with its data type, so Archi shows and edits the same types. A value
that is absent means "no value"; the export writes no empty properties.

### Card hierarchy as aggregation relationships

With **Export the card hierarchy as aggregation relationships** on, every card with a parent
card gets an ArchiMate® **Aggregation** relationship from its parent to it (ArchiMate®
*Composition* when the parent is a WorkPackage, i.e. an Initiative). The relationship is
named after the card's parent label when one is set. The links are written from the root
down, ordered on hierarchy level and name.

A parent–child pair that already has an Aggregation or Composition from the repository's
own relations is skipped, so no double diamond appears; a pair that involves a Grouping
element (TechCategory, Platform) is skipped as well. The report counts the links written
and skipped, and how many cards have a stored hierarchy level that disagrees with the depth
of their parent chain (a sign of a missed recalculation).

## Notes and limits

- The exchange file follows the ArchiMate® 3.1 XSD that The Open Group publishes for the
  Model Exchange File Format; there is no separate schema for ArchiMate® 4. The type names
  in the file come from the ArchiMate® mapping of the metamodel, which in current Turbo EA
  releases follows ArchiMate® 4. Archi opens the file as a normal 3.x exchange model.
- Cards of a card type without an ArchiMate® element, and relations of a relation type
  without an ArchiMate® relationship, are skipped and counted in the report; the file stays
  valid.
- A card that is not exported (hidden card type, archived when archived cards are
  excluded) is left out of the views as well.
- The extension reads cards and relations through the Turbo EA extension SDK
  (`core.cards.read`) and fetches the metamodel and the diagrams with the signed-in user's
  own session. It changes nothing in the repository and writes to no other service.
- The page follows the language setting of Turbo EA: English, Dutch, Swedish, German,
  French, Spanish, Italian, Portuguese, Chinese, Russian, Danish and Arabic.
- If two diagrams in Turbo EA carry the same name, both appear as views in the file; the
  export does not merge diagrams.

## Trademarks

ArchiMate® is a registered trademark of The Open Group. The ArchiMate® modeling language is a standard of The Open Group.

## Licence

MIT, see `LICENSE`. Source code and developer notes: see the `turbo-ea-archimate-export`
repository of `jgelauff` on GitHub.
