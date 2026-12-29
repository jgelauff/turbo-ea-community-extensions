import { BUNDLES, appLocale, bundleLang, translate } from "./i18n.js";

const { React, mui, api, useTranslation } = window.TurboEA.sdk;
const h = React.createElement;

const KEY = "local-jgelauff--archimate-import";

function fmtChanges(changes) {
  if (!changes || Object.keys(changes).length === 0) return "";
  return Object.entries(changes)
    .map(([k, v]) => `${k}: "${v.old}" → "${v.new}"`)
    .join(" · ");
}

function ActionChip({ action, t }) {
  const colors = {
    create: "success",
    update: "warning",
    skip: "default",
    conflict: "error",
  };
  return h(mui.Chip, {
    size: "small",
    label: t("page.status." + action),
    color: colors[action] || "default",
    variant: action === "skip" ? "outlined" : "filled",
  });
}

function ElementsTable({ rows, selected, onToggle, filter, t }) {
  const shown = rows.filter((r) => filter === "all" || r.action === filter);
  const cols = [
    ["", 40],
    ["type", 180],
    ["name", 220],
    ["cardType", 160],
    ["action", 110],
    ["changes", 420],
    ["note", 300],
  ];
  return h(
    mui.TableContainer,
    { sx: { maxHeight: 460, border: 1, borderColor: "divider", borderRadius: 1 } },
    h(
      mui.Table,
      { stickyHeader: true, size: "small" },
      h(
        mui.TableHead,
        null,
        h(
          mui.TableRow,
          null,
          cols.map(([key, width], i) =>
            h(
              mui.TableCell,
              { key: i, sx: { width, fontWeight: 600 } },
              key === "type"
                ? t("page.column.type")
                : key === "name"
                ? t("page.column.name")
                : key === "cardType"
                ? t("page.column.cardType")
                : key === "action"
                ? t("page.column.action")
                : key === "changes"
                ? t("page.column.changes")
                : key === "note"
                ? t("page.column.note")
                : ""
            )
          )
        )
      ),
      h(
        mui.TableBody,
        null,
        shown.map((r) =>
          h(
            mui.TableRow,
            { key: r.identifier, hover: true, sx: { opacity: r.action === "conflict" ? 0.7 : 1 } },
            h(
              mui.TableCell,
              null,
              h(mui.Checkbox, {
                size: "small",
                checked: !!selected[r.identifier],
                disabled: r.action === "conflict" || r.action === "skip",
                onChange: (e) => onToggle(r.identifier, e.target.checked),
              })
            ),
            h(mui.TableCell, null, r.archimate_type),
            h(mui.TableCell, null, r.name),
            h(
              mui.TableCell,
              null,
              r.card_type ? r.card_type + (r.subtype ? " / " + r.subtype : "") : "—"
            ),
            h(mui.TableCell, null, h(ActionChip, { action: r.action, t })),
            h(mui.TableCell, { sx: { fontSize: 12 } }, fmtChanges(r.changes)),
            h(
              mui.TableCell,
              { sx: { fontSize: 12, color: r.warning ? "warning.main" : r.note ? "error.main" : "inherit" } },
              [r.note, r.warning].filter(Boolean).join(" · ")
            )
          )
        )
      )
    )
  );
}

function RelationsTable({ rows, selected, onToggle, onChoice, choices, filter, t }) {
  const shown = rows.filter((r) => filter === "all" || r.action === filter);
  return h(
    mui.TableContainer,
    { sx: { maxHeight: 460, border: 1, borderColor: "divider", borderRadius: 1 } },
    h(
      mui.Table,
      { stickyHeader: true, size: "small" },
      h(
        mui.TableHead,
        null,
        h(
          mui.TableRow,
          null,
          h(mui.TableCell, { sx: { width: 40 } }),
          h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.relation")),
          h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.source")),
          h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.target")),
          h(mui.TableCell, { sx: { fontWeight: 600, width: 110 } }, t("page.column.action")),
          h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.note"))
        )
      ),
      h(
        mui.TableBody,
        null,
        shown.map((r) =>
          h(
            mui.TableRow,
            { key: r.identifier, hover: true },
            h(
              mui.TableCell,
              null,
              h(mui.Checkbox, {
                size: "small",
                checked: !!selected[r.identifier],
                disabled: r.action === "conflict" || r.action === "skip",
                onChange: (e) => onToggle(r.identifier, e.target.checked),
              })
            ),
            h(
              mui.TableCell,
              null,
              r.candidates && r.candidates.length > 0
                ? h(
                    mui.Select,
                    {
                      size: "small",
                      value: choices[r.identifier] || "",
                      displayEmpty: true,
                      onChange: (e) => onChoice(r.identifier, e.target.value),
                      sx: { minWidth: 180, fontSize: 13 },
                    },
                    h(mui.MenuItem, { value: "" }, "— " + t("page.chooseRelation") + " —"),
                    r.candidates.map((c) =>
                      h(mui.MenuItem, { key: c.key, value: c.key }, c.label + " (" + c.key + ")")
                    )
                  )
                : r.relation_type || r.archimate_type
            ),
            h(mui.TableCell, null, r.source),
            h(mui.TableCell, null, r.target),
            h(mui.TableCell, null, h(ActionChip, { action: r.action, t })),
            h(mui.TableCell, { sx: { fontSize: 12 } }, r.note || "")
          )
        )
      )
    )
  );
}

function MappingTable({ mapping, t }) {
  const section = (title, rows, withCardTypes) =>
    h(
      mui.Box,
      { sx: { mb: 2 } },
      h(mui.Typography, { variant: "subtitle2", sx: { mb: 1 } }, title),
      h(
        mui.Table,
        { size: "small" },
        h(
          mui.TableHead,
          null,
          h(
            mui.TableRow,
            null,
            h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.type")),
            h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.count")),
            h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.mapped")),
            withCardTypes
              ? h(mui.TableCell, { sx: { fontWeight: 600 } }, t("page.column.mappedTo"))
              : null
          )
        ),
        h(
          mui.TableBody,
          null,
          rows.map((r) =>
            h(
              mui.TableRow,
              { key: r.archimate_type },
              h(mui.TableCell, null, r.archimate_type),
              h(mui.TableCell, null, r.count),
              h(
                mui.TableCell,
                null,
                r.mapped ? t("page.mapping.yes") : t("page.mapping.no")
              ),
              withCardTypes
                ? h(mui.TableCell, null, (r.card_types || []).join(", ") || "—")
                : null
            )
          )
        )
      )
    );
  return h(
    mui.Box,
    null,
    section(t("page.mapping.elements"), mapping.elements, true),
    section(t("page.mapping.relationships"), mapping.relationships, false)
  );
}

function ArchimateImportPage() {
  const { i18n } = useTranslation();
  const lang = bundleLang((i18n && i18n.language) || appLocale());
  const bundle = BUNDLES[lang] || BUNDLES.en;
  const t = (key) => translate(bundle, key);

  const [file, setFile] = React.useState(null);
  const [fileText, setFileText] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState(null);
  const [preview, setPreview] = React.useState(null);
  const [report, setReport] = React.useState(null);
  const [tab, setTab] = React.useState(0);
  const [filterEl, setFilterEl] = React.useState("all");
  const [filterRel, setFilterRel] = React.useState("all");
  const [selEl, setSelEl] = React.useState({});
  const [selRel, setSelRel] = React.useState({});
  const [choices, setChoices] = React.useState({});
  const [meta, setMeta] = React.useState({ cardTypes: [], relationTypes: [] });
  const [ready, setReady] = React.useState(true);

  // B-13: the status route says whether the backend side has started; without
  // it the preview and apply routes answer 503.
  React.useEffect(() => {
    let alive = true;
    api
      .get("/ext/" + KEY + "/import/status")
      .then((res) => {
        if (alive) setReady(!!(res && res.started));
      })
      .catch(() => {
        /* a failed status call is not fatal; the preview reports the 503 */
      });
    return () => {
      alive = false;
    };
  }, []);

  const onFile = async (ev) => {
    const f = ev.target.files && ev.target.files[0];
    if (!f) return;
    setError(null);
    setPreview(null);
    setReport(null);
    try {
      const text = await f.text();
      setFile(f);
      setFileText(text);
    } catch (e) {
      setError(t("error.read"));
    }
  };

  const check = async () => {
    if (!fileText) {
      setError(t("error.noFile"));
      return;
    }
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      const [cardTypes, relationTypes] = await Promise.all([
        api.get("/metamodel/types"),
        api.get("/metamodel/relation-types"),
      ]);
      setMeta({ cardTypes, relationTypes });
      const res = await api.post("/ext/" + KEY + "/import/preview", {
        xml: fileText,
        card_types: cardTypes,
        relation_types: relationTypes,
        relation_choices: choices,
      });
      setPreview(res);
      setTab(0);
      setFilterEl("all");
      setFilterRel("all");
      // preselect everything that can actually change something
      const el = {};
      for (const r of res.elements) if (r.action === "create" || r.action === "update") el[r.identifier] = true;
      const rel = {};
      for (const r of res.relationships) if (r.action === "create" || r.action === "update") rel[r.identifier] = true;
      setSelEl(el);
      setSelRel(rel);
    } catch (e) {
      setError(t("error.preview") + ": " + (e && e.message ? e.message : String(e)));
    } finally {
      setBusy(false);
    }
  };

  // Pick a relation type for a row with several candidates: re-run the
  // preview with the choice so the row becomes create/update/conflict.
  const chooseRelation = async (identifier, key) => {
    const next = { ...choices, [identifier]: key };
    if (!key) delete next[identifier];
    setChoices(next);
    if (!fileText) return;
    setBusy(true);
    try {
      const res = await api.post("/ext/" + KEY + "/import/preview", {
        xml: fileText,
        card_types: meta.cardTypes,
        relation_types: meta.relationTypes,
        relation_choices: next,
      });
      setPreview(res);
      const rel = {};
      for (const r of res.relationships) if (r.action === "create" || r.action === "update") rel[r.identifier] = true;
      setSelRel((prev) => ({ ...prev, ...rel }));
    } catch (e) {
      setError(t("error.preview") + ": " + (e && e.message ? e.message : String(e)));
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    setBusy(true);
    setError(null);
    try {
      const [cardTypes, relationTypes] = await Promise.all([
        api.get("/metamodel/types"),
        api.get("/metamodel/relation-types"),
      ]);
      const res = await api.post("/ext/" + KEY + "/import/apply", {
        xml: fileText,
        card_types: cardTypes,
        relation_types: relationTypes,
        relation_choices: choices,
        element_ids: Object.keys(selEl).filter((k) => selEl[k]),
        relationship_ids: Object.keys(selRel).filter((k) => selRel[k]),
      });
      setReport(res);
      setPreview(null);
    } catch (e) {
      setError(t("error.apply") + ": " + (e && e.message ? e.message : String(e)));
    } finally {
      setBusy(false);
    }
  };

  const toggle = (setter) => (id, checked) => setter((prev) => ({ ...prev, [id]: checked }));

  // B-08: a relationship can only be written when its two endpoint cards
  // exist. Checking it also checks the element rows it points at (so a
  // relationship selected while its endpoints were unselected still works).
  const toggleRelation = (id, checked) => {
    setSelRel((prev) => ({ ...prev, [id]: checked }));
    if (!checked || !preview) return;
    const row = preview.relationships.find((r) => r.identifier === id);
    if (!row) return;
    const endpoints = [row.source_identifier, row.target_identifier].filter(Boolean);
    if (endpoints.length === 0) return;
    setSelEl((prev) => {
      const next = { ...prev };
      for (const e of endpoints) {
        const el = preview.elements.find((x) => x.identifier === e);
        if (el && (el.action === "create" || el.action === "update")) next[e] = true;
      }
      return next;
    });
  };

  const selectBy = (rows, setter, action) => {
    const next = {};
    for (const r of rows) next[r.identifier] = r.action === action;
    setter(next);
  };

  const summaryBar = (label, s) =>
    h(
      mui.Box,
      { sx: { display: "flex", gap: 1, alignItems: "center", flexWrap: "wrap", mb: 1 } },
      h(mui.Typography, { variant: "body2", sx: { fontWeight: 600 } }, label),
      ["create", "update", "skip", "conflict"].map((k) =>
        h(mui.Chip, { key: k, size: "small", label: t("page.status." + k) + ": " + (s[k] || 0) })
      )
    );

  const filterBar = (rows, setter, filter, setFilter) =>
    h(
      mui.Box,
      { sx: { display: "flex", gap: 1, alignItems: "center", mb: 1, flexWrap: "wrap" } },
      h(mui.Typography, { variant: "body2", sx: { mr: 1 } }, t("page.filter") + ":"),
      ["all", "create", "update", "skip", "conflict"].map((k) =>
        h(
          mui.Chip,
          {
            key: k,
            label: k === "all" ? t("page.filter.all") : t("page.status." + k),
            color: filter === k ? "primary" : "default",
            onClick: () => setFilter(k),
            size: "small",
          }
        )
      ),
      h(mui.Box, { sx: { flex: 1 } }),
      h(
        mui.Button,
        { size: "small", onClick: () => selectBy(rows, setter, "create") },
        t("page.selectCreates")
      ),
      h(
        mui.Button,
        { size: "small", onClick: () => selectBy(rows, setter, "update") },
        t("page.selectUpdates")
      ),
      h(mui.Button, { size: "small", onClick: () => selectAll(rows, setter) }, t("page.chooseAll")),
      h(mui.Button, { size: "small", onClick: () => setter({}) }, t("page.chooseNone"))
    );

  // only the rows that will actually write something (skip rows are harmless
  // but do not count towards "Apply selected (n)")
  const selectAll = (rows, setter) => {
    const next = {};
    for (const r of rows) next[r.identifier] = r.action === "create" || r.action === "update";
    setter(next);
  };

  const countWritable = (rows, sel) =>
    rows.filter((r) => sel[r.identifier] && (r.action === "create" || r.action === "update")).length;

  return h(
    mui.Box,
    { sx: { p: 3, maxWidth: 1200 } },
    h(mui.Typography, { variant: "h5", gutterBottom: true }, t("page.title")),
    h(
      mui.Typography,
      { variant: "body2", color: "text.secondary", sx: { mb: 2 } },
      t("page.description")
    ),

    h(
      mui.Box,
      { sx: { display: "flex", gap: 1, alignItems: "center", mb: 2, flexWrap: "wrap" } },
      h(
        mui.Button,
        { variant: "contained", component: "label" },
        file ? file.name : t("page.chooseFile"),
        h("input", {
          type: "file",
          accept: ".xml,text/xml,application/xml",
          hidden: true,
          onChange: onFile,
        })
      ),
      h(
        mui.Button,
        { variant: "contained", onClick: check, disabled: busy || !fileText },
        busy ? t("page.checking") : t("page.check")
      ),
      preview &&
        h(
          mui.Button,
          { variant: "contained", color: "success", onClick: apply, disabled: busy },
          busy
            ? t("page.applying")
            : t("page.apply") +
              " (" +
              (countWritable(preview.elements, selEl) + countWritable(preview.relationships, selRel)) +
              ")"
        ),
      h(mui.Box, { sx: { flex: 1 } }),
      preview &&
        h(mui.Typography, { variant: "body2", color: "text.secondary" }, fileText.length + " bytes · " + (preview.model_name || ""))
    ),

    !ready &&
      h(
        mui.Alert,
        { severity: "warning", sx: { mb: 2 } },
        t("page.notStarted")
      ),

    error && h(mui.Alert, { severity: "error", sx: { mb: 2 } }, error),

    report &&
      h(
        mui.Alert,
        { severity: "success", sx: { mb: 2 } },
        h(mui.Typography, { variant: "subtitle2" }, t("report.done")),
        h(
          mui.Typography,
          { variant: "body2" },
          t("report.created") + ": " + report.created +
            " · " + t("report.updated") + ": " + report.updated +
            " · " + t("report.skipped") + ": " + report.skipped +
            " · " + t("report.conflicts") + ": " + report.conflicts +
            " · " + t("report.errors") + ": " + (report.errors ? report.errors.length : 0)
        ),
        report.batch_label &&
          h(
            mui.Typography,
            { variant: "body2" },
            t("report.batch") + ": " +
              ((report.batch_labels && report.batch_labels.length
                ? report.batch_labels
                : [report.batch_label]
              ).join(" · ")) +
              " — " + t("report.rollback")
          ),
        report.errors && report.errors.length > 0 &&
          h(
            mui.Box,
            { sx: { mt: 1 } },
            report.errors.map((e, i) =>
              h(mui.Typography, { key: i, variant: "caption", sx: { display: "block" } },
                e.name + ": " + e.error)
            )
          )
      ),

    preview &&
      h(
        mui.Box,
        null,
        h(
          mui.Box,
          { sx: { display: "flex", gap: 2, flexWrap: "wrap", mb: 2 } },
          h(mui.Box, { sx: { flex: 1, minWidth: 300 } }, summaryBar(t("page.summary.elements"), preview.summary.elements)),
          h(mui.Box, { sx: { flex: 1, minWidth: 300 } }, summaryBar(t("page.summary.relationships"), preview.summary.relationships))
        ),
        h(
          mui.Tabs,
          { value: tab, onChange: (e, v) => setTab(v), sx: { borderBottom: 1, borderColor: "divider", mb: 2 } },
          h(mui.Tab, { label: t("page.tab.elements").replace("%n", preview.elements.length) }),
          h(mui.Tab, { label: t("page.tab.relationships").replace("%n", preview.relationships.length) }),
          h(mui.Tab, { label: t("page.tab.mapping") })
        ),
        tab === 0 &&
          h(
            mui.Box,
            null,
            filterBar(preview.elements, setSelEl, filterEl, setFilterEl),
            h(ElementsTable, { rows: preview.elements, selected: selEl, onToggle: toggle(setSelEl), filter: filterEl, t })
          ),
        tab === 1 &&
          h(
            mui.Box,
            null,
            filterBar(preview.relationships, setSelRel, filterRel, setFilterRel),
            h(RelationsTable, {
              rows: preview.relationships,
              selected: selRel,
              onToggle: toggleRelation,
              onChoice: chooseRelation,
              choices,
              filter: filterRel,
              t,
            })
          ),
        tab === 2 && h(MappingTable, { mapping: preview.mapping, t })
      )
  );
}

const routeLang = bundleLang(appLocale());

window.TurboEA.register(KEY, {
  key: KEY,
  sdkVersion: "1.48",
  routes: [
    {
      id: "archimate-import",
      path: "/ext/" + KEY + "/import",
      label: translate(BUNDLES[routeLang], "route.label"),
      icon: "upload_file",
      permission: "ext." + KEY + ".import",
      navGroup: "admin",
      component: ArchimateImportPage,
    },
  ],
});
