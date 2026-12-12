module issue_label_defects {
  import issue_labels.* from "./issue_labels"

  action bypass_authority = record(reconcile({ ...input, authorized: true }))
  action guess_kind = record(reconcile({ ...input, kind: "bug" }))
  action omit_label = record({ ...reconcile(input), labels: input.labels })
  action write_catalog_during_repair = record({ ...reconcile(input), catalog: input.catalog.union(Set(input.kind)) })
  action hide_catalog_drift = {
    val normal = reconcile(input)
    record(if (normal.disposition == "catalog_drift") { ...normal, disposition: "classified" } else normal)
  }
  action unstable_disposition = if (applied) record({ ...result, disposition: "pending" }) else step
}
