defmodule Tau.Adapters.FleetCi.Postgres do
  @moduledoc """
  PostgreSQL adapter for Fleet CI Reactor admission, cursor durability,
  worker registry, priority failover, and lease fencing (`#788`).
  """

  alias Tau.Contracts.FleetCi

  @admission_cols """
  delivery_id, journal_seq, trigger, repo_id, commit_sha,
  decision, reason, policy_revision, admitted_generations::text
  """

  @gen_fields ~w(generation trust_boundary policy_revision external_id admitted_by_delivery_id trigger verdict required_capabilities lease_owner lease_epoch lease_expires_at queued_at infra_retry_count max_infra_retries)a
  @gen_cols Enum.map_join(@gen_fields, ", ", &Atom.to_string/1)
  @worker_fields ~w(worker_id trust_boundary capabilities priority_tier availability last_heartbeat_at registered_at)a
  @worker_cols Enum.map_join(@worker_fields, ", ", &Atom.to_string/1)
  @lease_fields ~w(repo_id commit_sha check_name generation trust_boundary policy_revision external_id required_capabilities lease_owner lease_epoch lease_expires_at queued_at)a
  @lease_cols Enum.map_join(@lease_fields, ", ", &Atom.to_string/1)
  @intent_fields ~w(external_id repo_id commit_sha check_name generation verdict summary duration_ms policy_revision worker_id lease_epoch status github_check_run_id attempt_count created_at updated_at)a
  @intent_cols Enum.map_join(@intent_fields, ", ", &Atom.to_string/1)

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
    CREATE TABLE IF NOT EXISTS fleet_ci_workers (
      worker_id TEXT PRIMARY KEY CHECK (btrim(worker_id) <> ''), trust_boundary TEXT NOT NULL CHECK (btrim(trust_boundary) <> ''),
      capabilities TEXT[] NOT NULL CHECK (cardinality(capabilities) > 0), priority_tier INTEGER NOT NULL CHECK (priority_tier >= 1),
      availability TEXT NOT NULL DEFAULT 'active' CHECK (availability IN ('active', 'draining', 'paused')),
      last_heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT now(), registered_at TIMESTAMPTZ NOT NULL DEFAULT now()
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
      required_capabilities TEXT[] NOT NULL DEFAULT '{}'::text[],
      lease_owner TEXT REFERENCES fleet_ci_workers(worker_id),
      lease_epoch BIGINT NOT NULL DEFAULT 0 CHECK (lease_epoch >= 0),
      lease_expires_at TIMESTAMPTZ,
      queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      infra_retry_count INTEGER NOT NULL DEFAULT 0 CHECK (infra_retry_count >= 0),
      max_infra_retries INTEGER NOT NULL DEFAULT 3 CHECK (max_infra_retries >= 0),
      PRIMARY KEY (repo_id, commit_sha, check_name, generation)
    )
    """,
    "ALTER TABLE fleet_ci_generations ADD COLUMN IF NOT EXISTS required_capabilities TEXT[] NOT NULL DEFAULT '{}'::text[], ADD COLUMN IF NOT EXISTS lease_owner TEXT REFERENCES fleet_ci_workers(worker_id), ADD COLUMN IF NOT EXISTS lease_epoch BIGINT NOT NULL DEFAULT 0 CHECK (lease_epoch >= 0), ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ, ADD COLUMN IF NOT EXISTS infra_retry_count INTEGER NOT NULL DEFAULT 0 CHECK (infra_retry_count >= 0), ADD COLUMN IF NOT EXISTS max_infra_retries INTEGER NOT NULL DEFAULT 3 CHECK (max_infra_retries >= 0)",
    """
    CREATE TABLE IF NOT EXISTS fleet_ci_publish_intents (
      external_id TEXT PRIMARY KEY REFERENCES fleet_ci_generations(external_id),
      repo_id TEXT NOT NULL CHECK (btrim(repo_id) <> ''), commit_sha TEXT NOT NULL CHECK (commit_sha ~ '^[0-9a-f]{40}$'),
      check_name TEXT NOT NULL CHECK (btrim(check_name) <> ''), generation INTEGER NOT NULL CHECK (generation >= 1),
      verdict TEXT NOT NULL CHECK (verdict IN ('success', 'failure', 'infra_error')),
      summary TEXT NOT NULL DEFAULT '' CHECK (char_length(summary) <= 8192), duration_ms BIGINT NOT NULL CHECK (duration_ms >= 0),
      policy_revision TEXT NOT NULL CHECK (btrim(policy_revision) <> ''), worker_id TEXT NOT NULL REFERENCES fleet_ci_workers(worker_id),
      lease_epoch BIGINT NOT NULL CHECK (lease_epoch >= 1),
      status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'uncertain', 'published', 'superseded')),
      github_check_run_id BIGINT CHECK (github_check_run_id IS NULL OR github_check_run_id >= 1),
      attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS fleet_ci_generations_key_gen_idx ON fleet_ci_generations (repo_id, commit_sha, check_name, generation DESC)",
    "CREATE INDEX IF NOT EXISTS fleet_ci_generations_claim_idx ON fleet_ci_generations (verdict, trust_boundary, queued_at)",
    "CREATE INDEX IF NOT EXISTS fleet_ci_publish_intents_pending_idx ON fleet_ci_publish_intents (status, generation ASC)",
    "CREATE INDEX IF NOT EXISTS fleet_ci_publish_intents_key_idx ON fleet_ci_publish_intents (repo_id, commit_sha, check_name, generation)"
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
      {:error, reason} -> {:error, reason}
      {:reject, reason} -> tx(conn, &persist_rejection(&1, event, reason))
      {:ok, plan} -> tx(conn, &persist_admission(&1, plan))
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
    sql =
      "SELECT #{@gen_cols} FROM fleet_ci_generations WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3 ORDER BY generation ASC"

    Enum.map(q!(conn, sql, [repo_id, commit_sha, check_name]), &zip_row(@gen_fields, &1))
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

  @sql_heartbeat "UPDATE fleet_ci_workers SET last_heartbeat_at = $2 WHERE worker_id = $1 RETURNING #{@worker_cols}"
  @sql_resume "UPDATE fleet_ci_workers SET availability = 'active', last_heartbeat_at = $2 WHERE worker_id = $1 RETURNING #{@worker_cols}"
  @current_gen_sql "NOT EXISTS (SELECT 1 FROM fleet_ci_generations newer WHERE newer.repo_id = g.repo_id AND newer.commit_sha = g.commit_sha AND newer.check_name = g.check_name AND newer.generation > g.generation)"

  @spec register_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def register_worker(conn, params) do
    with {:ok, w} <- FleetCi.validate_worker_registration(params),
         do: tx(conn, &do_register_worker(&1, w))
  end

  @spec heartbeat_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def heartbeat_worker(conn, params), do: update_worker(conn, params, @sql_heartbeat, nil)

  @spec pause_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def pause_worker(conn, params) do
    with {:ok, a} <- FleetCi.validate_worker_action(params),
         do: tx(conn, &do_pause_worker(&1, a))
  end

  @spec resume_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def resume_worker(conn, params), do: update_worker(conn, params, @sql_resume, "worker_resumed")

  @spec worker(Postgrex.conn(), String.t()) :: {:ok, map()} | :error
  def worker(conn, worker_id) when is_binary(worker_id) do
    case q!(conn, "SELECT #{@worker_cols} FROM fleet_ci_workers WHERE worker_id = $1", [worker_id]) do
      [row] -> {:ok, zip_row(@worker_fields, row)}
      [] -> :error
    end
  end

  @spec claim_lease(Postgrex.conn(), map()) ::
          {:ok, :claimed, map()} | {:ok, :none_available, DateTime.t() | nil} | {:error, atom()}
  def claim_lease(conn, params) do
    with {:ok, p} <- FleetCi.validate_claim_params(params), do: tx(conn, &do_claim_lease(&1, p))
  end

  @spec renew_lease(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def renew_lease(conn, params) do
    with {:ok, p} <- FleetCi.validate_renew_params(params), do: tx(conn, &do_renew_lease(&1, p))
  end

  @spec expire_leases(Postgrex.conn(), map()) :: {:ok, map()} | {:error, :invalid_params}
  def expire_leases(conn, params \\ %{}) do
    with {:ok, now_param} <- FleetCi.validate_now_param(params),
         do: tx(conn, &do_expire_leases(&1, now_param))
  end

  @spec submit_verdict(Postgrex.conn(), map()) ::
          {:ok, :committed | :requeued | :terminal_infra_error, map()} | {:error, atom()}
  def submit_verdict(conn, params) do
    with {:ok, p} <- FleetCi.validate_verdict_params(params),
         do: tx(conn, &do_submit_verdict(&1, p))
  end

  @spec list_pending_publish_intents(Postgrex.conn(), map()) ::
          {:ok, [map()]} | {:error, :invalid_params | :invalid_publish_cursor}
  def list_pending_publish_intents(conn, params \\ %{}) do
    with {:ok, p} <- FleetCi.validate_list_intents_params(params),
         {:ok, generation, created_at} <- publish_page_anchor(conn, p.repo_id, p[:after]) do
      sql = """
      SELECT #{@intent_cols} FROM fleet_ci_publish_intents
      WHERE status IN ('pending', 'uncertain') AND ($1::text IS NULL OR repo_id = $1)
        AND ($3::text IS NULL OR (generation, created_at, external_id) > ($4, $5, $3))
      ORDER BY generation, created_at, external_id LIMIT $2
      """

      rows = q!(conn, sql, [p.repo_id, p.limit, p[:after], generation, created_at])
      {:ok, Enum.map(rows, &zip_row(@intent_fields, &1))}
    end
  end

  defp publish_page_anchor(_conn, _repo_id, nil), do: {:ok, nil, nil}

  defp publish_page_anchor(conn, repo_id, id) do
    sql = """
    SELECT generation, created_at FROM fleet_ci_publish_intents
    WHERE external_id = $1 AND ($2::text IS NULL OR repo_id = $2)
    """

    case q!(conn, sql, [id, repo_id]) do
      [[generation, created_at]] -> {:ok, generation, created_at}
      [] -> {:error, :invalid_publish_cursor}
    end
  end

  @doc "Reserve one create attempt durably before making a GitHub request."
  @spec claim_publish_intent(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def claim_publish_intent(conn, params) do
    with {:ok, p} <- FleetCi.validate_publish_claim_params(params) do
      sql =
        "UPDATE fleet_ci_publish_intents SET status = 'uncertain', attempt_count = attempt_count + 1, updated_at = $2 WHERE external_id = $1 RETURNING #{@intent_cols}"

      tx(
        conn,
        &transition_publish_intent(
          &1,
          p,
          ["pending"],
          sql,
          fn now -> [p.external_id, now] end,
          "uncertain"
        )
      )
    end
  end

  @spec fetch_publish_intent(Postgrex.conn(), String.t()) :: {:ok, map()} | {:error, atom()}
  def fetch_publish_intent(conn, id) do
    with {:ok, %{external_id: id}} <- FleetCi.validate_publish_claim_params(%{external_id: id}) do
      case q!(
             conn,
             "SELECT #{@intent_cols} FROM fleet_ci_publish_intents WHERE external_id = $1",
             [id]
           ) do
        [row] -> {:ok, zip_row(@intent_fields, row)}
        [] -> {:error, :unknown_publish_intent}
      end
    end
  end

  @spec mark_publish_succeeded(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def mark_publish_succeeded(conn, params) do
    with {:ok, p} <- FleetCi.validate_publish_succeeded_params(params) do
      sql =
        "UPDATE fleet_ci_publish_intents SET status = 'published', github_check_run_id = $2, attempt_count = attempt_count + 1, updated_at = $3 WHERE external_id = $1 RETURNING #{@intent_cols}"

      tx(
        conn,
        &transition_publish_intent(
          &1,
          p,
          ["uncertain"],
          sql,
          fn now -> [p.external_id, p.github_check_run_id, now] end,
          "published"
        )
      )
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
      lock_job!(tx, plan.repo_id, plan.commit_sha, check)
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

        notify_event!(tx, %{
          event: "admission",
          repo_id: plan.repo_id,
          commit_sha: plan.commit_sha,
          trigger: trigger_str
        })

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
         policy_revision, external_id, admitted_by_delivery_id, trigger, required_capabilities)
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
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
        trigger_str,
        plan.required_capabilities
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

  defp do_register_worker(tx, w) do
    now = resolve_now!(tx, w.now)

    row =
      q!(tx, "SELECT trust_boundary FROM fleet_ci_workers WHERE worker_id = $1 FOR UPDATE", [
        w.worker_id
      ])

    if match?([[tb]] when tb !== w.trust_boundary, row) and
         worker_has_live_lease?(tx, w.worker_id, now),
       do: {:error, :worker_has_active_lease},
       else: upsert_worker!(tx, w, now)
  end

  defp upsert_worker!(tx, w, now) do
    sql =
      "INSERT INTO fleet_ci_workers (worker_id, trust_boundary, capabilities, priority_tier, availability, last_heartbeat_at, registered_at) VALUES ($1, $2, $3, $4, 'active', $5, $5) ON CONFLICT (worker_id) DO UPDATE SET trust_boundary = EXCLUDED.trust_boundary, capabilities = EXCLUDED.capabilities, priority_tier = EXCLUDED.priority_tier, last_heartbeat_at = EXCLUDED.last_heartbeat_at RETURNING #{@worker_cols}"

    [row] = q!(tx, sql, [w.worker_id, w.trust_boundary, w.capabilities, w.priority_tier, now])
    {:ok, zip_row(@worker_fields, row)}
  end

  defp do_pause_worker(tx, a) do
    now = resolve_now!(tx, a.now)

    case q!(tx, "SELECT worker_id FROM fleet_ci_workers WHERE worker_id = $1 FOR UPDATE", [
           a.worker_id
         ]) do
      [] ->
        {:error, :unknown_worker}

      [[_]] ->
        next = if worker_has_live_lease?(tx, a.worker_id, now), do: "draining", else: "paused"

        [row] =
          q!(
            tx,
            "UPDATE fleet_ci_workers SET availability = $2 WHERE worker_id = $1 RETURNING #{@worker_cols}",
            [a.worker_id, next]
          )

        notify_event!(tx, %{event: "worker_paused", worker_id: a.worker_id, availability: next})
        {:ok, zip_row(@worker_fields, row)}
    end
  end

  defp worker_has_live_lease?(tx, wid, now),
    do:
      q!(
        tx,
        "SELECT 1 FROM fleet_ci_generations WHERE lease_owner = $1 AND verdict = 'none' AND lease_expires_at > $2 LIMIT 1",
        [wid, now]
      ) != []

  defp update_worker(conn, params, sql, event_name) do
    with {:ok, a} <- FleetCi.validate_worker_action(params),
         do: tx(conn, &do_update_worker(&1, a, sql, event_name))
  end

  defp do_update_worker(tx, a, sql, event_name) do
    case q!(tx, sql, [a.worker_id, resolve_now!(tx, a.now)]) do
      [row] ->
        worker = zip_row(@worker_fields, row)

        if event_name,
          do:
            notify_event!(tx, %{
              event: event_name,
              worker_id: worker.worker_id,
              availability: worker.availability
            })

        {:ok, worker}

      [] ->
        {:error, :unknown_worker}
    end
  end

  defp do_claim_lease(tx, p) do
    with {:ok, worker} <- lock_worker_for_claim(tx, p.worker_id),
         now = resolve_now!(tx, p.now),
         {:ok, worker} <- check_worker_active_fresh(worker, now, p.heartbeat_ttl_seconds) do
      claim_or_wait(tx, worker, now, p)
    end
  end

  defp claim_or_wait(tx, worker, now, p) do
    case find_claimable_generation(tx, worker, now, p) do
      [repo, sha, check, gen, prev_owner] ->
        sql =
          "UPDATE fleet_ci_generations SET lease_owner = $5, lease_epoch = lease_epoch + 1, lease_expires_at = $6 WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3 AND generation = $4 RETURNING #{@lease_cols}"

        granted_at = resolve_now!(tx, p.now)
        exp = DateTime.add(granted_at, p.lease_ttl_seconds, :second)
        [row] = q!(tx, sql, [repo, sha, check, gen, worker.worker_id, exp])
        if not is_nil(prev_owner), do: finish_draining_workers!(tx, granted_at)
        {:ok, :claimed, zip_row(@lease_fields, row)}

      nil ->
        {:ok, :none_available, compute_next_eligibility(tx, worker, now, p)}
    end
  end

  defp lock_worker_for_claim(tx, worker_id) do
    case q!(
           tx,
           "SELECT #{@worker_cols} FROM fleet_ci_workers WHERE worker_id = $1 FOR UPDATE",
           [worker_id]
         ) do
      [] -> {:error, :unknown_worker}
      [row] -> {:ok, zip_row(@worker_fields, row)}
    end
  end

  defp check_worker_active_fresh(%{availability: a}, _, _) when a !== "active",
    do: {:error, :worker_not_active}

  defp check_worker_active_fresh(w, now, hb_ttl),
    do:
      if(FleetCi.worker_fresh?(w.last_heartbeat_at, now, hb_ttl),
        do: {:ok, w},
        else: {:error, :worker_heartbeat_stale}
      )

  defp find_claimable_generation(tx, w, now, p) do
    sql = """
    SELECT g.repo_id, g.commit_sha, g.check_name, g.generation, g.lease_owner FROM fleet_ci_generations g
    WHERE g.verdict = 'none' AND #{@current_gen_sql} AND g.trust_boundary = $1 AND $2::text[] @> g.required_capabilities AND (g.lease_owner IS NULL OR g.lease_expires_at <= $3)
      AND (g.queued_at + ($4 * interval '1 second') <= $3 OR NOT EXISTS (
        SELECT 1 FROM fleet_ci_workers h WHERE h.priority_tier < $5 AND h.availability = 'active' AND h.trust_boundary = g.trust_boundary AND h.capabilities @> g.required_capabilities AND h.last_heartbeat_at + ($6 * interval '1 second') > $3
      )) ORDER BY g.queued_at ASC, g.generation ASC FOR UPDATE OF g SKIP LOCKED LIMIT 1
    """

    args = [
      w.trust_boundary,
      w.capabilities,
      now,
      p.grace_seconds,
      w.priority_tier,
      p.heartbeat_ttl_seconds
    ]

    List.first(q!(tx, sql, args))
  end

  defp compute_next_eligibility(tx, w, now, p) do
    g_sql =
      "SELECT g.queued_at, g.required_capabilities, g.lease_owner, g.lease_expires_at FROM fleet_ci_generations g WHERE g.verdict = 'none' AND #{@current_gen_sql} AND g.trust_boundary = $1 AND $2::text[] @> g.required_capabilities"

    h_sql =
      "SELECT last_heartbeat_at, capabilities FROM fleet_ci_workers WHERE priority_tier < $1 AND availability = 'active' AND trust_boundary = $2 AND last_heartbeat_at + ($3 * interval '1 second') > $4"

    gens =
      Enum.map(
        q!(tx, g_sql, [w.trust_boundary, w.capabilities]),
        &zip_row(~w(queued_at required_capabilities lease_owner lease_expires_at)a, &1)
      )

    higher =
      Enum.map(
        q!(tx, h_sql, [w.priority_tier, w.trust_boundary, p.heartbeat_ttl_seconds, now]),
        &zip_row(~w(last_heartbeat_at capabilities)a, &1)
      )

    FleetCi.next_eligibility_at(gens, higher, now, p)
  end

  defp do_renew_lease(tx, p) do
    sql =
      "SELECT verdict, lease_owner, lease_epoch, lease_expires_at, (SELECT MAX(generation) FROM fleet_ci_generations WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3) FROM fleet_ci_generations WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3 AND generation = $4 FOR UPDATE"

    case q!(tx, sql, [p.repo_id, p.commit_sha, p.check_name, p.generation]) do
      [] -> {:error, :unknown_generation}
      [row] -> apply_lease_renewal(tx, row, p, resolve_now!(tx, p.now))
    end
  end

  defp apply_lease_renewal(tx, row, p, now) do
    with :ok <- FleetCi.check_lease_renewal(row, p, now) do
      sql =
        "UPDATE fleet_ci_generations SET lease_expires_at = $5 WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3 AND generation = $4 RETURNING #{@lease_cols}"

      exp = DateTime.add(now, p.lease_ttl_seconds, :second)
      [updated] = q!(tx, sql, [p.repo_id, p.commit_sha, p.check_name, p.generation, exp])
      {:ok, zip_row(@lease_fields, updated)}
    end
  end

  defp do_expire_leases(tx, now_param) do
    now = resolve_now!(tx, now_param)

    sql =
      "UPDATE fleet_ci_generations SET lease_owner = NULL, lease_expires_at = NULL WHERE verdict = 'none' AND lease_owner IS NOT NULL AND lease_expires_at <= $1 RETURNING generation"

    expired_count = length(q!(tx, sql, [now]))
    paused = finish_draining_workers!(tx, now)

    if expired_count > 0 or paused != [] do
      notify_event!(tx, %{
        event: "leases_expired",
        expired_count: expired_count,
        paused_count: length(paused)
      })
    end

    {:ok, %{expired_count: expired_count, paused_workers: paused}}
  end

  defp do_submit_verdict(tx, p) do
    lock_job!(tx, p.repo_id, p.commit_sha, p.check_name)

    sql = """
    SELECT g.verdict, g.lease_owner, g.lease_epoch, g.lease_expires_at,
           (SELECT MAX(generation) FROM fleet_ci_generations WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3),
           g.external_id, g.policy_revision, g.infra_retry_count, g.max_infra_retries, g.queued_at
    FROM fleet_ci_generations g
    WHERE g.repo_id = $1 AND g.commit_sha = $2 AND g.check_name = $3 AND g.generation = $4
    FOR UPDATE
    """

    case q!(tx, sql, [p.repo_id, p.commit_sha, p.check_name, p.generation]) do
      [] -> {:error, :unknown_generation}
      [row] -> apply_verdict(tx, row, p, resolve_now!(tx, p.now))
    end
  end

  defp apply_verdict(
         tx,
         [v, o, ep, exp, max_g, ext_id, rev, retries, max_retries, queued_at],
         p,
         now
       ) do
    with :ok <- FleetCi.check_lease_renewal([v, o, ep, exp, max_g], p, now) do
      case p.outcome do
        "infra_failure" when retries + 1 < max_retries ->
          requeue_infra_failure!(tx, p, ext_id, retries + 1, max_retries, queued_at, now)

        "infra_failure" ->
          intent = commit_terminal_verdict!(tx, p, "infra_error", ext_id, rev, retries + 1, now)
          {:ok, :terminal_infra_error, intent}

        outcome ->
          intent = commit_terminal_verdict!(tx, p, outcome, ext_id, rev, retries, now)
          {:ok, :committed, intent}
      end
    end
  end

  defp requeue_infra_failure!(tx, p, ext_id, next_cnt, max_retries, queued_at, now) do
    q!(
      tx,
      "UPDATE fleet_ci_generations SET infra_retry_count = $5, lease_owner = NULL, lease_expires_at = NULL WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3 AND generation = $4",
      [p.repo_id, p.commit_sha, p.check_name, p.generation, next_cnt]
    )

    finish_draining_workers!(tx, now)

    notify_event!(tx, %{
      event: "infra_requeued",
      external_id: ext_id,
      repo_id: p.repo_id,
      generation: p.generation,
      infra_retry_count: next_cnt
    })

    {:ok, :requeued,
     %{
       external_id: ext_id,
       generation: p.generation,
       infra_retry_count: next_cnt,
       max_infra_retries: max_retries,
       queued_at: queued_at
     }}
  end

  defp commit_terminal_verdict!(tx, p, verdict, ext_id, policy_rev, retry_cnt, now) do
    q!(
      tx,
      "UPDATE fleet_ci_generations SET verdict = $5, infra_retry_count = $6, lease_owner = NULL, lease_expires_at = NULL WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3 AND generation = $4",
      [p.repo_id, p.commit_sha, p.check_name, p.generation, verdict, retry_cnt]
    )

    q!(
      tx,
      "UPDATE fleet_ci_publish_intents SET status = 'superseded', updated_at = $5 WHERE repo_id = $1 AND commit_sha = $2 AND check_name = $3 AND generation < $4 AND status = 'pending'",
      [p.repo_id, p.commit_sha, p.check_name, p.generation, now]
    )

    args = [
      ext_id,
      p.repo_id,
      p.commit_sha,
      p.check_name,
      p.generation,
      verdict,
      p.summary,
      p.duration_ms,
      policy_rev,
      p.worker_id,
      p.lease_epoch,
      now
    ]

    [row] =
      q!(
        tx,
        "INSERT INTO fleet_ci_publish_intents (external_id, repo_id, commit_sha, check_name, generation, verdict, summary, duration_ms, policy_revision, worker_id, lease_epoch, status, created_at, updated_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'pending', $12, $12) RETURNING #{@intent_cols}",
        args
      )

    finish_draining_workers!(tx, now)

    notify_event!(tx, %{
      event: "verdict_committed",
      external_id: ext_id,
      repo_id: p.repo_id,
      generation: p.generation,
      verdict: verdict
    })

    zip_row(@intent_fields, row)
  end

  defp transition_publish_intent(tx, p, allowed, update_sql, args_fn, next_status) do
    with :ok <- lock_publish_job(tx, p.external_id),
         :ok <- check_publish_transition(tx, p.external_id, allowed) do
      now = resolve_now!(tx, p.now)
      [row] = q!(tx, update_sql, args_fn.(now))

      notify_event!(tx, %{
        event: "publish_intent_updated",
        external_id: p.external_id,
        status: next_status
      })

      {:ok, zip_row(@intent_fields, row)}
    end
  end

  defp lock_publish_job(tx, external_id) do
    sql =
      "SELECT repo_id, commit_sha, check_name FROM fleet_ci_publish_intents WHERE external_id = $1"

    case q!(tx, sql, [external_id]) do
      [] ->
        {:error, :unknown_publish_intent}

      [[repo, sha, check]] ->
        lock_job!(tx, repo, sha, check)
        :ok
    end
  end

  defp check_publish_transition(tx, external_id, allowed) do
    sql = """
    SELECT intent.status, EXISTS (
      SELECT 1 FROM fleet_ci_publish_intents AS older
      WHERE (older.repo_id, older.commit_sha, older.check_name) =
            (intent.repo_id, intent.commit_sha, intent.check_name)
        AND older.generation < intent.generation
        AND older.status IN ('pending', 'uncertain')
    )
    FROM fleet_ci_publish_intents AS intent
    WHERE intent.external_id = $1
    """

    [[status, predecessor_unresolved?]] = q!(tx, sql, [external_id])

    cond do
      status not in allowed -> {:error, :invalid_publish_transition}
      predecessor_unresolved? -> {:error, :prior_publish_unresolved}
      true -> :ok
    end
  end

  defp lock_job!(tx, repo, sha, check),
    do:
      Postgrex.query!(tx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", [
        "#{repo}:#{sha}:#{check}"
      ])

  defp notify_event!(tx, payload),
    do:
      Postgrex.query!(tx, "SELECT pg_notify('tau_fleet_ci_events', $1)", [JSON.encode!(payload)])

  defp finish_draining_workers!(tx, now) do
    sql =
      "UPDATE fleet_ci_workers w SET availability = 'paused' WHERE w.availability = 'draining' AND NOT EXISTS (SELECT 1 FROM fleet_ci_generations g WHERE g.lease_owner = w.worker_id AND g.verdict = 'none' AND g.lease_expires_at > $1) RETURNING w.worker_id"

    Enum.map(q!(tx, sql, [now]), &hd/1)
  end

  defp q!(conn, sql, params \\ []), do: Postgrex.query!(conn, sql, params).rows
  defp zip_row(fields, row), do: fields |> Enum.zip(row) |> Map.new()

  defp tx(conn, fun) do
    {:ok, res} = Postgrex.transaction(conn, fun)
    res
  end

  defp resolve_now!(_tx, %DateTime{} = now), do: now
  defp resolve_now!(tx, nil), do: tx |> q!("SELECT clock_timestamp()") |> hd() |> hd()
end
