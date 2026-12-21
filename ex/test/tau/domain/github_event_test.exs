defmodule Tau.Domain.GithubEventTest do
  use ExUnit.Case, async: true

  alias Tau.Domain.GithubEvent

  @policy %{repos: %{"example/repo" => %{visibility: "private:ring", trust_boundary: "ring"}}}
  @body %{
    "repository" => %{"full_name" => "example/repo"},
    "action" => "closed",
    "number" => 7,
    "visibility" => "public",
    "pull_request" => %{"merged" => true}
  }

  test "verifies the exact signed bytes and rejects invalid signatures" do
    raw = ~s({ "action": "opened" })
    sig = "sha256=" <> Base.encode16(:crypto.mac(:hmac, :sha256, "secret", raw), case: :lower)
    assert GithubEvent.verify_signature("secret", raw, sig)
    refute GithubEvent.verify_signature("wrong", raw, sig)
    refute GithubEvent.verify_signature("secret", raw <> "\n", sig)
    refute GithubEvent.verify_signature("secret", raw, String.replace_prefix(sig, "sha256=", ""))
    refute GithubEvent.verify_signature("", raw, sig)
    refute GithubEvent.verify_signature("secret", raw, nil)
  end

  test "normalizes under repository authority and scopes the typed wake" do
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

  test "rejects unknown and malformed repositories even when payload claims public visibility" do
    for repo <- ["elsewhere/repo", "example/repo/extra", "example/.."] do
      body = %{@body | "repository" => %{"full_name" => repo}}

      assert {:error, :invalid_payload} =
               GithubEvent.normalize("delivery-3", "pull_request", body, @policy, "now")
    end
  end
end
