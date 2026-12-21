defmodule Tau.Domain.GithubEvent do
  @moduledoc "Verifies signed GitHub deliveries and derives canonical Journal records and wake directives."

  alias Tau.Contracts.Journal

  @events ~w(pull_request pull_request_review pull_request_review_comment check_suite)
  @slug ~r/\A[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\/[A-Za-z0-9_.-]+\z/
  @delivery ~r/\A[a-zA-Z0-9][a-zA-Z0-9-]{0,127}\z/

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

  def normalize(id, type, body, policy, observed_at) when type in @events do
    with true <- valid_delivery?(id),
         %{"repository" => %{"full_name" => slug}, "action" => action}
         when is_binary(slug) and is_binary(action) and action != "" <- body,
         true <- Regex.match?(@slug, slug),
         repo = String.downcase(slug),
         [_, name] when name not in [".", ".."] <- String.split(repo, "/"),
         number when is_integer(number) and number > 0 <- pr_number(type, body),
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
           "external_id" => "pr:#{repo}##{number}"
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

  def wake("pull_request", %{"action" => "ready_for_review"}), do: :check_ready

  def wake("pull_request_review", %{"review" => %{"state" => "changes_requested"}}),
    do: :wake_fixup

  def wake("pull_request_review", %{"action" => "submitted", "review" => %{"state" => "approved"}}),
      do: :check_ready

  def wake("pull_request_review_comment", %{"action" => "created"}), do: :wake_fixup
  def wake("check_suite", %{"check_suite" => %{"conclusion" => "success"}}), do: :check_ready

  def wake("check_suite", %{"check_suite" => %{"conclusion" => conclusion}})
      when conclusion in ~w(failure timed_out action_required),
      do: :wake_fixup

  def wake(_, _), do: :observe

  defp pr_number("pull_request", %{"number" => number}), do: number

  defp pr_number("check_suite", %{"check_suite" => %{"pull_requests" => [%{"number" => number}]}}),
       do: number

  defp pr_number(type, %{"pull_request" => %{"number" => number}})
       when type in ~w(pull_request_review pull_request_review_comment),
       do: number

  defp pr_number(_, _), do: nil
end
