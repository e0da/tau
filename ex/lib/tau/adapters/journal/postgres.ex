defmodule Tau.Adapters.Journal.Postgres do
  @moduledoc """
  PostgreSQL adapter for the `tau` durable journal (`#403`), enforcing Row-Level Security
  (RLS) visibility isolation on records and verdicts, idempotent capture under concurrency,
  atomic transactional outbox + `pg_notify`, monotonic persisted checkpoints, and pinned
  verdict integrity directly in Postgres.
  """

  alias Tau.Contracts.Journal, as: Contract

  @schema_statements [
    """
    CREATE TABLE IF NOT EXISTS journal_records (
      journal_seq BIGSERIAL PRIMARY KEY,
      record_id TEXT NOT NULL,
      visibility TEXT NOT NULL,
      repo TEXT NOT NULL,
      kind TEXT NOT NULL,
      external_id TEXT NOT NULL,
      content_hash TEXT NOT NULL,
      source_updated_at TEXT NOT NULL,
      observed_at TEXT NOT NULL,
      delivery_id TEXT,
      payload JSONB NOT NULL,
      CONSTRAINT journal_records_visibility_record_id_key
        UNIQUE (visibility, record_id),
      CONSTRAINT journal_records_logical_key
        UNIQUE (visibility, repo, kind, external_id, content_hash)
    )
    """,
    """
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'journal_records'::regclass
          AND conname = 'journal_records_visibility_record_id_key'
      ) THEN
        ALTER TABLE journal_records
          ADD CONSTRAINT journal_records_visibility_record_id_key UNIQUE (visibility, record_id);
      END IF;
    END $$
    """,
    "ALTER TABLE journal_records DROP CONSTRAINT IF EXISTS journal_records_record_id_key",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS journal_records_github_delivery_idx
      ON journal_records (delivery_id) WHERE kind = 'github_event'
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
    CREATE TABLE IF NOT EXISTS journal_checkpoints (
      visibility TEXT PRIMARY KEY,
      journal_seq BIGINT NOT NULL CHECK (journal_seq >= 0),
      committed_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE journal_checkpoints ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE journal_checkpoints FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS tau_checkpoints_visibility_policy ON journal_checkpoints",
    """
    CREATE POLICY tau_checkpoints_visibility_policy ON journal_checkpoints
      USING (
        current_setting('tau.visibilities', true) = '*'
        OR visibility = ANY(string_to_array(COALESCE(current_setting('tau.visibilities', true), ''), ','))
      )
      WITH CHECK (true)
    """,
    """
    CREATE TABLE IF NOT EXISTS journal_verdicts (
      verdict_id TEXT PRIMARY KEY,
      visibility TEXT NOT NULL,
      validator_revision TEXT NOT NULL,
      pinned_subjects JSONB NOT NULL,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE journal_verdicts ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE journal_verdicts FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS tau_verdicts_visibility_policy ON journal_verdicts",
    """
    CREATE POLICY tau_verdicts_visibility_policy ON journal_verdicts
      USING (
        current_setting('tau.visibilities', true) = '*'
        OR visibility = ANY(string_to_array(COALESCE(current_setting('tau.visibilities', true), ''), ','))
      )
      WITH CHECK (true)
    """
  ]

  @doc """
  Creates the journal tables and Row-Level Security policies idempotently.
  """
  @spec migrate!(Postgrex.conn()) :: :ok
  def migrate!(conn) do
    {:ok, :ok} =
      Postgrex.transaction(conn, fn tx ->
        Enum.each(@schema_statements, &Postgrex.query!(tx, &1, []))
        :ok
      end)

    :ok
  end

  @doc """
  Captures a canonical journal record atomically with a `:pending` outbox entry,
  monotonic persisted checkpoint, and `pg_notify('tau_journal_outbox', seq)`.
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

  @max_query_limit 1_000

  @doc """
  Queries journal records visible to `allowed_visibilities`, enforced by Postgres RLS.
  Supports optional filters: `:kind`, `:subject_id`, `:since_seq`, and `:limit`.
  """
  @spec query(Postgrex.conn(), [String.t()], map()) :: [map()]
  def query(conn, allowed_visibilities, filters \\ %{})
      when is_list(allowed_visibilities) and is_map(filters) do
    {sql, params} = build_query_sql(filters)

    {:ok, rows} =
      Postgrex.transaction(conn, fn tx ->
        set_visibilities!(tx, allowed_visibilities)
        %{rows: rows} = Postgrex.query!(tx, sql, params)
        Enum.map(rows, &row_to_record/1)
      end)

    rows
  end

  @doc false
  def outbox_record(conn, seq) do
    {:ok, record} =
      Postgrex.transaction(conn, fn tx ->
        Postgrex.query!(tx, "SELECT set_config('tau.visibilities', '*', true)", [])

        %{rows: [row]} =
          Postgrex.query!(
            tx,
            """
            SELECT journal_seq, record_id, visibility, repo, kind, external_id,
                   content_hash, source_updated_at, observed_at, delivery_id, payload::text
            FROM journal_records
            WHERE journal_seq = $1
            """,
            [seq]
          )

        row_to_record(row)
      end)

    record
  end

  defp build_query_sql(filters) do
    since_seq =
      case Map.get(filters, :since_seq) do
        n when is_integer(n) and n >= 0 -> n
        _ -> nil
      end

    {clauses, params} =
      {[], []}
      |> maybe_add_filter(Map.get(filters, :kind), fn idx -> "kind = $#{idx}" end)
      |> maybe_add_filter(Map.get(filters, :repo), fn idx -> "repo = $#{idx}" end)
      |> maybe_add_filter(Map.get(filters, :subject_id), fn idx -> "external_id = $#{idx}" end)
      |> maybe_add_filter(since_seq, fn idx -> "journal_seq > $#{idx}" end)

    where_sql =
      case clauses do
        [] -> ""
        list -> "WHERE " <> Enum.join(list, " AND ")
      end

    limit =
      case Map.get(filters, :limit) do
        n when is_integer(n) and n > 0 -> min(n, @max_query_limit)
        _ -> @max_query_limit
      end

    limit_idx = length(params) + 1

    sql = """
    SELECT journal_seq, record_id, visibility, repo, kind, external_id,
           content_hash, source_updated_at, observed_at, delivery_id, payload::text
    FROM journal_records
    #{where_sql}
    ORDER BY journal_seq ASC
    LIMIT $#{limit_idx}
    """

    {sql, params ++ [limit]}
  end

  defp maybe_add_filter(acc, nil, _clause_fn), do: acc
  defp maybe_add_filter(acc, "", _clause_fn), do: acc

  defp maybe_add_filter({clauses, params}, value, clause_fn) do
    idx = length(params) + 1
    {clauses ++ [clause_fn.(idx)], params ++ [value]}
  end

  @doc """
  Returns the persisted monotonic checkpoint `journal_seq` for `visibility` visible to
  `allowed_visibilities` (`0` if none or not visible), enforced by Postgres RLS.
  """
  @spec checkpoint(Postgrex.conn(), String.t(), [String.t()]) :: non_neg_integer()
  def checkpoint(conn, visibility, allowed_visibilities)
      when is_binary(visibility) and is_list(allowed_visibilities) do
    {:ok, seq} =
      Postgrex.transaction(conn, fn tx ->
        set_visibilities!(tx, allowed_visibilities)

        case Postgrex.query!(
               tx,
               "SELECT journal_seq FROM journal_checkpoints WHERE visibility = $1",
               [visibility]
             ) do
          %{rows: [[seq]]} -> seq
          %{rows: []} -> 0
        end
      end)

    seq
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
  Records a visibility-scoped verdict pinning existing `{subject, content_hash}` records
  along with `validator_revision`.
  """
  @spec pin_verdict(Postgrex.conn(), String.t(), String.t(), String.t(), [{map(), String.t()}]) ::
          :ok | {:error, :invalid_visibility | :missing_pinned_subject}
  def pin_verdict(conn, verdict_id, visibility, validator_revision, pinned_subjects)
      when is_binary(verdict_id) and verdict_id != "" and is_binary(validator_revision) and
             validator_revision != "" and is_list(pinned_subjects) and pinned_subjects != [] do
    with true <- Contract.valid_visibility?(visibility),
         {:ok, :ok} <-
           Postgrex.transaction(conn, fn tx ->
             do_pin_verdict(tx, verdict_id, visibility, validator_revision, pinned_subjects)
           end) do
      :ok
    else
      false -> {:error, :invalid_visibility}
      {:error, :missing_pinned_subject} -> {:error, :missing_pinned_subject}
    end
  end

  @doc """
  Returns verdicts visible to `allowed_visibilities`, enforced by Postgres RLS.
  """
  @spec verdicts(Postgrex.conn(), [String.t()]) :: [map()]
  def verdicts(conn, allowed_visibilities) when is_list(allowed_visibilities) do
    {:ok, rows} =
      Postgrex.transaction(conn, fn tx ->
        set_visibilities!(tx, allowed_visibilities)

        %{rows: rows} =
          Postgrex.query!(
            tx,
            """
            SELECT verdict_id, visibility, validator_revision, pinned_subjects::text
            FROM journal_verdicts
            ORDER BY verdict_id ASC
            """,
            []
          )

        Enum.map(rows, fn [id, vis, rev, pins_json] ->
          %{
            verdict_id: id,
            visibility: vis,
            validator_revision: rev,
            pinned_subjects: JSON.decode!(pins_json)
          }
        end)
      end)

    rows
  end

  defp do_pin_verdict(tx, verdict_id, visibility, validator_revision, pinned_subjects) do
    allowed = if visibility == "public", do: ["public"], else: ["public", visibility]
    set_visibilities!(tx, allowed)

    if all_pinned_exist?(tx, pinned_subjects) do
      encoded = encode_pins(pinned_subjects)

      Postgrex.query!(
        tx,
        """
        INSERT INTO journal_verdicts (verdict_id, visibility, validator_revision, pinned_subjects)
        VALUES ($1, $2, $3, $4::text::jsonb)
        """,
        [verdict_id, visibility, validator_revision, encoded]
      )

      :ok
    else
      Postgrex.rollback(tx, :missing_pinned_subject)
    end
  end

  defp capture_in_tx(conn, record) do
    subject = record["subject"]

    case Postgrex.transaction(conn, fn tx ->
           Postgrex.query!(tx, "SELECT set_config('tau.visibilities', '*', true)", [])
           insert_record_and_outbox(tx, record, subject)
         end) do
      {:ok, result} -> result
      {:error, :duplicate_record_id} -> {:error, :duplicate_record_id}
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

    conflict_target =
      if subject["kind"] == "github_event",
        do: "",
        else: "ON CONSTRAINT journal_records_logical_key"

    case Postgrex.query(
           tx,
           """
           INSERT INTO journal_records
             (record_id, visibility, repo, kind, external_id, content_hash,
              source_updated_at, observed_at, delivery_id, payload)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::jsonb)
           ON CONFLICT #{conflict_target} DO NOTHING
           RETURNING journal_seq
           """,
           params
         ) do
      {:ok, %{rows: [[seq]]}} ->
        commit_outbox_and_checkpoint!(tx, seq, subject["visibility"])
        {:ok, :captured, seq}

      {:ok, %{rows: []}} ->
        {:ok, :duplicate}

      {:error, %Postgrex.Error{postgres: %{code: :unique_violation}}} ->
        Postgrex.rollback(tx, :duplicate_record_id)
    end
  end

  defp commit_outbox_and_checkpoint!(tx, seq, visibility) do
    Postgrex.query!(
      tx,
      "INSERT INTO journal_outbox (journal_seq, status) VALUES ($1, 'pending')",
      [seq]
    )

    Postgrex.query!(
      tx,
      """
      INSERT INTO journal_checkpoints (visibility, journal_seq, committed_at)
      VALUES ($1, $2, now())
      ON CONFLICT (visibility) DO UPDATE
      SET journal_seq = GREATEST(journal_checkpoints.journal_seq, EXCLUDED.journal_seq),
          committed_at = now()
      """,
      [visibility, seq]
    )

    Postgrex.query!(tx, "SELECT pg_notify('tau_journal_outbox', $1)", [Integer.to_string(seq)])
  end

  defp set_visibilities!(tx, allowed_visibilities) do
    Postgrex.query!(tx, "SELECT set_config('tau.visibilities', $1, true)", [
      Enum.join(allowed_visibilities, ",")
    ])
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
