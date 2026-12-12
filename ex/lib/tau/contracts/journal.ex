defmodule Tau.Contracts.Journal do
  @moduledoc """
  Sans-IO contract helpers for canonical journal records (`schemas/journal.cue`).
  """

  @visibility_re ~r/^(public|private:[a-z][a-z0-9-]*)$/
  @sha256_re ~r/^[0-9a-f]{64}$/
  @record_id_re ~r/^jrec_[0-9a-z]{26}$/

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
  def valid_subject?(%{
        "visibility" => visibility,
        "repo" => repo,
        "kind" => kind,
        "external_id" => external_id
      })
      when is_binary(repo) and is_binary(kind) and is_binary(external_id) do
    valid_visibility?(visibility)
  end

  def valid_subject?(_), do: false

  @doc """
  Returns true when `record` satisfies the core `#JournalRecord` shape.
  """
  @spec valid_record?(term()) :: boolean()
  def valid_record?(%{
        "schema_version" => "1.0.0",
        "journal_seq" => seq,
        "record_id" => record_id,
        "subject" => subject,
        "content_hash" => content_hash,
        "source_updated_at" => source_updated_at,
        "observed_at" => observed_at,
        "payload" => payload
      })
      when is_integer(seq) and seq >= 1 and is_binary(record_id) and is_binary(content_hash) and
             is_binary(source_updated_at) and is_binary(observed_at) and is_map(payload) do
    Regex.match?(@record_id_re, record_id) and
      valid_subject?(subject) and
      Regex.match?(@sha256_re, content_hash)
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
end
