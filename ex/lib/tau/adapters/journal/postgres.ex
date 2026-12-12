defmodule Tau.Adapters.Journal.Postgres do
  @moduledoc """
  PostgreSQL adapter for the `tau` durable journal (`#403`), enforcing Row-Level Security
  (RLS) visibility isolation, idempotent capture, atomic transactional outbox + `pg_notify`,
  and pinned verdict integrity directly in Postgres.
  """

  alias Tau.Contracts.Journal, as: Contract

  @schema_statements [
    """
    CREATE TABLE IF NOT EXISTS journal_records (
      journal_seq BIGSERIAL PRIMARY KEY,
      record_id TEXT NOT NULL UNIQUE,
      visibility TEXT NOT NULL,
      repo TEXT NOT NULL,
      kind TEXT NOT NULL,
      external_id TEXT NOT NULL,
      content_hash TEXT NOT NULL,
      source_updated_at TEXT NOT NULL,
      observed_at TEXT NOT NULL,
      delivery_id TEXT,
      payload JSONB NOT NULL,
      UNIQUE (visibility, repo, kind, external_id, content_hash)
    )
    """,
    "ALTER TABLE journal_records ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE journal_records FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS tau_journal_visibility_policy ON journal_records",
    """
    CREATE POLICY tau_journal_visibility_policy ON journal_records
      USING (
        current_setting('tau.visibilities', true) = '*'
        OR visibility = ANY(string_to_array(COALESCE(current_setting('tau.visibilities', true), ''), ','))
      )
      WITH CHECK (true)
    """,
    """
    CREATE TABLE IF NOT EXISTS journal_outbox (
      journal_seq BIGINT PRIMARY KEY REFERENCES journal_records(journal_seq),
      status TEXT NOT NULL CHECK (status IN ('pending', 'published')),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      published_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS journal_verdicts (
      verdict_id TEXT PRIMARY KEY,
      validator_revision TEXT NOT NULL,
      pinned_subjects JSONB NOT NULL,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """
  ]

  @doc """
  Creates the journal tables and Row-Level Security policies idempotently.
  """
  @spec migrate!(Postgrex.conn()) :: :ok
  def migrate!(conn) do
    Enum.each(@schema_statements, &Postgrex.query!(conn, &1, []))
    :ok
  end

  @doc """
  Captures a canonical journal record atomically with a `:pending` outbox entry and
  `pg_notify('tau_journal_outbox', seq)`.
  """
  @spec capture(Postgrex.conn(), map()) ::
          {:ok, :captured, pos_integer()}
          | {:ok, :duplicate}
          | {:error, :invalid_record | :duplicate_record_id}
  def capture(conn, record) do
    if Contract.valid_record?(record) do
      capture_in_tx(conn, record)
    else
      {:error, :invalid_record}
    end
  end

  @doc """
  Queries journal records visible to `allowed_visibilities`, enforced by Postgres RLS.
  """
  @spec query(Postgrex.conn(), [String.t()]) :: [map()]
  def query(conn, allowed_visibilities) when is_list(allowed_visibilities) do
    {:ok, rows} =
      Postgrex.transaction(conn, fn tx ->
        Postgrex.query!(tx, "SELECT set_config('tau.visibilities', $1, true)", [
          Enum.join(allowed_visibilities, ",")
        ])

        %{rows: rows} =
          Postgrex.query!(
            tx,
            """
            SELECT journal_seq, record_id, visibility, repo, kind, external_id,
                   content_hash, source_updated_at, observed_at, delivery_id, payload::text
            FROM journal_records
            ORDER BY journal_seq ASC
            """,
            []
          )

        Enum.map(rows, &row_to_record/1)
      end)

    rows
  end

  @doc """
  Returns pending `journal_seq` values from `journal_outbox` in ascending order.
  """
  @spec pending_outbox(Postgrex.conn()) :: [pos_integer()]
  def pending_outbox(conn) do
    %{rows: rows} =
      Postgrex.query!(
        conn,
        "SELECT journal_seq FROM journal_outbox WHERE status = 'pending' ORDER BY journal_seq ASC",
        []
      )

    Enum.map(rows, fn [seq] -> seq end)
  end

  @doc """
  Marks a `:pending` outbox sequence as `:published`.
  """
  @spec mark_outbox_published(Postgrex.conn(), pos_integer()) :: :ok | {:error, :not_pending}
  def mark_outbox_published(conn, seq) when is_integer(seq) and seq >= 1 do
    %{num_rows: count} =
      Postgrex.query!(
        conn,
        """
        UPDATE journal_outbox
        SET status = 'published', published_at = now()
        WHERE journal_seq = $1 AND status = 'pending'
        """,
        [seq]
      )

    if count == 1, do: :ok, else: {:error, :not_pending}
  end

  @doc """
  Records a verdict pinning existing `{subject, content_hash}` records along with
  `validator_revision`.
  """
  @spec pin_verdict(Postgrex.conn(), String.t(), String.t(), [{map(), String.t()}]) ::
          :ok | {:error, :missing_pinned_subject}
  def pin_verdict(conn, verdict_id, validator_revision, pinned_subjects)
      when is_binary(verdict_id) and verdict_id != "" and is_binary(validator_revision) and
             validator_revision != "" and is_list(pinned_subjects) and pinned_subjects != [] do
    case Postgrex.transaction(conn, fn tx ->
           do_pin_verdict(tx, verdict_id, validator_revision, pinned_subjects)
         end) do
      {:ok, :ok} -> :ok
      {:error, :missing_pinned_subject} -> {:error, :missing_pinned_subject}
    end
  end

  defp do_pin_verdict(tx, verdict_id, validator_revision, pinned_subjects) do
    Postgrex.query!(tx, "SELECT set_config('tau.visibilities', '*', true)", [])

    if all_pinned_exist?(tx, pinned_subjects) do
      encoded = encode_pins(pinned_subjects)

      Postgrex.query!(
        tx,
        """
        INSERT INTO journal_verdicts (verdict_id, validator_revision, pinned_subjects)
        VALUES ($1, $2, $3::text::jsonb)
        """,
        [verdict_id, validator_revision, encoded]
      )

      :ok
    else
      Postgrex.rollback(tx, :missing_pinned_subject)
    end
  end

  @doc """
  Returns all recorded verdicts ordered by `verdict_id`.
  """
  @spec verdicts(Postgrex.conn()) :: [map()]
  def verdicts(conn) do
    %{rows: rows} =
      Postgrex.query!(
        conn,
        """
        SELECT verdict_id, validator_revision, pinned_subjects::text
        FROM journal_verdicts
        ORDER BY verdict_id ASC
        """,
        []
      )

    Enum.map(rows, fn [id, rev, pins_json] ->
      %{
        verdict_id: id,
        validator_revision: rev,
        pinned_subjects: JSON.decode!(pins_json)
      }
    end)
  end

  defp capture_in_tx(conn, record) do
    subject = record["subject"]

    case Postgrex.transaction(conn, fn tx ->
           Postgrex.query!(tx, "SELECT set_config('tau.visibilities', '*', true)", [])
           do_capture(tx, record, subject)
         end) do
      {:ok, result} -> result
      {:error, :duplicate_record_id} -> {:error, :duplicate_record_id}
    end
  end

  defp do_capture(tx, record, subject) do
    %{rows: existing} =
      Postgrex.query!(
        tx,
        """
        SELECT journal_seq FROM journal_records
        WHERE visibility = $1 AND repo = $2 AND kind = $3 AND external_id = $4 AND content_hash = $5
        """,
        [
          subject["visibility"],
          subject["repo"],
          subject["kind"],
          subject["external_id"],
          record["content_hash"]
        ]
      )

    if existing != [] do
      {:ok, :duplicate}
    else
      insert_record_and_outbox(tx, record, subject)
    end
  end

  defp insert_record_and_outbox(tx, record, subject) do
    params = [
      record["record_id"],
      subject["visibility"],
      subject["repo"],
      subject["kind"],
      subject["external_id"],
      record["content_hash"],
      record["source_updated_at"],
      record["observed_at"],
      Map.get(record, "delivery_id"),
      JSON.encode!(record["payload"])
    ]

    case Postgrex.query(
           tx,
           """
           INSERT INTO journal_records
             (record_id, visibility, repo, kind, external_id, content_hash,
              source_updated_at, observed_at, delivery_id, payload)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::jsonb)
           RETURNING journal_seq
           """,
           params
         ) do
      {:ok, %{rows: [[seq]]}} ->
        Postgrex.query!(
          tx,
          "INSERT INTO journal_outbox (journal_seq, status) VALUES ($1, 'pending')",
          [seq]
        )

        Postgrex.query!(tx, "SELECT pg_notify('tau_journal_outbox', $1)", [Integer.to_string(seq)])

        {:ok, :captured, seq}

      {:error, %Postgrex.Error{postgres: %{code: :unique_violation}}} ->
        Postgrex.rollback(tx, :duplicate_record_id)
    end
  end

  defp all_pinned_exist?(tx, pinned_subjects) do
    Enum.all?(pinned_subjects, fn {subject, content_hash} ->
      %{rows: rows} =
        Postgrex.query!(
          tx,
          """
          SELECT 1 FROM journal_records
          WHERE visibility = $1 AND repo = $2 AND kind = $3 AND external_id = $4 AND content_hash = $5
          """,
          [
            subject["visibility"],
            subject["repo"],
            subject["kind"],
            subject["external_id"],
            content_hash
          ]
        )

      rows != []
    end)
  end

  defp encode_pins(pinned_subjects) do
    pinned_subjects
    |> Enum.map(fn {subject, hash} -> %{"subject" => subject, "content_hash" => hash} end)
    |> JSON.encode!()
  end

  defp row_to_record([
         seq,
         record_id,
         visibility,
         repo,
         kind,
         external_id,
         content_hash,
         source_updated_at,
         observed_at,
         delivery_id,
         payload_json
       ]) do
    base = %{
      "schema_version" => "1.0.0",
      "journal_seq" => seq,
      "record_id" => record_id,
      "subject" => %{
        "visibility" => visibility,
        "repo" => repo,
        "kind" => kind,
        "external_id" => external_id
      },
      "content_hash" => content_hash,
      "source_updated_at" => source_updated_at,
      "observed_at" => observed_at,
      "payload" => JSON.decode!(payload_json)
    }

    if is_binary(delivery_id), do: Map.put(base, "delivery_id", delivery_id), else: base
  end
end
