defmodule Tau.Adapters.GitHubApp.Vault do
  @moduledoc """
  Host-vault adapter for loading GitHub App manifests, signing RS256 GitHub App JWTs,
  and minting short-lived, single-repository installation tokens (`#665`, `#758`).

  Uses Erlang stdlib `:public_key` with zero extra Hex dependencies. Never logs
  private keys or minted installation tokens.
  """

  @behaviour Tau.Contracts.GitHubAppBroker

  alias Tau.Adapters.GitHubApp.HTTP

  @jwt_backdate_seconds 60
  @jwt_ttl_seconds 540
  @github_api_base "https://api.github.com"
  @manifest_filename "apps.json"
  @default_permissions %{"checks" => "read", "contents" => "write", "pull_requests" => "write"}
  @review_default_permissions %{"checks" => "write", "pull_requests" => "write"}
  @ci_principal "principal.ci_app"
  @ci_permissions %{"checks" => "write"}

  @type vault_entry :: %{
          app_id: String.t(),
          installation_id: String.t(),
          pem: String.t(),
          repos: [String.t()],
          permissions: %{String.t() => String.t()}
        }

  @type broker_fn ::
          (String.t(), String.t() ->
             {:ok, Tau.Contracts.GitHubAppBroker.minted_token()} | {:error, term()})

  @type ci_broker_fn ::
          (String.t(), pos_integer() ->
             {:ok, Tau.Contracts.GitHubAppBroker.minted_token()} | {:error, term()})

  @spec load_manifest(String.t()) ::
          {:ok, %{optional(String.t()) => vault_entry()}} | {:error, atom()}
  def load_manifest(vault_dir) when is_binary(vault_dir) do
    with {:ok, vault_root} <- validate_vault_dir(vault_dir),
         {:ok, raw_entries} <- read_manifest_json(vault_root) do
      parse_manifest_entries(raw_entries, vault_root)
    end
  end

  def load_manifest(_), do: {:error, :invalid_vault_dir}

  @spec build_broker_fn(String.t(), keyword()) :: {:ok, broker_fn()} | {:error, atom()}
  def build_broker_fn(vault_dir, opts \\ []) when is_list(opts) do
    mint_fn = Keyword.get(opts, :mint_fn, &mint_installation_token/5)

    with {:ok, entries} <- load_manifest(vault_dir) do
      {:ok, fn principal, repo -> mint_from_vault(entries, principal, repo, mint_fn) end}
    end
  end

  @spec build_ci_broker_fn(String.t(), keyword()) :: {:ok, ci_broker_fn()} | {:error, atom()}
  def build_ci_broker_fn(vault_dir, opts \\ []) do
    mint = Keyword.get(opts, :mint_fn, &mint_installation_token/5)
    required_scopes = Keyword.get(opts, :required_scopes, %{})

    with {:ok, entries} <- load_manifest(vault_dir),
         {:ok, entry} <- fetch_vault_entry(entries, @ci_principal),
         :ok <- authorize_ci_scopes(entry, required_scopes) do
      {:ok, fn repo, app_id -> mint_ci_token(entry, repo, app_id, mint) end}
    end
  end

  defp authorize_ci_scopes(entry, required_scopes) do
    Enum.reduce_while(required_scopes, :ok, fn {repo, app_id}, :ok ->
      case authorize_ci_scope(entry, repo, app_id) do
        :ok -> {:cont, :ok}
        error -> {:halt, error}
      end
    end)
  end

  defp mint_ci_token(entry, repo, app_id, mint) do
    with :ok <- authorize_ci_scope(entry, repo, app_id) do
      mint.(entry.app_id, entry.pem, entry.installation_id, repo, @ci_permissions)
    end
  end

  defp authorize_ci_scope(entry, repo, app_id) do
    cond do
      entry.app_id != Integer.to_string(app_id) -> {:error, :ci_app_mismatch}
      repo not in entry.repos -> {:error, :repo_not_allowed}
      entry.permissions != @ci_permissions -> {:error, :invalid_ci_app_permissions}
      true -> :ok
    end
  end

  @impl Tau.Contracts.GitHubAppBroker
  def sign_app_jwt(app_id, pem, now_unix)
      when is_binary(app_id) and app_id != "" and is_binary(pem) and is_integer(now_unix) do
    with {:ok, private_key} <- decode_private_key(pem) do
      header = JSON.encode!(%{"alg" => "RS256", "typ" => "JWT"})

      payload =
        JSON.encode!(%{
          "iat" => now_unix - @jwt_backdate_seconds,
          "exp" => now_unix + @jwt_ttl_seconds,
          "iss" => app_id
        })

      signing_input =
        Base.url_encode64(header, padding: false) <>
          "." <> Base.url_encode64(payload, padding: false)

      signature = :public_key.sign(signing_input, :sha256, private_key)
      {:ok, signing_input <> "." <> Base.url_encode64(signature, padding: false)}
    end
  end

  def sign_app_jwt(_, _, _), do: {:error, :invalid_jwt_args}

  @impl Tau.Contracts.GitHubAppBroker
  def mint_installation_token(app_id, pem, installation_id, repo, permissions) do
    mint_installation_token(app_id, pem, installation_id, repo, permissions, [])
  end

  @spec mint_installation_token(
          String.t(),
          String.t(),
          String.t(),
          String.t(),
          map(),
          keyword()
        ) :: {:ok, Tau.Contracts.GitHubAppBroker.minted_token()} | {:error, term()}
  def mint_installation_token(app_id, pem, installation_id, repo, permissions, opts)
      when is_binary(installation_id) and is_binary(repo) and
             is_map(permissions) and map_size(permissions) > 0 do
    now_unix = Keyword.get(opts, :now_unix, System.system_time(:second))
    http_fn = Keyword.get(opts, :http_fn, &default_http_post/3)
    api_base = Keyword.get(opts, :api_base, @github_api_base)

    with :ok <- validate_installation_id(installation_id),
         {:ok, repo_name} <- extract_repo_name(repo),
         {:ok, jwt} <- sign_app_jwt(app_id, pem, now_unix) do
      url = "#{api_base}/app/installations/#{installation_id}/access_tokens"

      headers = [
        {"authorization", "Bearer #{jwt}"},
        {"accept", "application/vnd.github+json"},
        {"x-github-api-version", "2022-11-28"},
        {"user-agent", "tau-control-plane-broker"}
      ]

      body =
        JSON.encode!(%{
          "repositories" => [repo_name],
          "permissions" => permissions
        })

      parse_token_response(http_fn.(url, headers, body))
    end
  end

  def mint_installation_token(_, _, _, _, _, _), do: {:error, :invalid_mint_args}

  defp mint_from_vault(_entries, @ci_principal, _repo, _mint_fn), do: {:error, :ci_broker_only}

  defp mint_from_vault(entries, principal, repo, mint_fn)
       when is_binary(principal) and principal != "" and is_binary(repo) do
    with {:ok, entry} <- fetch_vault_entry(entries, principal),
         {:ok, _repo_name} <- extract_repo_name(repo),
         :ok <- verify_repo_allowed(entry.repos, repo) do
      mint_fn.(entry.app_id, entry.pem, entry.installation_id, repo, entry.permissions)
    end
  end

  defp mint_from_vault(_, _, _, _), do: {:error, :invalid_broker_request}

  defp fetch_vault_entry(entries, principal) do
    case Map.fetch(entries, principal) do
      {:ok, entry} -> {:ok, entry}
      :error -> {:error, :unknown_principal}
    end
  end

  defp verify_repo_allowed(allowed_repos, repo) do
    if repo in allowed_repos, do: :ok, else: {:error, :repo_not_allowed}
  end

  defp validate_vault_dir(vault_dir) do
    clean = String.trim(vault_dir)

    if clean == "" or String.contains?(clean, <<0>>) do
      {:error, :invalid_vault_dir}
    else
      check_vault_dir_stat(Path.expand(clean))
    end
  end

  defp check_vault_dir_stat(expanded) do
    case File.lstat(expanded) do
      {:ok, %File.Stat{type: :directory, mode: mode}} ->
        if Bitwise.band(mode, 0o022) == 0,
          do: {:ok, expanded},
          else: {:error, :insecure_vault_permissions}

      {:ok, %File.Stat{type: :symlink}} ->
        {:error, :symlink_not_allowed}

      {:ok, _} ->
        {:error, :invalid_vault_dir}

      {:error, _} ->
        {:error, :vault_dir_unavailable}
    end
  end

  defp read_manifest_json(vault_root) do
    manifest_path = Path.join(vault_root, @manifest_filename)

    with :ok <- check_regular_file(manifest_path, :manifest_unavailable, :invalid_manifest),
         {:ok, raw} <- File.read(manifest_path),
         {:ok, decoded} when is_map(decoded) <- decode_json(raw) do
      {:ok, decoded}
    else
      {:ok, _} -> {:error, :invalid_manifest}
      {:error, reason} -> {:error, reason}
    end
  end

  defp decode_json(raw) do
    case JSON.decode(raw) do
      {:ok, decoded} -> {:ok, decoded}
      {:error, _} -> {:error, :invalid_manifest}
    end
  end

  defp check_regular_file(path, missing_err, invalid_err) do
    case File.lstat(path) do
      {:ok, %File.Stat{type: :regular, mode: mode}} ->
        if Bitwise.band(mode, 0o022) == 0,
          do: :ok,
          else: {:error, :insecure_manifest_permissions}

      {:ok, %File.Stat{type: :symlink}} ->
        {:error, :symlink_not_allowed}

      {:ok, _} ->
        {:error, invalid_err}

      {:error, _} ->
        {:error, missing_err}
    end
  end

  defp parse_manifest_entries(raw_entries, vault_root) do
    Enum.reduce_while(raw_entries, {:ok, %{}}, fn {entry_key, raw_entry}, {:ok, acc} ->
      put_manifest_entry(acc, entry_key, raw_entry, vault_root)
    end)
  end

  defp put_manifest_entry(acc, entry_key, raw_entry, vault_root) do
    with {:ok, principal, entry} <- parse_manifest_entry(entry_key, raw_entry, vault_root),
         false <- Map.has_key?(acc, principal) do
      {:cont, {:ok, Map.put(acc, principal, entry)}}
    else
      true -> {:halt, {:error, :duplicate_principal}}
      {:error, reason} -> {:halt, {:error, reason}}
    end
  end

  defp parse_manifest_entry(entry_key, raw_entry, vault_root)
       when is_binary(entry_key) and entry_key != "" and is_map(raw_entry) do
    with {:ok, principal} <- parse_principal(entry_key, raw_entry),
         {:ok, app_id} <- fetch_non_empty_string(raw_entry, "app_id"),
         {:ok, installation_id} <- fetch_non_empty_string(raw_entry, "installation_id"),
         :ok <- validate_installation_id(installation_id),
         {:ok, pem_path} <- fetch_non_empty_string(raw_entry, "pem_path"),
         {:ok, repos} <- parse_repos(Map.get(raw_entry, "repos")),
         {:ok, permissions} <- parse_permissions(raw_entry, principal),
         {:ok, pem} <- read_secure_pem(vault_root, pem_path) do
      {:ok, principal,
       %{
         app_id: app_id,
         installation_id: installation_id,
         pem: pem,
         repos: repos,
         permissions: permissions
       }}
    end
  end

  defp parse_manifest_entry(_, _, _), do: {:error, :invalid_manifest}

  defp parse_principal(entry_key, raw_entry) do
    if Map.has_key?(raw_entry, "principal") do
      fetch_non_empty_string(raw_entry, "principal")
    else
      {:ok, entry_key}
    end
  end

  defp fetch_non_empty_string(map, key) do
    case Map.get(map, key) do
      val when is_binary(val) and val != "" -> {:ok, val}
      _ -> {:error, :invalid_manifest}
    end
  end

  defp parse_repos(repos) when is_list(repos) do
    if Enum.all?(repos, &(is_binary(&1) and match?({:ok, _}, extract_repo_name(&1)))) do
      {:ok, repos}
    else
      {:error, :invalid_manifest}
    end
  end

  defp parse_repos(_), do: {:error, :invalid_manifest}

  defp parse_permissions(raw_entry, principal) do
    if Map.has_key?(raw_entry, "permissions") do
      validate_permissions_map(Map.get(raw_entry, "permissions"))
    else
      {:ok, default_permissions_for_principal(principal)}
    end
  end

  defp default_permissions_for_principal("principal.review_app"), do: @review_default_permissions
  defp default_permissions_for_principal(@ci_principal), do: @ci_permissions
  defp default_permissions_for_principal(_principal), do: @default_permissions

  defp validate_permissions_map(perms) when is_map(perms) and map_size(perms) > 0 do
    valid? =
      Enum.all?(perms, fn {k, v} ->
        is_binary(k) and k != "" and is_binary(v) and v != ""
      end)

    if valid?, do: {:ok, perms}, else: {:error, :invalid_manifest}
  end

  defp validate_permissions_map(_), do: {:error, :invalid_manifest}

  defp read_secure_pem(vault_root, pem_path) do
    with {:ok, segments} <- resolve_contained_segments(vault_root, pem_path),
         {:ok, full_path} <- verify_pem_path_segments(vault_root, segments),
         {:ok, pem} when is_binary(pem) and byte_size(pem) > 0 <- File.read(full_path),
         {:ok, _private_key} <- decode_private_key(pem) do
      {:ok, pem}
    else
      {:ok, _} -> {:error, :invalid_pem}
      {:error, reason} -> {:error, reason}
    end
  end

  defp resolve_contained_segments(vault_root, pem_path) do
    if String.contains?(pem_path, <<0>>) do
      {:error, :pem_path_escapes_vault}
    else
      expanded = Path.expand(pem_path, vault_root)
      rel = Path.relative_to(expanded, vault_root)
      prefix = if vault_root == "/", do: "/", else: vault_root <> "/"
      segments = Path.split(rel)

      contained? =
        Path.type(rel) == :relative and
          rel != "." and
          segments != [] and
          not Enum.any?(segments, &(&1 in [".", ".."])) and
          String.starts_with?(expanded, prefix)

      if contained?, do: {:ok, segments}, else: {:error, :pem_path_escapes_vault}
    end
  end

  defp verify_pem_path_segments(vault_root, segments) do
    {dirs, [filename]} = Enum.split(segments, -1)

    with {:ok, parent_dir} <- verify_intermediate_dirs(vault_root, dirs),
         full_path = Path.join(parent_dir, filename),
         :ok <- verify_pem_file_stat(full_path) do
      {:ok, full_path}
    end
  end

  defp verify_intermediate_dirs(vault_root, dirs) do
    Enum.reduce_while(dirs, {:ok, vault_root}, fn dir, {:ok, acc} ->
      case check_intermediate_dir(Path.join(acc, dir)) do
        {:ok, next} -> {:cont, {:ok, next}}
        {:error, reason} -> {:halt, {:error, reason}}
      end
    end)
  end

  defp check_intermediate_dir(path) do
    case File.lstat(path) do
      {:ok, %File.Stat{type: :directory, mode: mode}} ->
        if Bitwise.band(mode, 0o022) == 0,
          do: {:ok, path},
          else: {:error, :insecure_vault_permissions}

      {:ok, %File.Stat{type: :symlink}} ->
        {:error, :symlink_not_allowed}

      {:ok, _} ->
        {:error, :invalid_pem_file}

      {:error, _} ->
        {:error, :pem_unavailable}
    end
  end

  defp verify_pem_file_stat(path) do
    case File.lstat(path) do
      {:ok, %File.Stat{type: :regular, mode: mode}} ->
        if Bitwise.band(mode, 0o077) == 0 do
          :ok
        else
          {:error, :insecure_pem_permissions}
        end

      {:ok, %File.Stat{type: :symlink}} ->
        {:error, :symlink_not_allowed}

      {:ok, _} ->
        {:error, :invalid_pem_file}

      {:error, _} ->
        {:error, :pem_unavailable}
    end
  end

  defp decode_private_key(pem) do
    case :public_key.pem_decode(pem) do
      [entry | _] ->
        case :public_key.pem_entry_decode(entry) do
          {:RSAPrivateKey, _, _, _, _, _, _, _, _, _, _} = key -> {:ok, key}
          _ -> {:error, :invalid_pem}
        end

      [] ->
        {:error, :invalid_pem}
    end
  rescue
    _ -> {:error, :invalid_pem}
  end

  defp validate_installation_id(installation_id) do
    if Regex.match?(~r/^\d+$/, installation_id) do
      :ok
    else
      {:error, :invalid_installation_id}
    end
  end

  defp extract_repo_name(repo) do
    case String.split(repo, "/") do
      [owner, name] ->
        if valid_repo_segment?(owner) and valid_repo_segment?(name) do
          {:ok, name}
        else
          {:error, :invalid_repo}
        end

      _ ->
        {:error, :invalid_repo}
    end
  end

  defp valid_repo_segment?(segment) do
    segment not in ["", ".", ".."] and Regex.match?(~r/^[A-Za-z0-9_.-]+$/, segment)
  end

  defp parse_token_response({:ok, status, resp_body})
       when status in [200, 201] and is_binary(resp_body) do
    case JSON.decode(resp_body) do
      {:ok, %{"token" => token, "expires_at" => expires_at}}
      when is_binary(token) and token != "" and is_binary(expires_at) ->
        {:ok, %{token: token, expires_at: expires_at}}

      _ ->
        {:error, :invalid_broker_response}
    end
  end

  defp parse_token_response({:ok, status, _resp_body}) when status in [200, 201] do
    {:error, :invalid_broker_response}
  end

  defp parse_token_response({:ok, status, _resp_body}), do: {:error, {:github_http_error, status}}
  defp parse_token_response({:error, reason}), do: {:error, reason}

  defp default_http_post(url, headers, body) do
    case HTTP.request(:post, url, headers, body) do
      {:ok, status, _headers, response} -> {:ok, status, response}
      {:error, _reason} = error -> error
    end
  end
end
