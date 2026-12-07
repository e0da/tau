package schemas

// Canonical Software Channels & Feature Flag Registry schema (D7, Model 0001).
// Feature flags are strictly boolean; stable defines every flag explicitly (totality).
#FlagMeta: {
	owner:        string & !=""
	review_after?: =~"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
	permanent?:   bool
}

#ChannelRegistry: {
	schema_version: "1.0.0"
	flags: [string]: #FlagMeta
	channels: {
		stable: [string]: bool
		beta: [string]:   bool
		alpha: [string]:  bool
	}
}
