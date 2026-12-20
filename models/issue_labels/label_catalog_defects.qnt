module label_catalog_defects {
  import label_catalog.* from "./label_catalog"

  action write_while_planning =
    progress(apply(live, plan(live)), live, "planned")
  action overwrite_drift = any {
    step,
    all { phase == "drifted", progress(apply(live, plan(observed)), observed, "applied") },
  }
  action skip_catalog_changes = all {
    authorized,
    progress(live, before, "applied"),
  }
  action write_on_refusal =
    progress(declared, observed, "refused")
}
