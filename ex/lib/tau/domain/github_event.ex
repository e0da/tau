defmodule Tau.Domain.GithubEvent do
  @moduledoc "Verifies signed GitHub deliveries and derives canonical Journal records and wake directives."

  alias Tau.Contracts.Journal

  @events ~w(pull_request pull_request_review pull_request_review_comment check_suite release workflow_run)
  @slug ~r/\A[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\/[A-Za-z0-9_.-]+\z/
  @delivery ~r/\A[a-zA-Z0-9][a-zA-Z0-9-]{0,127}\z/
  @release_tag ~r/\A[A-Za-z0-9][A-Za-z0-9._+-]*(?:\/[A-Za-z0-9][A-Za-z0-9._+-]*)*\z/
  @max_bigint 9_223_372_036_854_775_807

  def verify_signature(secret, raw, "sha256=" <> hex)
      when is_binary(secret) and secret != "" and is_binary(raw) and byte_size(hex) == 64 do
    case Base.decode16(hex, case: :lower) do
      {:ok, signature} ->
        Plug.Crypto.secure_compare(:crypto.mac(:hmac, :sha256, secret, raw), signature)

      :error ->
        false
    end
  end

  def verify_signature(_, _, _), do: false

  def valid_delivery?(id) when is_binary(id), do: Regex.match?(@delivery, id)

  def valid_delivery?(_), do: false

  def supported_events, do: @events

  def normalize_repo(slug) when is_binary(slug) do
    with true <- Regex.match?(@slug, slug),
         repo = String.downcase(slug),
         [_, name] when name not in [".", ".."] <- String.split(repo, "/") do
      {:ok, repo}
    else
      _ -> :error
    end
  end

  def normalize_repo(_), do: :error

  def wake_for_record(%{"payload" => %{"event_type" => type, "body" => body}})
      when is_binary(type) and is_map(body) do
    wake(type, body)
  end

  def wake_for_record(_), do: :observe

  def sse_frame(wake, %{"journal_seq" => seq} = record)
      when is_atom(wake) and is_integer(seq) do
    event_name = Atom.to_string(wake)

    if String.contains?(event_name, ["\r", "\n"]) do
      raise ArgumentError, "invalid SSE event name: #{inspect(wake)}"
    end

    "id: #{seq}\nevent: #{event_name}\ndata: #{JSON.encode!(record)}\n\n"
  end

  def matches_subscription?(
        %{
          "subject" => %{
            "kind" => "github_event",
            "repo" => record_repo,
            "visibility" => record_visibility
          },
          "payload" => %{"event_type" => type} = payload
        },
        repo,
        events,
        repo_visibility,
        repo_boundary
      )
      when is_binary(record_repo) and is_binary(repo) and is_list(events) do
    record_visibility == repo_visibility and
      boundary_matches?(payload, repo_visibility, repo_boundary) and
      String.downcase(record_repo) == repo and
      type in events
  end

  def matches_subscription?(_, _, _, _, _), do: false

  defp boundary_matches?(_payload, "public", _repo_boundary), do: true

  defp boundary_matches?(%{"trust_boundary" => boundary}, _visibility, repo_boundary)
       when is_binary(boundary) and is_binary(repo_boundary),
       do: boundary == repo_boundary

  defp boundary_matches?(_, _, _), do: false

  def normalize(id, type, body, policy, observed_at) when type in @events do
    with true <- valid_delivery?(id),
         %{"repository" => %{"full_name" => slug}, "action" => action}
         when is_binary(slug) and is_binary(action) and action != "" <- body,
         true <- Regex.match?(@slug, slug),
         repo = String.downcase(slug),
         [_, name] when name not in [".", ".."] <- String.split(repo, "/"),
         {:ok, external_id} <- subject_external_id(type, repo, body),
         %{repos: %{^repo => %{visibility: visibility, trust_boundary: boundary}}}
         when is_binary(boundary) and boundary != "" <- policy,
         true <- Journal.valid_visibility?(visibility) do
      hash = :crypto.hash(:sha256, id) |> Base.encode16(case: :lower)

      {:ok,
       %{
         "schema_version" => "1.0.0",
         "journal_seq" => 1,
         "record_id" => "github-" <> hash,
         "subject" => %{
           "visibility" => visibility,
           "repo" => repo,
           "kind" => "github_event",
           "external_id" => external_id
         },
         "content_hash" => hash,
         "source_updated_at" => observed_at,
         "observed_at" => observed_at,
         "delivery_id" => id,
         "payload" => %{"event_type" => type, "body" => body, "trust_boundary" => boundary}
       }}
    else
      _ -> {:error, :invalid_payload}
    end
  end

  def normalize(_, _, _, _, _), do: :ignored

  def subscription_topic(policy, principal, slug, type)
      when type in @events and is_binary(slug) do
    with true <- Regex.match?(@slug, slug),
         repo = String.downcase(slug),
         [_, name] when name not in [".", ".."] <- String.split(repo, "/"),
         %{
           repos: %{^repo => %{visibility: visibility, trust_boundary: boundary}},
           principals: %{^principal => %{trust_boundary: subscriber, capabilities: grants}}
         }
         when is_list(grants) and is_binary(boundary) and boundary != "" <- policy,
         true <- Journal.valid_visibility?(visibility),
         true <- :read_repo in grants and (visibility == "public" or subscriber == boundary) do
      {:ok, scoped_topic(visibility, boundary, repo, type)}
    else
      _ -> {:error, :forbidden_subscription}
    end
  end

  def subscription_topic(_, _, _, _), do: {:error, :forbidden_subscription}

  def topic(repo, "release"), do: "github:release:#{repo}:release"
  def topic(repo, "workflow_run"), do: "github:workflow:#{repo}:workflow_run"
  def topic(repo, type), do: "github:pr:#{repo}:#{type}"

  def scoped_topic("public", _boundary, repo, type), do: topic(repo, type)

  def scoped_topic(visibility, boundary, repo, type) do
    scope = Base.url_encode64(boundary, padding: false)
    "#{visibility}:#{scope}:" <> topic(repo, type)
  end

  def wake("pull_request", %{"action" => "closed", "pull_request" => %{"merged" => true}}),
    do: :advance_auto_merge_pointer

  def wake("pull_request", %{
        "action" => "edited",
        "changes" => %{"base" => %{"ref" => %{"from" => from}}},
        "pull_request" => %{"base" => %{"ref" => "main"}}
      })
      when from != "main",
      do: :advance_auto_merge_pointer

  def wake("pull_request", %{"action" => "edited", "changes" => %{"body" => _}}),
    do: :check_ready

  def wake("pull_request", %{"action" => action})
      when action in ~w(ready_for_review synchronize converted_to_draft),
      do: :check_ready

  def wake("pull_request_review", %{"action" => "dismissed"}), do: :check_ready

  def wake("pull_request_review", %{"review" => %{"state" => "changes_requested"}}),
    do: :wake_fixup

  def wake("pull_request_review", %{"action" => "submitted", "review" => %{"state" => "approved"}}),
      do: :check_ready

  def wake("pull_request_review_comment", %{"action" => "created"}), do: :wake_fixup
  def wake("check_suite", %{"check_suite" => %{"conclusion" => "success"}}), do: :check_ready

  def wake("check_suite", %{"check_suite" => %{"conclusion" => conclusion}})
      when conclusion in ~w(failure timed_out action_required),
      do: :wake_fixup

  def wake("release", %{
        "action" => "published",
        "release" => %{"draft" => false, "prerelease" => false}
      }),
      do: :reconcile_release_rollout

  def wake("workflow_run", %{
        "action" => "completed",
        "workflow_run" => %{"conclusion" => "success"}
      }),
      do: :workflow_completed

  def wake("workflow_run", %{
        "action" => "completed",
        "workflow_run" => %{"conclusion" => conclusion}
      })
      when conclusion in ~w(failure timed_out action_required cancelled startup_failure),
      do: :workflow_failed

  def wake(_, _), do: :observe

  defp subject_external_id("release", repo, %{"release" => %{"tag_name" => tag}}) do
    if valid_release_tag?(tag), do: {:ok, "release:#{repo}:#{tag}"}, else: :error
  end

  defp subject_external_id("workflow_run", repo, %{"workflow_run" => %{"id" => run_id}})
       when is_integer(run_id) and run_id > 0 and run_id <= @max_bigint do
    {:ok, "workflow_run:#{repo}##{run_id}"}
  end

  defp subject_external_id(type, repo, body) do
    case pr_number(type, body) do
      number when is_integer(number) and number > 0 -> {:ok, "pr:#{repo}##{number}"}
      _ -> :error
    end
  end

  defp valid_release_tag?(tag) when is_binary(tag) and byte_size(tag) <= 128 do
    Regex.match?(@release_tag, tag) and
      not String.contains?(tag, "..") and
      not String.ends_with?(tag, ".")
  end

  defp valid_release_tag?(_), do: false

  defp pr_number("pull_request", %{"number" => number}), do: number

  defp pr_number("check_suite", %{"check_suite" => %{"pull_requests" => [%{"number" => number}]}}),
       do: number

  defp pr_number(type, %{"pull_request" => %{"number" => number}})
       when type in ~w(pull_request_review pull_request_review_comment),
       do: number

  defp pr_number(_, _), do: nil
end
