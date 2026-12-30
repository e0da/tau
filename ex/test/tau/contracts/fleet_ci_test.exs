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
end
