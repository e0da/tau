defmodule Tau.Adapters.GitHubApp.CheckRuns do
  @moduledoc "Completed Check Runs created and reconciled by the Fleet CI App."

  alias Tau.Adapters.GitHubApp.HTTP
  alias Tau.Contracts.FleetCi
  alias Tau.Contracts.GitHubAppBroker

  @api "https://api.github.com"
  @page_size 100

  @type request :: (atom(), String.t(), [{String.t(), String.t()}], String.t() | nil ->
                      {:ok, non_neg_integer(), [{String.t(), String.t()}], binary()}
                      | {:error, term()})
  @type mint :: (-> {:ok, GitHubAppBroker.minted_token()} | {:error, term()})

  @spec port(String.t(), pos_integer(), mint(), request()) :: FleetCi.check_projection()
  def port(repo, app_id, mint, request \\ &HTTP.request/4) do
    %{
      create: fn check -> scoped(check, repo, mint, &create(&1, app_id, &2, request)) end,
      find: fn check -> scoped(check, repo, mint, &find(&1, app_id, &2, request)) end
    }
  end

  defp scoped(%{repo_id: repo} = check, repo, mint, action) do
    with {:ok, %{token: token}} <- mint.(), do: action.(check, headers(token))
  end

  defp scoped(_check, _repo, _mint, _action), do: {:error, :check_run_repo_mismatch}

  defp headers(token) do
    [
      {"authorization", "Bearer #{token}"},
      {"accept", "application/vnd.github+json"},
      {"x-github-api-version", "2022-11-28"},
      {"user-agent", "tau-control-plane-broker"}
    ]
  end

  defp create(check, app_id, headers, request) do
    path = "/repos/#{check.repo_id}/check-runs"

    body =
      JSON.encode!(%{
        name: check.check_name,
        head_sha: check.commit_sha,
        external_id: check.external_id,
        status: "completed",
        conclusion: conclusion(check.verdict),
        output: %{title: check.check_name, summary: check.summary}
      })

    with {:ok, run, _headers} <- response(request.(:post, @api <> path, headers, body), 201) do
      if matches?(run, check, app_id),
        do: confirmed(run, check),
        else: {:error, :check_run_mismatch}
    end
  end

  defp find(check, app_id, headers, request) do
    suites_path = "/repos/#{check.repo_id}/commits/#{check.commit_sha}/check-suites"
    params = [app_id: app_id]

    with {:ok, suites} <- list(suites_path, params, "check_suites", headers, request),
         {:ok, matches} <- matching_runs(suites, check, app_id, headers, request) do
      case Enum.uniq(matches) do
        [] -> :not_found
        [run] -> confirmed(run, check)
        _ -> {:error, :multiple_matching_check_runs}
      end
    end
  end

  defp matching_runs(suites, check, app_id, headers, request) do
    Enum.reduce_while(suites, {:ok, []}, fn suite, {:ok, found} ->
      case suite_runs(suite, check, app_id, headers, request) do
        {:ok, runs} -> {:cont, {:ok, Enum.filter(runs, &matches?(&1, check, app_id)) ++ found}}
        {:error, _reason} = error -> {:halt, error}
      end
    end)
  end

  defp suite_runs(
         %{"id" => id, "head_sha" => sha, "app" => %{"id" => app_id}},
         check,
         app_id,
         headers,
         request
       )
       when is_integer(id) and id > 0 and sha == check.commit_sha do
    path = "/repos/#{check.repo_id}/check-suites/#{id}/check-runs"
    list(path, [check_name: check.check_name, filter: "all"], "check_runs", headers, request)
  end

  defp suite_runs(_suite, _check, _app_id, _headers, _request), do: {:ok, []}

  defp list(path, params, key, headers, request) do
    fetch = fn page ->
      query = URI.encode_query(params ++ [per_page: @page_size, page: page])
      response(request.(:get, "#{@api}#{path}?#{query}", headers, nil), 200)
    end

    pages(fetch, key, 1, [])
  end

  defp pages(fetch, key, page, found) do
    case fetch.(page) do
      {:ok, %{^key => rows}, headers} when is_list(rows) ->
        if next_page?(headers),
          do: pages(fetch, key, page + 1, rows ++ found),
          else: {:ok, rows ++ found}

      {:ok, _body, _headers} ->
        {:error, :invalid_check_run_list}

      {:error, _reason} = error ->
        error
    end
  end

  defp next_page?(headers) do
    Enum.any?(headers, fn
      {"link", value} -> Regex.match?(~r/;\s*rel="next"(?:\s*[,;]|$)/, value)
      _ -> false
    end)
  end

  defp matches?(%{"app" => %{"id" => app_id}} = run, check, app_id) do
    run["head_sha"] == check.commit_sha and run["name"] == check.check_name and
      run["external_id"] == check.external_id
  end

  defp matches?(_run, _check, _app_id), do: false

  defp confirmed(%{"id" => id, "status" => "completed", "conclusion" => actual}, check) do
    cond do
      actual != conclusion(check.verdict) -> {:error, :check_run_verdict_mismatch}
      FleetCi.valid_check_run_id?(id) -> {:ok, id}
      true -> {:error, :invalid_check_run_id}
    end
  end

  defp confirmed(_run, _check), do: {:error, :check_run_unconfirmed}

  defp conclusion("success"), do: "success"
  defp conclusion(verdict) when verdict in ["failure", "infra_error"], do: "failure"

  defp response({:ok, expected, headers, body}, expected) do
    with {:ok, decoded} <- JSON.decode(body), do: {:ok, decoded, headers}
  end

  defp response({:ok, status, _headers, _body}, _expected),
    do: {:error, {:github_http_error, status}}

  defp response({:error, _reason} = error, _expected), do: error
end
