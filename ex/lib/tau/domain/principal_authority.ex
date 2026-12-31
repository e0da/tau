defmodule Tau.Domain.PrincipalAuthority do
  @moduledoc """
  Pure three-principal GitHub authority, trust-boundary isolation, and auto-merge
  pointer policy engine mirroring Model 0023 (`models/principal_authority/`) and
  `schemas/system_model.cue`.
  """

  @max_ttl_seconds 3600
  @forbidden_app_capabilities [:approve_pr, :bypass_protect_main]

  @type capability ::
          :open_pr
          | :push_branch
          | :approve_pr
          | :post_pr_review
          | :post_review_check
          | :arm_auto_merge
          | :cut_release_tag
          | :bypass_protect_main
          | :read_repo

  @type principal_kind :: :human_sovereign | :github_app

  @type principal_spec :: %{
          required(:kind) => principal_kind(),
          required(:trust_boundary) => String.t(),
          required(:capabilities) => [capability()]
        }

  @type repo_spec :: %{
          required(:trust_boundary) => String.t(),
          optional(:visibility) => String.t(),
          optional(:fleet_ci) => Tau.Contracts.FleetCi.publication_config()
        }

  @type policy :: %{
          required(:principals) => %{optional(String.t()) => principal_spec()},
          required(:repos) => %{optional(String.t()) => repo_spec()}
        }

  @spec authorize_write(policy(), %{
          required(:principal) => String.t(),
          required(:repo) => String.t(),
          required(:capability) => capability()
        }) :: :ok | {:error, atom()}
  def authorize_write(
        %{principals: principals, repos: repos},
        %{principal: principal_id, repo: repo_id, capability: capability}
      ) do
    with {:ok, principal} <- fetch_principal(principals, principal_id),
         {:ok, repo} <- fetch_repo(repos, repo_id),
         :ok <- check_human_sovereignty(principal, capability),
         :ok <- check_trust_boundary(principal, repo) do
      check_capability(principal, capability)
    end
  end

  def authorize_write(_, _), do: {:error, :invalid_request}

  @spec check_auto_merge_pointer(%{
          required(:base_ref) => String.t(),
          required(:armed_prs) => [pos_integer()],
          required(:pr_number) => pos_integer()
        }) :: :ok | {:error, :non_main_base | :multiple_armed_pointers}
  def check_auto_merge_pointer(%{base_ref: base_ref, armed_prs: armed_prs, pr_number: pr_number})
      when is_binary(base_ref) and is_list(armed_prs) and is_integer(pr_number) and pr_number > 0 do
    cond do
      base_ref != "main" ->
        {:error, :non_main_base}

      Enum.any?(armed_prs, &(&1 != pr_number)) ->
        {:error, :multiple_armed_pointers}

      true ->
        :ok
    end
  end

  def check_auto_merge_pointer(_), do: {:error, :non_main_base}

  @spec validate_ttl(integer()) :: {:ok, pos_integer()} | {:error, :invalid_ttl}
  def validate_ttl(ttl_seconds)
      when is_integer(ttl_seconds) and ttl_seconds > 0 and ttl_seconds <= @max_ttl_seconds do
    {:ok, ttl_seconds}
  end

  def validate_ttl(_), do: {:error, :invalid_ttl}

  defp fetch_principal(principals, principal_id) when is_map(principals) do
    case Map.fetch(principals, principal_id) do
      {:ok, spec} -> {:ok, spec}
      :error -> {:error, :unknown_principal}
    end
  end

  defp fetch_principal(_, _), do: {:error, :invalid_request}

  defp fetch_repo(repos, repo_id) when is_map(repos) do
    case Map.fetch(repos, repo_id) do
      {:ok, spec} -> {:ok, spec}
      :error -> {:error, :unknown_repo}
    end
  end

  defp fetch_repo(_, _), do: {:error, :invalid_request}

  defp check_human_sovereignty(%{kind: :human_sovereign}, capability)
       when capability in @forbidden_app_capabilities do
    :ok
  end

  defp check_human_sovereignty(_, capability)
       when capability in @forbidden_app_capabilities do
    {:error, :human_sovereignty_violation}
  end

  defp check_human_sovereignty(_, _), do: :ok

  defp check_trust_boundary(%{trust_boundary: p_tb}, %{trust_boundary: r_tb})
       when is_binary(p_tb) and p_tb != "" and p_tb == r_tb do
    :ok
  end

  defp check_trust_boundary(_, _), do: {:error, :cross_boundary_write_denied}

  defp check_capability(%{capabilities: caps}, capability) when is_list(caps) do
    if capability in caps, do: :ok, else: {:error, :capability_denied}
  end

  defp check_capability(_, _), do: {:error, :capability_denied}
end
