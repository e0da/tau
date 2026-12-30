defmodule Tau.Domain.GithubEventTest do
  use ExUnit.Case, async: true

  alias Tau.Domain.GithubEvent

  @max_bigint 9_223_372_036_854_775_807
  @policy %{repos: %{"example/repo" => %{visibility: "private:ring", trust_boundary: "ring"}}}
  @body %{
    "action" => "closed",
    "number" => 7,
    "repository" => %{"full_name" => "Example/Repo"},
    "pull_request" => %{"merged" => true}
  }
  @release_body %{
    "action" => "published",
    "repository" => %{"full_name" => "Example/Repo"},
    "release" => %{"tag_name" => "v1.2.3", "draft" => false, "prerelease" => false}
  }
  @workflow_body %{
    "action" => "completed",
    "repository" => %{"full_name" => "Example/Repo"},
    "workflow_run" => %{"id" => 42, "conclusion" => "success"}
  }

  test "verifies HMAC signatures strictly" do
    raw = ~s({"ok":true})
    hex = :crypto.mac(:hmac, :sha256, "secret", raw) |> Base.encode16(case: :lower)
    sig = "sha256=" <> hex

    assert GithubEvent.verify_signature("secret", raw, sig)
    refute GithubEvent.verify_signature("wrong", raw, sig)
    refute GithubEvent.verify_signature("secret", raw <> "\n", sig)
    refute GithubEvent.verify_signature("secret", raw, String.replace_prefix(sig, "sha256=", ""))
    refute GithubEvent.verify_signature("", raw, sig)
    refute GithubEvent.verify_signature("secret", raw, nil)

    refute GithubEvent.verify_signature("secret", raw, "sha256=" <> String.upcase(hex))
    refute GithubEvent.verify_signature("secret", raw, sig <> "a")
    refute GithubEvent.verify_signature("secret", raw, "sha256=" <> String.duplicate("g", 64))
    refute GithubEvent.valid_delivery?(nil)
  end

  test "normalizes pull request payloads and classifies wake directives" do
    assert {:ok, record} =
             GithubEvent.normalize("delivery-1", "pull_request", @body, @policy, "now")

    assert record["subject"] == %{
             "kind" => "github_event",
             "visibility" => "private:ring",
             "repo" => "example/repo",
             "external_id" => "pr:example/repo#7"
           }

    assert GithubEvent.topic("example/repo", "pull_request") ==
             "github:pr:example/repo:pull_request"

    assert GithubEvent.wake("pull_request", @body) == :advance_auto_merge_pointer

    assert GithubEvent.wake("pull_request_review", %{
             "review" => %{"state" => "changes_requested"}
           }) == :wake_fixup

    assert GithubEvent.wake("check_suite", %{"check_suite" => %{"conclusion" => "success"}}) ==
             :check_ready

    assert GithubEvent.wake("pull_request", %{"action" => "closed"}) == :observe

    assert {:error, :invalid_payload} =
             GithubEvent.normalize(
               "delivery-1",
               "pull_request",
               %{@body | "number" => 0},
               @policy,
               "now"
             )
  end

  test "normalizes review, comment and check suite payloads to the same PR subject" do
    for {type, details} <- [
          {"pull_request_review", %{"pull_request" => %{"number" => 7}}},
          {"pull_request_review_comment", %{"pull_request" => %{"number" => 7}}},
          {"check_suite", %{"check_suite" => %{"pull_requests" => [%{"number" => 7}]}}}
        ] do
      body =
        Map.merge(details, %{
          "action" => "completed",
          "repository" => %{"full_name" => "Example/Repo"}
        })

      assert {:ok, record} = GithubEvent.normalize("delivery-2", type, body, @policy, "now")
      assert record["subject"]["external_id"] == "pr:example/repo#7"
      assert record["payload"]["event_type"] == type
    end
  end

  test "normalizes release payloads and rejects invalid release tags" do
    for tag <- ["v1.2.3", "release/v1.0.0-rc.1+build.42", "2026.12.27"] do
      body = put_in(@release_body, ["release", "tag_name"], tag)

      assert {:ok, record} =
               GithubEvent.normalize("delivery-rel", "release", body, @policy, "now")

      assert record["subject"] == %{
               "kind" => "github_event",
               "visibility" => "private:ring",
               "repo" => "example/repo",
               "external_id" => "release:example/repo:#{tag}"
             }

      assert record["payload"]["event_type"] == "release"
      assert record["payload"]["trust_boundary"] == "ring"
    end

    assert GithubEvent.topic("example/repo", "release") == "github:release:example/repo:release"

    for bad_tag <- [
          "",
          ".",
          "..",
          "../v1.0.0",
          "v1..0",
          "release/../main",
          "/",
          "/v1.2.3",
          "v1.2.3/",
          "release//v1.2.3",
          "./v1.2.3",
          "release/./v1.2.3",
          "-v1.2.3",
          ".v1.2.3",
          "v1.2.3.",
          "v1.0.0 ",
          "v1 0",
          "v1.0.0\n",
          "v1.0.0\0",
          String.duplicate("a", 129),
          123,
          nil
        ] do
      body = put_in(@release_body, ["release", "tag_name"], bad_tag)

      assert {:error, :invalid_payload} =
               GithubEvent.normalize("delivery-rel-bad", "release", body, @policy, "now")
    end

    assert {:error, :invalid_payload} =
             GithubEvent.normalize(
               "delivery-rel-missing",
               "release",
               Map.delete(@release_body, "release"),
               @policy,
               "now"
             )
  end

  test "normalizes workflow_run payloads and rejects invalid run ids" do
    assert {:ok, record} =
             GithubEvent.normalize("delivery-wf", "workflow_run", @workflow_body, @policy, "now")

    assert record["subject"] == %{
             "kind" => "github_event",
             "visibility" => "private:ring",
             "repo" => "example/repo",
             "external_id" => "workflow_run:example/repo#42"
           }

    assert record["payload"]["event_type"] == "workflow_run"
    assert record["payload"]["trust_boundary"] == "ring"

    assert GithubEvent.topic("example/repo", "workflow_run") ==
             "github:workflow:example/repo:workflow_run"

    for bad_id <- [0, -1, -42, "42", nil, 1.5, true, false, @max_bigint + 1] do
      body = put_in(@workflow_body, ["workflow_run", "id"], bad_id)

      assert {:error, :invalid_payload} =
               GithubEvent.normalize("delivery-wf-bad", "workflow_run", body, @policy, "now")
    end

    assert {:error, :invalid_payload} =
             GithubEvent.normalize(
               "delivery-wf-missing",
               "workflow_run",
               Map.delete(@workflow_body, "workflow_run"),
               @policy,
               "now"
             )
  end

  test "rejects unknown and malformed repositories even when payload claims public visibility" do
    for {type, template} <- [
          {"pull_request", @body},
          {"release", @release_body},
          {"workflow_run", @workflow_body}
        ] do
      public_claimed =
        template
        |> Map.put("visibility", "public")
        |> put_in(["repository", "visibility"], "public")

      assert {:ok, record} =
               GithubEvent.normalize("delivery-3-valid", type, public_claimed, @policy, "now")

      assert record["subject"]["visibility"] == "private:ring"

      for repo <- ["elsewhere/repo", "example/repo/extra", "example/.."] do
        body =
          template
          |> Map.put("visibility", "public")
          |> Map.put("repository", %{"full_name" => repo, "visibility" => "public"})

        assert {:error, :invalid_payload} =
                 GithubEvent.normalize("delivery-3", type, body, @policy, "now")
      end
    end
  end

  test "subscriptions require repository read access and honor visibility across event types" do
    policy =
      Map.put(@policy, :principals, %{
        "reader" => %{trust_boundary: "ring", capabilities: [:read_repo]},
        "foreign" => %{trust_boundary: "other", capabilities: [:read_repo]},
        "writer" => %{trust_boundary: "ring", capabilities: [:write_repo]}
      })

    public = %{
      policy
      | repos: %{"example/repo" => %{visibility: "public", trust_boundary: "ring"}}
    }

    for {type, expected_public} <- [
          {"pull_request", "github:pr:example/repo:pull_request"},
          {"release", "github:release:example/repo:release"},
          {"workflow_run", "github:workflow:example/repo:workflow_run"}
        ] do
      assert {:ok, ^expected_public} =
               GithubEvent.subscription_topic(public, "foreign", "Example/Repo", type)

      assert {:ok, private_topic} =
               GithubEvent.subscription_topic(policy, "reader", "Example/Repo", type)

      assert String.starts_with?(private_topic, "private:ring:")
      assert String.ends_with?(private_topic, expected_public)

      for {principal, repo} <- [
            {"foreign", "example/repo"},
            {"writer", "example/repo"},
            {"reader", "example/repo/extra"},
            {"reader", "elsewhere/repo"}
          ] do
        assert {:error, :forbidden_subscription} =
                 GithubEvent.subscription_topic(policy, principal, repo, type)
      end
    end
  end

  test "classifies retargets, readiness, fixups, releases, and workflow runs" do
    edited = %{
      "action" => "edited",
      "changes" => %{"base" => %{"ref" => %{"from" => "stack"}}},
      "pull_request" => %{"base" => %{"ref" => "main"}}
    }

    assert GithubEvent.wake("pull_request", edited) == :advance_auto_merge_pointer
    assert GithubEvent.wake("pull_request", %{"action" => "ready_for_review"}) == :check_ready
    approved = %{"review" => %{"state" => "approved"}}
    assert GithubEvent.wake("pull_request_review", approved) == :observe

    assert GithubEvent.wake("pull_request_review", Map.put(approved, "action", "submitted")) ==
             :check_ready

    assert GithubEvent.wake("pull_request_review_comment", %{"action" => "created"}) ==
             :wake_fixup

    for conclusion <- ~w(failure timed_out action_required) do
      assert GithubEvent.wake("check_suite", %{"check_suite" => %{"conclusion" => conclusion}}) ==
               :wake_fixup
    end

    assert GithubEvent.wake("release", @release_body) == :reconcile_release_rollout

    for non_stable <- [
          put_in(@release_body, ["release", "draft"], true),
          put_in(@release_body, ["release", "prerelease"], true),
          update_in(@release_body, ["release"], &Map.delete(&1, "draft")),
          update_in(@release_body, ["release"], &Map.delete(&1, "prerelease")),
          %{@release_body | "action" => "created"},
          %{@release_body | "action" => "edited"},
          %{@release_body | "action" => "deleted"}
        ] do
      assert GithubEvent.wake("release", non_stable) == :observe
    end

    assert GithubEvent.wake("workflow_run", @workflow_body) == :workflow_completed

    for conclusion <- ~w(failure timed_out action_required cancelled startup_failure) do
      body = put_in(@workflow_body, ["workflow_run", "conclusion"], conclusion)
      assert GithubEvent.wake("workflow_run", body) == :workflow_failed
    end

    for non_terminal <- [
          %{"action" => "in_progress", "workflow_run" => %{"conclusion" => nil}},
          %{"action" => "requested", "workflow_run" => %{"conclusion" => nil}},
          %{"action" => "completed", "workflow_run" => %{"conclusion" => "skipped"}},
          %{"action" => "completed", "workflow_run" => %{"conclusion" => "neutral"}}
        ] do
      assert GithubEvent.wake("workflow_run", non_terminal) == :observe
    end
  end

  test "emits fail-closed policy recheck wakes on dismiss, body edit, synchronize, and draft conversion (#772, #845)" do
    assert GithubEvent.wake("pull_request_review", %{
             "action" => "dismissed",
             "review" => %{"state" => "dismissed"}
           }) == :check_ready

    assert GithubEvent.wake("pull_request_review", %{
             "action" => "dismissed",
             "review" => %{"state" => "changes_requested"}
           }) == :check_ready

    assert GithubEvent.wake("pull_request_review", %{
             "action" => "submitted",
             "review" => %{"state" => "changes_requested"}
           }) == :wake_fixup

    assert GithubEvent.wake("pull_request", %{
             "action" => "edited",
             "changes" => %{"body" => %{"from" => "old body"}}
           }) == :check_ready

    assert GithubEvent.wake("pull_request", %{
             "action" => "edited",
             "changes" => %{"title" => %{"from" => "old title"}}
           }) == :observe

    assert GithubEvent.wake("pull_request", %{
             "action" => "edited",
             "changes" => %{
               "base" => %{"ref" => %{"from" => "stack"}},
               "body" => %{"from" => "old body"}
             },
             "pull_request" => %{"base" => %{"ref" => "main"}}
           }) == :advance_auto_merge_pointer

    assert GithubEvent.wake("pull_request", %{"action" => "synchronize"}) == :check_ready
    assert GithubEvent.wake("pull_request", %{"action" => "converted_to_draft"}) == :check_ready
  end
end
