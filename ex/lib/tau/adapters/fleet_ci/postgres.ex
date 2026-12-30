defmodule Tau.Adapters.FleetCi.Postgres do
  @moduledoc """
  PostgreSQL adapter for Fleet CI Reactor Peel 2a atomic job admission, generation upsert,
  and durable consumer cursor advancement (`#788`).
  """

  alias Tau.Contracts.FleetCi

  @admission_cols """
  delivery_id, journal_seq, trigger, repo_id, commit_sha,
  decision, reason, policy_revision, admitted_generations::text
  """

  @schema_statements [
    """
    CREATE TABLE IF NOT EXISTS fleet_ci_consumer_cursors (
      consumer_id TEXT PRIMARY KEY CHECK (btrim(consumer_id) <> ''),
      last_journal_seq BIGINT NOT NULL CHECK (last_journal_seq >= 0),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fleet_ci_admissions (
      delivery_id TEXT PRIMARY KEY CHECK (btrim(delivery_id) <> ''),
      journal_seq BIGINT NOT NULL CHECK (journal_seq >= 0),
      trigger TEXT NOT NULL CHECK (trigger IN ('push', 'pull_request', 'rerequest')),
      repo_id TEXT NOT NULL CHECK (btrim(repo_id) <> ''),
      commit_sha TEXT NOT NULL CHECK (commit_sha ~ '^[0-9a-f]{40}$'),
      decision TEXT NOT NULL CHECK (decision IN ('admitted', 'rejected')),
      reason TEXT,
      policy_revision TEXT,
      admitted_generations JSONB NOT NULL DEFAULT '[]'::jsonb,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fleet_ci_generations (
      repo_id TEXT NOT NULL CHECK (btrim(repo_id) <> ''),
      commit_sha TEXT NOT NULL CHECK (commit_sha ~ '^[0-9a-f]{40}$'),
      check_name TEXT NOT NULL CHECK (btrim(check_name) <> ''),
      generation INTEGER NOT NULL CHECK (generation >= 1),
      trust_boundary TEXT NOT NULL CHECK (btrim(trust_boundary) <> ''),
      policy_revision TEXT NOT NULL CHECK (btrim(policy_revision) <> ''),
      external_id TEXT NOT NULL UNIQUE CHECK (btrim(external_id) <> ''),
      admitted_by_delivery_id TEXT NOT NULL REFERENCES fleet_ci_admissions(delivery_id),
      trigger TEXT NOT NULL CHECK (trigger IN ('push', 'pull_request', 'rerequest')),
      verdict TEXT NOT NULL DEFAULT 'none' CHECK (verdict IN ('none', 'success', 'failure', 'infra_error')),
      queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (repo_id, commit_sha, check_name, generation)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS fleet_ci_generations_key_gen_idx
      ON fleet_ci_generations (repo_id, commit_sha, check_name, generation DESC)
    """
  ]

  @spec migrate!(Postgrex.conn()) :: :ok
  def migrate!(conn) do
    {:ok, :ok} =
      Postgrex.transaction(conn, fn tx ->
        Enum.each(@schema_statements, &Postgrex.query!(tx, &1, []))
        :ok
      end)

    :ok
  end

  @spec admit(Postgrex.conn(), map(), map()) ::
          {:ok, :admitted | :duplicate, map()}
          | {:error, {:rejected, FleetCi.rejection_reason()} | :invalid_policy | :invalid_event}
  def admit(conn, policy, event) do
    case FleetCi.evaluate_admission(policy, event) do
      {:error, reason} ->
        {:error, reason}

      {:reject, reason} ->
        elem(Postgrex.transaction(conn, &persist_rejection(&1, event, reason)), 1)

      {:ok, plan} ->
        elem(Postgrex.transaction(conn, &persist_admission(&1, plan)), 1)
    end
  end

  @spec cursor(Postgrex.conn(), String.t()) :: non_neg_integer()
  def cursor(conn, consumer_id) when is_binary(consumer_id) do
    case Postgrex.query!(
           conn,
           "SELECT last_journal_seq FROM fleet_ci_consumer_cursors WHERE consumer_id = $1",
           [consumer_id]
         ) do
      %{rows: [[seq]]} -> seq
      %{rows: []} -> 0
    end
  end

  @spec generations(Postgrex.conn(), String.t(), String.t(), String.t()) :: [map()]
  def generations(conn, repo_id, commit_sha, check_name) do
    %{rows: rows} =
      Postgrex.query!(
        conn,
        """
        SELECT generation, trust_boundary, policy_revision, external_id,
               admitted_by_delivery_id, trigger, verdict
        FROM fleet_ci_generations
        WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3
        ORDER BY generation ASC
        """,
        [repo_id, commit_sha, check_name]
      )

    Enum.map(rows, fn [gen, tb, rev, ext, deliv, trig, verdict] ->
      %{
        generation: gen,
        trust_boundary: tb,
        policy_revision: rev,
        external_id: ext,
        admitted_by_delivery_id: deliv,
        trigger: trig,
        verdict: verdict
      }
    end)
  end

  @spec admission(Postgrex.conn(), String.t()) :: {:ok, map()} | :error
  def admission(conn, delivery_id) when is_binary(delivery_id) do
    case Postgrex.query!(
           conn,
           "SELECT #{@admission_cols} FROM fleet_ci_admissions WHERE delivery_id = $1",
           [delivery_id]
         ) do
      %{rows: [row]} -> {:ok, row_to_admission(row)}
      %{rows: []} -> :error
    end
  end

  defp persist_rejection(tx, event, reason) do
    inserted? =
      insert_admission!(tx, [
        event.delivery_id,
        event.journal_seq,
        Atom.to_string(event.trigger),
        event.repo_id,
        event.commit_sha,
        "rejected",
        Atom.to_string(reason),
        nil
      ])

    advance_cursor!(tx, event.consumer_id, event.journal_seq)
    if inserted?, do: {:error, {:rejected, reason}}, else: replay_result(tx, event.delivery_id)
  end

  defp persist_admission(tx, plan) do
    trigger_str = Atom.to_string(plan.trigger)

    inserted? =
      insert_admission!(tx, [
        plan.delivery_id,
        plan.journal_seq,
        trigger_str,
        plan.repo_id,
        plan.commit_sha,
        "admitted",
        nil,
        plan.policy_revision
      ])

    if inserted? do
      apply_plan(tx, plan, trigger_str)
    else
      advance_cursor!(tx, plan.consumer_id, plan.journal_seq)
      replay_result(tx, plan.delivery_id)
    end
  end

  defp apply_plan(tx, plan, trigger_str) do
    Enum.each(plan.check_names, fn check ->
      lock_key = "#{plan.repo_id}:#{plan.commit_sha}:#{check}"
      Postgrex.query!(tx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", [lock_key])
    end)

    case upsert_generations(tx, plan, trigger_str) do
      {:ok, gens} ->
        encoded =
          gens
          |> Enum.map(
            &%{
              "check_name" => &1.check_name,
              "generation" => &1.generation,
              "status" => Atom.to_string(&1.status)
            }
          )
          |> JSON.encode!()

        Postgrex.query!(
          tx,
          "UPDATE fleet_ci_admissions SET admitted_generations = $2::text::jsonb WHERE delivery_id = $1",
          [plan.delivery_id, encoded]
        )

        advance_cursor!(tx, plan.consumer_id, plan.journal_seq)

        {:ok, :admitted,
         %{
           delivery_id: plan.delivery_id,
           trigger: plan.trigger,
           policy_revision: plan.policy_revision,
           generations: gens
         }}

      {:reject, reason} ->
        Postgrex.query!(
          tx,
          "UPDATE fleet_ci_admissions SET decision = 'rejected', reason = $2, policy_revision = NULL WHERE delivery_id = $1",
          [plan.delivery_id, Atom.to_string(reason)]
        )

        advance_cursor!(tx, plan.consumer_id, plan.journal_seq)
        {:error, {:rejected, reason}}
    end
  end

  defp upsert_generations(tx, %{trigger: :rerequest} = plan, trigger_str) do
    max_by_check =
      Enum.map(plan.check_names, fn check ->
        %{rows: [[max_gen]]} =
          Postgrex.query!(
            tx,
            "SELECT MAX(generation) FROM fleet_ci_generations WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3",
            [plan.repo_id, plan.commit_sha, check]
          )

        {check, max_gen}
      end)

    if Enum.any?(max_by_check, fn {_, g} -> is_nil(g) end) do
      {:reject, :unknown_check_suite}
    else
      {:ok,
       Enum.map(max_by_check, fn {check, max_gen} ->
         next = max_gen + 1
         insert_gen!(tx, plan, check, next, trigger_str, "")
         %{check_name: check, generation: next, status: :created}
       end)}
    end
  end

  defp upsert_generations(tx, plan, trigger_str) do
    {:ok,
     Enum.map(plan.check_names, fn check ->
       status =
         case insert_gen!(
                tx,
                plan,
                check,
                1,
                trigger_str,
                "ON CONFLICT (repo_id, commit_sha, check_name, generation) DO NOTHING"
              ) do
           %{rows: [[1]]} -> :created
           %{rows: []} -> :existing
         end

       %{check_name: check, generation: 1, status: status}
     end)}
  end

  defp insert_gen!(tx, plan, check, gen, trigger_str, conflict_sql) do
    ext_id = FleetCi.external_id(plan.repo_id, plan.commit_sha, check, gen)

    Postgrex.query!(
      tx,
      """
      INSERT INTO fleet_ci_generations
        (repo_id, commit_sha, check_name, generation, trust_boundary,
         policy_revision, external_id, admitted_by_delivery_id, trigger)
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
      #{conflict_sql}
      RETURNING generation
      """,
      [
        plan.repo_id,
        plan.commit_sha,
        check,
        gen,
        plan.trust_boundary,
        plan.policy_revision,
        ext_id,
        plan.delivery_id,
        trigger_str
      ]
    )
  end

  defp insert_admission!(tx, params) do
    %{rows: rows} =
      Postgrex.query!(
        tx,
        """
        INSERT INTO fleet_ci_admissions
          (delivery_id, journal_seq, trigger, repo_id, commit_sha, decision, reason, policy_revision)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        ON CONFLICT (delivery_id) DO NOTHING
        RETURNING delivery_id
        """,
        params
      )

    rows != []
  end

  defp advance_cursor!(tx, consumer_id, journal_seq) do
    Postgrex.query!(
      tx,
      """
      INSERT INTO fleet_ci_consumer_cursors (consumer_id, last_journal_seq, updated_at)
      VALUES ($1, $2, now())
      ON CONFLICT (consumer_id) DO UPDATE
      SET last_journal_seq = GREATEST(fleet_ci_consumer_cursors.last_journal_seq, EXCLUDED.last_journal_seq),
          updated_at = now()
      """,
      [consumer_id, journal_seq]
    )
  end

  defp replay_result(tx, delivery_id) do
    %{rows: [row]} =
      Postgrex.query!(
        tx,
        "SELECT #{@admission_cols} FROM fleet_ci_admissions WHERE delivery_id = $1",
        [delivery_id]
      )

    existing = row_to_admission(row)

    case existing.decision do
      "rejected" -> {:error, {:rejected, FleetCi.rejection_atom(existing.reason)}}
      "admitted" -> {:ok, :duplicate, existing}
    end
  end

  defp row_to_admission([deliv, seq, trig, repo, sha, dec, reason, rev, gens_json]) do
    %{
      delivery_id: deliv,
      journal_seq: seq,
      trigger: trig,
      repo_id: repo,
      commit_sha: sha,
      decision: dec,
      reason: reason,
      policy_revision: rev,
      admitted_generations: JSON.decode!(gens_json)
    }
  end
end
