defmodule Tau.Adapters.GitHubApp.CheckRuns do
  @moduledoc "Completed Check Runs created and reconciled by the Fleet CI App."

  alias Tau.Adapters.GitHubApp.HTTP
  alias Tau.Contracts.FleetCi
  alias Tau.Contracts.GitHubAppBroker

  @api "https://api.github.com"
  @page_size 100

  @type request :: (atom(), String.t(), [{String.t(), String.t()}], String.t() | nil ->
                      {:ok, non_neg_integer(), binary()} | {:error, term()})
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

    with {:ok, run} <- response(request.(:post, @api <> path, headers, body), 201) do
      if matches?(run, check, app_id),
        do: confirmed(run, check),
        else: {:error, :check_run_mismatch}
    end
  end

  defp find(check, app_id, headers, request) do
    list = fn page -> list_page(check, headers, request, page) end
    matching = fn runs -> Enum.filter(runs, &matches?(&1, check, app_id)) end

    with {:ok, first, total} <- list.(1),
         {:ok, runs} <- remaining_pages(list, matching, total, matching.(first)) do
      case Enum.uniq(runs) do
        [] -> :not_found
        [run] -> confirmed(run, check)
        _ -> {:error, :multiple_matching_check_runs}
      end
    end
  end

  defp remaining_pages(list, matching, total, first) do
    last = div(total + @page_size - 1, @page_size)

    Enum.reduce_while(2..last//1, {:ok, first}, fn page, {:ok, found} ->
      case list.(page) do
        {:ok, runs, _total} -> {:cont, {:ok, matching.(runs) ++ found}}
        {:error, _reason} = error -> {:halt, error}
      end
    end)
  end

  defp list_page(check, headers, request, page) do
    query =
      URI.encode_query(
        check_name: check.check_name,
        filter: "all",
        per_page: @page_size,
        page: page
      )

    url = "#{@api}/repos/#{check.repo_id}/commits/#{check.commit_sha}/check-runs?#{query}"

    case response(request.(:get, url, headers, nil), 200) do
      {:ok, %{"check_runs" => runs, "total_count" => total}}
      when is_list(runs) and is_integer(total) and total >= 0 ->
        {:ok, runs, total}

      {:ok, _body} ->
        {:error, :invalid_check_run_list}

      {:error, _reason} = error ->
        error
    end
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

  defp response({:ok, expected, body}, expected), do: JSON.decode(body)
  defp response({:ok, status, _body}, _expected), do: {:error, {:github_http_error, status}}
  defp response({:error, _reason} = error, _expected), do: error
end
