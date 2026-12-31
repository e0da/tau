defmodule Tau.Adapters.Journal.AuthorityPolicy do
  @moduledoc """
  Host-filesystem adapter for loading a `Tau.Domain.PrincipalAuthority` policy
  from a JSON file (`#665`, `#758`, `#760`, `#766`).

  Enforces symlink rejection, regular-file checks, non-group/world-writable
  permissions, and strict allowlist decoding without dynamic atom creation.
  """

  alias Tau.Contracts.{FleetCi, Journal}
  alias Tau.Domain.{GithubEvent, PrincipalAuthority}

  @allowed_kinds %{
    "human_sovereign" => :human_sovereign,
    "github_app" => :github_app
  }

  @allowed_capabilities %{
    "open_pr" => :open_pr,
    "push_branch" => :push_branch,
    "approve_pr" => :approve_pr,
    "post_pr_review" => :post_pr_review,
    "post_review_check" => :post_review_check,
    "arm_auto_merge" => :arm_auto_merge,
    "cut_release_tag" => :cut_release_tag,
    "bypass_protect_main" => :bypass_protect_main,
    "read_repo" => :read_repo
  }

  @doc """
  Loads and validates an authority policy JSON file from `path`.

  Returns `{:ok, policy}` on success or `{:error, reason}` on any I/O,
  permission, symlink, JSON, or schema validation failure.
  """
  @spec load(String.t()) :: {:ok, PrincipalAuthority.policy()} | {:error, atom()}
  def load(path) when is_binary(path) do
    with {:ok, expanded} <- normalize_path(path),
         :ok <- check_regular_file(expanded),
         {:ok, raw} <- read_file(expanded),
         {:ok, decoded} <- decode_json(raw) do
      parse_policy(decoded)
    end
  end

  def load(_), do: {:error, :invalid_policy_path}

  defp normalize_path(path) do
    clean = String.trim(path)

    if clean == "" or String.contains?(clean, <<0>>) do
      {:error, :invalid_policy_path}
    else
      {:ok, Path.expand(clean)}
    end
  end

  defp check_regular_file(path) do
    case File.lstat(path) do
      {:ok, %File.Stat{type: :regular, mode: mode}} ->
        if Bitwise.band(mode, 0o022) == 0,
          do: :ok,
          else: {:error, :insecure_policy_permissions}

      {:ok, %File.Stat{type: :symlink}} ->
        {:error, :symlink_not_allowed}

      {:ok, _} ->
        {:error, :invalid_policy_file}

      {:error, _} ->
        {:error, :policy_unavailable}
    end
  end

  defp read_file(path) do
    case File.read(path) do
      {:ok, raw} -> {:ok, raw}
      {:error, _} -> {:error, :policy_unavailable}
    end
  end

  defp decode_json(raw) do
    case JSON.decode(raw) do
      {:ok, decoded} when is_map(decoded) -> {:ok, decoded}
      _ -> {:error, :invalid_policy_json}
    end
  end

  defp parse_policy(%{"principals" => raw_principals, "repos" => raw_repos})
       when is_map(raw_principals) and is_map(raw_repos) do
    with {:ok, principals} <- parse_principals(raw_principals),
         {:ok, repos} <- parse_repos(raw_repos) do
      {:ok, %{principals: principals, repos: repos}}
    end
  end

  defp parse_policy(_), do: {:error, :invalid_policy_schema}

  defp parse_principals(raw_principals) do
    Enum.reduce_while(raw_principals, {:ok, %{}}, fn {id, spec}, {:ok, acc} ->
      case parse_principal_entry(id, spec) do
        {:ok, parsed} -> {:cont, {:ok, Map.put(acc, id, parsed)}}
        {:error, reason} -> {:halt, {:error, reason}}
      end
    end)
  end

  defp parse_principal_entry(
         id,
         %{
           "kind" => raw_kind,
           "trust_boundary" => trust_boundary,
           "capabilities" => raw_capabilities
         }
       )
       when is_binary(id) and is_binary(trust_boundary) and is_list(raw_capabilities) do
    with :ok <- require_non_empty(id, :invalid_principal),
         :ok <- require_non_empty(trust_boundary, :invalid_principal),
         {:ok, kind} <- parse_kind(raw_kind),
         {:ok, capabilities} <- parse_capabilities(raw_capabilities) do
      {:ok, %{kind: kind, trust_boundary: trust_boundary, capabilities: capabilities}}
    end
  end

  defp parse_principal_entry(_, _), do: {:error, :invalid_principal}

  defp parse_kind(raw_kind) when is_binary(raw_kind) do
    case Map.fetch(@allowed_kinds, raw_kind) do
      {:ok, kind} -> {:ok, kind}
      :error -> {:error, :unknown_principal_kind}
    end
  end

  defp parse_kind(_), do: {:error, :unknown_principal_kind}

  defp parse_capabilities(raw_capabilities) do
    Enum.reduce_while(raw_capabilities, {:ok, []}, fn raw_cap, {:ok, acc} ->
      case parse_capability(raw_cap) do
        {:ok, cap} -> {:cont, {:ok, [cap | acc]}}
        {:error, reason} -> {:halt, {:error, reason}}
      end
    end)
    |> case do
      {:ok, caps} -> {:ok, Enum.reverse(caps)}
      {:error, reason} -> {:error, reason}
    end
  end

  defp parse_capability(raw_cap) when is_binary(raw_cap) do
    case Map.fetch(@allowed_capabilities, raw_cap) do
      {:ok, cap} -> {:ok, cap}
      :error -> {:error, :unknown_capability}
    end
  end

  defp parse_capability(_), do: {:error, :unknown_capability}

  defp parse_repos(raw_repos) do
    Enum.reduce_while(raw_repos, {:ok, %{}}, fn {slug, spec}, {:ok, acc} ->
      case parse_repo_entry(slug, spec) do
        {:ok, parsed} -> {:cont, {:ok, Map.put(acc, slug, parsed)}}
        {:error, reason} -> {:halt, {:error, reason}}
      end
    end)
  end

  defp parse_repo_entry(slug, %{"trust_boundary" => trust_boundary} = spec)
       when is_binary(slug) and is_binary(trust_boundary) do
    with :ok <- require_non_empty(slug, :invalid_repo),
         :ok <- require_non_empty(trust_boundary, :invalid_repo),
         {:ok, repo} <- maybe_put_visibility(%{trust_boundary: trust_boundary}, spec) do
      maybe_put_fleet_ci(repo, slug, spec)
    end
  end

  defp parse_repo_entry(_, _), do: {:error, :invalid_repo}

  defp maybe_put_visibility(repo_map, %{"visibility" => vis}) do
    if is_binary(vis) and String.trim(vis) != "" do
      {:ok, Map.put(repo_map, :visibility, vis)}
    else
      {:error, :invalid_repo_visibility}
    end
  end

  defp maybe_put_visibility(repo_map, _spec), do: {:ok, repo_map}

  defp maybe_put_fleet_ci(repo, slug, %{"fleet_ci" => raw_config}) do
    with {:ok, ^slug} <- GithubEvent.normalize_repo(slug),
         visibility when visibility != "public" <- Map.get(repo, :visibility),
         true <- Journal.valid_visibility?(visibility),
         {:ok, config} <- FleetCi.parse_publication_config(raw_config) do
      {:ok, Map.put(repo, :fleet_ci, config)}
    else
      _ -> {:error, :invalid_fleet_ci_policy}
    end
  end

  defp maybe_put_fleet_ci(repo, _slug, _spec), do: {:ok, repo}

  defp require_non_empty(value, err) when is_binary(value) do
    if String.trim(value) != "", do: :ok, else: {:error, err}
  end
end
