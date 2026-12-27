defmodule Tau.Contracts.Journal do
  @moduledoc """
  Sans-IO contract helpers for canonical journal records (`schemas/journal.cue`).
  """

  @visibility_re ~r/^(public|private:[a-z0-9][a-z0-9_-]*)$/
  @sha256_re ~r/^[0-9a-f]{64}$/
  @subject_kinds ~w(
    issue pr comment ci_run ci_job ci_step verdict
    pr_record deck_state ci_telemetry classification_telemetry gate_ladder usage_metric agent_mail github_event rollout_state
  )
  @subject_keys MapSet.new(~w(visibility repo kind external_id))
  @record_keys MapSet.new(
                 ~w(schema_version journal_seq record_id subject content_hash source_updated_at observed_at delivery_id payload)
               )

  @doc """
  Returns true when `visibility` matches `#Visibility` in `schemas/journal.cue`.
  """
  @spec valid_visibility?(term()) :: boolean()
  def valid_visibility?(visibility) when is_binary(visibility) do
    Regex.match?(@visibility_re, visibility)
  end

  def valid_visibility?(_), do: false

  @doc """
  Returns true when `subject` satisfies `#Subject` in `schemas/journal.cue`.
  """
  @spec valid_subject?(term()) :: boolean()
  def valid_subject?(
        %{
          "visibility" => visibility,
          "repo" => repo,
          "kind" => kind,
          "external_id" => external_id
        } = subject
      ) do
    exact_keys?(subject, @subject_keys) and
      valid_visibility?(visibility) and
      non_empty_string?(repo) and
      kind in @subject_kinds and
      non_empty_string?(external_id)
  end

  def valid_subject?(_), do: false

  @doc """
  Returns true when `record` satisfies `#JournalRecord` in `schemas/journal.cue`.
  """
  @spec valid_record?(term()) :: boolean()
  def valid_record?(
        %{
          "schema_version" => "1.0.0",
          "journal_seq" => seq,
          "record_id" => record_id,
          "subject" => subject,
          "content_hash" => content_hash,
          "source_updated_at" => source_updated_at,
          "observed_at" => observed_at,
          "payload" => payload
        } = record
      )
      when is_integer(seq) and seq >= 1 and is_map(payload) do
    subset_keys?(record, @record_keys) and
      valid_subject?(subject) and
      valid_sha256?(content_hash) and
      Enum.all?([record_id, source_updated_at, observed_at], &non_empty_string?/1) and
      valid_optional_delivery_id?(record)
  end

  def valid_record?(_), do: false

  @doc """
  Returns true when `record` is visible to a reader with `allowed_visibilities`.
  """
  @spec visible_to?(map(), [String.t()]) :: boolean()
  def visible_to?(%{"subject" => %{"visibility" => visibility}}, allowed_visibilities)
      when is_list(allowed_visibilities) do
    visibility in allowed_visibilities
  end

  def visible_to?(_, _), do: false

  @doc """
  Returns the idempotency key `{subject, content_hash}` for a journal record.
  """
  @spec idempotency_key(map()) :: {map(), String.t()}
  def idempotency_key(%{"subject" => subject, "content_hash" => content_hash}) do
    {subject, content_hash}
  end

  defp non_empty_string?(value), do: is_binary(value) and value != ""

  defp valid_sha256?(value), do: is_binary(value) and Regex.match?(@sha256_re, value)

  defp exact_keys?(map, expected), do: MapSet.equal?(MapSet.new(Map.keys(map)), expected)

  defp subset_keys?(map, allowed), do: MapSet.subset?(MapSet.new(Map.keys(map)), allowed)

  defp valid_optional_delivery_id?(%{"delivery_id" => id}), do: non_empty_string?(id)
  defp valid_optional_delivery_id?(_), do: true
end
