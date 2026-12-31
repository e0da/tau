defmodule Tau.Contracts.FleetCiTest do
  use ExUnit.Case, async: true

  alias Tau.Contracts.FleetCi

  @sha String.duplicate("a", 40)

  defp policy do
    %{
      repos: %{
        "acme/private-app" => %{
          visibility: "private:acme",
          trust_boundary: "tb.acme",
          installation_id: 42_001,
          default_branch: "main",
          ci_app_id: 90_001,
          check_names: ["tau / ci"],
          policy_revision: "pol-v1"
        }
      }
    }
  end

  defp base_event(overrides) do
    Map.merge(
      %{
        consumer_id: "fleet_ci_admission",
        journal_seq: 1,
        delivery_id: "deliv-1",
        trigger: :push,
        repo_id: "acme/private-app",
        commit_sha: @sha,
        installation_id: 42_001,
        ref: "refs/heads/main"
      },
      overrides
    )
  end

  test "external_id/4 matches canonical Model 0028 format" do
    assert FleetCi.external_id("acme/private-app", @sha, "tau / ci", 2) ==
             "acme/private-app:#{@sha}:tau / ci:gen:2"
  end

  test "valid_commit_sha?/1 requires 40 lowercase hex characters" do
    assert FleetCi.valid_commit_sha?(@sha)
    refute FleetCi.valid_commit_sha?(String.duplicate("A", 40))
    refute FleetCi.valid_commit_sha?(String.duplicate("a", 39))
    refute FleetCi.valid_commit_sha?(nil)
  end

  test "evaluates valid push, pull_request, and rerequest admissions" do
    assert {:ok, push_plan} = FleetCi.evaluate_admission(policy(), base_event(%{}))
    assert push_plan.check_names == ["tau / ci"]
    assert push_plan.policy_revision == "pol-v1"
    assert push_plan.trust_boundary == "tb.acme"

    pr_event =
      base_event(%{
        trigger: :pull_request,
        action: "synchronize",
        is_fork: false
      })

    assert {:ok, %{trigger: :pull_request}} = FleetCi.evaluate_admission(policy(), pr_event)

    rerun_event =
      base_event(%{
        trigger: :rerequest,
        ci_app_id: 90_001,
        check_names: ["tau / ci"]
      })

    assert {:ok, %{trigger: :rerequest, check_names: ["tau / ci"]}} =
             FleetCi.evaluate_admission(policy(), rerun_event)
  end

  test "fails closed on fork heads, non-opted-in repos, public repos, and auth mismatches" do
    assert {:reject, :repo_not_opted_in} =
             FleetCi.evaluate_admission(policy(), base_event(%{repo_id: "acme/other"}))

    public_policy = put_in(policy(), [:repos, "acme/private-app", :visibility], "public")

    assert {:reject, :public_repo_forbidden} =
             FleetCi.evaluate_admission(public_policy, base_event(%{}))

    assert {:reject, :unauthorized_installation} =
             FleetCi.evaluate_admission(policy(), base_event(%{installation_id: 99_999}))

    assert {:reject, :non_default_branch} =
             FleetCi.evaluate_admission(policy(), base_event(%{ref: "refs/heads/feature"}))

    assert {:reject, :fork_head_rejected} =
             FleetCi.evaluate_admission(
               policy(),
               base_event(%{trigger: :pull_request, action: "opened", is_fork: true})
             )

    assert {:reject, :fork_head_rejected} =
             FleetCi.evaluate_admission(
               policy(),
               base_event(%{trigger: :pull_request, action: "opened"})
             )

    assert {:reject, :unsupported_action} =
             FleetCi.evaluate_admission(
               policy(),
               base_event(%{trigger: :pull_request, action: "closed", is_fork: false})
             )

    assert {:reject, :unauthorized_ci_app} =
             FleetCi.evaluate_admission(
               policy(),
               base_event(%{trigger: :rerequest, ci_app_id: 11_111})
             )

    assert {:reject, :unconfigured_check_name} =
             FleetCi.evaluate_admission(
               policy(),
               base_event(%{trigger: :rerequest, ci_app_id: 90_001, check_names: ["unknown"]})
             )
  end

  test "returns contract error on malformed event or policy without admitting" do
    assert {:error, :invalid_policy} = FleetCi.evaluate_admission(%{}, base_event(%{}))

    assert {:error, :invalid_event} =
             FleetCi.evaluate_admission(policy(), base_event(%{commit_sha: "not-a-sha"}))

    assert {:error, :invalid_event} =
             FleetCi.evaluate_admission(policy(), base_event(%{delivery_id: ""}))

    assert {:error, :invalid_event} =
             FleetCi.evaluate_admission(policy(), base_event(%{journal_seq: -1}))
  end

  test "deduplicates check_names and normalizes required_capabilities" do
    dup_policy =
      policy()
      |> put_in([:repos, "acme/private-app", :check_names], ["b", "a", "b"])
      |> put_in([:repos, "acme/private-app", :required_capabilities], ["nix", "linux", "nix"])

    assert {:ok, plan} = FleetCi.evaluate_admission(dup_policy, base_event(%{}))
    assert plan.check_names == ["a", "b"]
    assert plan.required_capabilities == ["linux", "nix"]

    bad_caps = put_in(policy(), [:repos, "acme/private-app", :required_capabilities], [""])
    assert {:reject, :invalid_repo_policy} = FleetCi.evaluate_admission(bad_caps, base_event(%{}))
  end

  test "validates worker registration, claim, and renew contracts fail-closed" do
    assert {:ok, worker} =
             FleetCi.validate_worker_registration(%{
               worker_id: "w-1",
               trust_boundary: "tb.acme",
               capabilities: ["nix", "linux", "nix"],
               priority_tier: 1
             })

    assert worker.capabilities == ["linux", "nix"]

    assert {:error, :invalid_worker} =
             FleetCi.validate_worker_registration(%{
               worker_id: "w-1",
               trust_boundary: "tb.acme",
               capabilities: ["linux"],
               priority_tier: 0
             })

    assert {:error, :invalid_worker} =
             FleetCi.validate_worker_registration(%{
               worker_id: "w-1",
               trust_boundary: "tb.acme",
               capabilities: [],
               priority_tier: 1
             })

    assert {:error, :invalid_params} =
             FleetCi.validate_claim_params(%{
               worker_id: "w-1",
               lease_ttl_seconds: 0,
               heartbeat_ttl_seconds: 30,
               grace_seconds: 10
             })

    assert {:error, :invalid_params} =
             FleetCi.validate_renew_params(%{
               worker_id: "w-1",
               repo_id: "acme/private-app",
               commit_sha: "bad",
               check_name: "tau / ci",
               generation: 1,
               lease_epoch: 1,
               lease_ttl_seconds: 30
             })

    assert {:error, :invalid_worker} = FleetCi.validate_worker_registration(:bad)
    assert {:error, :invalid_worker} = FleetCi.validate_worker_action(:bad)
    assert {:error, :invalid_worker} = FleetCi.validate_worker_action(%{worker_id: ""})
    assert {:error, :invalid_params} = FleetCi.validate_claim_params(:bad)
    assert {:error, :invalid_params} = FleetCi.validate_renew_params(:bad)
    assert {:error, :invalid_params} = FleetCi.validate_now_param(:bad)
    assert {:error, :invalid_params} = FleetCi.validate_now_param(%{now: "not-dt"})

    struct_val = ~U[2026-01-01 00:00:00Z]
    assert {:error, :invalid_worker} = FleetCi.validate_worker_registration(struct_val)
    assert {:error, :invalid_worker} = FleetCi.validate_worker_action(struct_val)
    assert {:error, :invalid_params} = FleetCi.validate_claim_params(struct_val)
    assert {:error, :invalid_params} = FleetCi.validate_renew_params(struct_val)
    assert {:error, :invalid_params} = FleetCi.validate_now_param(struct_val)
  end

  test "check_lease_renewal enforces verdict, generation, epoch, expiry, and owner" do
    t0 = ~U[2026-01-01 00:00:00Z]
    exp = DateTime.add(t0, 30, :second)
    p = %{worker_id: "w-1", generation: 2, lease_epoch: 3}

    assert :ok = FleetCi.check_lease_renewal(["none", "w-1", 3, exp, 2], p, t0)

    assert {:error, :generation_decided} =
             FleetCi.check_lease_renewal(["success", "w-1", 3, exp, 2], p, t0)

    assert {:error, :stale_generation} =
             FleetCi.check_lease_renewal(["none", "w-1", 3, exp, 3], p, t0)

    assert {:error, :stale_lease_epoch} =
             FleetCi.check_lease_renewal(["none", "w-1", 4, exp, 2], p, t0)

    assert {:error, :lease_expired} =
             FleetCi.check_lease_renewal(["none", "w-1", 3, t0, 2], p, t0)

    assert {:error, :not_lease_owner} =
             FleetCi.check_lease_renewal(["none", "w-2", 3, exp, 2], p, t0)
  end

  test "next_eligibility_at computes exact grace, heartbeat staleness, and lease expiry deadlines" do
    t0 = ~U[2026-01-01 00:00:00Z]
    now = DateTime.add(t0, 5, :second)
    opts = %{heartbeat_ttl_seconds: 20, grace_seconds: 30}

    gen = %{
      queued_at: t0,
      required_capabilities: ["linux"],
      lease_owner: nil,
      lease_expires_at: nil
    }

    tier1_soon_stale = %{last_heartbeat_at: t0, capabilities: ["linux"]}
    tier1_fresh = %{last_heartbeat_at: now, capabilities: ["linux"]}
    tier1_incapable = %{last_heartbeat_at: now, capabilities: ["macos"]}

    assert FleetCi.next_eligibility_at([gen], [tier1_soon_stale], now, opts) ==
             DateTime.add(t0, 20, :second)

    assert FleetCi.next_eligibility_at([gen], [tier1_fresh], now, %{opts | grace_seconds: 12}) ==
             DateTime.add(t0, 12, :second)

    leased_gen = %{gen | lease_owner: "w-1", lease_expires_at: DateTime.add(t0, 45, :second)}

    assert FleetCi.next_eligibility_at([leased_gen], [tier1_incapable], now, opts) ==
             DateTime.add(t0, 45, :second)

    assert FleetCi.next_eligibility_at([], [tier1_fresh], now, opts) == nil
  end

  test "publish confirmation accepts only positive signed BIGINT Check Run IDs" do
    maximum = 9_223_372_036_854_775_807

    assert {:ok, %{github_check_run_id: ^maximum}} =
             FleetCi.validate_publish_succeeded_params(%{
               external_id: "ext-1",
               github_check_run_id: maximum
             })

    for invalid <- [0, -1, maximum + 1, 1.5, "1"] do
      assert {:error, :invalid_params} =
               FleetCi.validate_publish_succeeded_params(%{
                 external_id: "ext-1",
                 github_check_run_id: invalid
               })
    end
  end

  test "validates verdict and publish-intent contracts fail-closed and rejects structs" do
    valid_verdict = %{
      worker_id: "w-1",
      repo_id: "acme/private-app",
      commit_sha: @sha,
      check_name: "tau / ci",
      generation: 1,
      lease_epoch: 2,
      outcome: "success",
      summary: "all checks passed",
      duration_ms: 1200
    }

    assert {:ok, parsed} = FleetCi.validate_verdict_params(valid_verdict)
    assert parsed.outcome == "success"
    assert parsed.summary == "all checks passed"
    assert parsed.duration_ms == 1200

    assert {:ok, %{summary: ""}} =
             FleetCi.validate_verdict_params(Map.delete(valid_verdict, :summary))

    assert {:error, :invalid_params} =
             FleetCi.validate_verdict_params(%{valid_verdict | outcome: "infra_error"})

    assert {:error, :invalid_params} =
             FleetCi.validate_verdict_params(%{valid_verdict | duration_ms: -1})

    assert {:error, :invalid_params} =
             FleetCi.validate_verdict_params(%{
               valid_verdict
               | summary: String.duplicate("x", 8193)
             })

    assert {:error, :invalid_params} =
             FleetCi.validate_verdict_params(%{
               valid_verdict
               | summary: String.duplicate("e\u0301", 5000)
             })

    assert {:error, :invalid_params} =
             FleetCi.validate_verdict_params(%{valid_verdict | summary: <<0xFF, 0xFE>>})

    assert {:error, :invalid_params} =
             FleetCi.validate_verdict_params(%{valid_verdict | summary: "ok\0bad"})

    assert {:error, :invalid_params} =
             FleetCi.validate_verdict_params(%{valid_verdict | summary: nil})

    assert {:ok, %{limit: 100, repo_id: nil}} = FleetCi.validate_list_intents_params(%{})

    assert {:ok, %{limit: 10, repo_id: "acme/private-app"}} =
             FleetCi.validate_list_intents_params(%{limit: 10, repo_id: "acme/private-app"})

    assert {:error, :invalid_params} = FleetCi.validate_list_intents_params(%{limit: 0})
    assert {:error, :invalid_params} = FleetCi.validate_list_intents_params(%{repo_id: ""})

    assert {:ok, %{external_id: "ext-1"}} =
             FleetCi.validate_publish_claim_params(%{external_id: "ext-1"})

    assert {:error, :invalid_params} =
             FleetCi.validate_publish_claim_params(%{external_id: ""})

    assert {:ok, %{external_id: "ext-1", github_check_run_id: 999}} =
             FleetCi.validate_publish_succeeded_params(%{
               external_id: "ext-1",
               github_check_run_id: 999
             })

    assert {:error, :invalid_params} =
             FleetCi.validate_publish_succeeded_params(%{
               external_id: "ext-1",
               github_check_run_id: 0
             })

    struct_val = ~U[2026-01-01 00:00:00Z]
    assert {:error, :invalid_params} = FleetCi.validate_verdict_params(struct_val)
    assert {:error, :invalid_params} = FleetCi.validate_list_intents_params(struct_val)
    assert {:error, :invalid_params} = FleetCi.validate_publish_claim_params(struct_val)
    assert {:error, :invalid_params} = FleetCi.validate_publish_succeeded_params(struct_val)
    assert {:error, :invalid_params} = FleetCi.validate_verdict_params(:bad)
    assert {:error, :invalid_params} = FleetCi.validate_list_intents_params(:bad)
    assert {:error, :invalid_params} = FleetCi.validate_publish_claim_params(:bad)
    assert {:error, :invalid_params} = FleetCi.validate_publish_succeeded_params(:bad)
  end
end
