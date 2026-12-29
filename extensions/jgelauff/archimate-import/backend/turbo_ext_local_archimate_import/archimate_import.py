"""Imports an ArchiMate® Exchange File Format (XML) file into Turbo EA.

The extension has three routes under ``/api/v1/ext/<key>/``:

* ``POST /import/preview``  — parse the XML, check the element and
  relationship types against the ArchiMate® mapping in the metamodel and
  return per-row what would be created, updated, skipped or conflicts;
* ``POST /import/apply``    — perform the selected rows through the extension
  data bridge, in one audited batch (rollback in Admin → Audit log);
* ``GET  /import/status``   — a small "is the extension started" check.

The preview is stateless: the file is sent along on every call. Nothing is
stored in the database and the metamodel is never changed: an ArchiMate®
element type without a card type in the metamodel is a conflict row.

Round-trip with the ArchiMate® Export extension (0.7.0+ with the "Export card
fields as properties" option): the card id is read from the element
identifier ``id-<uuid>`` (or the ``prop-turboea-card`` link), the card type
and subtype from ``tea-card-type`` / ``tea-subtype``, the fields from
``tea-attr-<key>``, the lifecycle from ``tea-lifecycle-<phase>``, the parent
from ``tea-parent``, and the relationship type from ``tea-relation-type``.
Without those properties the metamodel mapping (``archimate_element``,
``archimate_relationship`` + ``archimate_inverse``) is used.
"""
from __future__ import annotations

import hashlib
import logging
import re
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.services.extensions.sdk import (  # noqa: F401
    ExtensionContext,
    ExtensionJob,
    ExtensionMigration,
    get_current_user,
    require_permission,
)


logger = logging.getLogger(__name__)

KEY = "local-jgelauff--archimate-import"
IMPORT_PERM = f"ext.{KEY}.import"

router = APIRouter()
_state: dict[str, Any] = {"ctx": None}

NS = "http://www.opengroup.org/xsd/archimate/3.0/"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
XSI_TYPE = f"{{{XSI}}}type"

# Property identifiers written by the export extension (0.6.0 / 0.7.0).
P_CARD_LINK = "prop-turboea-card"
P_CARD_TYPE = "tea-card-type"
P_SUBTYPE = "tea-subtype"
P_STATUS = "tea-status"
P_ALIAS = "tea-alias"
P_PARENT = "tea-parent"
P_LIFECYCLE = "tea-lifecycle-"
P_ATTR = "tea-attr-"
P_TAG = "tea-tag"
P_STAKEHOLDER = "tea-stakeholder"
P_PARENT_LABEL = "tea-parent-label"
P_REL_TYPE = "tea-relation-type"
P_REL_ATTR = "tea-rel-attr-"
P_REL_LIFECYCLE = "tea-rel-lifecycle-"

LIFECYCLE_PHASES = ("plan", "phaseIn", "active", "phaseOut", "endOfLife")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DERIVED_FIELDS = {"hierarchyLevel", "capabilityLevel"}


# --- small helpers ---------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _camel(kebab: str | None) -> str | None:
    """'application-component' -> 'ApplicationComponent'."""
    if not kebab:
        return None
    value = str(kebab).strip()
    if value == "association-directed":
        return "Association"
    parts = [p for p in value.replace("_", "-").split("-") if p]
    if not parts:
        return None
    return "".join(p[0].upper() + p[1:] for p in parts)


def _safe_parse(xml: str) -> ET.Element:
    """Parse XML without DTD or entity expansion (same guard as the export)."""
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate(namespace_separator=" ")

    def _no_doctype(*_args: Any) -> None:
        raise ET.ParseError("DTD declarations are not accepted in ArchiMate® exchange XML")

    def _q(name: str) -> str:
        ns, _, local = name.rpartition(" ")
        return f"{{{ns}}}{local}" if ns else name

    def _start(name: str, attrs: dict[str, str]) -> None:
        builder.start(_q(name), {_q(k): v for k, v in attrs.items()})

    def _end(name: str) -> None:
        builder.end(_q(name))

    parser.StartDoctypeDeclHandler = _no_doctype
    parser.EntityDeclHandler = _no_doctype
    parser.UnparsedEntityDeclHandler = _no_doctype
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(xml, True)
    except expat.ExpatError as exc:
        raise ET.ParseError(str(exc)) from exc
    root = builder.close()
    if root is None:
        raise ET.ParseError("empty document")
    return root


def _child_text(el: ET.Element, local: str) -> str:
    for child in el:
        if _local(child.tag) == local:
            return child.text or ""
    return ""


def _has_child(el: ET.Element, local: str) -> bool:
    """Whether the element has this child at all (an empty one counts)."""
    return any(_local(child.tag) == local for child in el)


def _props_of(el: ET.Element) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for child in el:
        if _local(child.tag) != "properties":
            continue
        for prop in child:
            if _local(prop.tag) != "property":
                continue
            ref = prop.get("propertyDefinitionRef") or ""
            values = [v.text or "" for v in prop if _local(v.tag) == "value"]
            out.setdefault(ref, []).extend(values)
    return out


# --- parsing the exchange file --------------------------------------------


def parse_exchange(xml: str) -> dict[str, Any]:
    """Parse the model into plain dicts: name, elements, relationships."""
    root = _safe_parse(xml.strip())
    if _local(root.tag) != "model":
        raise ValueError("Not an ArchiMate® exchange file: the root element is not <model>")

    name = ""
    elements: list[dict[str, Any]] = []
    relationships: list[dict[str, Any]] = []
    for child in root:
        local = _local(child.tag)
        if local == "name" and not name:
            name = (child.text or "").strip()
        elif local == "elements":
            for el in child:
                if _local(el.tag) != "element":
                    continue
                elements.append(
                    {
                        "identifier": el.get("identifier") or "",
                        "type": el.get(XSI_TYPE) or "",
                        "name": _child_text(el, "name").strip(),
                        "documentation": _child_text(el, "documentation").strip(),
                        "has_documentation": _has_child(el, "documentation"),
                        "properties": _props_of(el),
                    }
                )
        elif local == "relationships":
            for rel in child:
                if _local(rel.tag) != "relationship":
                    continue
                relationships.append(
                    {
                        "identifier": rel.get("identifier") or "",
                        "type": rel.get(XSI_TYPE) or "",
                        "source": rel.get("source") or "",
                        "target": rel.get("target") or "",
                        "name": _child_text(rel, "name").strip(),
                        "documentation": _child_text(rel, "documentation").strip(),
                        "has_documentation": _has_child(rel, "documentation"),
                        "properties": _props_of(rel),
                    }
                )
    return {"name": name, "elements": elements, "relationships": relationships}


# --- metamodel mapping ------------------------------------------------------


def _card_type_index(card_types: list[dict]) -> dict[str, list[tuple[str, str | None]]]:
    """ArchiMate® element name -> [(card type key, subtype key or None)]."""
    index: dict[str, list[tuple[str, str | None]]] = {}
    for t in card_types or []:
        key = str(t.get("key") or "")
        element = _camel(t.get("archimate_element"))
        if element:
            index.setdefault(element, []).append((key, None))
        for st in t.get("subtypes") or []:
            sub_element = _camel(st.get("archimate_element"))
            if sub_element:
                index.setdefault(sub_element, []).append((key, st.get("key")))
    return index


def _choose_card_type(
    archi_type: str, card_types_by_key: dict[str, dict], index: dict[str, list[tuple[str, str | None]]]
) -> tuple[str | None, str | None, str]:
    """(card type, subtype, note) for an ArchiMate® element type.

    1. exactly one card type without a subtype -> that one;
    2. several card types without a subtype -> conflict (the card type itself
       is in doubt: BusinessActor -> Organization or Provider, Grouping ->
       Platform or TechCategory);
    3. only subtypes of ONE card type -> the subtype whose key, camel cased,
       equals the element type (valueStream -> BusinessContext/valueStream,
       customerJourney does not count);
    4. no exact match but exactly one subtype whose key is a suffix of the
       element type (service -> TechnologyService) -> that one;
    5. otherwise a conflict with the candidates in the note.
    """
    candidates = index.get(archi_type, [])
    if not candidates:
        return None, None, f"Geen kaarttype in het metamodel voor ArchiMate®-element {archi_type}"
    plain = [c for c in candidates if c[1] is None]
    if len(plain) == 1:
        return plain[0][0], None, ""
    if len(plain) > 1:
        return None, None, "Meerdere kaarttypen voor " + archi_type + ": " + ", ".join(c[0] for c in plain)

    card_types = {c[0] for c in candidates}
    if len(card_types) == 1:
        # only subtypes of one card type: the subtype is the only question
        exact = [c for c in candidates if _camel(c[1]) == archi_type]
        if len(exact) == 1:
            return exact[0][0], exact[0][1], ""
        suffix = [
            c for c in candidates
            if c[1] and archi_type.lower().endswith(str(c[1]).lower())
        ]
        if len(suffix) == 1:
            return suffix[0][0], suffix[0][1], ""

    if len(candidates) == 1:
        return candidates[0][0], candidates[0][1], ""
    return (
        None,
        None,
        "Meerdere subtypes voor " + archi_type + ": "
        + ", ".join(f"{c[0]}/{c[1]}" for c in candidates),
    )


def _choose_relation_type(
    archi_relation: str, source_type: str, target_type: str, relation_types: list[dict]
) -> tuple[dict | None, list[dict]]:
    """The Turbo EA relation type for an ArchiMate® relationship + card types.

    Returns (the single match, []) or (None, the candidates) when several
    relation types fit the pair (or none does: the list is empty then).
    """
    matches: list[dict] = []
    for rt in relation_types or []:
        if _camel(rt.get("archimate_relationship")) != archi_relation:
            continue
        source, target = rt.get("source_type_key"), rt.get("target_type_key")
        if rt.get("archimate_inverse"):
            # The ArchiMate® direction is the reverse of the Turbo EA direction.
            if target == source_type and source == target_type:
                matches.append(rt)
        elif source == source_type and target == target_type:
            matches.append(rt)
    if len(matches) == 1:
        return matches[0], []
    return None, matches


def _relation_direction(rt: dict) -> tuple[str, str]:
    """(source side, target side) in the ArchiMate® direction: 'source' / 'target'.

    Returns ('target', 'source') when archimate_inverse is set: the ArchiMate®
    source is the Turbo EA target.
    """
    if rt.get("archimate_inverse"):
        return "target", "source"
    return "source", "target"


# --- field values ------------------------------------------------------------


def _field_defs(card_types: list[dict]) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for t in card_types or []:
        key = str(t.get("key") or "")
        for section in t.get("fields_schema") or []:
            for field in section.get("fields") or []:
                if field.get("key"):
                    out[(key, str(field["key"]))] = field
    return out


def _coerce_value(values: list[str], field_type: str | None) -> Any:
    if field_type == "multiple_select":
        return list(values)
    text = values[0] if values else ""
    if field_type in ("number", "percentage", "cost"):
        try:
            number = float(text)
        except ValueError:
            return text
        return int(number) if number.is_integer() else number
    if field_type == "boolean":
        return text.strip().lower() in ("true", "yes", "1")
    return text


def _card_id_of(identifier: str, props: dict[str, list[str]]) -> str | None:
    """The Turbo EA card id behind an element identifier, if any."""
    if identifier.startswith("id-"):
        candidate = identifier[3:]
        if _UUID_RE.fullmatch(candidate):
            return candidate.lower()
    for value in props.get(P_CARD_LINK, []):
        match = _UUID_RE.search(value)
        if match:
            return match.group(0).lower()
    return None


def _relationship_id_of(identifier: str) -> str | None:
    if identifier.startswith("rel-"):
        candidate = identifier[4:]
        if _UUID_RE.fullmatch(candidate):
            return candidate.lower()
    return None


def _card_dict(card: Any) -> dict[str, Any]:
    """Normalise an ExtCard (or any object with the same fields) to a dict."""
    def get(name: str, default: Any = None) -> Any:
        if isinstance(card, dict):
            return card.get(name, default)
        return getattr(card, name, default)

    return {
        "id": str(get("id") or ""),
        "type": str(get("type") or ""),
        "subtype": get("subtype"),
        "name": get("name") or "",
        "description": get("description"),
        "parent_id": get("parent_id"),
        "parent_label": get("parent_label"),
        "alias": get("alias"),
        "status": get("status") or "ACTIVE",
        "lifecycle": dict(get("lifecycle") or {}),
        "attributes": dict(get("attributes") or {}),
    }


def _relation_dict(rel: Any) -> dict[str, Any]:
    def get(name: str, default: Any = None) -> Any:
        if isinstance(rel, dict):
            return rel.get(name, default)
        return getattr(rel, name, default)

    return {
        "id": str(get("id") or ""),
        "type": str(get("type") or ""),
        "source_id": str(get("source_id") or ""),
        "target_id": str(get("target_id") or ""),
        "attributes": dict(get("attributes") or {}),
        "description": get("description"),
        "lifecycle": dict(get("lifecycle") or {}),
    }


def _error_text(exc: Exception) -> str:
    """A short, readable message for a failed row write (409 prose, not the SQL).

    Only a message the bridge raised on purpose (an HTTPException detail) is passed on.
    Any other exception text can carry internals (SQL, paths, driver messages): it is
    logged and the caller gets a fixed message (CodeQL py/stack-trace-exposure).
    """
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict) and detail.get("message"):
        return str(detail["message"])
    if isinstance(detail, str) and detail:
        return detail
    logger.warning("ArchiMate import row write failed: %s", exc)
    return "Schrijffout (zie de log van de backend)"


def _same(old: Any, new: Any) -> bool:
    if old is None:
        old = ""
    if new is None:
        new = ""
    if isinstance(old, list) or isinstance(new, list):
        a = old if isinstance(old, list) else ([old] if old != "" else [])
        b = new if isinstance(new, list) else ([new] if new != "" else [])
        return [str(x) for x in a] == [str(x) for x in b]
    return str(old).strip() == str(new).strip()


# --- preview -----------------------------------------------------------------


def build_preview(
    *,
    xml: str,
    card_types: list[dict],
    relation_types: list[dict],
    existing_cards: dict[str, dict],
    existing_relations: dict[str, dict],
    tag_index: dict[str, str] | None = None,
    tag_by_id: dict[str, str] | None = None,
    existing_tags: dict[str, list[str]] | None = None,
    users_by_email: dict[str, dict] | None = None,
    users_by_id: dict[str, dict] | None = None,
    existing_stakeholders: dict[str, list[dict]] | None = None,
    relation_choices: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Everything the preview page shows, computed from the file and the current state.

    ``existing_cards`` must also hold the parent cards named by ``tea-parent`` /
    the ``hier-`` links (the route fetches them): a parent that is neither in
    the file nor among the existing cards does not exist and is not written.

    What a missing property means depends on the file. Only a *properties
    export* (the export extension with "Export card fields as properties":
    ``tea-card-type`` on the element) carries every value, so there an absent
    ``tea-alias`` / ``tea-status`` / ``tea-tag`` / ``tea-parent`` means "empty
    in Turbo EA". A plain export or a file from another tool carries none of
    them, and absence then means "the file does not say" — the existing value
    is left alone. The same goes for ``<documentation>``: absent in a plain
    export leaves the description, absent in a properties export clears it.

    ``tag_index`` maps a lower-cased tag name to its tag id, ``tag_by_id``
    the tag id to its name and ``existing_tags`` a card id to its tag ids.
    ``users_by_email`` maps a lower-cased e-mail to the user ``{id, email}``,
    ``users_by_id`` the id to the same dict, and ``existing_stakeholders`` a
    card id to its ``{user_id, role}`` rows. Without them (or when the file
    has no such properties) tags and stakeholders are not compared.
    ``relation_choices`` maps a relationship identifier to the Turbo EA
    relation type the user picked in the preview for a pair with several
    candidates (see ``_choose_relation_type``).
    """
    parsed = parse_exchange(xml)
    card_types_by_key = {str(t.get("key") or ""): t for t in card_types or []}
    index = _card_type_index(card_types)
    field_defs = _field_defs(card_types)

    elements_out: list[dict[str, Any]] = []
    by_identifier: dict[str, dict[str, Any]] = {}
    parent_links: dict[str, str] = {}  # child identifier -> parent identifier (hier- relationships)

    for rel in parsed["relationships"]:
        if rel["identifier"].startswith("hier-"):
            parent_links[rel["target"]] = rel["source"]

    # identifiers the file itself brings (so a parent may be created in the same import)
    file_identifiers = {el["identifier"] for el in parsed["elements"]}

    for el in parsed["elements"]:
        identifier = el["identifier"]
        props = el["properties"]
        archi_type = el["type"]
        row: dict[str, Any] = {
            "identifier": identifier,
            "archimate_type": archi_type,
            "name": el["name"],
            "documentation": el["documentation"],
            "card_type": None,
            "subtype": None,
            "card_id": None,
            "action": "conflict",
            "changes": {},
            "note": "",
            "warning": "",
        }

        card_id = _card_id_of(identifier, props)
        row["card_id"] = card_id
        # A properties export (the export extension with "Export card fields
        # as properties") carries every tea-* value, so an absent one means
        # "empty in Turbo EA". A plain export or a file from another tool
        # carries none: absence there means "the file does not say".
        props_export = P_CARD_TYPE in props
        row["properties_export"] = props_export

        # card type: the export property when present and known, else the
        # card type of the existing card (by id), else the metamodel mapping.
        existing = existing_cards.get(card_id) if card_id else None
        ctype = None
        subtype = None
        declared = (props.get(P_CARD_TYPE) or [""])[0]
        declared_sub = (props.get(P_SUBTYPE) or [""])[0] or None
        if declared and declared in card_types_by_key:
            ctype = declared
            subtype = declared_sub
        elif existing is not None and existing["type"] in card_types_by_key:
            ctype = existing["type"]
            subtype = declared_sub or existing.get("subtype")
        else:
            ctype, subtype, note = _choose_card_type(archi_type, card_types_by_key, index)
            if ctype is None:
                row["note"] = note
                elements_out.append(row)
                by_identifier[identifier] = row
                continue
            if declared_sub and declared_sub != subtype:
                subtype = declared_sub

        row["card_type"] = ctype
        row["subtype"] = subtype

        # desired values from the file
        lifecycle = {
            phase: (props.get(P_LIFECYCLE + phase) or [""])[0]
            for phase in LIFECYCLE_PHASES
            if (props.get(P_LIFECYCLE + phase) or [""])[0]
        }
        attributes: dict[str, Any] = {}
        for ref, values in props.items():
            if not ref.startswith(P_ATTR):
                continue
            key = ref[len(P_ATTR):]
            if key in DERIVED_FIELDS:
                continue
            field = field_defs.get((ctype, key))
            attributes[key] = _coerce_value(values, (field or {}).get("type"))
        alias = (props.get(P_ALIAS) or [None])[0]
        alias_known = P_ALIAS in props or props_export
        status = (props.get(P_STATUS) or [None])[0]
        status_known = P_STATUS in props or props_export
        parent_label = (props.get(P_PARENT_LABEL) or [None])[0]
        parent_id = (props.get(P_PARENT) or [None])[0]
        # Whether the file says anything about this element's parent at all:
        # a tea-parent property, a hier- link, or the tea-card-type of a
        # properties export (there a missing tea-parent means "no parent").
        # None of the three is there when the file was exported without
        # properties and the hierarchy link was skipped (Grouping, or a pair
        # the ArchiMate matrix does not allow, like BusinessActor -> Location).
        # Then the parent is unknown here and the existing parent must be left
        # alone, not cleared.
        parent_known = P_PARENT in props or identifier in parent_links or P_CARD_TYPE in props
        tag_names = [str(v) for v in (props.get(P_TAG) or []) if str(v).strip()]
        stakeholder_lines = [str(v) for v in (props.get(P_STAKEHOLDER) or []) if str(v).strip()]
        # documentation: the export writes it when the card has one, so in a
        # properties export an absent one means "empty"; in a plain export or
        # another tool's file, absent means the file does not say.
        documentation_known = el.get("has_documentation", False) or props_export
        documentation = (el["documentation"] if documentation_known else
                         (existing.get("description") if existing is not None else "") or "")
        if not parent_id and identifier in parent_links:
            parent_identifier = parent_links[identifier]
            parent_row = next(
                (e for e in parsed["elements"] if e["identifier"] == parent_identifier), None
            )
            if parent_row is not None:
                parent_id = _card_id_of(parent_row["identifier"], parent_row["properties"]) or (
                    "new:" + parent_identifier
                )

        if existing is not None and not declared_sub and subtype is None:
            # the file carries no subtype (plain export, element with one card type):
            # do not clear the subtype the card already has
            subtype = existing.get("subtype")

        # a parent must exist: in the file (created first) or among the existing
        # cards; a dangling parent_id makes the card write fail on the foreign key
        if parent_id and not str(parent_id).startswith("new:"):
            file_card_ids = {
                _card_id_of(e["identifier"], e["properties"]) for e in parsed["elements"]
            }
            if parent_id not in existing_cards and parent_id not in file_card_ids:
                row["warning"] = (
                    f"Ouder-kaart {parent_id} bestaat niet (meer); de kaart wordt "
                    "aangemaakt zonder ouder"
                )
                parent_id = None
        if parent_id and str(parent_id).startswith("new:"):
            parent_identifier = str(parent_id)[len("new:"):]
            if parent_identifier not in file_identifiers:
                row["warning"] = "Ouder-kaart staat niet in het bestand; wordt zonder ouder aangemaakt"
                parent_id = None

        desired = {
            "name": el["name"],
            "description": documentation,
            "subtype": subtype,
            "alias": alias,
            "parent_id": parent_id,
            "parent_label": parent_label,
            "status": status or (existing.get("status") if existing is not None else "ACTIVE"),
            "lifecycle": lifecycle,
            "attributes": attributes,
            "tags": tag_names,
            "stakeholders": stakeholder_lines,
        }
        # No parent information in the file: keep whatever the card has.
        row["parent_known"] = parent_known
        if not parent_known:
            desired["parent_id"] = existing.get("parent_id") if existing is not None else None
        # a value the file does not carry keeps the existing one
        if not alias_known:
            desired["alias"] = existing.get("alias") if existing is not None else None
        if not status_known:
            desired["status"] = existing.get("status") if existing is not None else "ACTIVE"
        row["alias_known"] = alias_known
        row["status_known"] = status_known
        row["documentation_known"] = documentation_known
        row["tags_known"] = bool(tag_names) or (props_export and P_TAG in props)
        row["stakeholders_known"] = bool(stakeholder_lines) or (
            props_export and P_STAKEHOLDER in props
        )
        row["desired"] = desired

        if existing is not None and existing["type"] != ctype:
            row["action"] = "conflict"
            row["note"] = (
                f"Kaart {card_id} bestaat als {existing['type']}, niet als {ctype}"
            )
            elements_out.append(row)
            by_identifier[identifier] = row
            continue

        if existing is None:
            row["action"] = "create"
        else:
            changes: dict[str, dict[str, Any]] = {}
            fields = ["name", "description", "subtype", "alias", "parent_id", "parent_label", "status"]
            if not documentation_known:
                fields.remove("description")
            if not alias_known:
                fields.remove("alias")
            if not status_known:
                fields.remove("status")
            if not parent_known:
                fields.remove("parent_id")
            if not parent_label and (existing.get("parent_label") or "") == "":
                fields.remove("parent_label")
            for field in fields:
                new = desired.get(field)
                old = existing.get(field)
                if new is None and old in (None, ""):
                    continue
                if not _same(old, new):
                    changes[field] = {"old": old if old is not None else "", "new": new if new is not None else ""}
            old_lifecycle = existing.get("lifecycle") or {}
            for phase, value in lifecycle.items():
                if not _same(old_lifecycle.get(phase), value):
                    changes[f"lifecycle.{phase}"] = {"old": old_lifecycle.get(phase) or "", "new": value}
            old_attributes = existing.get("attributes") or {}
            for key, value in attributes.items():
                if not _same(old_attributes.get(key), value):
                    changes[f"attr.{key}"] = {"old": old_attributes.get(key, ""), "new": value}
            # status: archived <-> active is a change of the status field; the
            # bridge has archive_card / restore_card for it, not update_card
            if "status" in changes and changes["status"]["new"] not in ("ACTIVE", "ARCHIVED"):
                changes.pop("status")
            row["changes"] = changes
            row["action"] = "update" if changes else "skip"

        # tags and stakeholders: resolve the names / e-mail addresses to ids
        # for a new card as well as for a changed one
        if row["tags_known"] and tag_index and existing_tags is not None:
            wanted_names = [n.strip() for n in tag_names if n.strip()]
            wanted_ids = []
            unknown_tags = []
            for n in wanted_names:
                tid = tag_index.get(n.lower())
                if tid:
                    wanted_ids.append(tid)
                else:
                    unknown_tags.append(n)
            row["tags_to_set"] = wanted_ids
            row["tags_unknown"] = unknown_tags
            if unknown_tags:
                row["warning"] = (row.get("warning") + " · " if row.get("warning") else "") + (
                    "Onbekende tag(s): " + ", ".join(unknown_tags) + " (worden niet gezet)"
                )
            if existing is not None:
                have_ids = list(existing_tags.get(existing["id"], []))
                if sorted(set(wanted_ids)) != sorted(set(have_ids)):
                    row["changes"]["tags"] = {
                        "old": ", ".join(sorted((tag_by_id or {}).get(t, t) for t in have_ids)),
                        "new": ", ".join(sorted(wanted_names)),
                    }
                if row["changes"] and row["action"] == "skip":
                    row["action"] = "update"
        if row["stakeholders_known"] and users_by_email and existing_stakeholders is not None:
            wanted = []
            unknown_users = []
            for line in stakeholder_lines:
                who, _, role = line.partition("=")
                email = who.strip().lower()
                role = role.strip()
                if not email or not role:
                    continue
                user = users_by_email.get(email)
                if user is None:
                    unknown_users.append(who.strip())
                    continue
                wanted.append((user["id"], role))
            row["stakeholders_to_add"] = [{"user_id": uid, "role": r} for uid, r in wanted]
            row["stakeholders_unknown"] = unknown_users
            if unknown_users:
                row["warning"] = (row.get("warning") + " · " if row.get("warning") else "") + (
                    "Onbekende gebruiker(s): " + ", ".join(unknown_users) + " (worden niet toegewezen)"
                )
            if existing is not None:
                have = sorted((s_row["user_id"], s_row["role"])
                              for s_row in existing_stakeholders.get(existing["id"], []))
                if sorted(set(wanted)) != have:
                    def label(pairs: list[tuple[str, str]]) -> str:
                        return ", ".join(f"{who}={role}" for who, role in pairs)

                    known_users = users_by_id or {}
                    row["changes"]["stakeholders"] = {
                        "old": label(sorted(
                            (known_users.get(uid, {}).get("email") or uid, role)
                            for uid, role in have
                        )),
                        "new": label(sorted(
                            (line.partition("=")[0].strip().lower(),
                             line.partition("=")[2].strip())
                            for line in stakeholder_lines
                        )),
                    }
                row["stakeholders_to_remove"] = [
                    {"user_id": uid, "role": r} for uid, r in have if (uid, r) not in set(wanted)
                ]
                if row["changes"] and row["action"] == "skip":
                    row["action"] = "update"

        elements_out.append(row)
        by_identifier[identifier] = row

    # a child of a conflict element cannot get its parent: flag it in the preview
    conflict_rows = {r["identifier"]: r for r in elements_out if r["action"] == "conflict"}
    for row in elements_out:
        if row["action"] == "conflict" or row.get("warning"):
            continue
        desired = row.get("desired") or {}
        parent = desired.get("parent_id")
        if not parent:
            continue
        parent_key = str(parent)
        parent_row = None
        if parent_key.startswith("new:"):
            parent_row = conflict_rows.get(parent_key[len("new:"):])
        else:
            for other in elements_out:
                if other["action"] == "conflict" and other.get("card_id") == parent_key:
                    parent_row = other
                    break
        if parent_row is not None:
            row["warning"] = (
                f"Ouder {parent_row['name']} is een conflict en wordt niet aangemaakt; "
                "de kaart blijft op het hoogste niveau"
            )
            desired["parent_id"] = None

    # a second new card of the same type and name under the same parent cannot
    # be created (Turbo EA refuses a duplicate name at the same level)
    seen_new: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in elements_out:
        if row["action"] != "create":
            continue
        desired = row.get("desired") or {}
        key = (
            str(row["card_type"] or ""),
            (desired.get("name") or row["name"]).strip().lower(),
            str(desired.get("parent_id") or ""),
        )
        first = seen_new.get(key)
        if first is not None:
            row["action"] = "conflict"
            row["note"] = (
                f"Zelfde type en naam als {first['name']} in het bestand ({first['identifier']})"
            )
        else:
            seen_new[key] = row

    relationships_out: list[dict[str, Any]] = []
    for rel in parsed["relationships"]:
        identifier = rel["identifier"]
        if identifier.startswith("hier-"):
            continue  # folded into the element's parent_id
        archi_relation = rel["type"]
        source_el = by_identifier.get(rel["source"])
        target_el = by_identifier.get(rel["target"])
        row = {
            "identifier": identifier,
            "archimate_type": archi_relation,
            "name": rel["name"],
            "documentation": rel["documentation"],
            "source": source_el["name"] if source_el else rel["source"],
            "target": target_el["name"] if target_el else rel["target"],
            "source_identifier": rel["source"],
            "target_identifier": rel["target"],
            "relation_type": None,
            "source_card": None,
            "target_card": None,
            "action": "conflict",
            "changes": {},
            "note": "",
        }
        relationships_out.append(row)

        if source_el is None or target_el is None:
            row["note"] = "Eindpunt niet gevonden in het bestand"
            continue
        if source_el["card_type"] is None or target_el["card_type"] is None:
            row["note"] = "Eindpunt heeft geen kaarttype (conflict bij het element)"
            continue

        rt, candidates = _choose_relation_type(
            archi_relation, source_el["card_type"], target_el["card_type"], relation_types
        )
        if rt is None and candidates:
            # several relation types fit this pair: the preview offers the
            # candidates and the user picks one (relation_choices)
            row["candidates"] = [
                {
                    "key": c["key"],
                    "label": c.get("label") or c["key"],
                    "source_type": c.get("source_type_key"),
                    "target_type": c.get("target_type_key"),
                    "inverse": bool(c.get("archimate_inverse")),
                }
                for c in candidates
            ]
            picked = (relation_choices or {}).get(identifier, "")
            if picked:
                chosen = next((c for c in candidates if c["key"] == picked), None)
                if chosen is not None:
                    rt = chosen
                    candidates = []
        if rt is None:
            if candidates:
                row["note"] = "Meerdere relatietypen mogelijk: " + ", ".join(
                    str(c.get("key")) for c in candidates
                )
            else:
                row["note"] = (
                    f"Geen Turbo EA-relatietype voor {archi_relation} tussen "
                    f"{source_el['card_type']} en {target_el['card_type']}"
                )
            continue

        row["relation_type"] = rt["key"]
        src_side, tgt_side = _relation_direction(rt)
        src_identifier = rel["source"] if src_side == "source" else rel["target"]
        tgt_identifier = rel["target"] if tgt_side == "target" else rel["source"]
        src_el = by_identifier[src_identifier]
        tgt_el = by_identifier[tgt_identifier]
        row["source_identifier"] = src_identifier
        row["target_identifier"] = tgt_identifier
        row["source"] = src_el["name"]
        row["target"] = tgt_el["name"]
        row["source_card"] = src_el["card_id"]
        row["target_card"] = tgt_el["card_id"]

        # relationship attributes from the export properties
        attributes: dict[str, Any] = {}
        schema = {
            str(f.get("key")): f for f in (rt.get("attributes_schema") or []) if isinstance(f, dict)
        }
        for ref, values in rel["properties"].items():
            if ref.startswith(P_REL_ATTR):
                key = ref[len(P_REL_ATTR):]
                attributes[key] = _coerce_value(values, (schema.get(key) or {}).get("type"))
        row["attributes"] = attributes
        rel_lifecycle = {
            phase: (rel["properties"].get(P_REL_LIFECYCLE + phase) or [""])[0]
            for phase in LIFECYCLE_PHASES
            if (rel["properties"].get(P_REL_LIFECYCLE + phase) or [""])[0]
        }
        row["desired"] = {
            "description": rel["name"],
            "attributes": attributes,
            "lifecycle": rel_lifecycle,
        }

        rel_id = _relationship_id_of(identifier)
        existing = existing_relations.get(rel_id) if rel_id else None
        if existing is not None:
            if (
                existing["type"] != rt["key"]
                or existing["source_id"] != src_el["card_id"]
                or existing["target_id"] != tgt_el["card_id"]
            ):
                row["action"] = "conflict"
                row["note"] = "Relatie-id bestaat met een ander type of andere eindpunten"
                continue
            changes = {}
            if not _same(existing.get("description"), rel["name"]):
                changes["description"] = {
                    "old": existing.get("description") or "",
                    "new": rel["name"],
                }
            for key, value in attributes.items():
                if not _same((existing.get("attributes") or {}).get(key), value):
                    changes[f"attr.{key}"] = {
                        "old": (existing.get("attributes") or {}).get(key, ""),
                        "new": value,
                    }
            old_rel_lifecycle = existing.get("lifecycle") or {}
            for phase, value in rel_lifecycle.items():
                if not _same(old_rel_lifecycle.get(phase), value):
                    changes[f"lifecycle.{phase}"] = {
                        "old": old_rel_lifecycle.get(phase) or "",
                        "new": value,
                    }
            row["changes"] = changes
            row["action"] = "update" if changes else "skip"
        else:
            row["action"] = "create"

    def summary(rows: list[dict]) -> dict[str, int]:
        counts = {"create": 0, "update": 0, "skip": 0, "conflict": 0}
        for r in rows:
            counts[r["action"]] = counts.get(r["action"], 0) + 1
        return counts

    # mapping check: the ArchiMate types present in the file against the metamodel
    used_elements: dict[str, int] = {}
    for row in elements_out:
        used_elements[row["archimate_type"]] = used_elements.get(row["archimate_type"], 0) + 1
    used_relations: dict[str, int] = {}
    for row in relationships_out:
        used_relations[row["archimate_type"]] = used_relations.get(row["archimate_type"], 0) + 1

    mapping = {
        "elements": [
            {
                "archimate_type": archi_type,
                "count": count,
                "mapped": bool(index.get(archi_type)),
                "card_types": sorted({c[0] for c in index.get(archi_type, [])}),
            }
            for archi_type, count in sorted(used_elements.items())
        ],
        "relationships": [
            {
                "archimate_type": archi_type,
                "count": count,
                "mapped": any(
                    _camel(rt.get("archimate_relationship")) == archi_type
                    for rt in relation_types or []
                ),
            }
            for archi_type, count in sorted(used_relations.items())
        ],
    }

    return {
        "sha256": hashlib.sha256(xml.encode("utf-8")).hexdigest(),
        "model_name": parsed["name"],
        "elements": elements_out,
        "relationships": relationships_out,
        "summary": {
            "elements": summary(elements_out),
            "relationships": summary(relationships_out),
        },
        "mapping": mapping,
    }


def _recount(preview: dict[str, Any]) -> None:
    """Recompute the element/relationship summary after a post-check changed rows."""
    def counts(rows: list[dict]) -> dict[str, int]:
        c = {"create": 0, "update": 0, "skip": 0, "conflict": 0}
        for r in rows:
            c[r["action"]] = c.get(r["action"], 0) + 1
        return c

    preview["summary"] = {
        "elements": counts(preview["elements"]),
        "relationships": counts(preview["relationships"]),
    }


async def _check_sibling_conflicts(ctx: ExtensionContext, preview: dict[str, Any]) -> None:
    """Turn a *create* row into a *conflict* when the card already exists.

    Turbo EA refuses a second active card of the same type with the same name
    under the same parent (``card_uniqueness.check_sibling_name_unique``: 409).
    The file may carry a new identifier for a card that is already there under
    another id — the preview shows the existing card instead of failing later.
    """
    for row in preview["elements"]:
        if row["action"] != "create":
            continue
        desired = row.get("desired") or {}
        name = (desired.get("name") or row["name"] or "").strip()
        if not name:
            continue
        parent = desired.get("parent_id")
        if parent and str(parent).startswith("new:"):
            continue  # the parent is created in this same import: no existing sibling
        try:
            page = await ctx.data.search_cards(
                type=row["card_type"], search=name, parent_id=parent or None, page_size=50
            )
        except Exception:  # noqa: BLE001 - a failed search is not a reason to block
            continue
        wanted = name.lower()
        for card in getattr(page, "items", []) or []:
            c = _card_dict(card)
            if (
                c["type"] == row["card_type"]
                and c["name"].strip().lower() == wanted
                and (c.get("parent_id") or None) == (parent or None)
            ):
                row["action"] = "conflict"
                row["existing_card_id"] = c["id"]
                row["note"] = (
                    f'Kaart van type {row["card_type"]} met naam "{c["name"]}" bestaat al '
                    f"op dit niveau (kaart {c['id']})"
                )
                break

    # a relationship whose endpoint is now a conflict cannot be created either
    conflict_ids = {r["identifier"] for r in preview["elements"] if r["action"] == "conflict"}
    for row in preview["relationships"]:
        if row["action"] == "conflict":
            continue
        if row["source_identifier"] in conflict_ids or row["target_identifier"] in conflict_ids:
            row["action"] = "conflict"
            row["note"] = "Eindpunt is een conflict (zie tab Elementen)"
    _recount(preview)


# --- routes -----------------------------------------------------------------


class ImportRequest(BaseModel):
    xml: str
    card_types: list[dict[str, Any]] = []
    relation_types: list[dict[str, Any]] = []
    relation_choices: dict[str, str] = {}


class ApplyRequest(ImportRequest):
    element_ids: list[str] = []
    relationship_ids: list[str] = []


async def _existing_state(
    ctx: ExtensionContext, identifier_rows: list[tuple[str, str | None]]
) -> tuple[dict[str, dict], dict[str, dict]]:
    """Fetch the cards and relations the file refers to."""
    card_ids = sorted({cid for cid, _ in identifier_rows if cid})
    cards: dict[str, dict] = {}
    for start in range(0, len(card_ids), 500):
        chunk = card_ids[start:start + 500]
        try:
            rows = await ctx.data.get_cards(chunk)
        except Exception:  # noqa: BLE001 - a missing id or a denied read is not fatal
            rows = []
        for card in rows:
            d = _card_dict(card)
            cards[d["id"]] = d

    relations: dict[str, dict] = {}
    if card_ids:
        for start in range(0, len(card_ids), 500):
            chunk = card_ids[start:start + 500]
            try:
                rows = await ctx.data.get_relations_for(chunk)
            except Exception:  # noqa: BLE001
                rows = []
            for rel in rows:
                d = _relation_dict(rel)
                relations[d["id"]] = d
    return cards, relations


async def _caps_state(ctx: ExtensionContext, identifier_rows: list[tuple[str, str | None]]) -> dict[str, Any]:
    """Tags, users and stakeholders the preview needs, best effort.

    Every call is wrapped: a missing grant (core.users.read, or a bridge
    without the tag / stakeholder methods) only means that part is not
    compared, never that the preview fails.
    """
    out: dict[str, Any] = {}
    card_ids = sorted({cid for cid, _ in identifier_rows if cid})

    tag_index: dict[str, str] = {}
    tag_by_id: dict[str, str] = {}
    try:
        for group in await ctx.data.get_tag_groups():
            for tag in group.get("tags") or []:
                if not tag.get("id") or not tag.get("name"):
                    continue
                tag_index[str(tag["name"]).strip().lower()] = str(tag["id"])
                tag_by_id[str(tag["id"])] = str(tag["name"])
    except Exception:  # noqa: BLE001 - no grant or no bridge: no tag check
        tag_index, tag_by_id = {}, {}
    out["tag_index"] = tag_index
    out["tag_by_id"] = tag_by_id

    existing_tags: dict[str, list[str]] = {}
    if card_ids and tag_by_id:
        for cid in card_ids:
            try:
                existing_tags[cid] = [str(t) for t in await ctx.data.get_card_tags(cid)]
            except Exception:  # noqa: BLE001
                existing_tags[cid] = []
    out["existing_tags"] = existing_tags

    users_by_email: dict[str, dict] = {}
    users_by_id: dict[str, dict] = {}
    try:
        users = ctx.users
        for user in await users.list(include_inactive=True):
            item = {
                "id": str(user.id),
                "email": str(user.email or ""),
                "display_name": str(user.display_name or ""),
            }
            if item["email"]:
                users_by_email[item["email"].strip().lower()] = item
            users_by_id[item["id"]] = item
    except Exception:  # noqa: BLE001 - no core.users.read grant: no stakeholder check
        users_by_email, users_by_id = {}, {}
    out["users_by_email"] = users_by_email
    out["users_by_id"] = users_by_id

    existing_stakeholders: dict[str, list[dict]] = {}
    if card_ids and users_by_id:
        try:
            rows = await ctx.data.get_stakeholders_for(card_ids)
            for row in rows:
                existing_stakeholders.setdefault(str(row.card_id), []).append(
                    {"user_id": str(row.user_id), "role": str(row.role)}
                )
        except Exception:  # noqa: BLE001
            existing_stakeholders = {}
    out["existing_stakeholders"] = existing_stakeholders
    return out


def _identifiers_in(xml: str) -> list[tuple[str, str | None]]:
    """(card id, relationship id) pairs a quick scan finds, for the state lookup.

    Also collects the parent card ids named by ``tea-parent`` and by the ``hier-``
    links, so the preview can tell an existing parent from a dangling one.
    """
    try:
        parsed = parse_exchange(xml)
    except (ET.ParseError, ValueError):
        return []
    out: list[tuple[str, str | None]] = []
    for el in parsed["elements"]:
        out.append((_card_id_of(el["identifier"], el["properties"]), None))
        for value in el["properties"].get(P_PARENT, []):
            match = _UUID_RE.search(value)
            if match:
                out.append((match.group(0).lower(), None))
    for rel in parsed["relationships"]:
        out.append((None, _relationship_id_of(rel["identifier"])))
        if rel["identifier"].startswith("hier-"):
            # the parent of a hier- link is an element of the file: its card id too
            parent_cid = _card_id_of(rel["source"], {})
            if parent_cid:
                out.append((parent_cid, None))
    return out


@router.post("/import/preview")
async def import_preview(
    body: ImportRequest,
    dependencies=[Depends(require_permission(IMPORT_PERM))],
) -> dict[str, Any]:
    ctx = _state.get("ctx")
    if ctx is None:
        raise HTTPException(status_code=503, detail="The extension has not started yet")
    try:
        scan = _identifiers_in(body.xml)
        existing_cards, existing_relations = await _existing_state(ctx, scan)
        caps = await _caps_state(ctx, scan)
        preview = build_preview(
            xml=body.xml,
            card_types=body.card_types,
            relation_types=body.relation_types,
            existing_cards=existing_cards,
            existing_relations=existing_relations,
            relation_choices=getattr(body, "relation_choices", {}) or {},
            **caps,
        )
        await _check_sibling_conflicts(ctx, preview)
        return preview
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"XML niet leesbaar: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import/apply")
async def import_apply(
    body: ApplyRequest,
    user: Any = Depends(get_current_user),
    dependencies=[Depends(require_permission(IMPORT_PERM))],
) -> dict[str, Any]:
    ctx = _state.get("ctx")
    if ctx is None:
        raise HTTPException(status_code=503, detail="The extension has not started yet")
    try:
        scan = _identifiers_in(body.xml)
        existing_cards, existing_relations = await _existing_state(ctx, scan)
        caps = await _caps_state(ctx, scan)
        preview = build_preview(
            xml=body.xml,
            card_types=body.card_types,
            relation_types=body.relation_types,
            existing_cards=existing_cards,
            existing_relations=existing_relations,
            relation_choices=getattr(body, "relation_choices", {}) or {},
            **caps,
        )
        await _check_sibling_conflicts(ctx, preview)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"XML niet leesbaar: {exc}") from exc

    selected_elements = set(body.element_ids)
    selected_relations = set(body.relationship_ids)
    report = {"created": 0, "updated": 0, "skipped": 0, "errors": [], "conflicts": 0}
    created_ids: dict[str, str] = {}  # element identifier -> new card id
    # old card id (the id an element had in the file) -> new card id, for the
    # cards created in pass 1: a child's tea-parent still names the OLD id
    file_card_to_new: dict[str, str] = {}

    # One import is more than one audited batch: Turbo EA caps the writes in
    # one batch (EXTENSION_MAX_WRITES_PER_BATCH, 500 by default) and every
    # card, parent link, tag, stakeholder and relation counts as a write.
    # When a write hits that cap the bridge has not executed it yet, so the
    # batch is closed, a new one is opened under the next part number and the
    # same write is tried again. The limit is the operator's, not ours.
    batch_state: dict[str, Any] = {"cm": None, "labels": []}
    base_label = f"ArchiMate® import {preview['model_name'] or ''}".strip()

    async def open_batch() -> None:
        part = len(batch_state["labels"]) + 1
        lbl = base_label if part == 1 else f"{base_label} ({part})"
        cm = ctx.data.batch(lbl)
        await cm.__aenter__()
        batch_state["cm"] = cm
        batch_state["labels"].append(lbl)

    async def close_batch(exc: BaseException | None = None) -> None:
        cm = batch_state["cm"]
        batch_state["cm"] = None
        if cm is None:
            return
        if exc is None:
            await cm.__aexit__(None, None, None)
        else:
            await cm.__aexit__(type(exc), exc, exc.__traceback__)

    async def write(step: Any) -> Any:
        """Run one bridge write; on the per-batch cap, continue in a new batch."""
        while True:
            try:
                return await step()
            except Exception as exc:  # noqa: BLE001
                if "per-batch write cap" not in str(exc):
                    raise
                await close_batch()
                await open_batch()

    async def run() -> None:
        # pass 1: the elements themselves (name, description, subtype, fields, lifecycle)
        for row in preview["elements"]:
            if row["identifier"] not in selected_elements:
                continue
            if row["action"] == "conflict":
                report["conflicts"] += 1
                continue
            if row["action"] == "skip":
                report["skipped"] += 1
                continue
            desired = row.get("desired") or {}
            try:
                if row["action"] == "create":
                    card = await write(lambda: ctx.data.create_card(
                        type=row["card_type"],
                        name=desired.get("name") or row["name"] or "(naamloos)",
                        subtype=desired.get("subtype"),
                        description=desired.get("description") or None,
                        lifecycle=desired.get("lifecycle") or None,
                        attributes=desired.get("attributes") or None,
                        alias=desired.get("alias") or None,
                    ))
                    created_ids[row["identifier"]] = str(card.id)
                    if row.get("card_id"):
                        # the file's old id for this element now points at the new card
                        file_card_to_new[row["card_id"]] = str(card.id)
                    report["created"] += 1
                else:
                    patch: dict[str, Any] = {}
                    for field in ("name", "description", "subtype", "alias"):
                        if f"{field}" in row["changes"]:
                            patch[field] = desired.get(field)
                    # attributes: send only the changed keys (update_card merges)
                    attr_patch = {
                        k[len("attr."):]: v["new"]
                        for k, v in row["changes"].items()
                        if k.startswith("attr.")
                    }
                    if attr_patch:
                        patch["attributes"] = attr_patch
                    lifecycle = {
                        phase: row["changes"][f"lifecycle.{phase}"]["new"]
                        for phase in LIFECYCLE_PHASES
                        if f"lifecycle.{phase}" in row["changes"]
                    }
                    if lifecycle:
                        patch["lifecycle"] = lifecycle
                    if patch:
                        await write(lambda: ctx.data.update_card(row["card_id"], patch))
                    report["updated"] += 1
            except Exception as exc:  # noqa: BLE001 - report per row, keep going
                report["errors"].append(
                    {"identifier": row["identifier"], "name": row["name"], "error": _error_text(exc)}
                )
                continue

            # status, tags and stakeholders are separate bridge calls on the
            # same card (the card exists now, also for a create row)
            card_id = created_ids.get(row["identifier"]) or row.get("card_id")
            if not card_id:
                continue
            try:
                status = (row.get("desired") or {}).get("status") or "ACTIVE"
                change_status = row["action"] == "create" or "status" in row.get("changes", {})
                if change_status and status in ("ACTIVE", "ARCHIVED"):
                    if status == "ARCHIVED":
                        await write(lambda: ctx.data.archive_card(card_id))
                    elif row["action"] == "create":
                        # a new card is ACTIVE already
                        pass
                    else:
                        await write(lambda: ctx.data.restore_card(card_id))
                if row.get("tags_known") and row.get("tags_to_set") is not None:
                    tag_ids = row.get("tags_to_set") or []
                    if row["action"] == "create" or "tags" in row.get("changes", {}):
                        await write(lambda: ctx.data.set_card_tags(card_id, tag_ids))
                if row.get("stakeholders_known") and row.get("stakeholders_to_add") is not None:
                    if row["action"] == "create" or "stakeholders" in row.get("changes", {}):
                        for assignment in row.get("stakeholders_to_add") or []:
                            await write(lambda a=assignment: ctx.data.assign_stakeholder(
                                card_id, a["user_id"], a["role"]
                            ))
                        for assignment in row.get("stakeholders_to_remove") or []:
                            await write(lambda a=assignment: ctx.data.remove_stakeholder(
                                card_id, a["user_id"], a["role"]
                            ))
            except Exception as exc:  # noqa: BLE001
                report["errors"].append(
                    {"identifier": row["identifier"], "name": row["name"], "error": _error_text(exc)}
                )

        # helper to resolve an element identifier to a card id (existing or just created)
        def resolve(identifier: str) -> str | None:
            if identifier in created_ids:
                return created_ids[identifier]
            row = next((r for r in preview["elements"] if r["identifier"] == identifier), None)
            return (row or {}).get("card_id")

        # pass 2: parent links (from tea-parent or the hier- relationships).
        # A parent is only set when that card really exists: it was already in
        # the repository (not a conflict, in the state we looked up) or it was
        # created in pass 1. A child of a conflict or failed parent stays at the
        # root instead of failing on the parent_id foreign key.
        planned_parents = {
            r.get("existing_card_id"): None
            for r in preview["elements"]
            if r.get("existing_card_id")
        }
        for row in preview["elements"]:
            if row["identifier"] not in selected_elements or row["action"] not in ("create", "update"):
                continue
            desired = row.get("desired") or {}
            parent = desired.get("parent_id")
            if not parent:
                continue
            parent_key = str(parent)
            parent_identifier = parent_key[len("new:"):] if parent_key.startswith("new:") else None
            if parent_identifier is not None:
                parent_card = resolve(parent_identifier)
            else:
                parent_card = parent_key
                # a tea-parent still carries the id the parent had in the file;
                # when the parent was created in pass 1, use its new card id
                if parent_card in file_card_to_new:
                    parent_card = file_card_to_new[parent_card]
                elif parent_card not in existing_cards:
                    # the id belongs to an element of the file created under another id
                    for r in preview["elements"]:
                        if r.get("card_id") == parent_card and r["identifier"] in created_ids:
                            parent_card = created_ids[r["identifier"]]
                            break
            # the parent must be a card that exists after pass 1
            parent_exists = bool(parent_card) and (
                parent_card in created_ids.values()
                or parent_card in planned_parents
                or any(r.get("card_id") == parent_card and r["action"] in ("update", "skip")
                       for r in preview["elements"])
                or parent_card in existing_cards
            )
            if not parent_exists:
                report["errors"].append(
                    {
                        "identifier": row["identifier"],
                        "name": row["name"],
                        "error": (
                            "Ouder-kaart is niet aangemaakt (conflict of fout); "
                            "de kaart blijft op het hoogste niveau"
                        ),
                    }
                )
                continue
            card_id = resolve(row["identifier"])
            if not card_id:
                continue
            if row["action"] == "create" or "parent_id" in row.get("changes", {}):
                try:
                    await write(lambda: ctx.data.update_card(card_id, {"parent_id": parent_card}))
                    # children that were planned under this identifier can find it now
                    created_ids.setdefault(row["identifier"], card_id)
                except Exception as exc:  # noqa: BLE001
                    report["errors"].append(
                        {"identifier": row["identifier"], "name": row["name"], "error": _error_text(exc)}
                    )

        # pass 3: relationships
        for row in preview["relationships"]:
            if row["identifier"] not in selected_relations:
                continue
            if row["action"] == "conflict":
                report["conflicts"] += 1
                continue
            if row["action"] == "skip":
                report["skipped"] += 1
                continue
            source_id = resolve(row["source_identifier"])
            target_id = resolve(row["target_identifier"])
            if not source_id or not target_id:
                report["errors"].append(
                    {
                        "identifier": row["identifier"],
                        "name": row["name"],
                        "error": "Eindpunt niet gevonden (niet geselecteerd of niet aangemaakt)",
                    }
                )
                continue
            desired_rel = row.get("desired") or {}
            try:
                kwargs = {
                    "type": row["relation_type"],
                    "source_id": source_id,
                    "target_id": target_id,
                    "attributes": desired_rel.get("attributes") or None,
                    "description": row["name"] or None,
                }
                if desired_rel.get("lifecycle"):
                    kwargs["lifecycle"] = desired_rel["lifecycle"]
                await write(lambda: ctx.data.upsert_relation(**kwargs))
                report["updated" if row["action"] == "update" else "created"] += 1
            except Exception as exc:  # noqa: BLE001
                report["errors"].append(
                    {"identifier": row["identifier"], "name": row["name"], "error": _error_text(exc)}
                )

    label = base_label
    try:
        await open_batch()
        scope = ctx.on_behalf_of(user) if hasattr(ctx, "on_behalf_of") else None
        if scope is not None:
            with scope:
                await run()
        else:
            await run()
    except Exception as exc:  # noqa: BLE001
        await close_batch(exc)
        # The exception text can carry internals (SQL, paths); it goes to the log, not
        # to the caller (CodeQL py/stack-trace-exposure).
        logger.exception("ArchiMate import failed")
        raise HTTPException(status_code=500, detail="Import mislukt; zie de log van de backend") from None
    await close_batch()

    report["batch_label"] = label
    report["batch_labels"] = list(batch_state["labels"])
    return report


@router.get("/import/status")
async def import_status(
    dependencies=[Depends(require_permission(IMPORT_PERM))],
) -> dict[str, Any]:
    ctx = _state.get("ctx")
    return {"started": ctx is not None, "key": getattr(ctx, "key", None)}


# --- extension object -------------------------------------------------------


class ArchimateImportExtension:
    key = KEY
    sdk_version = "1.23"

    def get_router(self) -> APIRouter:
        return router

    def get_permissions(self) -> dict[str, str]:
        return {IMPORT_PERM: "Import an ArchiMate® exchange file into Turbo EA"}

    def get_migrations(self) -> list[ExtensionMigration]:
        return []

    def get_jobs(self) -> list[ExtensionJob]:
        return []

    async def on_startup(self, ctx: ExtensionContext) -> None:
        _state["ctx"] = ctx


extension = ArchimateImportExtension()
