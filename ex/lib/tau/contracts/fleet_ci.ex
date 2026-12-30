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

  @spec external_id(String.t(), String.t(), String.t(), pos_integer()) :: String.t()
  def external_id(repo_id, commit_sha, check_name, generation)
      when is_binary(repo_id) and is_binary(commit_sha) and is_binary(check_name) and
             is_integer(generation) and generation >= 1,
      do: "#{repo_id}:#{commit_sha}:#{check_name}:gen:#{generation}"

  @spec valid_commit_sha?(term()) :: boolean()
  def valid_commit_sha?(sha) when is_binary(sha), do: Regex.match?(@commit_sha_re, sha)
  def valid_commit_sha?(_), do: false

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
         check_names: Enum.sort(check_names)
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

  defp validate_private_repo(%{
         visibility: vis,
         trust_boundary: tb,
         policy_revision: rev,
         default_branch: branch,
         check_names: checks
       }) do
    cond do
      not Journal.valid_visibility?(vis) or vis == "public" ->
        {:reject, :public_repo_forbidden}

      not (Enum.all?([tb, rev, branch], &non_empty?/1) and valid_checks?(checks)) ->
        {:reject, :invalid_repo_policy}

      true ->
        :ok
    end
  end

  defp validate_private_repo(_), do: {:reject, :invalid_repo_policy}

  defp validate_installation(%{installation_id: exp}, %{installation_id: act})
       when not is_nil(exp) and exp == act,
       do: :ok

  defp validate_installation(_, _), do: {:reject, :unauthorized_installation}

  defp validate_trigger(%{default_branch: branch, check_names: checks}, %{
         trigger: :push,
         ref: ref
       }),
       do:
         if(ref == "refs/heads/" <> branch,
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
      is_nil(exp) or Map.get(event, :ci_app_id) != exp ->
        {:reject, :unauthorized_ci_app}

      not valid_checks?(req) or not Enum.all?(req, &(&1 in cfg)) ->
        {:reject, :unconfigured_check_name}

      true ->
        {:ok, Enum.uniq(req)}
    end
  end

  defp validate_trigger(_, %{trigger: :rerequest}), do: {:reject, :unauthorized_ci_app}

  defp valid_checks?(names),
    do: is_list(names) and names != [] and Enum.all?(names, &non_empty?/1)

  defp non_empty?(v), do: is_binary(v) and String.trim(v) != ""
end
