defmodule Tau.Contracts.FleetCi do
  @moduledoc """
  Pure Sans-IO contracts and fail-closed admission rules for the Fleet CI Reactor (`#788`).
  """

  alias Tau.Contracts.Journal

  @commit_sha_re ~r/\A[0-9a-f]{40}\z/
  @triggers [:push, :pull_request, :rerequest]
  @pr_actions ~w(opened synchronize reopened)
  @rejections ~w(
    repo_not_opted_in public_repo_forbidden invalid_repo_policy unauthorized_installation
    non_default_branch fork_head_rejected unsupported_action unauthorized_ci_app
    unconfigured_check_name unknown_check_suite
  )a
  @rejection_atoms Map.new(@rejections, &{Atom.to_string(&1), &1})

  @type trigger :: :push | :pull_request | :rerequest
  @type rejection_reason :: atom()

  @type publication_config :: %{
          ci_app_id: pos_integer(),
          policy_revision: String.t(),
          default_branch: String.t(),
          check_names: [String.t()]
        }

  @type check_lookup :: %{
          required(:repo_id) => String.t(),
          required(:commit_sha) => String.t(),
          required(:check_name) => String.t(),
          required(:external_id) => String.t(),
          required(:verdict) => String.t()
        }
  @type check_run :: %{
          required(:repo_id) => String.t(),
          required(:commit_sha) => String.t(),
          required(:check_name) => String.t(),
          required(:external_id) => String.t(),
          required(:verdict) => String.t(),
          required(:summary) => String.t()
        }
  @type check_projection :: %{
          create: (check_run() -> {:ok, pos_integer()} | {:error, term()}),
          find: (check_lookup() -> {:ok, pos_integer()} | :not_found | {:error, term()})
        }

  @spec external_id(String.t(), String.t(), String.t(), pos_integer()) :: String.t()
  def external_id(repo_id, commit_sha, check_name, generation)
      when is_binary(repo_id) and is_binary(commit_sha) and is_binary(check_name) and
             is_integer(generation) and generation >= 1,
      do: "#{repo_id}:#{commit_sha}:#{check_name}:gen:#{generation}"

  @spec valid_commit_sha?(term()) :: boolean()
  def valid_commit_sha?(sha) when is_binary(sha), do: Regex.match?(@commit_sha_re, sha)
  def valid_commit_sha?(_), do: false

  @spec parse_publication_config(term()) ::
          {:ok, publication_config()} | {:error, :invalid_fleet_ci_policy}
  def parse_publication_config(%{
        "ci_app_id" => app_id,
        "policy_revision" => revision,
        "default_branch" => branch,
        "check_names" => names
      }) do
    if pos_int?(app_id) and non_empty?(revision) and non_empty?(branch) and valid_checks?(names) do
      {:ok,
       %{ci_app_id: app_id, policy_revision: revision, default_branch: branch, check_names: names}}
    else
      {:error, :invalid_fleet_ci_policy}
    end
  end

  def parse_publication_config(_), do: {:error, :invalid_fleet_ci_policy}

  @spec projection_app(map(), map()) ::
          {:ok, pos_integer()} | {:error, :unauthorized_ci_projection}
  def projection_app(%{repos: repos}, %{
        repo_id: repo_id,
        policy_revision: revision,
        check_name: name
      })
      when is_map(repos) do
    with {:ok, %{policy_revision: ^revision, ci_app_id: app_id} = repo} <-
           fetch_repo(repos, repo_id),
         :ok <- validate_private_repo(repo),
         true <- pos_int?(app_id) and name in repo.check_names do
      {:ok, app_id}
    else
      _ -> {:error, :unauthorized_ci_projection}
    end
  end

  def projection_app(_policy, _intent), do: {:error, :unauthorized_ci_projection}

  @spec rejection_atom(String.t()) :: rejection_reason()
  def rejection_atom(reason) when is_binary(reason), do: Map.fetch!(@rejection_atoms, reason)

  @spec evaluate_admission(term(), term()) ::
          {:ok, map()}
          | {:reject, rejection_reason()}
          | {:error, :invalid_policy | :invalid_event}
  def evaluate_admission(%{repos: repos}, event) when is_map(repos) and is_map(event) do
    with :ok <- validate_envelope(event),
         {:ok, repo_policy} <- fetch_repo(repos, event.repo_id),
         :ok <- validate_private_repo(repo_policy),
         :ok <- validate_installation(repo_policy, event),
         {:ok, check_names} <- validate_trigger(repo_policy, event) do
      {:ok,
       %{
         consumer_id: event.consumer_id,
         journal_seq: event.journal_seq,
         delivery_id: event.delivery_id,
         trigger: event.trigger,
         repo_id: event.repo_id,
         commit_sha: event.commit_sha,
         trust_boundary: repo_policy.trust_boundary,
         policy_revision: repo_policy.policy_revision,
         check_names: check_names |> Enum.uniq() |> Enum.sort(),
         required_capabilities:
           repo_policy
           |> Map.get(:required_capabilities, [])
           |> Enum.uniq()
           |> Enum.sort()
       }}
    end
  end

  def evaluate_admission(policy, _event)
      when not is_map(policy) or not is_map_key(policy, :repos),
      do: {:error, :invalid_policy}

  def evaluate_admission(_policy, _event), do: {:error, :invalid_event}

  defp validate_envelope(%{
         consumer_id: c,
         journal_seq: seq,
         delivery_id: d,
         trigger: t,
         repo_id: r,
         commit_sha: sha
       })
       when is_integer(seq) and seq >= 0 and t in @triggers do
    if Enum.all?([c, d, r], &non_empty?/1) and valid_commit_sha?(sha),
      do: :ok,
      else: {:error, :invalid_event}
  end

  defp validate_envelope(_), do: {:error, :invalid_event}

  defp fetch_repo(repos, repo_id) do
    case Map.fetch(repos, repo_id) do
      {:ok, spec} when is_map(spec) -> {:ok, spec}
      _ -> {:reject, :repo_not_opted_in}
    end
  end

  defp validate_private_repo(
         %{
           visibility: vis,
           trust_boundary: tb,
           policy_revision: rev,
           default_branch: branch,
           check_names: checks
         } = repo
       ) do
    req_caps = Map.get(repo, :required_capabilities, [])

    cond do
      not Journal.valid_visibility?(vis) or vis === "public" ->
        {:reject, :public_repo_forbidden}

      not (Enum.all?([tb, rev, branch], &non_empty?/1) and valid_checks?(checks) and
               valid_optional_list?(req_caps)) ->
        {:reject, :invalid_repo_policy}

      true ->
        :ok
    end
  end

  defp validate_private_repo(_), do: {:reject, :invalid_repo_policy}

  defp validate_installation(%{installation_id: exp}, %{installation_id: act})
       when not is_nil(exp) and exp === act,
       do: :ok

  defp validate_installation(_, _), do: {:reject, :unauthorized_installation}

  defp validate_trigger(%{default_branch: branch, check_names: checks}, %{
         trigger: :push,
         ref: ref
       }),
       do:
         if(ref === "refs/heads/" <> branch,
           do: {:ok, checks},
           else: {:reject, :non_default_branch}
         )

  defp validate_trigger(_, %{trigger: :push}), do: {:reject, :non_default_branch}

  defp validate_trigger(%{check_names: checks}, %{trigger: :pull_request} = event) do
    cond do
      Map.get(event, :is_fork) !== false -> {:reject, :fork_head_rejected}
      Map.get(event, :action) not in @pr_actions -> {:reject, :unsupported_action}
      true -> {:ok, checks}
    end
  end

  defp validate_trigger(%{ci_app_id: exp, check_names: cfg}, %{trigger: :rerequest} = event) do
    req = Map.get(event, :check_names, cfg)

    cond do
      is_nil(exp) or Map.get(event, :ci_app_id) !== exp ->
        {:reject, :unauthorized_ci_app}

      not valid_checks?(req) or not Enum.all?(req, &(&1 in cfg)) ->
        {:reject, :unconfigured_check_name}

      true ->
        {:ok, Enum.uniq(req)}
    end
  end

  defp validate_trigger(_, %{trigger: :rerequest}), do: {:reject, :unauthorized_ci_app}

  @worker_keys ~w(worker_id trust_boundary capabilities priority_tier)a
  @claim_keys ~w(worker_id lease_ttl_seconds heartbeat_ttl_seconds grace_seconds)a
  @renew_keys ~w(worker_id repo_id commit_sha check_name generation lease_epoch lease_ttl_seconds)a
  @verdict_keys ~w(worker_id repo_id commit_sha check_name generation lease_epoch outcome duration_ms)a
  @outcomes ~w(success failure infra_failure)
  @max_summary_len 8192
  @max_check_run_id 9_223_372_036_854_775_807
  @max_publish_page_size 1_000

  @spec validate_worker_registration(term()) :: {:ok, map()} | {:error, :invalid_worker}
  def validate_worker_registration(p) when is_map(p) and not is_struct(p) do
    ok? =
      non_empty?(p[:worker_id]) and non_empty?(p[:trust_boundary]) and
        valid_checks?(p[:capabilities]) and pos_int?(p[:priority_tier]) and valid_now?(p[:now])

    if ok?,
      do:
        {:ok,
         p
         |> put_now(@worker_keys)
         |> Map.update!(:capabilities, &(&1 |> Enum.uniq() |> Enum.sort()))},
      else: {:error, :invalid_worker}
  end

  def validate_worker_registration(_), do: {:error, :invalid_worker}

  @spec validate_worker_action(term()) :: {:ok, map()} | {:error, :invalid_worker}
  def validate_worker_action(%{worker_id: wid} = p) when not is_struct(p) do
    if non_empty?(wid) and valid_now?(p[:now]),
      do: {:ok, %{worker_id: wid, now: p[:now]}},
      else: {:error, :invalid_worker}
  end

  def validate_worker_action(_), do: {:error, :invalid_worker}

  @spec validate_claim_params(term()) :: {:ok, map()} | {:error, :invalid_params}
  def validate_claim_params(p) when is_map(p) and not is_struct(p) do
    ok? =
      non_empty?(p[:worker_id]) and pos_int?(p[:lease_ttl_seconds]) and
        pos_int?(p[:heartbeat_ttl_seconds]) and non_neg_int?(p[:grace_seconds]) and
        valid_now?(p[:now])

    if ok?, do: {:ok, put_now(p, @claim_keys)}, else: {:error, :invalid_params}
  end

  def validate_claim_params(_), do: {:error, :invalid_params}

  @spec validate_renew_params(term()) :: {:ok, map()} | {:error, :invalid_params}
  def validate_renew_params(p) when is_map(p) and not is_struct(p) do
    ok? =
      Enum.all?([p[:worker_id], p[:repo_id], p[:check_name]], &non_empty?/1) and
        valid_commit_sha?(p[:commit_sha]) and valid_now?(p[:now]) and
        Enum.all?([p[:generation], p[:lease_epoch], p[:lease_ttl_seconds]], &pos_int?/1)

    if ok?, do: {:ok, put_now(p, @renew_keys)}, else: {:error, :invalid_params}
  end

  def validate_renew_params(_), do: {:error, :invalid_params}

  @spec validate_now_param(term()) :: {:ok, DateTime.t() | nil} | {:error, :invalid_params}
  def validate_now_param(p) when is_map(p) and not is_struct(p),
    do: if(valid_now?(p[:now]), do: {:ok, p[:now]}, else: {:error, :invalid_params})

  def validate_now_param(_), do: {:error, :invalid_params}

  @spec validate_verdict_params(term()) :: {:ok, map()} | {:error, :invalid_params}
  def validate_verdict_params(p) when is_map(p) and not is_struct(p) do
    summary = Map.get(p, :summary, "")

    ok? =
      Enum.all?([p[:worker_id], p[:repo_id], p[:check_name]], &non_empty?/1) and
        Enum.all?([p[:generation], p[:lease_epoch]], &pos_int?/1) and
        valid_commit_sha?(p[:commit_sha]) and p[:outcome] in @outcomes and
        non_neg_int?(p[:duration_ms]) and valid_summary?(summary) and valid_now?(p[:now])

    if ok?,
      do: {:ok, p |> put_now(@verdict_keys) |> Map.put(:summary, summary)},
      else: {:error, :invalid_params}
  end

  def validate_verdict_params(_), do: {:error, :invalid_params}

  @spec validate_list_intents_params(term()) :: {:ok, map()} | {:error, :invalid_params}
  def validate_list_intents_params(p) when is_map(p) and not is_struct(p) do
    limit = Map.get(p, :limit, 100)
    repo_id = Map.get(p, :repo_id)
    after_id = Map.get(p, :after)

    if is_integer(limit) and limit in 1..@max_publish_page_size and
         valid_publish_page_filter?(repo_id) and valid_publish_page_filter?(after_id),
       do: {:ok, %{limit: limit, repo_id: repo_id, after: after_id}},
       else: {:error, :invalid_params}
  end

  def validate_list_intents_params(_), do: {:error, :invalid_params}

  defp valid_publish_page_filter?(nil), do: true

  defp valid_publish_page_filter?(value),
    do:
      is_binary(value) and String.valid?(value) and non_empty?(value) and
        not String.contains?(value, <<0>>)

  @spec validate_publish_claim_params(term()) :: {:ok, map()} | {:error, :invalid_params}
  def validate_publish_claim_params(p) when is_map(p) and not is_struct(p) do
    if non_empty?(p[:external_id]) and valid_now?(p[:now]),
      do: {:ok, %{external_id: p[:external_id], now: p[:now]}},
      else: {:error, :invalid_params}
  end

  def validate_publish_claim_params(_), do: {:error, :invalid_params}

  @spec valid_check_run_id?(term()) :: boolean()
  def valid_check_run_id?(id), do: pos_int?(id) and id <= @max_check_run_id

  @spec validate_publish_succeeded_params(term()) :: {:ok, map()} | {:error, :invalid_params}
  def validate_publish_succeeded_params(p) when is_map(p) and not is_struct(p) do
    if non_empty?(p[:external_id]) and valid_check_run_id?(p[:github_check_run_id]) and
         valid_now?(p[:now]),
       do:
         {:ok,
          %{
            external_id: p[:external_id],
            github_check_run_id: p[:github_check_run_id],
            now: p[:now]
          }},
       else: {:error, :invalid_params}
  end

  def validate_publish_succeeded_params(_), do: {:error, :invalid_params}

  @spec worker_fresh?(DateTime.t(), DateTime.t(), pos_integer()) :: boolean()
  def worker_fresh?(%DateTime{} = hb, %DateTime{} = now, ttl) when is_integer(ttl) and ttl > 0,
    do: DateTime.compare(DateTime.add(hb, ttl, :second), now) === :gt

  @spec check_lease_renewal(list(), map(), DateTime.t()) :: :ok | {:error, atom()}
  def check_lease_renewal([v, _, _, _, _], _, _) when v !== "none",
    do: {:error, :generation_decided}

  def check_lease_renewal([_, _, _, _, m], %{generation: g}, _) when g !== m,
    do: {:error, :stale_generation}

  def check_lease_renewal([_, _, ep, _, _], %{lease_epoch: e}, _) when ep !== e,
    do: {:error, :stale_lease_epoch}

  def check_lease_renewal([_, o, _, exp, _], %{worker_id: wid}, now) do
    cond do
      is_nil(o) or is_nil(exp) or DateTime.compare(exp, now) !== :gt -> {:error, :lease_expired}
      o !== wid -> {:error, :not_lease_owner}
      true -> :ok
    end
  end

  @spec next_eligibility_at([map()], [map()], DateTime.t(), map()) :: DateTime.t() | nil
  def next_eligibility_at([], _higher, _now, _opts), do: nil

  def next_eligibility_at(gens, higher, %DateTime{} = now, opts),
    do: gens |> Enum.map(&gen_eligibility_at(&1, higher, now, opts)) |> Enum.min(DateTime)

  defp gen_eligibility_at(gen, higher, now, opts) do
    capable =
      Enum.filter(higher, &Enum.all?(gen.required_capabilities, fn c -> c in &1.capabilities end))

    tier_at = tier_unblock_at(capable, gen.queued_at, now, opts)

    lease_at =
      if gen.lease_owner && gen.lease_expires_at &&
           DateTime.compare(gen.lease_expires_at, now) === :gt,
         do: gen.lease_expires_at,
         else: now

    max_dt(lease_at, tier_at)
  end

  defp tier_unblock_at([], _queued_at, now, _opts), do: now

  defp tier_unblock_at(capable, queued_at, now, opts) do
    stale =
      capable
      |> Enum.map(&DateTime.add(&1.last_heartbeat_at, opts.heartbeat_ttl_seconds, :second))
      |> Enum.max(DateTime)

    max_dt(now, min_dt(DateTime.add(queued_at, opts.grace_seconds, :second), stale))
  end

  defp put_now(p, keys), do: Map.put(Map.take(p, keys), :now, Map.get(p, :now))
  defp pos_int?(v), do: is_integer(v) and v >= 1
  defp non_neg_int?(v), do: is_integer(v) and v >= 0
  defp min_dt(a, b), do: if(DateTime.compare(a, b) === :lt, do: a, else: b)
  defp max_dt(a, b), do: if(DateTime.compare(a, b) === :gt, do: a, else: b)
  defp valid_now?(nil), do: true
  defp valid_now?(%DateTime{}), do: true
  defp valid_now?(_), do: false
  defp valid_optional_list?(items), do: is_list(items) and Enum.all?(items, &non_empty?/1)

  defp valid_checks?(names),
    do: is_list(names) and names != [] and Enum.all?(names, &non_empty?/1)

  defp valid_summary?(s),
    do:
      is_binary(s) and byte_size(s) <= @max_summary_len and String.valid?(s) and
        not String.contains?(s, <<0>>)

  defp non_empty?(v), do: is_binary(v) and String.trim(v) != ""
end
