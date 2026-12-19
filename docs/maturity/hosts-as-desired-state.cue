system: "hosts-as-desired-state"
components: [
	{
		id:             "host_cli"
		system:         "hosts-as-desired-state"
		node_path:      "py/tau/entrypoints/cli.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "host_domain"
		system:         "hosts-as-desired-state"
		node_path:      "py/tau/domain/host.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "ansible_driver"
		system:         "hosts-as-desired-state"
		node_path:      "py/tau/adapters/host/ansible.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "role_tau_checkout"
		system:         "hosts-as-desired-state"
		node_path:      "hosts/roles/tau_checkout/tasks/main.yml"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "role_git_credentials"
		system:         "hosts-as-desired-state"
		node_path:      "hosts/roles/git_credentials/tasks/main.yml"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "role_harness_hooks"
		system:         "hosts-as-desired-state"
		node_path:      "hosts/roles/harness_hooks/tasks/main.yml"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "role_worker_color"
		system:         "hosts-as-desired-state"
		node_path:      "hosts/roles/worker_color/tasks/main.yml"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "role_unpushed_work"
		system:         "hosts-as-desired-state"
		node_path:      "hosts/roles/unpushed_work/tasks/main.yml"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "role_nightly_drift"
		system:         "hosts-as-desired-state"
		node_path:      "hosts/roles/nightly_drift/tasks/main.yml"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "role_inference_server"
		system:         "hosts-as-desired-state"
		node_path:      "hosts/roles/inference_server/tasks/main.yml"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
]
