package schemas

// Canonical bundle manifest schema for chatgpt-export.
#FileDigest: {
	path:   string & !=""
	sha256: =~"^[0-9a-f]{64}$"
	bytes:  int & >=0
}

#ResourceRecord: {
	reference:    string & !=""
	kind:         "upload" | "generated_image" | "sandbox_file" | "attachment" | "other"
	status:       "retrieved" | "unavailable" | "unsupported" | "failed"
	local_path:   string | null
	sha256:       (=~"^[0-9a-f]{64}$") | null
	bytes:        (int & >=0) | null
	content_type: string | null
	reason:       string | null
}

#ChatGPTExportManifest: {
	schema_version: "1.0.0"
	tool_version:   string & !=""
	exported_at:    string & !=""
	conversation: {
		id:          string & !=""
		title:       string
		create_time: number | null
		update_time: number | null
		is_archived: bool
		url:         string & !=""
	}
	completeness: {
		status:                 "complete" | "partial"
		active_branch_messages: int & >=0
		total_mapping_nodes:    int & >=0
		alternate_branches:     int & >=0
		resource_coverage:      "all_retrieved" | "partial" | "none_referenced" | "not_verified"
		warnings: [...string]
	}
	files: {
		capture_json:  #FileDigest
		transcript_md: #FileDigest
	}
	resources: [...#ResourceRecord]
}
