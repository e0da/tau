package schemas

// Canonical closed schema for declarative Live Dashboard view definitions (e0da/tau#543).
// Overlays supply view files in `$TAU_DASHBOARD_VIEWS_DIR`; tau hot-reloads them without code changes.

#DashboardSortSpec: {
	field: string & !=""
	dir:   "asc" | "desc"
}

#DashboardQuery: {
	kind:   "decision" | "pr" | "bug"
	where?: [string]: string | bool | int
}

#CatchUpBand: {
	id:        string & !=""
	title:     string & !=""
	query:     #DashboardQuery
	group_by?: string & !=""
	sort?:     [...#DashboardSortSpec]
}

#DashboardComponent: "catch_up_stack" | "decision_card_list" | "pr_stack_table" | "pr_table" | "bug_table"

#DashboardSection: {
	id:        string & !=""
	title:     string & !=""
	component: #DashboardComponent
	query?:    #DashboardQuery
	bands?:    [...#CatchUpBand]
	group_by?: string & !=""
	sort?:     [...#DashboardSortSpec]
}

#DashboardView: {
	schema_version: "1"
	id:             =~"^[a-z0-9][a-z0-9_-]*$"
	title:          string & !=""
	sections:       [...#DashboardSection] & [_, ...]
}
